"""Global Background Growth Director (`GrowthDirector` & `GrowthDaemon`).

Watches completed missions and real-world outcome receipts across workspaces, attributes
Prediction-vs-Reality wins and misses to individual `Person`s, `Skill`s, and `org.py`
topologies, and routes bounded, Answer-Guard-clean growth proposals (Prune before Promote).

Anti-Goodhart invariants:
  1. Never invent cognitive cards from ungrounded AI-only self-play: at least one objective
     signal (external OUTCOME receipt, deterministic GATE run, HUMAN_RESOLUTION, or hard
     validator/prose-rebuttal failure) is required before proposing cognitive growth.
  2. Prune before Promote: when a Person is at `max_active_cards` (default 8), proposals
     explicitly nominate the lowest-utility/oldest card to evict before inserting a new one.
  3. Code over Prose: structural/verifiable defects route to `org_mutation` (Gate/Parallel)
     or `skill_graduate` rather than bloating persona prose.
  4. Human-safe staging: cognitive mutations land as idempotent Proposals in
     `PERSONA_ORG_HOME/growth/proposals.json` and apply cleanly on explicit approval.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone
import errno
try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
from typing import Any, Iterator

from .org_synth import diagnose_project_org, evolve_org_py
from .people import PeopleRegistry, PersonRuntime
from .scheduler import TaskScheduler
from .skills_engine import default_org_skills_dir
from .spec import canonical_sha256, check_answer_guard

VALID_OUTCOME_RESULTS = frozenset({"pass", "fail", "partial"})
DEFAULT_MAX_ACTIVE_CARDS = 8
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _atomic_write_text(path: Path, text: str) -> None:
    """Atomically write UTF-8 text via same-directory temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(text)
            fh.flush()
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _write_no_follow(path: Path, text: str, *, mode: int) -> None:
    """Write UTF-8 text without following a symlink at `path` (TOCTOU-safe via O_NOFOLLOW + fchmod)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags, mode)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f"Refusing to write through symlink: {path}") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Refusing to write to non-regular file: {path}")
        if hasattr(os, "fchmod"):
            os.fchmod(fd, mode)
        data = text.encode("utf-8")
        view = memoryview(data)
        written = 0
        while written < len(data):
            written += os.write(fd, view[written:])
    finally:
        os.close(fd)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slug(text: str, max_len: int = 36) -> str:
    s = _SLUG_RE.sub("-", (text or "").lower()).strip("-")
    return (s[:max_len].strip("-") or "lesson")


def default_growth_dir() -> Path:
    base = os.environ.get("PERSONA_ORG_HOME")
    if base:
        return Path(base).expanduser().resolve() / "growth"
    return (Path.home() / ".persona-org" / "growth").expanduser().resolve()


def _sanitize_for_answer_guard(text: str) -> str:
    """Strip one-off dates/PR IDs so distilled general lessons pass Answer-Guard cleanly."""
    out = re.sub(r"\b202\d-\d{2}-\d{2}\b", "<date>", text or "")
    out = re.sub(r"#\d{3,5}\b", "#<id>", out)
    return out.strip()


def record_outcome(
    project_dir: Path,
    *,
    result: str,
    summary: str,
    source: str = "operator",
    missed_issues: list[str] | None = None,
    false_positives: list[str] | None = None,
    metrics: dict[str, Any] | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    """Append an objective real-world Outcome receipt into `<project>/.team/outcomes.jsonl`."""
    res_norm = str(result or "").strip().lower()
    if res_norm not in VALID_OUTCOME_RESULTS:
        raise ValueError(f"Invalid outcome result {result!r} (expected one of {sorted(VALID_OUTCOME_RESULTS)})")
    summary_clean = (summary or "").strip()
    if not summary_clean:
        raise ValueError("Outcome summary must be non-empty")

    root = Path(project_dir).expanduser().resolve()
    team_dir = root / ".team"
    team_dir.mkdir(parents=True, exist_ok=True)
    outcomes_path = team_dir / "outcomes.jsonl"

    entry = {
        "schema_version": 1,
        "record_type": "OUTCOME",
        "outcome_id": f"out-{hashlib.sha256(f'{_now_iso()}:{res_norm}:{summary_clean}'.encode('utf-8')).hexdigest()[:10]}",
        "at": _now_iso(),
        "result": res_norm,
        "source": (source or "operator").strip(),
        "summary": summary_clean,
        "missed_issues": [str(x).strip() for x in (missed_issues or ()) if str(x).strip()],
        "false_positives": [str(x).strip() for x in (false_positives or ()) if str(x).strip()],
        "metrics": dict(metrics or {}),
        "tags": [str(t).strip() for t in (tags or ()) if str(t).strip()],
    }
    # Bind tagged observations now. A later scan may see a different team.
    if any(t.startswith(("topic:", "staffing:")) for t in entry["tags"]):
        from .consolidation import staffing_at_outcome

        entry["staffing"] = staffing_at_outcome(root)
    with outcomes_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def read_outcomes(project_dir: Path) -> list[dict[str, Any]]:
    p = Path(project_dir).expanduser().resolve() / ".team" / "outcomes.jsonl"
    if not p.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                rows.append(obj)
        except Exception:
            continue
    return rows


def _workspace_trace_digest(project_dir: Path) -> str:
    root = Path(project_dir).expanduser().resolve()
    parts: dict[str, str] = {}
    for rel in (".team/decisions.jsonl", ".team/outcomes.jsonl", "gate_report.json", "org.py"):
        f = root / rel
        if f.is_file():
            parts[rel] = hashlib.sha256(f.read_bytes()).hexdigest()
    return canonical_sha256(parts)


def _reflection_inputs(root, all_rows):
    gate_rows = [r for r in all_rows if r.get("record_type") == "GATE" or (
        r.get("record_type") == "DECISION" and r.get("protocol") == "GATE"
        and r.get("provider") == "deterministic" and not r.get("advisory")
    )]
    human_rows = [r for r in all_rows if r.get("record_type") == "HUMAN_RESOLUTION"]
    outcomes = read_outcomes(root)
    return gate_rows, human_rows, outcomes


class GrowthDirector:
    """Global Meta-Coach that reflects on completed missions and routes growth to People, Skills, and org.py."""

    def __init__(
        self,
        *,
        growth_dir: Path | None = None,
        global_people_dir: Path | None = None,
        global_skills_dir: Path | None = None,
        max_active_cards: int = DEFAULT_MAX_ACTIVE_CARDS,
        require_ablation_for_skills: bool = False,
    ) -> None:
        self.growth_dir = (growth_dir or default_growth_dir()).expanduser().resolve()
        self.global_people_dir = global_people_dir
        self.global_skills_dir = global_skills_dir
        self.max_active_cards = max(1, int(max_active_cards))
        self.require_ablation_for_skills = bool(require_ablation_for_skills)
        self.proposals_path = self.growth_dir / "proposals.json"
        self.ledger_path = self.growth_dir / "evolution_ledger.jsonl"
        self.state_path = self.growth_dir / "state.json"
        self.lock_path = self.growth_dir / ".growth.lock"
        self._lock = threading.Lock()

    def _ensure_dir(self) -> None:
        self.growth_dir.mkdir(parents=True, exist_ok=True)

    @contextlib.contextmanager
    def _file_lock(self) -> Iterator[None]:
        """Acquire in-process thread lock plus cross-process advisory file lock on growth_dir/.growth.lock."""
        with self._lock:
            self._ensure_dir()
            if fcntl is None:  # pragma: no cover - non-POSIX fallback
                yield
                return
            fd = os.open(str(self.lock_path), os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _load_proposals(self) -> list[dict[str, Any]]:
        if not self.proposals_path.is_file():
            return []
        try:
            data = json.loads(self.proposals_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_proposals(self, rows: list[dict[str, Any]]) -> None:
        self._ensure_dir()
        _atomic_write_text(
            self.proposals_path,
            json.dumps(rows, indent=2, ensure_ascii=False) + "\n",
        )

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"workspaces": {}, "updated_at": None}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {"workspaces": {}, "updated_at": None}
        except Exception:
            return {"workspaces": {}, "updated_at": None}

    def _save_state(self, st: dict[str, Any]) -> None:
        self._ensure_dir()
        st["updated_at"] = _now_iso()
        _atomic_write_text(self.state_path, json.dumps(st, indent=2, ensure_ascii=False) + "\n")

    def _append_ledger(self, record: dict[str, Any]) -> None:
        self._ensure_dir()
        row = {"at": _now_iso(), **record}
        with self.ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    def read_ledger(self) -> list[dict[str, Any]]:
        if not self.ledger_path.is_file():
            return []
        out: list[dict[str, Any]] = []
        for line in self.ledger_path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    out.append(obj)
            except Exception:
                continue
        return out

    def list_proposals(self, *, status: str | None = None) -> list[dict[str, Any]]:
        with self._file_lock():
            rows = self._load_proposals()
        if status:
            return [r for r in rows if r.get("status") == status]
        return rows

    def _pick_eviction_candidate(self, rt: PersonRuntime) -> str | None:
        """Select lowest-utility / oldest active card when Person is at or above cap (Prune before Promote)."""
        active = rt.list_cards(include_inactive=False)
        if len(active) < self.max_active_cards:
            return None
        active.sort(key=lambda c: (c.helpful - c.unhelpful, c.uses, c.last_used or "", c.id))
        return active[0].id

    def _make_proposal_id(self, fingerprint_payload: dict[str, Any]) -> str:
        return f"gp-{canonical_sha256(fingerprint_payload)[:12]}"

    def reflect(
        self,
        project_dir: Path,
        *,
        auto_score_cards: bool = True,
        force: bool = False,
    ) -> dict[str, Any]:
        """Analyze one workspace's decisions, gates, human resolutions, and outcomes; emit Growth Proposals."""
        root = Path(project_dir).expanduser().resolve()
        if not (root / "teams").is_dir():
            raise ValueError(f"Not a valid persona-org workspace (missing teams/): {root}")

        trace_digest = _workspace_trace_digest(root)
        with self._file_lock():
            st = self._load_state()
            prev = (st.get("workspaces") or {}).get(str(root))
            if not force and prev and prev.get("trace_digest") == trace_digest:
                return {
                    "status": "UNCHANGED",
                    "project_dir": str(root),
                    "project_id": str(prev.get("project_id") or root.name),
                    "trace_digest": trace_digest,
                    "new_proposals": [],
                    "card_feedback_applied": [],
                }

        sched = TaskScheduler(root, workspace_root=root)
        proj_id = sched.project.spec.project_id if sched.project else root.name
        all_rows = sched.bb.read_decisions()
        decisions = [r for r in all_rows if r.get("record_type") == "DECISION"]
        gate_rows, human_rows, outcomes = _reflection_inputs(root, all_rows)

        # Resolve concrete People participating in this workspace
        reg_ppl = PeopleRegistry(root, global_dir=self.global_people_dir)
        role_people: dict[str, PersonRuntime] = {}
        for role in sched.team.roster:
            p_rt = sched.resolve_person_for_role(role)
            if p_rt is None and sched.project is not None:
                pid = sched.project.spec.assignments.get(role)
                if pid:
                    p_rt = reg_ppl.get(pid)
            if p_rt is not None:
                role_people[role] = p_rt

        # Check objective signals (Anti-Goodhart Gate)
        has_cal_failures = False
        for p_rt in role_people.values():
            cal = p_rt.load_calibration()
            if int(cal.get("validator_failures") or 0) > 0 or int(cal.get("prose_only_rebuttals") or 0) > 0:
                has_cal_failures = True
        has_objective_signal = bool(outcomes or gate_rows or human_rows or has_cal_failures)

        if not has_objective_signal:
            with self._file_lock():
                st = self._load_state()
                st.setdefault("workspaces", {})[str(root)] = {
                    "project_id": proj_id,
                    "trace_digest": trace_digest,
                    "last_reflected_at": _now_iso(),
                    "status": "SKIPPED_NO_OBJECTIVE_SIGNAL",
                }
                self._save_state(st)
            return {
                "status": "SKIPPED_NO_OBJECTIVE_SIGNAL",
                "project_dir": str(root),
                "project_id": proj_id,
                "reason": "No objective feedback signal (OUTCOME, GATE, HUMAN_RESOLUTION, or hard validator failure) yet — skipping to prevent self-play Goodharting.",
                "new_proposals": [],
                "card_feedback_applied": [],
            }

        # Build attribution findings
        candidates: list[dict[str, Any]] = []
        card_feedback_applied: list[dict[str, Any]] = []
        disconfirmed_notes: list[dict[str, Any]] = []

        # Helper to map roles by role_type
        blind_roles = [r for r in sched.team.roster if sched.personas[r].context_contract.get("anonymize_sources")]
        builder_roles = [r for r in sched.team.roster if sched.personas[r].role_type in ("builder", "worker")]
        advisor_roles = [r for r in sched.team.roster if sched.personas[r].role_type == "advisor"]

        # Keep legacy proposal fingerprints so replay never reopens a reviewed outcome.
        # Suffix only the stored card ID: distinct corrections can have identical ASCII slugs.
        # 1. External Outcomes (Prediction vs Reality)
        for out in outcomes:
            res = str(out.get("result") or "")
            summary = str(out.get("summary") or "")
            src_label = str(out.get("source") or "external")
            missed = list(out.get("missed_issues") or [])
            fps = list(out.get("false_positives") or [])

            tags = list(dict.fromkeys(out.get("tags") or []))
            # Staffing observations belong to the organizer, not to a blind reviewer.
            if {"staffing:missing-research", "staffing:excess-research"}.intersection(tags):
                continue
            topics = [t for t in tags if t.startswith("topic:")]
            miss_tags = list(dict.fromkeys(["growth", "anti-pattern", *tags]))
            if res in ("fail", "partial") or missed:
                # Did any blind critic rubber-stamp APPROVE before a real failure?
                approving_critics = [
                    d for d in decisions
                    if d.get("persona") in blind_roles and d.get("verdict") == "APPROVE"
                ]
                target_roles = [d["persona"] for d in approving_critics] or blind_roles or builder_roles
                seen_pids: set[str] = set()
                for role in target_roles:
                    p_rt = role_people.get(role)
                    if p_rt is None or p_rt.spec.person_id in seen_pids:
                        continue
                    seen_pids.add(p_rt.spec.person_id)
                    defect_text = "; ".join(missed) if missed else summary
                    clean_title = _sanitize_for_answer_guard(f"Catch missed failure: {defect_text[:68]}")
                    clean_body = _sanitize_for_answer_guard(
                        f"Real outcome ({src_label}) disconfirmed prior approval. "
                        f"Always verify explicitly before approving: {defect_text}. "
                        f"Demand runnable evidence or line-anchored counterexample."
                    )
                    card_id = f"growth-{_slug(defect_text, 28)}"
                    evict_id = self._pick_eviction_candidate(p_rt)
                    fp = {"kind": "person_card", "person_id": p_rt.spec.person_id, "card_id": card_id, "outcome_id": out.get("outcome_id")}
                    card_id += "-" + canonical_sha256([proj_id, defect_text, sorted(topics)])[:12]
                    candidates.append(
                        {
                            "proposal_id": self._make_proposal_id(fp),
                            "kind": "person_card",
                            "target_type": "person",
                            "target_id": p_rt.spec.person_id,
                            "role": role,
                            "project_id": proj_id,
                            "project_dir": str(root),
                            "evidence": f"Prediction vs Reality miss ({src_label}): {summary}",
                            "payload": {
                                "card_id": card_id,
                                "title": clean_title,
                                "body": clean_body,
                                "card_kind": "anti_pattern",
                                "general": True,
                                "tags": miss_tags if topics else miss_tags[:6],
                                "sources": [f"outcome:{src_label}:{proj_id}"],
                                "evict_card_id": evict_id,
                            },
                            "status": "pending",
                            "created_at": _now_iso(),
                        }
                    )
                    disconfirmed_notes.append(
                        {
                            "event": "disconfirmed_prediction",
                            "project_id": proj_id,
                            "person_id": p_rt.spec.person_id,
                            "role": role,
                            "prediction": "APPROVE" if approving_critics else "PASS",
                            "reality": f"{res}: {defect_text}",
                        }
                    )

            if fps:
                for role in blind_roles:
                    p_rt = role_people.get(role)
                    if p_rt is None:
                        continue
                    fp_text = "; ".join(fps)
                    card_id = f"cal-{_slug(fp_text, 28)}"
                    evict_id = self._pick_eviction_candidate(p_rt)
                    fp_key = {"kind": "person_card", "person_id": p_rt.spec.person_id, "card_id": card_id, "outcome_id": out.get("outcome_id")}
                    card_id += "-" + canonical_sha256([proj_id, fp_text, sorted(topics)])[:12]
                    candidates.append(
                        {
                            "proposal_id": self._make_proposal_id(fp_key),
                            "kind": "person_card",
                            "target_type": "person",
                            "target_id": p_rt.spec.person_id,
                            "role": role,
                            "project_id": proj_id,
                            "project_dir": str(root),
                            "evidence": f"False-positive calibration ({src_label}): {fp_text}",
                            "payload": {
                                "card_id": card_id,
                                "title": _sanitize_for_answer_guard(f"Avoid false positive: {fp_text[:68]}"),
                                "body": _sanitize_for_answer_guard(
                                    f"External feedback ({src_label}) flagged a false positive: {fp_text}. "
                                    "Restrict blockers to verifiable regressions or spec violations."
                                ),
                                "card_kind": "lesson",
                                "general": True,
                                "tags": ["growth", "calibration", *topics],
                                "sources": [f"outcome:{src_label}:{proj_id}"],
                                "evict_card_id": evict_id,
                            },
                            "status": "pending",
                            "created_at": _now_iso(),
                        }
                    )

            if res == "pass" and auto_score_cards:
                # Reward active cards on participating People whose project succeeded objectively!
                for role, p_rt in role_people.items():
                    active_cards = p_rt.list_cards(include_inactive=False)
                    if not active_cards:
                        continue
                    # Boost top-1 most relevant/recent active card to avoid inflating every card blindly
                    top_card = sorted(active_cards, key=lambda c: (-(c.helpful - c.unhelpful), c.id))[0]
                    updated = p_rt.record_card_use(top_card.id, helpful=True)
                    card_feedback_applied.append(
                        {
                            "person_id": p_rt.spec.person_id,
                            "card_id": top_card.id,
                            "helpful": updated.helpful,
                            "reason": f"Objective pass outcome ({src_label})",
                        }
                    )

        # 2. Gate failures -> attribute concrete builder lesson
        gate_fails = [g for g in gate_rows if g.get("verdict") == "GATE_FAIL"]
        if gate_fails:
            last_fail = gate_fails[-1]
            failures = list((last_fail.get("payload") or {}).get("failures") or [])
            fail_msg = "; ".join(str(x) for x in failures[:2]) or "Deterministic gate failed"
            for role in builder_roles:
                p_rt = role_people.get(role)
                if p_rt is None:
                    continue
                card_id = f"gate-{_slug(fail_msg, 28)}"
                evict_id = self._pick_eviction_candidate(p_rt)
                fp = {"kind": "person_card", "person_id": p_rt.spec.person_id, "card_id": card_id, "project_id": proj_id}
                candidates.append(
                    {
                        "proposal_id": self._make_proposal_id(fp),
                        "kind": "person_card",
                        "target_type": "person",
                        "target_id": p_rt.spec.person_id,
                        "role": role,
                        "project_id": proj_id,
                        "project_dir": str(root),
                        "evidence": f"Deterministic gate failure ({last_fail.get('gate', 'verify_gate')}): {fail_msg}",
                        "payload": {
                            "card_id": card_id,
                            "title": _sanitize_for_answer_guard(f"Run gate pre-check before handoff: {fail_msg[:60]}"),
                            "body": _sanitize_for_answer_guard(
                                f"Deterministic gate caught a pre-handoff defect ({fail_msg}). "
                                "Run local verification and confirm non-empty diff before emitting PATCH_READY."
                            ),
                            "card_kind": "anti_pattern",
                            "general": True,
                            "tags": ["growth", "gate", "verification"],
                            "sources": [f"gate:{proj_id}"],
                            "evict_card_id": evict_id,
                        },
                        "status": "pending",
                        "created_at": _now_iso(),
                    }
                )

        # 3. Human Override -> attribute calibration card to advisor
        for hr in human_rows:
            if str(hr.get("action") or "").lower() == "override":
                note = str(hr.get("note") or "Human operator overrode advisor decision")
                for role in advisor_roles:
                    p_rt = role_people.get(role)
                    if p_rt is None:
                        continue
                    card_id = f"hitl-{_slug(note, 28)}"
                    evict_id = self._pick_eviction_candidate(p_rt)
                    fp = {"kind": "person_card", "person_id": p_rt.spec.person_id, "card_id": card_id, "decision_id": hr.get("target_decision_id")}
                    candidates.append(
                        {
                            "proposal_id": self._make_proposal_id(fp),
                            "kind": "person_card",
                            "target_type": "person",
                            "target_id": p_rt.spec.person_id,
                            "role": role,
                            "project_id": proj_id,
                            "project_dir": str(root),
                            "evidence": f"Human HITL override on {hr.get('target_decision_id')}: {note}",
                            "payload": {
                                "card_id": card_id,
                                "title": _sanitize_for_answer_guard(f"Align sign-off bar: {note[:64]}"),
                                "body": _sanitize_for_answer_guard(
                                    f"Human operator overrode prior advisor verdict with feedback: {note}. "
                                    "Verify this constraint before escalating final sign-off."
                                ),
                                "card_kind": "lesson",
                                "general": True,
                                "tags": ["growth", "hitl", "calibration"],
                                "sources": [f"hitl:{proj_id}"],
                                "evict_card_id": evict_id,
                            },
                            "status": "pending",
                            "created_at": _now_iso(),
                        }
                    )

        # 4. Skill Graduation check: if a Person accumulated >=2 verified general cards (helpful >= 1), propose graduating to shared SKILL.md!
        for role, p_rt in role_people.items():
            verified_general = [
                c for c in p_rt.list_cards(include_inactive=False)
                if c.general and c.helpful >= 1 and not check_answer_guard(f"{c.title}\n{c.body}")
            ]
            if len(verified_general) >= 2:
                skill_slug = f"{_slug(p_rt.spec.person_id, 18)}-playbook"
                if skill_slug not in p_rt.spec.skills:
                    card_ids = [c.id for c in verified_general[:4]]
                    fp = {"kind": "skill_graduate", "person_id": p_rt.spec.person_id, "skill_name": skill_slug, "cards": sorted(card_ids)}
                    candidates.append(
                        {
                            "proposal_id": self._make_proposal_id(fp),
                            "kind": "skill_graduate",
                            "target_type": "skill",
                            "target_id": skill_slug,
                            "role": role,
                            "project_id": proj_id,
                            "project_dir": str(root),
                            "evidence": f"@{p_rt.spec.person_id} accumulated {len(verified_general)} verified general cards (helpful >= 1).",
                            "payload": {
                                "person_id": p_rt.spec.person_id,
                                "skill_name": skill_slug,
                                "card_ids": card_ids,
                                "description": f"Graduated field playbook from @{p_rt.spec.person_id} ({role}).",
                            },
                            "status": "pending",
                            "created_at": _now_iso(),
                        }
                    )

        # 5. Structural Org Diagnosis (Code/Topology over Prose!)
        try:
            diag = diagnose_project_org(sched)
            actionable = [
                s for s in (diag.get("suggestions") or [])
                if s.get("kind") in ("missing_deterministic_gate", "weak_audit_gate", "single_draft_anchoring")
            ]
            if actionable and (root / "org.py").is_file():
                kinds = sorted({str(s["kind"]) for s in actionable})
                fp = {"kind": "org_mutation", "project_id": proj_id, "kinds": kinds}
                candidates.append(
                    {
                        "proposal_id": self._make_proposal_id(fp),
                        "kind": "org_mutation",
                        "target_type": "org",
                        "target_id": proj_id,
                        "role": "org",
                        "project_id": proj_id,
                        "project_dir": str(root),
                        "evidence": "; ".join(f"{s['kind']} ({s['evidence']})" for s in actionable[:3]),
                        "payload": {
                            "project_dir": str(root),
                            "mutations": kinds,
                            "gate_cmd": "pytest -q",
                        },
                        "status": "pending",
                        "created_at": _now_iso(),
                    }
                )
        except Exception:
            pass

        # Deduplicate against existing proposals & persist
        new_proposals: list[dict[str, Any]] = []
        with self._file_lock():
            existing = self._load_proposals()
            existing_ids = {str(r.get("proposal_id")) for r in existing}
            for cand in candidates:
                if cand["proposal_id"] not in existing_ids:
                    existing.append(cand)
                    existing_ids.add(cand["proposal_id"])
                    new_proposals.append(cand)
            self._save_proposals(existing)

            st = self._load_state()
            st.setdefault("workspaces", {})[str(root)] = {
                "project_id": proj_id,
                "trace_digest": trace_digest,
                "last_reflected_at": _now_iso(),
                "status": "REFLECTED",
                "new_proposals_count": len(new_proposals),
                "new_proposal_ids": [p["proposal_id"] for p in new_proposals],
            }
            self._save_state(st)

        for dn in disconfirmed_notes:
            self._append_ledger(dn)
        if new_proposals or card_feedback_applied:
            self._append_ledger(
                {
                    "event": "reflection_completed",
                    "project_id": proj_id,
                    "new_proposals": [p["proposal_id"] for p in new_proposals],
                    "card_feedback_count": len(card_feedback_applied),
                }
            )

        return {
            "status": "REFLECTED",
            "project_dir": str(root),
            "project_id": proj_id,
            "trace_digest": trace_digest,
            "objective_signals": {
                "outcomes": len(outcomes),
                "gates": len(gate_rows),
                "human_resolutions": len(human_rows),
            },
            "new_proposals": new_proposals,
            "card_feedback_applied": card_feedback_applied,
            "disconfirmed_predictions": disconfirmed_notes,
        }

    def apply_proposal(
        self,
        proposal_id: str,
        *,
        note: str = "Approved via GrowthDirector",
        ablation_report: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Apply a pending Growth Proposal cleanly (Prune before Promote + Blinded Ablation + FTS5 reindex)."""
        pruned_payload: dict[str, Any] | None = None
        with self._file_lock():
            rows = self._load_proposals()
            target = next((r for r in rows if r.get("proposal_id") == proposal_id), None)
            if target is None:
                raise ValueError(f"Growth proposal {proposal_id!r} not found")
            if target.get("status") != "pending":
                return {"status": "already_resolved", "proposal": target}

            kind = target["kind"]
            if kind == "skill_graduate" and self.require_ablation_for_skills and ablation_report is None:
                raise ValueError(
                    "Skill graduation requires a passing blinded ablation_report when require_ablation_for_skills=True"
                )
            if ablation_report is not None:
                if not isinstance(ablation_report, dict):
                    raise ValueError("ablation_report must be a dict produced by evaluate_blinded_ablation()")
                dec = str(ablation_report.get("decision") or "").upper()
                if dec == "PRUNE":
                    raw_reasons = ablation_report.get("reasons")
                    if isinstance(raw_reasons, list):
                        reasons = "; ".join(str(x) for x in raw_reasons)
                    elif isinstance(raw_reasons, str):
                        reasons = raw_reasons.strip()
                    else:
                        reasons = ""
                    prune_note = f"Pruned by blinded ablation gate{(': ' + reasons) if reasons else ''}"
                    for r in rows:
                        if r.get("proposal_id") == proposal_id:
                            r["status"] = "rejected"
                            r["resolved_at"] = _now_iso()
                            r["resolution_note"] = prune_note
                            r["ablation_decision"] = "PRUNE"
                            target = r
                            break
                    self._save_proposals(rows)
                    pruned_payload = {
                        "proposal": target,
                        "ablation": ablation_report,
                        "note": prune_note,
                    }
                elif dec != "PROMOTE" or ablation_report.get("ok") is not True:
                    raise ValueError(
                        f"Blinded ablation gate did not pass (decision={dec or 'UNKNOWN'}): "
                        "collect more replicates or use a cross-family judge before promoting"
                    )
                else:
                    if ablation_report.get("cross_family_ok") is False:
                        raise ValueError("Blinded ablation report failed cross-family judge check")
                    n_rep = ablation_report.get("n_replicates")
                    min_rep = ablation_report.get("min_replicates", 1)
                    if (
                        type(n_rep) is not int
                        or type(min_rep) is not int
                        or min_rep < 1
                        or n_rep < min_rep
                    ):
                        raise ValueError(
                            f"Blinded ablation report has invalid replicate counts (n_replicates={n_rep!r}, min_replicates={min_rep!r})"
                        )
                    rep_target = str(ablation_report.get("target") or "").strip()
                    if rep_target and rep_target != "unnamed_prose_candidate":
                        norm_rep_target = rep_target.split(":", 1)[-1]
                        expected_tid = str(target.get("target_id") or "").strip()
                        if expected_tid and norm_rep_target != expected_tid:
                            raise ValueError(
                                f"Blinded ablation report target {rep_target!r} does not match proposal target_id {expected_tid!r}"
                            )

            if pruned_payload is None:
                payload = target.get("payload") or {}
                proj_dir = Path(str(target.get("project_dir") or ".")).expanduser().resolve()
                reg_ppl = PeopleRegistry(
                    proj_dir if (proj_dir / "people").is_dir() else None,
                    global_dir=self.global_people_dir,
                )
                applied_detail: dict[str, Any] = {}

                if kind == "person_card":
                    p_rt = reg_ppl.require(str(target["target_id"]))
                    evict_id = payload.get("evict_card_id")
                    if evict_id:
                        try:
                            p_rt.evict_card(str(evict_id), reason=f"Pruned to make room for {payload['card_id']}")
                            applied_detail["evicted_card_id"] = str(evict_id)
                        except Exception:
                            pass
                    card = p_rt.add_card(
                        card_id=str(payload["card_id"]),
                        title=str(payload["title"]),
                        body=str(payload["body"]),
                        kind=str(payload.get("card_kind") or "lesson"),
                        general=bool(payload.get("general", True)),
                        tags=list(payload.get("tags") or []),
                        sources=list(payload.get("sources") or []),
                        project_origin=str(target.get("project_id") or ""),
                    )
                    applied_detail.update({"person_id": p_rt.spec.person_id, "card_id": card.id, "title": card.title})

                elif kind == "skill_graduate":
                    p_rt = reg_ppl.require(str(payload["person_id"]))
                    dest_skills = self.global_skills_dir or default_org_skills_dir()
                    grad = p_rt.graduate_to_skill(
                        str(payload["skill_name"]),
                        card_ids=list(payload.get("card_ids") or []) or None,
                        min_helpful=1,
                        description=str(payload.get("description") or ""),
                        dest_root=dest_skills,
                        force=True,
                    )
                    p_rt.equip_skill(str(payload["skill_name"]))
                    applied_detail = grad

                elif kind == "org_mutation":
                    sched = TaskScheduler(proj_dir, workspace_root=proj_dir)
                    applied_detail = evolve_org_py(
                        sched,
                        gate_cmd=str(payload.get("gate_cmd") or "pytest -q"),
                        apply=True,
                    )
                else:
                    raise ValueError(f"Unsupported proposal kind {kind!r}")

                if ablation_report is not None:
                    applied_detail["ablation_decision"] = "PROMOTE"
                    applied_detail["ablation_delta_vs_minimal"] = ablation_report.get("delta_vs_minimal")

                for r in rows:
                    if r.get("proposal_id") == proposal_id:
                        r["status"] = "approved"
                        r["resolved_at"] = _now_iso()
                        r["resolution_note"] = note
                        r["applied_detail"] = applied_detail
                        target = r
                        break
                self._save_proposals(rows)

        if pruned_payload is not None:
            self._append_ledger(
                {
                    "event": "proposal_pruned_by_ablation",
                    "proposal_id": proposal_id,
                    "kind": target.get("kind"),
                    "target_type": target.get("target_type"),
                    "target_id": target.get("target_id"),
                    "project_id": target.get("project_id"),
                    "note": pruned_payload["note"],
                    "ablation": {
                        "decision": pruned_payload["ablation"].get("decision"),
                        "delta_vs_minimal": pruned_payload["ablation"].get("delta_vs_minimal"),
                        "win_rate_vs_minimal": pruned_payload["ablation"].get("win_rate_vs_minimal"),
                        "reasons": pruned_payload["ablation"].get("reasons"),
                    },
                }
            )
            return {
                "status": "pruned_by_ablation",
                "proposal": pruned_payload["proposal"],
                "ablation": pruned_payload["ablation"],
            }

        self._append_ledger(
            {
                "event": "proposal_applied",
                "proposal_id": proposal_id,
                "kind": kind,
                "target_type": target.get("target_type"),
                "target_id": target.get("target_id"),
                "project_id": target.get("project_id"),
                "detail": applied_detail,
            }
        )
        return {"status": "applied", "proposal": target, "detail": applied_detail}

    def reject_proposal(self, proposal_id: str, *, note: str = "Rejected by operator") -> dict[str, Any]:
        with self._file_lock():
            rows = self._load_proposals()
            target = None
            for r in rows:
                if r.get("proposal_id") == proposal_id:
                    r["status"] = "rejected"
                    r["resolved_at"] = _now_iso()
                    r["resolution_note"] = note
                    target = r
                    break
            if target is None:
                raise ValueError(f"Growth proposal {proposal_id!r} not found")
            self._save_proposals(rows)
        self._append_ledger(
            {
                "event": "proposal_rejected",
                "proposal_id": proposal_id,
                "kind": target.get("kind"),
                "target_id": target.get("target_id"),
                "note": note,
            }
        )
        return {"status": "rejected", "proposal": target}

    def approve_all_pending(self, *, note: str = "Batch approved via GrowthDirector") -> dict[str, Any]:
        pending = self.list_proposals(status="pending")
        applied: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        for p in pending:
            try:
                res = self.apply_proposal(p["proposal_id"], note=note)
                if res.get("status") == "applied":
                    applied.append(res)
            except Exception as exc:
                errors.append({"proposal_id": p["proposal_id"], "error": str(exc)})
        return {"applied_count": len(applied), "applied": applied, "errors": errors}

    def approve_safe_pending(
        self,
        *,
        note: str = "Safe auto-applied via GrowthDirector",
        workspace_project_id: str | None = None,
    ) -> dict[str, Any]:
        """Auto-apply only low-risk memory card proposals (`person_card`); leave Skill graduations & org mutations for HITL."""
        ws_pid: str | None = None
        if workspace_project_id is not None:
            ws_pid = str(workspace_project_id).strip()
            if not ws_pid:
                raise ValueError("workspace_project_id must be a non-empty string when provided")

        pending = self.list_proposals(status="pending")
        applied: list[dict[str, Any]] = []
        skipped_hitl_ids: list[str] = []
        errors: list[dict[str, str]] = []
        for p in pending:
            if ws_pid is not None and str(p.get("project_id") or "") != ws_pid:
                continue
            if str(p.get("kind") or "") not in SAFE_AUTO_APPLY_KINDS:
                skipped_hitl_ids.append(str(p.get("proposal_id") or ""))
                continue
            try:
                res = self.apply_proposal(p["proposal_id"], note=note)
                if res.get("status") == "applied":
                    applied.append(res)
            except Exception as exc:
                errors.append({"proposal_id": p["proposal_id"], "error": str(exc)})
        return {
            "applied_count": len(applied),
            "applied": applied,
            "skipped_hitl_count": len(skipped_hitl_ids),
            "skipped_hitl_ids": skipped_hitl_ids,
            "errors": errors,
        }

    def growth_report(self) -> dict[str, Any]:
        """Generate a shareable Proof-of-Growth dossier across all reflected projects, People, and Skills."""
        proposals = self.list_proposals()
        ledger = self.read_ledger()
        st = self._load_state()
        reg_ppl = PeopleRegistry(None, global_dir=self.global_people_dir)
        people = reg_ppl.list_all(include_inactive=False)

        approved = [p for p in proposals if p.get("status") == "approved"]
        pending = [p for p in proposals if p.get("status") == "pending"]
        disconfirmed = [e for e in ledger if e.get("event") == "disconfirmed_prediction"]

        lines = [
            "# persona-org · Proof-of-Growth Report",
            "",
            f"- **Tracked Workspaces**: {len(st.get('workspaces') or {})}",
            f"- **Applied Growth Upgrades**: {len(approved)} ({sum(1 for p in approved if p['kind'] == 'person_card')} Person cards · {sum(1 for p in approved if p['kind'] == 'skill_graduate')} graduated Skills · {sum(1 for p in approved if p['kind'] == 'org_mutation')} org mutations)",
            f"- **Pending Proposals**: {len(pending)}",
            f"- **Disconfirmed Predictions Absorbed**: {len(disconfirmed)}",
            "",
            "## Active Talent Pool Progression",
        ]
        for p in people:
            cal = p["calibration"]
            vpass = f"{cal['validator_pass_rate']:.0%}"
            lines.append(
                f"- **@{p['person_id']}** (`{p['persona']}`): {cal['total_steps']} steps · {vpass} validator pass · {cal['active_cards']} cards · {len(p['skills'])} skills"
            )
        if approved:
            lines.extend(["", "## Recent Verified Growth Upgrades"])
            for p in approved[-10:]:
                lines.append(f"- `{p['proposal_id']}` [{p['kind']} -> `{p['target_id']}`]: {p['evidence']}")

        return {
            "tracked_workspaces": len(st.get("workspaces") or {}),
            "pending_count": len(pending),
            "approved_count": len(approved),
            "rejected_count": sum(1 for p in proposals if p.get("status") == "rejected"),
            "disconfirmed_predictions_count": len(disconfirmed),
            "pending_proposals": pending,
            "recent_applied": approved[-10:],
            "markdown": "\n".join(lines).rstrip() + "\n",
        }


SAFE_AUTO_APPLY_KINDS: frozenset[str] = frozenset({"person_card"})

_POSIX_SHELL_NAMES: frozenset[str] = frozenset({"sh", "bash", "dash", "ash", "zsh", "ksh"})
_GIT_HOOK_START = "# >>> persona-org-auto-evolve >>>"
_GIT_HOOK_END = "# <<< persona-org-auto-evolve <<<"
_GIT_HOOK_SNIPPET = f"""{_GIT_HOOK_START}
(
  if command -v porg >/dev/null 2>&1; then
    _porg_repo_root="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
    porg evolve watch --root "$_porg_repo_root" --once --auto-approve-safe >/dev/null 2>&1 || true
  fi
)
{_GIT_HOOK_END}
"""

_GITHUB_EVOLVE_WORKFLOW = """name: persona-org Evolution Audit

on:
  workflow_dispatch:
  schedule:
    - cron: "0 6 * * *"

permissions:
  contents: read

jobs:
  evolve-audit:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Install persona-org
        run: |
          # Switch to `pip install persona-org==<version>` once published to PyPI
          if [ -f pyproject.toml ] && grep -q 'name = "persona-org"' pyproject.toml; then
            pip install .
          else
            pip install "persona-org @ git+https://github.com/shangliy/persona-org.git"
          fi
      - name: Sweep workspace traces and generate Evolution Audit Report
        run: |
          porg evolve watch --root . --once --json > evolution-sweep.json
          porg evolve growth --report --json > evolution-audit-report.json
          porg evolve growth --report >> "$GITHUB_STEP_SUMMARY"
      - name: Upload Evolution Audit Report
        uses: actions/upload-artifact@v4
        with:
          name: persona-org-evolution-audit
          path: |
            evolution-sweep.json
            evolution-audit-report.json
"""


def _extract_shebang_shell(first_line: str) -> str | None:
    """Return the interpreter basename if `first_line` is a `#!` shebang, else None."""
    if not first_line.startswith("#!"):
        return None
    tokens = first_line[2:].strip().split()
    if not tokens:
        return ""
    head = Path(tokens[0]).name
    if head == "env":
        for tok in tokens[1:]:
            if tok.startswith("-") or "=" in tok:
                continue
            return Path(tok).name
        return ""
    return head


def _has_trailing_top_level_exit(script: str) -> bool:
    """Return True if the last non-empty, non-comment top-level line unconditionally exits or execs."""
    for raw in reversed(script.splitlines()):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        # Only flag top-level (unindented) exit/exec statements at EOF
        if raw == raw.lstrip():
            if stripped == "exit" or stripped.startswith("exit ") or stripped.startswith("exec "):
                return True
        return False
    return False


def _resolve_git_repo_and_hooks(start: Path) -> tuple[Path, Path]:
    """Walk upward from `start` to locate a local git repo root and hooks dir (supports worktrees; rejects symlinks)."""
    for cand in (start, *start.parents):
        dot_git = cand / ".git"
        try:
            st = os.lstat(dot_git)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode):
            raise ValueError(f"Refusing to write through symlinked .git entry: {dot_git}")
        if stat.S_ISDIR(st.st_mode):
            return cand, dot_git / "hooks"
        if stat.S_ISREG(st.st_mode):
            raw = dot_git.read_text(encoding="utf-8", errors="replace").strip()
            if not raw.startswith("gitdir:"):
                raise ValueError(f"Cannot install git hook: invalid .git file (missing gitdir:) in {cand}")
            raw_dir = raw.split(":", 1)[1].strip()
            git_dir = Path(raw_dir)
            git_dir = git_dir.resolve() if git_dir.is_absolute() else (cand / git_dir).resolve()
            if git_dir.is_symlink() or not git_dir.is_dir():
                raise ValueError(f"Cannot install git hook: resolved gitdir is invalid: {git_dir}")
            commondir_file = git_dir / "commondir"
            try:
                cst = os.lstat(commondir_file)
                if stat.S_ISREG(cst.st_mode):
                    cdir_raw = commondir_file.read_text(encoding="utf-8", errors="replace").strip()
                    if cdir_raw:
                        cdir = Path(cdir_raw)
                        cdir = cdir.resolve() if cdir.is_absolute() else (git_dir / cdir).resolve()
                        if cdir.is_dir() and not cdir.is_symlink():
                            return cand, cdir / "hooks"
            except FileNotFoundError:
                pass
            return cand, git_dir / "hooks"
        raise ValueError(f"Cannot install git hook: unsupported .git entry type at {dot_git}")
    raise ValueError(
        f"Cannot install git hook: no local git repository found for {start} "
        "(run inside a git repo, pass --dir <repo>, run 'git init', or use --target github-ci)"
    )


def _read_regular_no_follow(path: Path, *, label: str) -> tuple[str, int] | None:
    """Return `(text, st_mode)` if `path` exists as a regular file, None if absent, or raise ValueError on symlink/non-regular."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(st.st_mode):
        raise ValueError(f"Refusing to write through symlinked {label}: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Refusing to modify non-regular {label}: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f"Refusing to write through symlinked {label}: {path}") from exc
        raise
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise ValueError(f"Refusing to modify non-regular {label}: {path}")
        chunks: list[bytes] = []
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            chunks.append(buf)
        return b"".join(chunks).decode("utf-8", errors="replace"), stat.S_IMODE(fst.st_mode)
    finally:
        os.close(fd)


def install_evolution_hooks(
    repo_root: Path,
    *,
    targets: tuple[str, ...] = ("git", "github-ci"),
    force: bool = False,
) -> dict[str, Any]:
    """Install non-destructive local Git `post-merge` and/or GitHub Actions auto-evolution hooks (symlinks rejected)."""
    root = Path(repo_root).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository directory does not exist: {root}")

    valid_targets = {"git", "github-ci"}
    req_targets = [t.strip().lower() for t in targets if str(t).strip()]
    unknown = [t for t in req_targets if t not in valid_targets]
    if unknown:
        raise ValueError(f"Unsupported hook target(s): {', '.join(unknown)} (expected git, github-ci)")

    installed: list[str] = []
    skipped: list[str] = []
    paths: dict[str, str] = {}
    effective_root = root

    if "git" in req_targets:
        git_root, hooks_dir = _resolve_git_repo_and_hooks(root)
        effective_root = git_root
        try:
            hst = os.lstat(hooks_dir)
            if stat.S_ISLNK(hst.st_mode):
                raise ValueError(f"Refusing to write through symlinked hooks directory: {hooks_dir}")
            if not stat.S_ISDIR(hst.st_mode):
                raise ValueError(f"Cannot install git hook: hooks path is not a directory: {hooks_dir}")
        except FileNotFoundError:
            hooks_dir.mkdir(parents=True, exist_ok=True)

        hook_path = hooks_dir / "post-merge"
        existing_info = _read_regular_no_follow(hook_path, label="git hook")
        if existing_info is not None:
            existing, orig_mode = existing_info
            lines = existing.splitlines()
            first_line = lines[0] if lines else ""
            shell_name = _extract_shebang_shell(first_line)
            if shell_name is not None and shell_name not in _POSIX_SHELL_NAMES:
                raise ValueError(
                    f"Refusing to merge POSIX shell snippet into non-shell git hook ({first_line.strip()}): {hook_path}"
                )

            start_cnt = existing.count(_GIT_HOOK_START)
            end_cnt = existing.count(_GIT_HOOK_END)
            has_any_marker = start_cnt > 0 or end_cnt > 0
            if has_any_marker:
                if start_cnt != 1 or end_cnt != 1 or existing.index(_GIT_HOOK_START) >= existing.index(_GIT_HOOK_END):
                    raise ValueError(
                        f"Malformed persona-org hook markers in {hook_path}; repair the file manually before re-running."
                    )
                if not force:
                    skipped.append("git")
                    paths["git"] = str(hook_path)
                else:
                    pre = existing.split(_GIT_HOOK_START, 1)[0].rstrip()
                    post = existing.split(_GIT_HOOK_END, 1)[1].lstrip()
                    if shell_name is None:
                        pre = ("#!/bin/sh\n" + pre) if pre else "#!/bin/sh"
                    merged = (pre + "\n\n" if pre else "") + _GIT_HOOK_SNIPPET + ("\n" + post if post else "")
                    new_mode = orig_mode | ((orig_mode & 0o444) >> 2) or 0o700
                    _write_no_follow(hook_path, merged, mode=new_mode)
                    installed.append("git")
                    paths["git"] = str(hook_path)
            else:
                if _has_trailing_top_level_exit(existing):
                    raise ValueError(
                        f"Existing git hook {hook_path} ends with top-level 'exec' or 'exit', "
                        "which would make the appended persona-org hook unreachable; add the snippet manually before it."
                    )
                body = existing.rstrip()
                if shell_name is None:
                    body = ("#!/bin/sh\n\n" + body) if body else "#!/bin/sh"
                merged = body + "\n\n" + _GIT_HOOK_SNIPPET
                new_mode = orig_mode | ((orig_mode & 0o444) >> 2) or 0o700
                _write_no_follow(hook_path, merged, mode=new_mode)
                installed.append("git")
                paths["git"] = str(hook_path)
        else:
            _write_no_follow(hook_path, "#!/bin/sh\nset -eu\n\n" + _GIT_HOOK_SNIPPET, mode=0o755)
            installed.append("git")
            paths["git"] = str(hook_path)

    if "github-ci" in req_targets:
        gh_dir = effective_root / ".github"
        wf_dir = gh_dir / "workflows"
        for d in (gh_dir, wf_dir):
            try:
                dst = os.lstat(d)
                if stat.S_ISLNK(dst.st_mode):
                    raise ValueError(f"Refusing to write through symlinked workflows directory: {wf_dir}")
                if not stat.S_ISDIR(dst.st_mode):
                    raise ValueError(f"Cannot install GitHub workflow: path is not a directory: {d}")
            except FileNotFoundError:
                pass
        wf_dir.mkdir(parents=True, exist_ok=True)
        wf_path = wf_dir / "persona-org-evolve.yml"
        wf_existing = _read_regular_no_follow(wf_path, label="workflow file")
        if wf_existing is not None and not force:
            skipped.append("github-ci")
        else:
            _write_no_follow(wf_path, _GITHUB_EVOLVE_WORKFLOW, mode=0o644)
            installed.append("github-ci")
        paths["github-ci"] = str(wf_path)

    return {
        "status": "installed" if installed else "up_to_date",
        "repo_root": str(effective_root),
        "installed": installed,
        "skipped": skipped,
        "paths": paths,
    }


class GrowthDaemon:
    """Always-on background watcher that automatically reflects whenever watched projects finish or get outcomes."""

    def __init__(
        self,
        watch_roots: list[Path],
        *,
        director: GrowthDirector | None = None,
        interval_sec: float = 5.0,
        auto_approve: bool = False,
        auto_apply_safe: bool = False,
        consolidate_every: int | None = None,
    ) -> None:
        if auto_approve and auto_apply_safe:
            raise ValueError("Cannot set both auto_approve and auto_apply_safe")
        if consolidate_every is not None and consolidate_every < 1:
            raise ValueError("Consolidation interval must be positive")
        self.consolidate_every = consolidate_every
        self.watch_roots = [Path(r).expanduser().resolve() for r in watch_roots]
        self.director = director or GrowthDirector()
        self.interval_sec = max(0.5, float(interval_sec))
        self.auto_approve = auto_approve
        self.auto_apply_safe = auto_apply_safe
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def discover_workspaces(self) -> list[Path]:
        found: list[Path] = []
        seen: set[Path] = set()
        for root in self.watch_roots:
            if not root.exists():
                continue
            if (root / "teams").is_dir() and ((root / ".team" / "decisions.jsonl").is_file() or (root / ".team" / "outcomes.jsonl").is_file()):
                if root not in seen:
                    found.append(root)
                    seen.add(root)
            for child in sorted(root.iterdir()) if root.is_dir() else []:
                if child.is_dir() and not child.name.startswith(".") and (child / "teams").is_dir():
                    if ((child / ".team" / "decisions.jsonl").is_file() or (child / ".team" / "outcomes.jsonl").is_file()) and child not in seen:
                        found.append(child)
                        seen.add(child)
        return found

    def sweep_once(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for ws in self.discover_workspaces():
            try:
                res = self.director.reflect(ws)
                if self.auto_approve and res.get("new_proposals"):
                    res["auto_applied"] = self.director.approve_all_pending(note="Auto-approved by GrowthDaemon")
                elif self.auto_apply_safe:
                    pid = str(res.get("project_id") or "").strip()
                    if pid:
                        res["auto_applied_safe"] = self.director.approve_safe_pending(
                            note="Safe auto-applied by GrowthDaemon",
                            workspace_project_id=pid,
                        )
                results.append(res)
            except Exception as exc:
                results.append({"status": "ERROR", "project_dir": str(ws), "error": str(exc)})
        if self.consolidate_every:
            from .consolidation import consolidate

            try:
                results.append({"consolidation": consolidate(self.watch_roots, every=self.consolidate_every)})
            except Exception as exc:
                results.append({"status": "ERROR", "error": str(exc)})
        return results

    def start_background(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                self.sweep_once()
                self._stop_event.wait(self.interval_sec)

        self._thread = threading.Thread(target=_loop, daemon=True, name="porg-growth-daemon")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def serve_forever(self) -> None:
        try:
            while not self._stop_event.is_set():
                self.sweep_once()
                self._stop_event.wait(self.interval_sec)
        except KeyboardInterrupt:
            return
