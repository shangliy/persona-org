"""One-command Mission Studio & Autonomous Live Dashboard (`porg up`).

Unifies the entire 4-stage lifecycle into one zero-dependency engine:
  1. Build Team: recruit calibrated People, pull from a shared pool, create new People, equip Skills
  2. Setup Goal & Blueprint Org: configure goal, acceptance criteria, budget, deterministic Gate, synthesize & compile `org.py`
  3. Verify: fail-closed pre-flight checks (org.py AST, ACL contracts, roster/skills, goal activation, providers)
  4. Autonomous Run + Live Dashboard: background loop execution alongside a live Web Kanban & HITL approval UI
"""

from __future__ import annotations

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import subprocess
import threading
from typing import Any
from urllib.parse import urlparse

import yaml

from .board import collect_board_data, write_board_markdown
from .dx import approve_inbox_items, collect_inbox, pick_primary_route, run_doctor, slugify
from .growth import GrowthDirector, record_outcome
from .org_dsl import compile_org_source, parse_org_dsl
from .org_synth import synthesize_org
from .people import PeopleRegistry
from .portable import install_starter_pack, pull_person
from .project import infer_template_for_goal
from .providers import DryRunProvider, ProviderError, ProviderRegistry
from .scheduler import TaskScheduler
from .skills_engine import discover_skills
from .spec import validate_organization

_MAX_STUDIO_BODY_BYTES = 262_144
_MAX_DIFF_PREVIEW_CHARS = 32_000
_ARTIFACT_DIFF_CANDIDATES: tuple[str, ...] = (
    "changes.diff",
    "candidate.patch",
    "harness.diff",
    "patch.diff",
)


def _read_bounded_artifact_diff(root: Path, *, max_chars: int) -> dict[str, Any] | None:
    """Safely read up to `max_chars` from a workspace-contained non-symlink patch artifact."""
    max_bytes = (max_chars * 4) + 1
    for rel in _ARTIFACT_DIFF_CANDIDATES:
        cand = root / rel
        try:
            if cand.is_symlink() or not cand.is_file():
                continue
            resolved = cand.resolve()
            if not resolved.is_relative_to(root):
                continue
            total_size = resolved.stat().st_size
            with resolved.open("rb") as fh:
                raw_bytes = fh.read(max_bytes)
        except OSError:
            continue
        raw = raw_bytes.decode("utf-8", errors="replace")
        if not raw.strip():
            continue
        truncated = len(raw) > max_chars or total_size > len(raw_bytes)
        return {
            "source": f"artifact:{rel}",
            "has_diff": True,
            "diff": raw[:max_chars],
            "truncated": truncated,
            "total_chars": max(len(raw), total_size if truncated else len(raw)),
            "status_short": "",
        }
    return None


def _collect_workspace_diff(ws: Path, *, max_chars: int = _MAX_DIFF_PREVIEW_CHARS) -> dict[str, Any]:
    """Read-only workspace diff preview (scoped git diff or workspace patch artifact) for HITL review."""
    root = ws.expanduser().resolve()
    git_base = ["git", "-c", "core.fsmonitor=false", "-c", "diff.external="]
    git_error: str | None = None
    is_repo_root = False

    try:
        top_proc = subprocess.run(
            [*git_base, "rev-parse", "--show-toplevel"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if top_proc.returncode == 0 and top_proc.stdout.strip():
            toplevel = Path(top_proc.stdout.strip()).resolve()
            is_repo_root = toplevel == root
    except (subprocess.TimeoutExpired, OSError) as exc:
        git_error = f"{type(exc).__name__}: {exc}"

    if is_repo_root:
        try:
            has_head = (
                subprocess.run(
                    [*git_base, "rev-parse", "--verify", "HEAD"],
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                ).returncode
                == 0
            )
            diff_cmd = (
                [*git_base, "diff", "--no-ext-diff", "--no-textconv", "HEAD", "--", "."]
                if has_head
                else [*git_base, "diff", "--no-ext-diff", "--no-textconv", "--", "."]
            )
            diff_proc = subprocess.run(
                diff_cmd,
                cwd=str(root),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=10,
                check=False,
            )
            stat_proc = subprocess.run(
                [*git_base, "status", "--short", "--", "."],
                cwd=str(root),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=5,
                check=False,
            )
            raw = diff_proc.stdout
            if not raw.strip() and stat_proc.stdout.strip():
                raw = "# Modified/untracked files (no tracked diff against HEAD):\n" + stat_proc.stdout
            if raw.strip():
                return {
                    "source": "git",
                    "has_diff": True,
                    "diff": raw[:max_chars],
                    "truncated": len(raw) > max_chars,
                    "total_chars": len(raw),
                    "status_short": stat_proc.stdout.strip(),
                }
        except (subprocess.TimeoutExpired, OSError) as exc:
            git_error = f"{type(exc).__name__}: {exc}"

    # Check workspace patch artifacts (always checked when not repo root OR when git tree is clean)
    art = _read_bounded_artifact_diff(root, max_chars=max_chars)
    if art is not None:
        if git_error:
            art["warning"] = git_error
        return art

    out: dict[str, Any] = {
        "source": "git" if is_repo_root else "none",
        "has_diff": False,
        "diff": "",
        "truncated": False,
        "total_chars": 0,
        "status_short": "",
    }
    if git_error:
        out["warning"] = git_error
    return out


def _reject_inbox_item(
    sched: TaskScheduler,
    item_id: str,
    *,
    reason: str = "Changes requested via Mission Studio",
) -> dict[str, Any]:
    """Reject a currently pending HITL decision, queued approval, or memory proposal with critique feedback."""
    iid = str(item_id or "").strip()
    if not iid:
        raise ValueError("Provide a non-empty `item_id` (e.g. dec-... or mem-...)")
    note = str(reason or "").strip() or "Changes requested via Mission Studio"
    inbox = collect_inbox(sched)
    pending_dec_ids = {str(d.get("id")) for d in (inbox.get("pending_decisions") or [])}
    pending_mem_ids = {str(m.get("id")) for m in (inbox.get("pending_memory_proposals") or [])}
    queued_ids = {
        str(q.get("decision_id") or q.get("id") or "")
        for q in (inbox.get("queued_approvals") or [])
    }

    def _mark_queue_rejected(target_id: str) -> bool:
        qpath = sched.bb.team_dir / "approval_queue.json"
        if not qpath.is_file():
            return False
        rows = json.loads(qpath.read_text(encoding="utf-8"))
        changed = False
        for q in rows:
            if q.get("status", "pending") == "pending" and (
                q.get("decision_id") == target_id or q.get("id") == target_id
            ):
                q["status"] = "rejected"
                q["resolution_note"] = note
                changed = True
        if changed:
            qpath.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return changed

    if iid in pending_dec_ids:
        res = sched.resolve_human_decision(iid, action="override", reason=note)
        _mark_queue_rejected(iid)
        return {
            "rejected": [{"id": iid, "kind": "decision", "status": res["state"]["status"], "reason": note}],
            "count": 1,
        }
    if iid in pending_mem_ids:
        res = sched.memory.reject(iid, reason=note)
        return {
            "rejected": [{"id": iid, "kind": "memory", "status": res["resolution"], "reason": note}],
            "count": 1,
        }
    if iid in queued_ids and _mark_queue_rejected(iid):
        return {
            "rejected": [{"id": iid, "kind": "queued_approval", "status": "rejected", "reason": note}],
            "count": 1,
        }
    raise ValueError(f"Item {iid!r} is not currently pending HITL approval")

DOMAIN_BLUEPRINTS: dict[str, dict[str, Any]] = {
    "coding-software": {
        "label": "Software Dev",
        "roles": {"builder": "engineer", "critic": "blind_reviewer", "advisor": "architect"},
        "default_gate_cmd": "pytest -q",
        "human_gate": ["APPROVE_MERGE"],
        "default_criteria": [
            "All P0/P1 blind-review findings resolved with concrete file:line evidence.",
            "Deterministic verify_gate passes cleanly with a non-empty diff.",
            "No silent fallbacks, trust-boundary escapes, or untested regressions.",
        ],
    },
    "research-paper": {
        "label": "Research & Paper",
        "roles": {"builder": "phd_student", "critic": "reviewer", "advisor": "professor"},
        "default_gate_cmd": "",
        "human_gate": ["READY_TO_SUBMIT"],
        "default_criteria": [
            "Every quantitative claim verified against raw evaluation logs.",
            "Blind reviewer fatal flaws resolved with zero fabricated citations or metrics.",
            "Tables, figures, and story arc are self-contained and calibrated.",
        ],
    },
    "gtm-brand": {
        "label": "GTM & Brand",
        "roles": {"builder": "gtm_operator", "critic": "skeptical_buyer", "advisor": "brand_strategist"},
        "default_gate_cmd": "",
        "human_gate": ["READY_TO_PUBLISH"],
        "default_criteria": [
            "Concrete proof points replace generic AI-slop buzzwords.",
            "Skeptical ICP buyer objections addressed with verifiable evidence.",
        ],
    },
    "content-creator": {
        "label": "Content Creator",
        "roles": {"builder": "creator_writer", "critic": "cold_audience", "advisor": "creative_director"},
        "default_gate_cmd": "",
        "human_gate": ["READY_TO_PRODUCE"],
        "default_criteria": [
            "First 5-second hook earns cold-audience attention without filler.",
            "Tight pacing, distinctive voice, and clear narrative payoff.",
        ],
    },
    "rsi-benchmark": {
        "label": "RSI & Benchmarks",
        "roles": {"builder": "rsi_engineer", "critic": "benchmark_critic", "advisor": "principal_architect"},
        "default_gate_cmd": "pytest -q",
        "human_gate": ["PROMOTE_HARNESS", "ROLLBACK_AND_PIVOT"],
        "default_criteria": [
            "Held-out evaluation improves without grader leakage or reward hacking.",
            "Cost/token overhead stays within hard budget bounds.",
        ],
    },
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def verify_mission(
    project_dir: Path,
    *,
    providers_config: Path | None = None,
    has_dry_run: bool = False,
) -> dict[str, Any]:
    """Run fail-closed Step 3 pre-flight verification across org.py, ACL contracts, roster, skills, goal, and providers."""
    root = Path(project_dir).expanduser().resolve()
    checks: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []

    # 1. org.py static AST check (if present)
    org_py_path = root / "org.py"
    if org_py_path.is_file():
        try:
            ir = parse_org_dsl(org_py_path.read_text(encoding="utf-8"))
            checks.append(
                {
                    "id": "org_dsl",
                    "label": "Blueprint org.py AST",
                    "status": "pass",
                    "detail": f"Compiled clean · {len(ir.people)} roles · {len(ir.gates)} gate(s) · sha256:{ir.source_sha256[:12]}",
                }
            )
        except Exception as exc:
            msg = f"org.py parse error: {exc}"
            errors.append(msg)
            checks.append({"id": "org_dsl", "label": "Blueprint org.py AST", "status": "fail", "detail": msg})
    else:
        checks.append(
            {
                "id": "org_dsl",
                "label": "Blueprint org.py AST",
                "status": "warn",
                "detail": "No org.py present (using TEAM.yaml + PROJECT.yaml directly).",
            }
        )

    # 2. Organization contracts & ACL validation
    try:
        val = validate_organization(root)
        checks.append(
            {
                "id": "org_contracts",
                "label": "ACL & Isolation Contracts",
                "status": "pass",
                "detail": f"{len(val.get('personas') or {})} personas · team={val.get('team')} · 0 contract violations",
            }
        )
    except Exception as exc:
        msg = f"Contract validation failed: {exc}"
        errors.append(msg)
        checks.append(
            {
                "id": "org_contracts",
                "label": "ACL & Isolation Contracts",
                "status": "fail",
                "detail": msg,
            }
        )

    # 3. Roster, assigned People, and discoverable Skills
    avail_skills = discover_skills(root)
    roster_ok = True
    roster_notes: list[str] = []
    missing_skills: list[str] = []
    try:
        sched = TaskScheduler(root, workspace_root=root)
        for role in sched.team.roster:
            p_rt = sched.resolve_person_for_role(role)
            if p_rt is None:
                roster_notes.append(f"{role}=unassigned")
                warnings.append(f"Role {role!r} has no concrete Person assigned")
                continue
            roster_notes.append(f"{role}={p_rt.spec.person_id}")
            for sk in p_rt.spec.skills:
                if sk not in avail_skills and sk not in missing_skills:
                    missing_skills.append(sk)
        if missing_skills:
            warnings.append(f"Equipped skills not found locally: {', '.join(missing_skills)}")
        checks.append(
            {
                "id": "roster_and_skills",
                "label": "Team Roster & Skills",
                "status": "warn" if missing_skills else "pass",
                "detail": ", ".join(roster_notes) + (f" (missing skills: {', '.join(missing_skills)})" if missing_skills else ""),
            }
        )

        # 4. Goal & Acceptance Criteria
        if sched.project is None:
            msg = "Missing PROJECT.yaml in workspace"
            errors.append(msg)
            checks.append({"id": "goal_confirmed", "label": "Goal & Acceptance Criteria", "status": "fail", "detail": msg})
        else:
            sp = sched.project.spec
            g_status = str(sp.goal.get("status") or "proposed")
            criteria = list(sp.goal.get("acceptance_criteria") or [])
            if not str(sp.goal.get("statement") or "").strip():
                msg = "PROJECT.yaml goal statement is empty"
                errors.append(msg)
                checks.append({"id": "goal_confirmed", "label": "Goal & Acceptance Criteria", "status": "fail", "detail": msg})
            else:
                checks.append(
                    {
                        "id": "goal_confirmed",
                        "label": "Goal & Acceptance Criteria",
                        "status": "pass" if g_status == "active" else "warn",
                        "detail": f"status={g_status} · {len(criteria)} acceptance criteria · budget=${sp.budget.get('max_total_usd', 0)}",
                    }
                )
    except Exception as exc:
        roster_ok = False
        msg = f"Scheduler/roster load failed: {exc}"
        errors.append(msg)
        checks.append({"id": "roster_and_skills", "label": "Team Roster & Skills", "status": "fail", "detail": msg})

    # 5. Providers & runtime readiness
    doc = run_doctor(root, providers_config=providers_config)
    live_provs = (
        list(doc.get("ready_api_providers") or [])
        + list(doc.get("ready_cli_providers") or [])
        + list(doc.get("local_openai_endpoints") or [])
    )
    if has_dry_run:
        checks.append(
            {
                "id": "providers",
                "label": "LLM Providers / Runtime",
                "status": "pass",
                "detail": "Dry-run fixtures configured (deterministic mode).",
            }
        )
    elif live_provs:
        checks.append(
            {
                "id": "providers",
                "label": "LLM Providers / Runtime",
                "status": "pass",
                "detail": f"Ready: {', '.join(live_provs[:5])}",
            }
        )
    else:
        w = "No live LLM API keys or CLI binaries detected (set OPENAI_API_KEY / ANTHROPIC_API_KEY / GEMINI_API_KEY, install claude/codex/gemini CLI, or pass --dry-run-json)."
        warnings.append(w)
        checks.append({"id": "providers", "label": "LLM Providers / Runtime", "status": "warn", "detail": w})

    return {
        "ok": len(errors) == 0 and roster_ok,
        "project_dir": str(root),
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
        "ready_providers": live_provs,
    }


def _apply_criteria_and_activate(
    project_dir: Path,
    *,
    acceptance_criteria: list[str] | None = None,
    activate_goal: bool = True,
) -> None:
    pfile = project_dir / "PROJECT.yaml"
    if not pfile.is_file():
        return
    raw = yaml.safe_load(pfile.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        return
    goal = raw.get("goal")
    if isinstance(goal, dict):
        if acceptance_criteria is not None:
            cleaned = [str(c).strip() for c in acceptance_criteria if str(c).strip()]
            if cleaned:
                goal["acceptance_criteria"] = cleaned
        if activate_goal:
            goal["status"] = "active"
        pfile.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8")


def prepare_mission(
    idea: str,
    *,
    dest: Path | None = None,
    domain: str | None = None,
    budget_usd: float = 25.0,
    max_rounds: int = 3,
    gate_cmd: str | None = None,
    acceptance_criteria: list[str] | None = None,
    pull_sources: list[str] | None = None,
    role_overrides: dict[str, str] | None = None,
    skill_overrides: dict[str, list[str]] | None = None,
    org_py_source: str | None = None,
    people_scope: str = "global",
    activate_goal: bool = True,
    force: bool = False,
    providers_config: Path | None = None,
    has_dry_run: bool = False,
) -> dict[str, Any]:
    """Run Stages 1-3 (Pull/Staff -> Synthesize/Compile org.py -> Verify) and return full mission state."""
    idea_clean = (idea or "").strip()
    if not idea_clean:
        raise ValueError("Goal/idea must be non-empty")

    _, inferred_dom = infer_template_for_goal(idea_clean, domain_hint=domain)
    dom = domain or inferred_dom
    target_dir = (dest or (Path.cwd() / slugify(idea_clean))).expanduser().resolve()

    # Stage 1: Cold-start starter seeding (when pool is empty) + optional pull from external bundles
    starters_seeded: list[str] = []
    reg_stage1 = PeopleRegistry(target_dir if people_scope == "local" else None)
    if not pull_sources and not reg_stage1.list_all(include_inactive=True):
        seed_res = install_starter_pack(registry=reg_stage1, scope="global", force=False)
        starters_seeded = list(seed_res.get("people_installed") or [])

    pulled: list[dict[str, Any]] = []
    if pull_sources:
        for src in pull_sources:
            pulled.append(pull_person(src, registry=reg_stage1, scope=people_scope, force=True))

    # Stage 2: Synthesize (or accept edited) org.py and compile into target_dir
    if org_py_source and org_py_source.strip():
        synth = {"status": "custom", "domain": dom, "org_py": org_py_source.strip() + "\n"}
        parse_org_dsl(synth["org_py"])
    else:
        synth = synthesize_org(
            idea_clean,
            workspace_root=target_dir if target_dir.is_dir() else None,
            domain=dom,
            budget_usd=budget_usd,
            role_overrides=role_overrides,
            skill_overrides=skill_overrides,
            gate_cmd=gate_cmd,
            max_rounds=max_rounds,
        )

    compiled = compile_org_source(
        synth["org_py"],
        target_dir,
        people_scope=people_scope,
        force=force or (target_dir / "PROJECT.yaml").is_file(),
    )

    preset_crit = DOMAIN_BLUEPRINTS.get(dom, DOMAIN_BLUEPRINTS["coding-software"])["default_criteria"]
    _apply_criteria_and_activate(
        target_dir,
        acceptance_criteria=acceptance_criteria if acceptance_criteria is not None else preset_crit,
        activate_goal=activate_goal,
    )

    sched = TaskScheduler(target_dir, workspace_root=target_dir)
    write_board_markdown(sched)

    # Stage 3: Pre-flight Verify
    verification = verify_mission(
        target_dir,
        providers_config=providers_config,
        has_dry_run=has_dry_run,
    )

    return {
        "status": "VERIFIED" if verification["ok"] else "VERIFICATION_FAILED",
        "project_id": compiled["project_id"],
        "project_dir": str(target_dir),
        "domain": dom,
        "goal": idea_clean,
        "starters_seeded": starters_seeded,
        "pulled_people": pulled,
        "org_py": synth["org_py"],
        "compiled": compiled,
        "verification": verification,
        "board_path": str(target_dir / "BOARD.md"),
    }


class MissionRunner:
    """Thread-safe background autonomous runner with live event stream and HITL approval support."""

    def __init__(
        self,
        *,
        providers_config: Path | None = None,
        dry_run_fixtures: dict[str, Any] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.providers_config = providers_config
        self.dry_run_fixtures = dry_run_fixtures
        self.state: dict[str, Any] = {
            "status": "IDLE",
            "project_dir": None,
            "route": None,
            "rounds": 0,
            "started_at": None,
            "finished_at": None,
            "error": None,
            "last_result": None,
            "events": [],
        }

    def _log(self, kind: str, message: str) -> None:
        with self._lock:
            ev = list(self.state["events"])
            ev.append({"at": _now_iso(), "kind": kind, "message": message})
            self.state["events"] = ev[-100:]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self.state,
                "is_running": bool(self._thread is not None and self._thread.is_alive()),
                "events": list(self.state["events"]),
            }

    def stop(self) -> dict[str, Any]:
        self._stop_event.set()
        self._log("stop", "Stop requested by operator.")
        with self._lock:
            if self.state["status"] == "RUNNING":
                self.state["status"] = "STOPPING"
        return self.snapshot()

    def _build_resolver(
        self,
        sched: TaskScheduler,
        *,
        provider: str,
        provider_map: dict[str, str],
        model: str | None,
        base_url: str | None,
    ):
        if self.dry_run_fixtures is not None:
            dry = DryRunProvider(self.dry_run_fixtures)
            return lambda spec, disallowed: dry
        reg = ProviderRegistry()
        cfg = self.providers_config or (sched.workspace_root / "providers.yaml")
        if cfg and cfg.is_file():
            reg.load_config(cfg)
        return lambda spec, disallowed: sched.resolve_provider(
            reg,
            spec,
            disallowed_families=disallowed,
            explicit_provider=provider,
            provider_map=provider_map,
            model=model,
            base_url=base_url,
        )

    def run_sync(
        self,
        project_dir: Path,
        *,
        prompt: str | None = None,
        rounds: int = 3,
        provider: str = "auto",
        provider_map: dict[str, str] | None = None,
        model: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Execute autonomous loop synchronously (used by `porg up --yes` and background thread)."""
        root = Path(project_dir).expanduser().resolve()
        self._stop_event.clear()
        sched = TaskScheduler(root, workspace_root=root)
        route = pick_primary_route(sched)
        goal_prompt = (
            prompt
            or (sched.project.spec.goal.get("statement") if sched.project else "")
            or f"Execute {route}"
        )
        with self._lock:
            self.state.update(
                {
                    "status": "RUNNING",
                    "project_dir": str(root),
                    "route": route,
                    "rounds": int(rounds),
                    "started_at": _now_iso(),
                    "finished_at": None,
                    "error": None,
                }
            )
        self._log("start", f"Autonomous loop started (route={route}, max_rounds={rounds}).")
        try:
            resolver = self._build_resolver(
                sched,
                provider=provider,
                provider_map=provider_map or {},
                model=model,
                base_url=base_url,
            )
            res = sched.run_loop(
                route,
                provider_resolver=resolver,
                task_prompt=str(goal_prompt),
                max_rounds=max(1, int(rounds)),
            )
            write_board_markdown(sched)
            final_status = str(res.get("status") or "COMPLETED")
            if self._stop_event.is_set():
                final_status = "STOPPED"
            with self._lock:
                self.state.update(
                    {
                        "status": final_status,
                        "finished_at": _now_iso(),
                        "last_result": res,
                    }
                )
            self._log("finish", f"Loop ended with status={final_status}.")
            try:
                ref = GrowthDirector().reflect(root)
                n_prop = len(ref.get("new_proposals") or [])
                if n_prop:
                    self._log("growth", f"GrowthDirector generated {n_prop} new growth proposal(s) ({ref['status']}).")
            except Exception:
                pass
            return res
        except ProviderError as exc:
            write_board_markdown(sched)
            with self._lock:
                self.state.update(
                    {
                        "status": "READY_NO_PROVIDER",
                        "finished_at": _now_iso(),
                        "error": str(exc),
                    }
                )
            self._log("provider_missing", str(exc))
            return {"status": "READY_NO_PROVIDER", "error": str(exc)}
        except Exception as exc:
            try:
                write_board_markdown(sched)
            except Exception:
                pass
            with self._lock:
                self.state.update(
                    {
                        "status": "FAILED",
                        "finished_at": _now_iso(),
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
            self._log("error", f"{type(exc).__name__}: {exc}")
            return {"status": "FAILED", "error": f"{type(exc).__name__}: {exc}"}

    def start_background(
        self,
        project_dir: Path,
        *,
        prompt: str | None = None,
        rounds: int = 3,
        provider: str = "auto",
        provider_map: dict[str, str] | None = None,
        model: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("MissionRunner is already running")
        t = threading.Thread(
            target=self.run_sync,
            args=(project_dir,),
            kwargs={
                "prompt": prompt,
                "rounds": rounds,
                "provider": provider,
                "provider_map": provider_map,
                "model": model,
                "base_url": base_url,
            },
            daemon=True,
            name="porg-mission-runner",
        )
        with self._lock:
            self._thread = t
            self.state["status"] = "RUNNING"
            self.state["project_dir"] = str(Path(project_dir).expanduser().resolve())
        t.start()
        return self.snapshot()


def render_mission_studio_html(*, csrf_token: str) -> str:
    """Render self-contained 4-Step Mission Studio & Live Autonomous Dashboard HTML (zero external CDN deps)."""
    csrf_json = json.dumps(csrf_token)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>persona-org · Mission Studio & Live Dashboard</title>
<style>
  :root {{
    --bg: #0f1117;
    --panel: #161923;
    --card: #1d212e;
    --inset: #10131c;
    --border: #2b3142;
    --accent: #e0a444;
    --accent-2: #38bdf8;
    --ok: #34d399;
    --warn: #fbbf24;
    --err: #f87171;
    --text: #ece7dc;
    --muted: #98a0b3;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: var(--sans); background: var(--bg); color: var(--text); line-height: 1.5; }}
  header {{
    position: sticky; top: 0; z-index: 20;
    background: rgba(15,17,23,0.95); backdrop-filter: blur(8px);
    border-bottom: 1px solid var(--border); padding: 12px 20px;
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
  }}
  .brand {{ font-weight: 700; font-size: 15px; letter-spacing: 0.4px; display: flex; align-items: center; gap: 8px; }}
  .brand span {{ color: var(--accent); font-family: var(--mono); }}
  .stepper {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .step-btn {{
    background: var(--panel); color: var(--muted); border: 1px solid var(--border);
    padding: 6px 12px; border-radius: 999px; font-size: 12px; font-weight: 600; cursor: pointer;
    font-family: var(--mono);
  }}
  .step-btn.active {{ background: var(--accent); color: #141008; border-color: var(--accent); }}
  .step-btn.done {{ border-color: var(--ok); color: var(--ok); }}
  main {{ max-width: 1240px; margin: 0 auto; padding: 20px; }}
  .grid-2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 16px; }}
  .grid-3 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px; }}
  .panel {{ background: var(--panel); border: 1px solid var(--border); border-radius: 14px; padding: 16px; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px; }}
  h2 {{ margin: 0 0 10px 0; font-size: 15px; color: var(--accent); font-family: var(--mono); text-transform: uppercase; letter-spacing: 0.6px; }}
  h3 {{ margin: 0 0 8px 0; font-size: 14px; }}
  label {{ display: block; font-size: 12px; color: var(--muted); margin: 8px 0 4px; font-family: var(--mono); }}
  input, select, textarea {{
    width: 100%; background: var(--inset); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 8px 10px; font-size: 13px; font-family: var(--sans);
  }}
  textarea.code {{ font-family: var(--mono); font-size: 12px; min-height: 280px; line-height: 1.45; }}
  button.btn {{
    background: var(--card); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 8px 14px; font-size: 12px; font-weight: 600;
    cursor: pointer; font-family: var(--mono);
  }}
  button.btn:hover {{ border-color: var(--accent); }}
  button.btn.primary {{ background: var(--accent); color: #151006; border-color: var(--accent); }}
  button.btn.ok {{ background: #0f2c22; color: var(--ok); border-color: var(--ok); }}
  button.btn.danger {{ background: #2d1216; color: var(--err); border-color: var(--err); }}
  .row {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
  .between {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }}
  .pill {{
    display: inline-block; font-family: var(--mono); font-size: 11px; padding: 2px 8px;
    border-radius: 999px; border: 1px solid var(--border); background: var(--inset); color: var(--muted);
  }}
  .pill.pass {{ border-color: var(--ok); color: var(--ok); background: #0b241c; }}
  .pill.warn {{ border-color: var(--warn); color: var(--warn); background: #261d0a; }}
  .pill.fail {{ border-color: var(--err); color: var(--err); background: #2b1014; }}
  .pill.info {{ border-color: var(--accent-2); color: var(--accent-2); background: #0b1f2e; }}
  .muted {{ color: var(--muted); font-size: 12px; }}
  .mono {{ font-family: var(--mono); }}
  .hidden {{ display: none !important; }}
  .toast {{
    position: fixed; right: 18px; bottom: 18px; z-index: 50;
    background: var(--card); border: 1px solid var(--accent); color: var(--text);
    padding: 10px 14px; border-radius: 10px; font-size: 12px; font-family: var(--mono);
    max-width: 420px; box-shadow: 0 8px 28px rgba(0,0,0,0.45);
  }}
  .bar-bg {{ height: 8px; background: var(--inset); border-radius: 999px; overflow: hidden; border: 1px solid var(--border); }}
  .bar-fill {{ height: 100%; background: var(--accent); transition: width 0.3s; }}
  .log-box {{
    max-height: 240px; overflow-y: auto; background: var(--inset); border: 1px solid var(--border);
    border-radius: 10px; padding: 10px; font-family: var(--mono); font-size: 11px;
  }}
</style>
</head>
<body>
<header>
  <div class="brand"><span>porg up</span> · Mission Studio &amp; Live Dashboard</div>
  <div class="stepper" id="stepper">
    <button class="step-btn active" data-step="1_team">1. Build Team</button>
    <button class="step-btn" data-step="2_blueprint">2. Goal &amp; Blueprint</button>
    <button class="step-btn" data-step="3_verify">3. Verify</button>
    <button class="step-btn" data-step="4_live">4. Live Dashboard</button>
  </div>
  <div class="row">
    <a class="btn" href="/replay" target="_blank" rel="noopener noreferrer" style="text-decoration:none;">Replay Demo</a>
    <span id="runner-badge" class="pill info">IDLE</span>
    <button class="btn" id="btn-refresh">Refresh</button>
  </div>
</header>

<main>
  <!-- STAGE 1: BUILD TEAM -->
  <section id="sec-1_team" class="space">
    <div class="grid-2">
      <div class="panel">
        <h2>1A · Recruit / Pull / Equip Team</h2>
        <p class="muted">Select a domain blueprint and assign concrete People to each role, or pull directly from a shared pool.</p>
        <label>Task Domain Blueprint</label>
        <select id="sel-domain"></select>
        <div id="role-pickers" style="margin-top:10px; display:grid; gap:10px;"></div>
        <div class="card" style="margin-top:12px;">
          <div class="mono" style="font-size:12px; color:var(--accent-2); margin-bottom:6px;">PULL PERSON FROM GITHUB / BUNDLE</div>
          <div class="row">
            <input id="inp-pull-src" placeholder="github:<owner>/<pool>/rev_code" style="flex:1;" />
            <button class="btn" id="btn-pull">Pull</button>
          </div>
        </div>
        <div class="row" style="margin-top:14px; justify-content:flex-end;">
          <button class="btn primary" id="btn-to-step2">Next: Setup Goal &amp; Blueprint →</button>
        </div>
      </div>

      <div class="panel">
        <h2>1B · Create New Person / Equip Skills</h2>
        <div class="card" style="margin-bottom:12px;">
          <div class="mono" style="font-size:12px; color:var(--ok); margin-bottom:6px;">+ CREATE NEW PERSON</div>
          <div class="grid-2" style="gap:8px;">
            <div><label>Person ID (slug)</label><input id="new-pid" placeholder="eng_nova" /></div>
            <div><label>Persona Role</label><input id="new-persona" placeholder="engineer" /></div>
          </div>
          <label>Display Name</label><input id="new-name" placeholder="Nova Systems Engineer" />
          <label>Operating Trait</label><input id="new-trait" placeholder="Write failing repro before patching." />
          <div class="row" style="margin-top:10px;">
            <button class="btn ok" id="btn-create-person">Create Person</button>
          </div>
        </div>

        <div class="card">
          <div class="mono" style="font-size:12px; color:var(--accent); margin-bottom:6px;">EQUIP / UNEQUIP SKILL</div>
          <div class="grid-2" style="gap:8px;">
            <div><label>Target Person</label><select id="eq-person"></select></div>
            <div><label>Skill</label><select id="eq-skill"></select></div>
          </div>
          <div class="row" style="margin-top:10px;">
            <button class="btn" id="btn-equip">Equip Skill</button>
            <button class="btn" id="btn-unequip">Unequip</button>
          </div>
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:16px;">
      <div class="between"><h2>Available Talent Pool (<span id="pool-count">0</span>)</h2></div>
      <div id="pool-grid" class="grid-3"></div>
    </div>
  </section>

  <!-- STAGE 2: GOAL & BLUEPRINT -->
  <section id="sec-2_blueprint" class="hidden">
    <div class="grid-2">
      <div class="panel">
        <h2>2A · Goal, Criteria &amp; Guardrails</h2>
        <label>Task Goal / Idea</label>
        <textarea id="inp-goal" rows="3" placeholder="Fix Django ORM annotation bug with regression tests"></textarea>
        <div class="grid-2" style="gap:8px;">
          <div><label>Target Project Directory</label><input id="inp-dest" placeholder="./my-mission" /></div>
          <div><label>Hard Budget (USD)</label><input id="inp-budget" type="number" step="1" value="25" /></div>
        </div>
        <div class="grid-2" style="gap:8px;">
          <div><label>Max Rounds</label><input id="inp-rounds" type="number" min="1" max="10" value="3" /></div>
          <div><label>Deterministic Gate Command (optional)</label><input id="inp-gate" placeholder="pytest -q" /></div>
        </div>
        <label>Acceptance Criteria (one per line)</label>
        <textarea id="inp-criteria" rows="4"></textarea>
        <div class="row" style="margin-top:12px;">
          <button class="btn" id="btn-synthesize">Synthesize org.py Blueprint</button>
          <button class="btn primary" id="btn-compile-verify">Compile &amp; Verify →</button>
        </div>
      </div>

      <div class="panel">
        <div class="between">
          <h2>2B · Editable Blueprint (`org.py`)</h2>
          <span class="pill info" id="org-sha-badge">draft</span>
        </div>
        <p class="muted">Safely AST-compiled (zero exec/eval). Inspect or tweak roles, slots, gates, and loop steps before compiling.</p>
        <textarea id="inp-org-py" class="code" placeholder="Click 'Synthesize org.py Blueprint' to generate..."></textarea>
      </div>
    </div>
  </section>

  <!-- STAGE 3: VERIFY -->
  <section id="sec-3_verify" class="hidden">
    <div class="panel">
      <div class="between">
        <h2>3 · Pre-flight Verification Gate</h2>
        <div class="row">
          <button class="btn" id="btn-reverify">Re-run Verify</button>
          <button class="btn primary" id="btn-launch">🚀 Launch Autonomous Run</button>
        </div>
      </div>
      <p class="muted" id="verify-project-dir"></p>
      <div id="verify-checks" style="display:grid; gap:10px; margin-top:12px;"></div>
      <div class="card" style="margin-top:14px;">
        <div class="mono" style="font-size:12px; color:var(--accent-2); margin-bottom:6px;">RUN CONFIGURATION</div>
        <div class="grid-3">
          <div><label>Provider (auto / openai / anthropic / claude-cli / ...)</label><input id="run-provider" value="auto" /></div>
          <div><label>Provider Map (optional: role=provider,...)</label><input id="run-provider-map" placeholder="blind_reviewer=anthropic,engineer=openai" /></div>
          <div><label>Max Rounds</label><input id="run-rounds" type="number" min="1" max="10" value="3" /></div>
        </div>
      </div>
    </div>
  </section>

  <!-- STAGE 4: LIVE AUTONOMOUS DASHBOARD -->
  <section id="sec-4_live" class="hidden">
    <div class="panel" style="margin-bottom:16px;">
      <div class="between">
        <div>
          <div class="row">
            <h2 style="margin:0;" id="live-proj-name">Mission Control</h2>
            <span id="live-status-pill" class="pill info">IDLE</span>
          </div>
          <div class="muted" id="live-goal-text" style="margin-top:4px;"></div>
        </div>
        <div class="row">
          <button class="btn ok" id="btn-live-run">▶ Run / Resume</button>
          <button class="btn danger" id="btn-live-stop">■ Stop</button>
        </div>
      </div>
      <div style="margin-top:12px;">
        <div class="between muted mono" style="font-size:11px; margin-bottom:4px;">
          <span id="live-budget-text">Budget: $0.00 / $25.00</span>
          <span id="live-token-text">Tokens: 0 · Steps: 0</span>
        </div>
        <div class="bar-bg"><div class="bar-fill" id="live-budget-bar" style="width:0%"></div></div>
      </div>
    </div>

    <div id="live-hitl-box" class="panel hidden" style="margin-bottom:16px; border-color:var(--warn);">
      <div class="between">
        <h2 style="margin:0; color:var(--warn);">HITL Approval Gate — Action Required</h2>
        <div class="row">
          <button class="btn" id="btn-load-diff">View Workspace Diff</button>
          <button class="btn primary" id="btn-approve-all">Approve All &amp; Resume</button>
        </div>
      </div>
      <div id="live-hitl-items" style="margin-top:10px; display:grid; gap:8px;"></div>
      <pre id="live-diff-box" class="log-box hidden" style="margin-top:10px; max-height:280px; white-space:pre-wrap; overflow:auto;"></pre>
    </div>

    <div class="grid-2" style="margin-bottom:16px;">
      <div class="panel">
        <h2>Active Roster</h2>
        <div id="live-roster" style="display:grid; gap:8px;"></div>
      </div>
      <div class="panel">
        <h2>Live Execution Log</h2>
        <div id="live-log" class="log-box">Waiting for mission launch...</div>
      </div>
    </div>

    <div class="panel" style="margin-bottom:16px; border-color:var(--ok);">
      <div class="between">
        <div>
          <h2 style="margin:0; color:var(--ok);">Global Growth Director · Background Meta-Coach</h2>
          <div class="muted" id="growth-stats-text">0 upgrades applied · 0 disconfirmed predictions · 0 pending</div>
        </div>
        <div class="row">
          <button class="btn" id="btn-growth-reflect">Reflect Now</button>
          <button class="btn ok" id="btn-growth-approve-all">Approve All Growth</button>
        </div>
      </div>
      <div class="grid-2" style="margin-top:12px;">
        <div class="card">
          <div class="mono" style="font-size:12px; color:var(--accent-2); margin-bottom:6px;">LOG REAL-WORLD OUTCOME (PREDICTION VS REALITY)</div>
          <div class="grid-2" style="gap:8px;">
            <div>
              <label>Result</label>
              <select id="out-result">
                <option value="pass">pass (verified win)</option>
                <option value="fail">fail (missed defect / rejected)</option>
                <option value="partial">partial (mixed feedback)</option>
              </select>
            </div>
            <div><label>Source</label><input id="out-source" value="pr-review" /></div>
          </div>
          <label>Outcome Summary</label><input id="out-summary" placeholder="e.g. Production caught race condition in token refresh" />
          <label>Missed Issue / False Positive (optional)</label><input id="out-missed" placeholder="e.g. Missing lock around refresh token swap" />
          <div class="row" style="margin-top:10px;">
            <button class="btn primary" id="btn-log-outcome">Log Outcome &amp; Reflect</button>
          </div>
        </div>
        <div class="card">
          <div class="mono" style="font-size:12px; color:var(--accent); margin-bottom:6px;">PENDING GROWTH PROPOSALS (PERSON / SKILL / ORG)</div>
          <div id="growth-proposals" style="display:grid; gap:8px; max-height:240px; overflow-y:auto;"></div>
        </div>
      </div>
    </div>

    <div class="panel">
      <h2>Kanban Decision Flow</h2>
      <div id="live-kanban" class="grid-3"></div>
    </div>
  </section>
</main>

<div id="toast" class="toast hidden"></div>

<script>
const CSRF = {csrf_json};
let STATE = null;
let CURRENT_STEP = '1_team';
let ROLE_SELECTIONS = {{}};
const REJECT_DRAFTS = {{}};
let LAST_HITL_SIG = '';

const esc = s => String(s ?? '').replace(/[&<>"']/g, m => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[m]));

function showToast(msg) {{
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(window.__t);
  window.__t = setTimeout(() => el.classList.add('hidden'), 3200);
}}

async function apiGet(url) {{
  const r = await fetch(url);
  const data = await r.json();
  if (!r.ok) throw new Error((data && data.error) || ('HTTP ' + r.status));
  return data;
}}

async function apiPost(url, body) {{
  const r = await fetch(url, {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json', 'X-Porg-CSRF': CSRF }},
    body: JSON.stringify(body || {{}}),
  }});
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || ('HTTP ' + r.status));
  return data;
}}

function setStep(step) {{
  CURRENT_STEP = step;
  ['1_team', '2_blueprint', '3_verify', '4_live'].forEach(s => {{
    document.getElementById('sec-' + s).classList.toggle('hidden', s !== step);
  }});
  document.querySelectorAll('#stepper .step-btn').forEach(b => {{
    b.classList.toggle('active', b.dataset.step === step);
  }});
}}

function flattenInbox(rawInbox) {{
  if (Array.isArray(rawInbox)) return rawInbox;
  if (!rawInbox || typeof rawInbox !== 'object') return [];
  const items = [];
  (rawInbox.pending_decisions || []).forEach(d => items.push({{
    id: d.id,
    kind: d.kind || 'decision',
    persona: d.persona || '',
    verdict: d.verdict || '',
    summary: d.rationale || d.verdict || '',
    rejectable: true,
  }}));
  (rawInbox.pending_memory_proposals || []).forEach(m => items.push({{
    id: m.id,
    kind: m.kind || 'memory',
    persona: m.persona || '',
    verdict: '',
    summary: m.summary || m.reason || '',
    rejectable: true,
  }}));
  (rawInbox.queued_approvals || []).forEach(q => items.push({{
    id: q.decision_id || q.id || 'queued',
    kind: q.type || 'queued_approval',
    persona: q.persona || '',
    verdict: q.verdict || '',
    summary: q.summary || q.rationale || '',
    rejectable: Boolean(q.decision_id || q.id),
  }}));
  return items;
}}

function buildKanbanColumns(boardData, flatInbox) {{
  if (boardData && boardData.kanban && typeof boardData.kanban === 'object') {{
    return boardData.kanban;
  }}
  const decs = (boardData && Array.isArray(boardData.recent_decisions)) ? boardData.recent_decisions : [];
  const pendingIds = new Set((flatInbox || []).map(it => String(it.id || '')));
  const awaiting = (flatInbox || []).map(it => ({{
    persona: it.persona || it.kind,
    verdict: it.verdict || it.kind,
    summary: it.summary || it.id,
  }}));
  const revise = [];
  const completed = [];
  decs.forEach(d => {{
    const did = String(d.decision_id || '');
    const res = String(d.human_resolution || '').toLowerCase();
    if (pendingIds.has(did) || (d.requires_human_confirm && !res)) {{
      return;
    }}
    const v = String(d.verdict || '').toUpperCase();
    const card = {{
      persona: d.persona + (d.person_id ? ` (@${{d.person_id}})` : ''),
      verdict: d.verdict || d.protocol || '',
      summary: `${{d.protocol || ''}}${{d.isolation_mode ? ' · ' + d.isolation_mode : ''}}${{res ? ' · human:' + res : ''}}`,
    }};
    const isNegative = (
      res === 'override'
      || res === 'reject'
      || v.includes('REQUEST_CHANGES')
      || v.includes('REVISION')
      || v.includes('REVISE')
      || v.includes('REJECT')
      || v.includes('FAIL')
      || v.includes('BLOCK')
      || v.includes('KILL')
      || v.includes('ESCALATE')
    );
    if (isNegative) {{
      revise.push(card);
    }} else {{
      completed.push(card);
    }}
  }});
  return {{
    awaiting_hitl: awaiting,
    revise_or_blocked: revise,
    completed_decisions: completed,
  }};
}}

function renderState() {{
  if (!STATE) return;
  const d = STATE.draft || {{}};
  const domains = STATE.domains || {{}};
  const people = STATE.pool_people || [];
  const skills = STATE.available_skills || [];

  // Runner badge
  const runSt = (STATE.runner && STATE.runner.status) || 'IDLE';
  const badge = document.getElementById('runner-badge');
  badge.textContent = runSt;
  badge.className = 'pill ' + (runSt === 'RUNNING' ? 'warn' : (runSt === 'COMPLETED' ? 'pass' : (runSt === 'FAILED' ? 'fail' : 'info')));

  // Domain dropdown (populate once)
  const domSel = document.getElementById('sel-domain');
  if (!domSel.options.length) {{
    Object.entries(domains).forEach(([k, v]) => {{
      const o = document.createElement('option');
      o.value = k; o.textContent = `${{v.label}} (${{k}})`;
      domSel.appendChild(o);
    }});
    domSel.value = d.domain || 'coding-software';
  }}

  const curDom = domSel.value || d.domain || 'coding-software';
  const bp = domains[curDom] || Object.values(domains)[0] || {{ roles: {{}} }};

  // Role pickers
  const rp = document.getElementById('role-pickers');
  rp.innerHTML = Object.entries(bp.roles || {{}}).map(([slotKey, roleName]) => {{
    const matching = people.filter(p => p.persona === roleName);
    const others = people.filter(p => p.persona !== roleName);
    const curVal = ROLE_SELECTIONS[slotKey] || (d.role_overrides && d.role_overrides[slotKey]) || (matching[0] ? matching[0].person_id : '');
    ROLE_SELECTIONS[slotKey] = curVal;
    const opts = [
      `<option value="">(auto-create / best fit for ${{esc(roleName)}})</option>`,
      ...matching.map(p => `<option value="${{esc(p.person_id)}}" ${{curVal === p.person_id ? 'selected' : ''}}>${{esc(p.person_id)}} — ${{esc(p.display_name)}} (${{p.calibration.total_steps}} steps, ${{p.skills.length}} skills)</option>`),
      ...others.map(p => `<option value="${{esc(p.person_id)}}" ${{curVal === p.person_id ? 'selected' : ''}}>[other: ${{esc(p.persona)}}] ${{esc(p.person_id)}}</option>`),
    ].join('');
    return `
      <div class="card">
        <div class="between">
          <span class="mono" style="font-size:12px; color:var(--accent);">${{esc(slotKey.toUpperCase())}} · Persona.${{esc(roleName)}}</span>
          <span class="pill info">${{matching.length}} match</span>
        </div>
        <select data-role-slot="${{esc(slotKey)}}" style="margin-top:6px;">${{opts}}</select>
      </div>
    `;
  }}).join('');
  rp.querySelectorAll('select[data-role-slot]').forEach(sel => sel.addEventListener('change', () => {{
    ROLE_SELECTIONS[sel.dataset.roleSlot] = sel.value;
  }}));

  // Equip dropdowns
  const eqP = document.getElementById('eq-person');
  const prevEqP = eqP.value;
  eqP.innerHTML = people.map(p => `<option value="${{esc(p.person_id)}}">${{esc(p.person_id)}} (${{esc(p.persona)}})</option>`).join('');
  if (prevEqP) eqP.value = prevEqP;

  const eqS = document.getElementById('eq-skill');
  const prevEqS = eqS.value;
  eqS.innerHTML = skills.map(s => `<option value="${{esc(s.name)}}">${{esc(s.name)}} [${{esc(s.source_host)}}]</option>`).join('');
  if (prevEqS) eqS.value = prevEqS;

  // Talent pool grid
  document.getElementById('pool-count').textContent = String(people.length);
  document.getElementById('pool-grid').innerHTML = people.map(p => `
    <div class="card">
      <div class="between">
        <strong class="mono">${{esc(p.person_id)}}</strong>
        <span class="pill info">${{esc(p.persona)}}</span>
      </div>
      <div class="muted" style="margin:4px 0;">${{esc(p.display_name)}}</div>
      <div class="row" style="margin-top:6px;">
        <span class="pill">steps:${{p.calibration.total_steps}}</span>
        <span class="pill">cards:${{p.calibration.active_cards}}</span>
        ${{(p.skills || []).map(sk => `<span class="pill pass">${{esc(sk)}}</span>`).join('')}}
      </div>
    </div>
  `).join('') || '<div class="muted">No People in pool yet — create one or pull from github:<owner>/<pool>/rev_code.</div>';

  // Seed Stage 2 fields if empty
  const gEl = document.getElementById('inp-goal');
  if (!gEl.value && d.goal) gEl.value = d.goal;
  const dEl = document.getElementById('inp-dest');
  if (!dEl.value && d.project_dir) dEl.value = d.project_dir;
  const gateEl = document.getElementById('inp-gate');
  if (!gateEl.dataset.touched && d.gate_cmd !== undefined) gateEl.value = d.gate_cmd || '';
  const critEl = document.getElementById('inp-criteria');
  if (!critEl.value && d.acceptance_criteria) critEl.value = (d.acceptance_criteria || []).join('\\n');
  const orgEl = document.getElementById('inp-org-py');
  if (!orgEl.value && d.org_py) orgEl.value = d.org_py;

  // Stage 3 Verify checks
  const ver = STATE.verification;
  if (ver) {{
    document.getElementById('verify-project-dir').textContent = 'Workspace: ' + (ver.project_dir || '');
    document.getElementById('verify-checks').innerHTML = (ver.checks || []).map(c => `
      <div class="card between">
        <div>
          <strong class="mono">${{esc(c.label)}}</strong>
          <div class="muted">${{esc(c.detail)}}</div>
        </div>
        <span class="pill ${{esc(c.status)}}">${{esc(c.status.toUpperCase())}}</span>
      </div>
    `).join('');
  }}

  // Stage 4 Live Dashboard
  const b = STATE.board;
  const r = STATE.runner || {{}};
  document.getElementById('live-status-pill').textContent = runSt;
  document.getElementById('live-status-pill').className = badge.className;
  if (b) {{
    const proj = b.project || {{}};
    const bud = b.budget || {{}};
    document.getElementById('live-proj-name').textContent = proj.name || proj.project_id || 'Mission Control';
    document.getElementById('live-goal-text').textContent = proj.goal_statement || '';
    const maxUsd = Number(bud.max_total_usd || 0);
    const spentUsd = Number(bud.spent_usd || 0);
    const pct = maxUsd > 0 ? Math.min(100, Math.round((spentUsd / maxUsd) * 100)) : 0;
    document.getElementById('live-budget-text').textContent = `Budget: $${{spentUsd.toFixed(4)}} / $${{maxUsd.toFixed(2)}} (${{pct}}%)`;
    document.getElementById('live-token-text').textContent = `Tokens: ${{bud.spent_tokens || 0}} · Decisions: ${{bud.iterations || 0}}`;
    document.getElementById('live-budget-bar').style.width = pct + '%';

    // HITL box (normalized from collect_board_data() dict contract; preserves input drafts & focus across polls)
    const inbox = flattenInbox(b.inbox);
    const hbox = document.getElementById('live-hitl-box');
    const hitlContainer = document.getElementById('live-hitl-items');
    hbox.classList.toggle('hidden', inbox.length === 0);
    if (inbox.length === 0) {{
      const diffBox = document.getElementById('live-diff-box');
      if (diffBox) {{
        diffBox.classList.add('hidden');
        diffBox.textContent = '';
      }}
    }}
    const hitlSig = JSON.stringify(inbox.map(it => [it.id, it.kind, it.summary, it.verdict]));
    const isTypingInHitl = Boolean(document.activeElement && hitlContainer.contains(document.activeElement));
    if (hitlSig !== LAST_HITL_SIG && !isTypingInHitl) {{
      LAST_HITL_SIG = hitlSig;
      hitlContainer.innerHTML = inbox.map(item => `
        <div class="card" style="display:grid; gap:8px;">
          <div class="between">
            <div>
              <strong class="mono">${{esc(item.id)}} · ${{esc(item.kind)}}${{item.persona ? ' · ' + esc(item.persona) : ''}}</strong>
              <div class="muted">${{esc(item.summary || item.verdict || '')}}</div>
            </div>
            <button class="btn ok" data-approve-id="${{esc(item.id)}}">Approve</button>
          </div>
          ${{item.rejectable ? `
          <div class="row" style="gap:6px;">
            <input data-reject-reason="${{esc(item.id)}}" value="${{esc(REJECT_DRAFTS[item.id] || '')}}" placeholder="Critique / requested changes before retry..." style="flex:1;" />
            <button class="btn danger" data-reject-id="${{esc(item.id)}}">Request Changes</button>
          </div>` : ''}}
        </div>
      `).join('');
      hitlContainer.querySelectorAll('[data-reject-reason]').forEach(inp => inp.addEventListener('input', () => {{
        REJECT_DRAFTS[inp.dataset.rejectReason] = inp.value;
      }}));
      hitlContainer.querySelectorAll('[data-approve-id]').forEach(btn => btn.addEventListener('click', async () => {{
        try {{
          const iid = btn.dataset.approveId;
          await apiPost('/api/approve', {{ item_id: iid, resume: false }});
          delete REJECT_DRAFTS[iid];
          LAST_HITL_SIG = '';
          showToast('Approved ' + iid);
          await refreshState();
        }} catch (e) {{ showToast('Error: ' + e.message); }}
      }}));
      hitlContainer.querySelectorAll('[data-reject-id]').forEach(btn => btn.addEventListener('click', async () => {{
        try {{
          const iid = btn.dataset.rejectId;
          const inp = hitlContainer.querySelector(`[data-reject-reason="${{CSS.escape(iid)}}"]`);
          const reason = (inp && inp.value.trim()) || (REJECT_DRAFTS[iid] || '').trim() || 'Changes requested via Mission Studio';
          await apiPost('/api/reject', {{ item_id: iid, reason }});
          delete REJECT_DRAFTS[iid];
          LAST_HITL_SIG = '';
          showToast('Requested changes on ' + iid);
          await refreshState();
        }} catch (e) {{ showToast('Reject error: ' + e.message); }}
      }}));
    }}

    // Roster
    document.getElementById('live-roster').innerHTML = (b.roster || []).map(ag => `
      <div class="card between">
        <div>
          <strong class="mono">${{esc(ag.name)}}</strong>
          ${{ag.assigned_person ? `<span class="pill info">@${{esc(ag.assigned_person.person_id)}}</span>` : ''}}
          ${{ag.anonymized ? '<span class="pill warn">BLIND</span>' : ''}}
          <div class="muted">${{esc(ag.role_type)}} · last verdict: ${{esc(ag.last_verdict || 'none')}}</div>
        </div>
        <span class="pill ${{ag.status === 'WORKING' ? 'warn' : (ag.status === 'DONE_LAST_STEP' ? 'pass' : 'info')}}">${{esc(ag.status)}}</span>
      </div>
    `).join('');

    // Kanban columns (derived cleanly from recent_decisions + flattened inbox)
    const cols = buildKanbanColumns(b, inbox);
    document.getElementById('live-kanban').innerHTML = Object.entries(cols).map(([cname, items]) => `
      <div class="card">
        <div class="between" style="margin-bottom:8px;">
          <strong class="mono" style="font-size:12px; color:var(--accent);">${{esc(cname.replace(/_/g, ' ').toUpperCase())}}</strong>
          <span class="pill">${{(items || []).length}}</span>
        </div>
        <div style="display:grid; gap:6px;">
          ${{(items || []).slice(0, 6).map(it => `
            <div style="padding:8px; border-radius:8px; background:var(--inset); border:1px solid var(--border); font-size:12px;">
              <div class="mono" style="color:var(--accent-2);">${{esc(it.persona || it.kind || '')}} · ${{esc(it.verdict || it.title || '')}}</div>
              <div class="muted">${{esc(String(it.summary || it.detail || '').slice(0, 140))}}</div>
            </div>
          `).join('') || '<div class="muted">Empty</div>'}}
        </div>
      </div>
    `).join('');
  }}

  const evs = r.events || [];
  if (evs.length) {{
    document.getElementById('live-log').innerHTML = evs.slice().reverse().map(e =>
      `<div>[${{esc(e.at.slice(11, 19))}}] <span style="color:var(--accent)">${{esc(e.kind)}}</span>: ${{esc(e.message)}}</div>`
    ).join('');
  }}

  const g = STATE.growth;
  if (g) {{
    document.getElementById('growth-stats-text').textContent =
      `${{g.approved_count || 0}} upgrades applied · ${{g.disconfirmed_predictions_count || 0}} disconfirmed predictions · ${{g.pending_count || 0}} pending`;
    const props = g.pending_proposals || [];
    document.getElementById('growth-proposals').innerHTML = props.map(pr => `
      <div style="padding:8px; border-radius:8px; background:var(--inset); border:1px solid var(--border); font-size:12px;">
        <div class="between">
          <strong class="mono" style="color:var(--ok);">${{esc(pr.kind)}} → ${{esc(pr.target_id)}}</strong>
          <div class="row">
            <button class="btn ok" style="padding:4px 8px;" data-growth-approve="${{esc(pr.proposal_id)}}">Approve</button>
            <button class="btn danger" style="padding:4px 8px;" data-growth-reject="${{esc(pr.proposal_id)}}">Reject</button>
          </div>
        </div>
        <div class="muted" style="margin-top:4px;">${{esc(pr.evidence)}}</div>
        ${{pr.payload && pr.payload.evict_card_id ? `<div class="muted mono" style="color:var(--warn);">Prunes old card: ${{esc(pr.payload.evict_card_id)}}</div>` : ''}}
      </div>
    `).join('') || '<div class="muted">No pending proposals. Log an objective outcome or complete a gated run to evolve People &amp; Skills.</div>';

    document.querySelectorAll('[data-growth-approve]').forEach(btn => btn.addEventListener('click', async () => {{
      try {{
        await apiPost('/api/growth/resolve', {{ proposal_id: btn.dataset.growthApprove, action: 'approve' }});
        showToast('Applied growth upgrade ' + btn.dataset.growthApprove);
        await refreshState();
      }} catch (e) {{ showToast('Approve failed: ' + e.message); }}
    }}));
    document.querySelectorAll('[data-growth-reject]').forEach(btn => btn.addEventListener('click', async () => {{
      try {{
        await apiPost('/api/growth/resolve', {{ proposal_id: btn.dataset.growthReject, action: 'reject' }});
        showToast('Rejected ' + btn.dataset.growthReject);
        await refreshState();
      }} catch (e) {{ showToast('Reject failed: ' + e.message); }}
    }}));
  }}
}}

async function refreshState() {{
  STATE = await apiGet('/api/state');
  renderState();
}}

document.querySelectorAll('#stepper .step-btn').forEach(b => b.addEventListener('click', () => setStep(b.dataset.step)));
document.getElementById('btn-refresh').addEventListener('click', refreshState);
document.getElementById('sel-domain').addEventListener('change', () => {{
  const dom = document.getElementById('sel-domain').value;
  const bp = (STATE && STATE.domains && STATE.domains[dom]) || {{}};
  document.getElementById('inp-gate').value = bp.default_gate_cmd || '';
  document.getElementById('inp-criteria').value = (bp.default_criteria || []).join('\\n');
  ROLE_SELECTIONS = {{}};
  renderState();
}});
document.getElementById('inp-gate').addEventListener('input', e => {{ e.target.dataset.touched = '1'; }});
document.getElementById('btn-to-step2').addEventListener('click', () => setStep('2_blueprint'));

document.getElementById('btn-pull').addEventListener('click', async () => {{
  const src = document.getElementById('inp-pull-src').value.trim();
  if (!src) return showToast('Enter a github:owner/repo/person_id or bundle path.');
  try {{
    const res = await apiPost('/api/team/pull', {{ source: src }});
    showToast(`Pulled @${{res.person_id}} (${{res.cards_installed}} cards)`);
    await refreshState();
  }} catch (e) {{ showToast('Pull failed: ' + e.message); }}
}});

document.getElementById('btn-create-person').addEventListener('click', async () => {{
  try {{
    const res = await apiPost('/api/team/create', {{
      person_id: document.getElementById('new-pid').value.trim(),
      persona: document.getElementById('new-persona').value.trim(),
      display_name: document.getElementById('new-name').value.trim(),
      traits: [document.getElementById('new-trait').value.trim()].filter(Boolean),
    }});
    showToast(`Created @${{res.person_id}}`);
    await refreshState();
  }} catch (e) {{ showToast('Create failed: ' + e.message); }}
}});

async function doEquip(unequip) {{
  try {{
    await apiPost('/api/team/equip', {{
      person_id: document.getElementById('eq-person').value,
      skill_name: document.getElementById('eq-skill').value,
      unequip: unequip,
    }});
    showToast((unequip ? 'Unequipped ' : 'Equipped ') + document.getElementById('eq-skill').value);
    await refreshState();
  }} catch (e) {{ showToast('Error: ' + e.message); }}
}}
document.getElementById('btn-equip').addEventListener('click', () => doEquip(false));
document.getElementById('btn-unequip').addEventListener('click', () => doEquip(true));

document.getElementById('btn-synthesize').addEventListener('click', async () => {{
  try {{
    const res = await apiPost('/api/blueprint/synthesize', {{
      goal: document.getElementById('inp-goal').value.trim(),
      domain: document.getElementById('sel-domain').value,
      budget_usd: Number(document.getElementById('inp-budget').value || 25),
      max_rounds: Number(document.getElementById('inp-rounds').value || 3),
      gate_cmd: document.getElementById('inp-gate').value.trim(),
      role_overrides: ROLE_SELECTIONS,
    }});
    document.getElementById('inp-org-py').value = res.org_py;
    document.getElementById('org-sha-badge').textContent = 'sha256:' + (res.org_sha256 || '').slice(0, 12);
    showToast('Synthesized verified org.py');
  }} catch (e) {{ showToast('Synthesize failed: ' + e.message); }}
}});

document.getElementById('btn-compile-verify').addEventListener('click', async () => {{
  try {{
    const criteria = document.getElementById('inp-criteria').value.split('\\n').map(x => x.trim()).filter(Boolean);
    const res = await apiPost('/api/blueprint/compile', {{
      goal: document.getElementById('inp-goal').value.trim(),
      domain: document.getElementById('sel-domain').value,
      dest: document.getElementById('inp-dest').value.trim(),
      budget_usd: Number(document.getElementById('inp-budget').value || 25),
      max_rounds: Number(document.getElementById('inp-rounds').value || 3),
      gate_cmd: document.getElementById('inp-gate').value.trim(),
      acceptance_criteria: criteria,
      role_overrides: ROLE_SELECTIONS,
      org_py: document.getElementById('inp-org-py').value,
    }});
    document.getElementById('inp-dest').value = res.project_dir;
    document.getElementById('inp-org-py').value = res.org_py;
    showToast(res.verification.ok ? 'Compiled & Verified!' : 'Verification found errors');
    await refreshState();
    setStep('3_verify');
  }} catch (e) {{ showToast('Compile failed: ' + e.message); }}
}});

document.getElementById('btn-reverify').addEventListener('click', async () => {{
  try {{
    const res = await apiPost('/api/verify', {{}});
    showToast(res.ok ? 'Verification PASS' : 'Verification FAIL');
    await refreshState();
  }} catch (e) {{ showToast('Verify failed: ' + e.message); }}
}});

async function launchAutonomous() {{
  try {{
    const pmapRaw = document.getElementById('run-provider-map').value.trim();
    const pmap = {{}};
    if (pmapRaw) {{
      pmapRaw.split(',').forEach(pair => {{
        const [k, v] = pair.split('=').map(s => s.trim());
        if (k && v) pmap[k] = v;
      }});
    }}
    await apiPost('/api/launch', {{
      provider: document.getElementById('run-provider').value.trim() || 'auto',
      provider_map: pmap,
      rounds: Number(document.getElementById('run-rounds').value || 3),
    }});
    showToast('Autonomous mission launched!');
    setStep('4_live');
    await refreshState();
  }} catch (e) {{ showToast('Launch failed: ' + e.message); }}
}}
document.getElementById('btn-launch').addEventListener('click', launchAutonomous);
document.getElementById('btn-live-run').addEventListener('click', launchAutonomous);

document.getElementById('btn-live-stop').addEventListener('click', async () => {{
  try {{
    await apiPost('/api/stop', {{}});
    showToast('Stop requested.');
    await refreshState();
  }} catch (e) {{ showToast('Stop failed: ' + e.message); }}
}});

document.getElementById('btn-approve-all').addEventListener('click', async () => {{
  try {{
    await apiPost('/api/approve', {{ approve_all: true, resume: true }});
    showToast('Approved HITL items & resumed!');
    await refreshState();
  }} catch (e) {{ showToast('Approve failed: ' + e.message); }}
}});

document.getElementById('btn-log-outcome').addEventListener('click', async () => {{
  const summary = document.getElementById('out-summary').value.trim();
  if (!summary) return showToast('Enter an objective outcome summary.');
  const missed = document.getElementById('out-missed').value.trim();
  try {{
    const res = await apiPost('/api/outcome', {{
      result: document.getElementById('out-result').value,
      source: document.getElementById('out-source').value.trim() || 'operator',
      summary: summary,
      missed_issues: missed ? [missed] : [],
    }});
    document.getElementById('out-summary').value = '';
    document.getElementById('out-missed').value = '';
    const n = (res.reflection && res.reflection.new_proposals && res.reflection.new_proposals.length) || 0;
    showToast(`Outcome logged · GrowthDirector generated ${{n}} proposal(s)`);
    await refreshState();
  }} catch (e) {{ showToast('Outcome failed: ' + e.message); }}
}});

document.getElementById('btn-growth-reflect').addEventListener('click', async () => {{
  try {{
    const res = await apiPost('/api/growth/reflect', {{ force: true }});
    showToast(`Reflect [${{res.status}}]: ${{(res.new_proposals || []).length}} new proposal(s)`);
    await refreshState();
  }} catch (e) {{ showToast('Reflect failed: ' + e.message); }}
}});

document.getElementById('btn-load-diff').addEventListener('click', async () => {{
  const box = document.getElementById('live-diff-box');
  try {{
    const d = await apiGet('/api/diff');
    box.classList.remove('hidden');
    if (!d.has_diff) {{
      box.textContent = `(No uncommitted diff or candidate patch found; source=${{d.source || 'none'}})`;
    }} else {{
      const suffix = d.truncated ? `\\n... [truncated at ${{d.diff.length}} of ${{d.total_chars}} chars]` : '';
      box.textContent = `# source: ${{d.source}}\\n` + d.diff + suffix;
    }}
  }} catch (e) {{
    box.classList.remove('hidden');
    box.textContent = 'Failed to load diff: ' + e.message;
  }}
}});

document.getElementById('btn-growth-approve-all').addEventListener('click', async () => {{
  try {{
    const res = await apiPost('/api/growth/resolve', {{ approve_all: true, action: 'approve' }});
    showToast(`Applied ${{res.applied_count || 0}} growth upgrade(s) to People/Skills!`);
    await refreshState();
  }} catch (e) {{ showToast('Approve all failed: ' + e.message); }}
}});

(async () => {{
  await refreshState();
  if (STATE && STATE.stage) setStep(STATE.stage);
  setInterval(async () => {{
    if (CURRENT_STEP === '4_live' || (STATE && STATE.runner && STATE.runner.is_running)) {{
      try {{ await refreshState(); }} catch (err) {{ console.error('porg studio refresh error:', err); }}
    }}
  }}, 1500);
}})();
</script>
</body>
</html>
"""


def serve_mission_studio(
    *,
    initial_idea: str = "",
    project_dir: Path | None = None,
    domain: str | None = None,
    budget_usd: float = 25.0,
    max_rounds: int = 3,
    gate_cmd: str | None = None,
    role_overrides: dict[str, str] | None = None,
    providers_config: Path | None = None,
    dry_run_fixtures: dict[str, Any] | None = None,
    runner: MissionRunner | None = None,
    initial_stage: str | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    allow_non_local: bool = False,
) -> ThreadingHTTPServer:
    """Create the ThreadingHTTPServer for `porg up` 4-Step Mission Studio & Live Dashboard."""
    if not allow_non_local and host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(
            f"Refusing to bind mission studio to non-local host {host!r} without allow_non_local=True"
        )

    # Cold-start: ensure a brand-new user sees 3 sanitized starter personas immediately in Stage 1
    reg_studio = PeopleRegistry()
    if not reg_studio.list_all(include_inactive=True):
        install_starter_pack(registry=reg_studio, scope="global", force=False)

    csrf_token = secrets.token_hex(24)
    state_lock = threading.Lock()
    mission_runner = runner or MissionRunner(
        providers_config=providers_config,
        dry_run_fixtures=dry_run_fixtures,
    )

    _, inferred_dom = infer_template_for_goal(initial_idea or "software task", domain_hint=domain)
    dom = domain or inferred_dom
    preset = DOMAIN_BLUEPRINTS.get(dom, DOMAIN_BLUEPRINTS["coding-software"])

    resolved_proj = project_dir.expanduser().resolve() if project_dir is not None else None
    has_compiled = bool(resolved_proj and (resolved_proj / "PROJECT.yaml").is_file())
    init_verification = (
        verify_mission(resolved_proj, providers_config=providers_config, has_dry_run=dry_run_fixtures is not None)
        if has_compiled and resolved_proj is not None
        else None
    )

    studio_ctx: dict[str, Any] = {
        "stage": initial_stage or ("4_live" if has_compiled else "1_team"),
        "project_dir": str(resolved_proj) if resolved_proj else "",
        "draft": {
            "goal": initial_idea.strip(),
            "domain": dom,
            "budget_usd": float(budget_usd),
            "max_rounds": int(max_rounds),
            "gate_cmd": gate_cmd if gate_cmd is not None else preset["default_gate_cmd"],
            "acceptance_criteria": list(preset["default_criteria"]),
            "role_overrides": dict(role_overrides or {}),
            "org_py": (
                (resolved_proj / "org.py").read_text(encoding="utf-8")
                if (resolved_proj and (resolved_proj / "org.py").is_file())
                else ""
            ),
            "project_dir": str(resolved_proj) if resolved_proj else "",
        },
        "verification": init_verification,
    }

    def _current_ws() -> Path | None:
        raw = studio_ctx.get("project_dir")
        if not raw:
            return None
        p = Path(str(raw)).expanduser().resolve()
        return p if p.is_dir() else None

    def _collect_state() -> dict[str, Any]:
        ws = _current_ws()
        reg_ppl = PeopleRegistry(ws if (ws and (ws / "PROJECT.yaml").is_file()) else None)
        people = reg_ppl.list_all(include_inactive=False)
        found_skills = discover_skills(ws if (ws and (ws / "PROJECT.yaml").is_file()) else None)
        uniq_skills = {
            doc.name: {"name": doc.name, "source_host": doc.source_host, "description": doc.description}
            for doc in found_skills.values()
        }
        board_data = None
        if ws and (ws / "PROJECT.yaml").is_file() and (ws / "teams").is_dir():
            try:
                sched = TaskScheduler(ws, workspace_root=ws)
                board_data = collect_board_data(sched)
            except Exception:
                board_data = None
        growth_data = None
        try:
            growth_data = GrowthDirector().growth_report()
        except Exception:
            growth_data = None
        with state_lock:
            return {
                "stage": studio_ctx["stage"],
                "draft": dict(studio_ctx["draft"]),
                "domains": DOMAIN_BLUEPRINTS,
                "pool_people": people,
                "available_skills": [uniq_skills[k] for k in sorted(uniq_skills.keys())],
                "verification": studio_ctx["verification"],
                "runner": mission_runner.snapshot(),
                "board": board_data,
                "growth": growth_data,
            }

    class StudioHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _check_csrf(self) -> str | None:
            origin = self.headers.get("Origin")
            if origin:
                parsed = urlparse(origin)
                if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
                    return f"Forbidden Origin {origin!r}"
            tok = self.headers.get("X-Porg-CSRF") or ""
            if not secrets.compare_digest(tok, csrf_token):
                return "Missing or invalid X-Porg-CSRF token"
            return None

        def _read_json(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length")
            length = int(raw_len) if raw_len is not None else 0
            if length < 0 or length > _MAX_STUDIO_BODY_BYTES:
                raise ValueError(f"Invalid payload length ({length})")
            if length == 0:
                return {}
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("Request body must be a JSON object")
            return data

        def do_GET(self) -> None:
            route = urlparse(self.path).path
            if route in ("/", "/index.html"):
                html_out = render_mission_studio_html(csrf_token=csrf_token).encode("utf-8")
                self._send(200, html_out, "text/html; charset=utf-8")
                return
            if route == "/api/state":
                payload = json.dumps(_collect_state(), ensure_ascii=False).encode("utf-8")
                self._send(200, payload, "application/json; charset=utf-8")
                return
            if route == "/api/diff":
                ws = _current_ws()
                if ws is None:
                    self._send(404, b'{"error":"No active workspace"}', "application/json")
                    return
                try:
                    payload = json.dumps(_collect_workspace_diff(ws), ensure_ascii=False).encode("utf-8")
                    self._send(200, payload, "application/json; charset=utf-8")
                except Exception as exc:
                    self._send(
                        500,
                        json.dumps({"error": str(exc), "type": type(exc).__name__}, ensure_ascii=False).encode("utf-8"),
                        "application/json",
                    )
                return
            if urlparse(self.path).path == "/replay":
                try:
                    from .replay import render_replay_html

                    ws = _current_ws()
                    ws_arg = ws if (ws and (ws / ".team" / "decisions.jsonl").is_file()) else None
                    replay_html = render_replay_html(workspace_dir=ws_arg).encode("utf-8")
                    self._send(200, replay_html, "text/html; charset=utf-8")
                except Exception as exc:
                    self._send(
                        500,
                        json.dumps({"error": str(exc), "type": type(exc).__name__}, ensure_ascii=False).encode("utf-8"),
                        "application/json",
                    )
                return
            self._send(404, b'{"error":"not found"}', "application/json")

        def do_POST(self) -> None:
            err = self._check_csrf()
            if err:
                self._send(403, json.dumps({"error": err}).encode("utf-8"), "application/json")
                return
            try:
                body = self._read_json()

                if self.path == "/api/team/pull":
                    src = str(body.get("source") or "").strip()
                    reg = PeopleRegistry(None)
                    res = pull_person(src, registry=reg, scope="global", force=bool(body.get("force", True)))
                    self._send(200, json.dumps(res, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                if self.path == "/api/team/create":
                    reg = PeopleRegistry(None)
                    rt = reg.create(
                        str(body.get("person_id") or "").strip(),
                        persona=str(body.get("persona") or "").strip(),
                        display_name=str(body.get("display_name") or "").strip() or None,
                        provider=str(body.get("provider") or "").strip() or None,
                        model=str(body.get("model") or "").strip() or None,
                        traits=[str(t).strip() for t in (body.get("traits") or []) if str(t).strip()],
                        skills=[str(s).strip() for s in (body.get("skills") or []) if str(s).strip()],
                        scope="global",
                        force=bool(body.get("force", False)),
                    )
                    res = {
                        "status": "created",
                        "person_id": rt.spec.person_id,
                        "display_name": rt.spec.display_name,
                        "persona": rt.spec.persona,
                    }
                    self._send(200, json.dumps(res, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                if self.path == "/api/team/equip":
                    reg = PeopleRegistry(_current_ws())
                    rt = reg.require(str(body.get("person_id") or "").strip())
                    sk_name = str(body.get("skill_name") or "").strip()
                    res = rt.unequip_skill(sk_name) if body.get("unequip") else rt.equip_skill(sk_name)
                    self._send(200, json.dumps(res, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                if self.path == "/api/blueprint/synthesize":
                    goal_txt = str(body.get("goal") or "").strip()
                    if not goal_txt:
                        raise ValueError("Goal must be non-empty")
                    dom_val = str(body.get("domain") or "").strip() or None
                    bud = float(body.get("budget_usd") or 25.0)
                    rds = int(body.get("max_rounds") or 3)
                    g_cmd = str(body.get("gate_cmd")) if "gate_cmd" in body else None
                    r_ov = {
                        str(k): str(v)
                        for k, v in (body.get("role_overrides") or {}).items()
                        if str(v).strip()
                    }
                    synth = synthesize_org(
                        goal_txt,
                        workspace_root=_current_ws(),
                        domain=dom_val,
                        budget_usd=bud,
                        role_overrides=r_ov,
                        gate_cmd=g_cmd,
                        max_rounds=rds,
                    )
                    with state_lock:
                        studio_ctx["draft"].update(
                            {
                                "goal": goal_txt,
                                "domain": synth["domain"],
                                "budget_usd": bud,
                                "max_rounds": rds,
                                "gate_cmd": g_cmd or "",
                                "role_overrides": r_ov,
                                "org_py": synth["org_py"],
                            }
                        )
                    self._send(200, json.dumps(synth, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                if self.path == "/api/blueprint/compile":
                    goal_txt = str(body.get("goal") or studio_ctx["draft"]["goal"]).strip()
                    if not goal_txt:
                        raise ValueError("Goal must be non-empty")
                    dom_val = str(body.get("domain") or studio_ctx["draft"]["domain"]).strip() or None
                    dest_raw = str(body.get("dest") or studio_ctx.get("project_dir") or "").strip()
                    dest_p = Path(dest_raw).expanduser().resolve() if dest_raw else (Path.cwd() / slugify(goal_txt)).resolve()
                    r_ov = {
                        str(k): str(v)
                        for k, v in (body.get("role_overrides") or {}).items()
                        if str(v).strip()
                    }
                    prep = prepare_mission(
                        goal_txt,
                        dest=dest_p,
                        domain=dom_val,
                        budget_usd=float(body.get("budget_usd") or 25.0),
                        max_rounds=int(body.get("max_rounds") or 3),
                        gate_cmd=str(body.get("gate_cmd")) if "gate_cmd" in body else None,
                        acceptance_criteria=body.get("acceptance_criteria"),
                        role_overrides=r_ov,
                        org_py_source=str(body.get("org_py") or "").strip() or None,
                        activate_goal=True,
                        force=True,
                        providers_config=providers_config,
                        has_dry_run=dry_run_fixtures is not None,
                    )
                    with state_lock:
                        studio_ctx["project_dir"] = prep["project_dir"]
                        studio_ctx["verification"] = prep["verification"]
                        studio_ctx["stage"] = "3_verify"
                        studio_ctx["draft"].update(
                            {
                                "goal": goal_txt,
                                "domain": prep["domain"],
                                "project_dir": prep["project_dir"],
                                "org_py": prep["org_py"],
                                "role_overrides": r_ov,
                            }
                        )
                    self._send(200, json.dumps(prep, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                if self.path == "/api/verify":
                    ws = _current_ws()
                    if ws is None:
                        raise ValueError("Compile a blueprint first before verifying")
                    ver = verify_mission(
                        ws,
                        providers_config=providers_config,
                        has_dry_run=dry_run_fixtures is not None,
                    )
                    with state_lock:
                        studio_ctx["verification"] = ver
                    self._send(200, json.dumps(ver, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                if self.path == "/api/launch":
                    ws = _current_ws()
                    if ws is None or not (ws / "PROJECT.yaml").is_file():
                        raise ValueError("Compile & verify your blueprint before launching")
                    ver = verify_mission(
                        ws,
                        providers_config=providers_config,
                        has_dry_run=dry_run_fixtures is not None,
                    )
                    with state_lock:
                        studio_ctx["verification"] = ver
                    if not ver["ok"]:
                        raise ValueError("Verification failed: " + "; ".join(ver["errors"]))
                    snap = mission_runner.start_background(
                        ws,
                        prompt=str(body.get("prompt") or studio_ctx["draft"]["goal"] or "").strip() or None,
                        rounds=int(body.get("rounds") or studio_ctx["draft"]["max_rounds"] or 3),
                        provider=str(body.get("provider") or "auto"),
                        provider_map=dict(body.get("provider_map") or {}),
                    )
                    with state_lock:
                        studio_ctx["stage"] = "4_live"
                    self._send(200, json.dumps(snap, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                if self.path == "/api/stop":
                    snap = mission_runner.stop()
                    self._send(200, json.dumps(snap, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                if self.path == "/api/approve":
                    ws = _current_ws()
                    if ws is None:
                        raise ValueError("No active workspace")
                    sched = TaskScheduler(ws, workspace_root=ws)
                    res = approve_inbox_items(
                        sched,
                        item_id=str(body.get("item_id")) if body.get("item_id") else None,
                        approve_all=bool(body.get("approve_all")) and not bool(body.get("item_id")),
                        note=str(body.get("note") or "Approved via porg up Mission Studio"),
                    )
                    write_board_markdown(sched)
                    try:
                        GrowthDirector().reflect(ws)
                    except Exception:
                        pass
                    if body.get("resume") and not mission_runner.snapshot()["is_running"]:
                        mission_runner.start_background(ws, rounds=int(studio_ctx["draft"].get("max_rounds") or 2))
                    self._send(200, json.dumps(res, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                if self.path == "/api/reject":
                    ws = _current_ws()
                    if ws is None:
                        raise ValueError("No active workspace")
                    sched = TaskScheduler(ws, workspace_root=ws)
                    res = _reject_inbox_item(
                        sched,
                        str(body.get("item_id") or ""),
                        reason=str(body.get("reason") or body.get("note") or "Changes requested via Mission Studio"),
                    )
                    write_board_markdown(sched)
                    try:
                        GrowthDirector().reflect(ws)
                    except Exception:
                        pass
                    self._send(200, json.dumps(res, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                if self.path == "/api/outcome":
                    ws = _current_ws()
                    if ws is None:
                        raise ValueError("No active workspace")
                    out_rec = record_outcome(
                        ws,
                        result=str(body.get("result") or "pass"),
                        summary=str(body.get("summary") or "").strip(),
                        source=str(body.get("source") or "operator"),
                        missed_issues=list(body.get("missed_issues") or []),
                        false_positives=list(body.get("false_positives") or []),
                        tags=list(body.get("tags") or []),
                    )
                    ref = GrowthDirector().reflect(ws, force=True)
                    self._send(
                        200,
                        json.dumps({"outcome": out_rec, "reflection": ref}, ensure_ascii=False).encode("utf-8"),
                        "application/json",
                    )
                    return

                if self.path == "/api/growth/reflect":
                    ws = _current_ws()
                    if ws is None:
                        raise ValueError("No active workspace")
                    ref = GrowthDirector().reflect(ws, force=bool(body.get("force", True)))
                    self._send(200, json.dumps(ref, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                if self.path == "/api/growth/resolve":
                    gd = GrowthDirector()
                    action = str(body.get("action") or "approve").strip().lower()
                    note = str(body.get("note") or "Resolved via Mission Studio")
                    if body.get("approve_all"):
                        res = gd.approve_all_pending(note=note)
                    else:
                        pid = str(body.get("proposal_id") or "").strip()
                        if not pid:
                            raise ValueError("Specify `proposal_id` or `approve_all: true`")
                        res = gd.reject_proposal(pid, note=note) if action == "reject" else gd.apply_proposal(pid, note=note)
                    self._send(200, json.dumps(res, ensure_ascii=False).encode("utf-8"), "application/json")
                    return

                self._send(404, b'{"error":"not found"}', "application/json")
            except Exception as exc:
                self._send(
                    400,
                    json.dumps({"error": str(exc), "type": type(exc).__name__}, ensure_ascii=False).encode("utf-8"),
                    "application/json",
                )

    srv = ThreadingHTTPServer((host, port), StudioHandler)
    srv.csrf_token = csrf_token  # type: ignore[attr-defined]
    srv.mission_runner = mission_runner  # type: ignore[attr-defined]
    return srv
