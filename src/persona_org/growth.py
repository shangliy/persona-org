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

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any

from .org_synth import diagnose_project_org, evolve_org_py
from .people import PeopleRegistry, PersonRuntime
from .scheduler import TaskScheduler
from .skills_engine import default_org_skills_dir
from .spec import canonical_sha256, check_answer_guard

VALID_OUTCOME_RESULTS = frozenset({"pass", "fail", "partial"})
DEFAULT_MAX_ACTIVE_CARDS = 8
_SLUG_RE = re.compile(r"[^a-z0-9]+")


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


class GrowthDirector:
    """Global Meta-Coach that reflects on completed missions and routes growth to People, Skills, and org.py."""

    def __init__(
        self,
        *,
        growth_dir: Path | None = None,
        global_people_dir: Path | None = None,
        global_skills_dir: Path | None = None,
        max_active_cards: int = DEFAULT_MAX_ACTIVE_CARDS,
    ) -> None:
        self.growth_dir = (growth_dir or default_growth_dir()).expanduser().resolve()
        self.global_people_dir = global_people_dir
        self.global_skills_dir = global_skills_dir
        self.max_active_cards = max(1, int(max_active_cards))
        self.proposals_path = self.growth_dir / "proposals.json"
        self.ledger_path = self.growth_dir / "evolution_ledger.jsonl"
        self.state_path = self.growth_dir / "state.json"
        self._lock = threading.Lock()

    def _ensure_dir(self) -> None:
        self.growth_dir.mkdir(parents=True, exist_ok=True)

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
        self.proposals_path.write_text(
            json.dumps(rows, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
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
        self.state_path.write_text(json.dumps(st, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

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
        with self._lock:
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
        with self._lock:
            st = self._load_state()
            prev = (st.get("workspaces") or {}).get(str(root))
            if not force and prev and prev.get("trace_digest") == trace_digest:
                return {
                    "status": "UNCHANGED",
                    "project_dir": str(root),
                    "trace_digest": trace_digest,
                    "new_proposals": [],
                    "card_feedback_applied": [],
                }

        sched = TaskScheduler(root, workspace_root=root)
        proj_id = sched.project.spec.project_id if sched.project else root.name
        all_rows = sched.bb.read_decisions()
        decisions = [r for r in all_rows if r.get("record_type") == "DECISION"]
        gate_rows = [r for r in all_rows if r.get("record_type") == "GATE"]
        human_rows = [r for r in all_rows if r.get("record_type") == "HUMAN_RESOLUTION"]
        outcomes = read_outcomes(root)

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
            with self._lock:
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

        # 1. External Outcomes (Prediction vs Reality)
        for out in outcomes:
            res = str(out.get("result") or "")
            summary = str(out.get("summary") or "")
            src_label = str(out.get("source") or "external")
            missed = list(out.get("missed_issues") or [])
            fps = list(out.get("false_positives") or [])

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
                                "tags": list(dict.fromkeys(["growth", "anti-pattern", *list(out.get("tags") or [])]))[:6],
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
                                "tags": ["growth", "calibration"],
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
        with self._lock:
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

    def apply_proposal(self, proposal_id: str, *, note: str = "Approved via GrowthDirector") -> dict[str, Any]:
        """Apply a pending Growth Proposal cleanly (Prune before Promote + Answer-Guard + FTS5 reindex)."""
        with self._lock:
            rows = self._load_proposals()
            target = next((r for r in rows if r.get("proposal_id") == proposal_id), None)
            if target is None:
                raise ValueError(f"Growth proposal {proposal_id!r} not found")
            if target.get("status") != "pending":
                return {"status": "already_resolved", "proposal": target}

        kind = target["kind"]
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

        with self._lock:
            rows = self._load_proposals()
            for r in rows:
                if r.get("proposal_id") == proposal_id:
                    r["status"] = "approved"
                    r["resolved_at"] = _now_iso()
                    r["resolution_note"] = note
                    r["applied_detail"] = applied_detail
                    target = r
                    break
            self._save_proposals(rows)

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
        with self._lock:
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
                applied.append(self.apply_proposal(p["proposal_id"], note=note))
            except Exception as exc:
                errors.append({"proposal_id": p["proposal_id"], "error": str(exc)})
        return {"applied_count": len(applied), "applied": applied, "errors": errors}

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


class GrowthDaemon:
    """Always-on background watcher that automatically reflects whenever watched projects finish or get outcomes."""

    def __init__(
        self,
        watch_roots: list[Path],
        *,
        director: GrowthDirector | None = None,
        interval_sec: float = 5.0,
        auto_approve: bool = False,
    ) -> None:
        self.watch_roots = [Path(r).expanduser().resolve() for r in watch_roots]
        self.director = director or GrowthDirector()
        self.interval_sec = max(0.5, float(interval_sec))
        self.auto_approve = auto_approve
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
                    self.director.approve_all_pending(note="Auto-approved by GrowthDaemon")
                results.append(res)
            except Exception as exc:
                results.append({"status": "ERROR", "project_dir": str(ws), "error": str(exc)})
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
