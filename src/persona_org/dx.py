"""Ergonomic porcelain helpers: workspace auto-discovery, slugify, inbox aggregation, doctor, goal-prompt, and skill installer."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
from typing import Any

from . import planning, readme_studio
from .leader_review import fields, veto_verdicts, suggestions, feedback_errors
from .project import BudgetExceededError, DEFAULT_CRITERIA, ProjectRuntime, infer_template_for_goal
from .providers import ProviderError, ProviderRegistry
from .scheduler import TaskScheduler
from .spec import discover_teams, validate_organization
from .staffing import (
    needs_organization_research, prepare_reviews, refresh_proposal, review_candidates, review_needs,
    review_skills, team_summary, visual_surface,
)
from .templates import scaffold_project


PRIMARY_CYCLE_ROUTES: dict[str, str] = {
    "paper-iteration": "paper_iteration",
    "research-team": "idea_triage",
    "auto-research": "experiment_cycle",
    "software-dev": "dev_cycle",
    "code-review": "review_cycle",
    "gtm-brand": "gtm_cycle",
    "content-creator": "creator_cycle",
    "rsi-library-dev": "rsi_cycle",
}

BUNDLED_SKILL_PATH = Path(__file__).resolve().parent / "skills" / "SKILL.md"


def slugify(text: str, *, fallback: str = "my-project", max_len: int = 36) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if not s or not s[0].isalpha():
        s = f"proj-{s}" if s else fallback
    return s[:max_len].rstrip("-") or fallback


def find_workspace_root(start: Path | None = None) -> Path | None:
    """Walk upward from `start` (like git) to locate a directory containing PROJECT.yaml or teams/."""
    cur = (start or Path.cwd()).resolve()
    for cand in (cur, *cur.parents):
        if (cand / "PROJECT.yaml").is_file() or (cand / "teams").is_dir():
            return cand
    return None


def resolve_workspace_and_workdir(
    workspace_arg: Path | None,
    work_dir_arg: Path | None,
) -> tuple[Path, Path]:
    if workspace_arg is not None:
        ws = workspace_arg.resolve()
        wd = work_dir_arg.resolve() if work_dir_arg else ws
        return ws, wd
    found = find_workspace_root(Path.cwd())
    if found is None:
        cwd = Path.cwd().resolve()
        return cwd, (work_dir_arg.resolve() if work_dir_arg else cwd)
    wd = work_dir_arg.resolve() if work_dir_arg else found
    return found, wd


def pick_primary_route(sched: TaskScheduler) -> str:
    tname = sched.team.name
    pref = PRIMARY_CYCLE_ROUTES.get(tname)
    if pref and pref in sched.team.task_routes:
        return pref
    return sorted(sched.team.task_routes.keys())[0]


def collect_inbox(sched: TaskScheduler) -> dict[str, Any]:
    """Aggregate pending HITL decisions, pending goal confirmations, and pending T2/T3 memory proposals."""
    state = sched.load_state()
    pending_decisions: list[dict[str, Any]] = []
    pending_ids: list[str] = []
    for raw_pid in list(state.get("pending_decision_ids") or []):
        if raw_pid and str(raw_pid) not in pending_ids:
            pending_ids.append(str(raw_pid))
    scalar_pid = state.get("pending_decision_id")
    if scalar_pid and str(scalar_pid) not in pending_ids:
        pending_ids.append(str(scalar_pid))
    if pending_ids:
        dec_by_id = {
            str(row.get("decision_id")): row
            for row in sched.bb.read_decisions()
            if row.get("record_type") == "DECISION" and row.get("decision_id")
        }
        for pid in pending_ids:
            row = dec_by_id.get(pid)
            if row is not None:
                payload = row.get("payload") or {}
                entry = {
                    "id": pid,
                    "kind": "decision",
                    "persona": row.get("persona"),
                    "verdict": row.get("verdict"),
                    "rationale": payload.get("rationale", ""),
                    "recorded_at": row.get("recorded_at"),
                }
                persona = sched.personas.get(row["persona"])
                checked = row.get("veto_feedback_checked") or row.get("leader_feedback_checked")
                if checked or (persona and row.get("verdict") in veto_verdicts(sched.team, persona)):
                    reason, actions = fields(persona) if persona else ("rationale", "suggestions")
                    findings = payload.get("verified_defects")
                    missing = feedback_errors(payload, reason, actions) or (
                        not isinstance(findings, list) or not findings)
                    entry.update(
                        rationale=payload.get(reason, ""),
                        suggestions=suggestions(payload, actions),
                        verified_defects=findings if isinstance(findings, list) else [],
                        evidence_status="CHECKED" if checked else
                                        "MISSING" if missing else "UNVERIFIED",
                    )
                pending_decisions.append(entry)
    pending_mem = [
        {
            "id": p["proposal_id"],
            "kind": f"memory_{p['tier']}",
            "persona": p.get("target_persona") or "public",
            "summary": (p.get("entry") or {}).get("rule")
            or (p.get("entry") or {}).get("title")
            or "",
            "reason": p.get("reason", ""),
            "recorded_at": p.get("recorded_at"),
        }
        for p in sched.memory.list_proposals(status="pending")
    ]
    goal_pending: list[str] = []
    goal_status = None
    if sched.project is not None:
        sched.project.reload()
        g = sched.project.spec.goal
        goal_status = g.get("status")
        if goal_status == "proposed":
            done = {c.get("persona") for c in (g.get("confirmed_by") or [])}
            goal_pending = sorted(set(g.get("required_confirmers") or ()) - done)

    queued_approvals: list[dict[str, Any]] = []
    qpath = sched.bb.team_dir / "approval_queue.json"
    pending_dec_ids = {d["id"] for d in pending_decisions}
    if qpath.is_file():
        raw_q = json.loads(qpath.read_text(encoding="utf-8"))
        queued_approvals = [
            q for q in raw_q
            if q.get("status", "pending") == "pending"
            and q.get("decision_id") not in pending_dec_ids
        ]

    return {
        "workspace": str(sched.workspace_root),
        "work_dir": str(sched.work_dir),
        "team": sched.team.name,
        "state_status": state.get("status"),
        "goal_status": goal_status,
        "pending_goal_confirmers": goal_pending,
        "pending_decisions": pending_decisions,
        "pending_memory_proposals": pending_mem,
        "queued_approvals": queued_approvals,
        "total_actionable": len(pending_decisions) + len(pending_mem) + len(queued_approvals),
    }


def _resolve_approval_queue(
    sched: TaskScheduler,
    *,
    decision_ids: set[str] | None = None,
    approve_all: bool = False,
    note: str = "",
) -> int:
    qpath = sched.bb.team_dir / "approval_queue.json"
    if not qpath.is_file():
        return 0
    rows = json.loads(qpath.read_text(encoding="utf-8"))
    changed = 0
    for q in rows:
        if q.get("status", "pending") != "pending":
            continue
        qid = q.get("decision_id") or q.get("id")
        if approve_all or (decision_ids and qid in decision_ids):
            q["status"] = "approved"
            q["resolution_note"] = note
            changed += 1
    if changed:
        qpath.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return changed


def approve_inbox_items(
    sched: TaskScheduler,
    *,
    item_id: str | None = None,
    approve_all: bool = False,
    note: str = "Approved via porg approve",
) -> dict[str, Any]:
    inbox = collect_inbox(sched)
    approved: list[dict[str, Any]] = []

    if approve_all:
        resolved_dec_ids: set[str] = set()
        for d in inbox["pending_decisions"]:
            res = sched.resolve_human_decision(d["id"], action="approve", reason=note)
            approved.append({"id": d["id"], "kind": "decision", "status": res["state"]["status"]})
            resolved_dec_ids.add(d["id"])
        for m in inbox["pending_memory_proposals"]:
            res = sched.memory.approve(m["id"], note=note)
            approved.append({"id": m["id"], "kind": m["kind"], "status": res["resolution"]})
        q_cleared = _resolve_approval_queue(sched, approve_all=True, note=note)
        for q in inbox.get("queued_approvals") or []:
            qid = q.get("decision_id") or q.get("id") or "queued"
            approved.append({"id": qid, "kind": "queued_approval", "status": "approved"})
        if sched.project is not None and sched.project.spec.goal.get("status") == "confirmed":
            act = sched.project.set_goal_status("active")
            approved.append({"id": sched.project.spec.project_id, "kind": "project_activate", "status": act["goal_status"]})
        if q_cleared and not approved:
            approved.append({"id": "approval_queue", "kind": "queued_approval", "status": "approved"})
        return {"approved": approved, "count": len(approved)}

    if not item_id:
        raise ValueError("Provide an item ID (e.g. dec-... or mem-...) or pass --all")

    if item_id.startswith("dec-"):
        res = sched.resolve_human_decision(item_id, action="approve", reason=note)
        _resolve_approval_queue(sched, decision_ids={item_id}, note=note)
        return {"approved": [{"id": item_id, "kind": "decision", "status": res["state"]["status"]}], "count": 1}
    if item_id.startswith("mem-"):
        res = sched.memory.approve(item_id, note=note)
        return {"approved": [{"id": item_id, "kind": "memory", "status": res["resolution"]}], "count": 1}
    if _resolve_approval_queue(sched, decision_ids={item_id}, note=note) > 0:
        return {"approved": [{"id": item_id, "kind": "queued_approval", "status": "approved"}], "count": 1}
    raise ValueError(f"Unrecognized item id {item_id!r} (expected dec-... or mem-...)")


def run_doctor(workspace: Path | None, providers_config: Path | None = None) -> dict[str, Any]:
    ws = workspace.resolve() if workspace else find_workspace_root(Path.cwd())
    reg = ProviderRegistry()
    cfg = providers_config or (ws / "providers.yaml" if ws else None)
    if cfg and cfg.is_file():
        reg.load_config(cfg)
    provs = reg.detect_available()
    ready_apis = [p["name"] for p in provs if p["available"] and p["kind"].endswith("Provider") and p["name"] not in ("ollama", "vllm", "subagent") and not p["name"].endswith("-cli")]
    ready_clis = [p["name"] for p in provs if p["available"] and p["name"].endswith("-cli")]
    local_endpoints = [p["name"] for p in provs if p["available"] and p["name"] in ("ollama", "vllm")]

    ws_status: dict[str, Any] = {"detected": False}
    if ws and (ws / "teams").is_dir():
        try:
            teams = discover_teams(ws)
            val = validate_organization(ws, team_name=teams[0] if teams else None)
            ws_status = {
                "detected": True,
                "path": str(ws),
                "team": val["team"],
                "personas": sorted(val["personas"].keys()),
                "valid": True,
            }
        except Exception as exc:
            ws_status = {"detected": True, "path": str(ws), "valid": False, "error": str(exc)}

    proj_status: dict[str, Any] = {"detected": False}
    if ws and (ws / "PROJECT.yaml").is_file():
        try:
            rt = ProjectRuntime(ws / "PROJECT.yaml")
            proj_status = {
                "detected": True,
                "project_id": rt.spec.project_id,
                "goal_status": rt.spec.goal.get("status"),
                "budget": rt.budget_summary(),
                "credentials": rt.inspect_credentials(),
            }
        except Exception as exc:
            proj_status = {"detected": True, "valid": False, "error": str(exc)}

    hints: list[str] = []
    if not ready_apis and not ready_clis:
        hints.append(
            "No cloud API key or coding CLI detected. Export OPENAI_API_KEY / ANTHROPIC_API_KEY / GEMINI_API_KEY / DEEPSEEK_API_KEY, install claude/codex/gemini CLI, run local Ollama, or use `--provider subagent`."
        )
    if not ws_status["detected"]:
        hints.append('No persona-org workspace found here. Run: porg new "Your project goal"')
    if proj_status.get("goal_status") == "proposed":
        hints.append("Project goal is still `proposed`. Run `porg go` to let personas confirm and tighten the goal.")

    return {
        "workspace": ws_status,
        "project": proj_status,
        "ready_api_providers": ready_apis,
        "ready_cli_providers": ready_clis,
        "local_openai_endpoints": local_endpoints,
        "hints": hints,
    }


def build_goal_prompt(ws: Path, work_dir: Path, *, team: str | None = None) -> dict[str, Any]:
    sched = TaskScheduler(work_dir, workspace_root=ws, team_name=team)
    route = pick_primary_route(sched)
    prompt = f"/goal porg go {work_dir} (route: {route})"
    return {
        "workspace": str(ws),
        "team": sched.team.name,
        "primary_route": route,
        "goal_prompt": prompt,
    }


INSTALL_HOSTS = {
    "codex": ".agents/skills",
    "claude": ".claude/skills",
    "gemini": ".gemini/skills",
    "cursor": ".cursor/skills",
    "opencode": ".config/opencode/skills",
    "antigravity": ".gemini/config/skills",
}


# Preserve the three original destinations for legacy setup flags.
HOST_SKILL_PATHS: dict[str, tuple[str, ...]] = {
    "antigravity": (".agents", "skills", "persona-org", "SKILL.md"),
    "claude-code": (".claude", "skills", "persona-org", "SKILL.md"),
    "codex": (".codex", "skills", "persona-org", "SKILL.md"),
}


def _write_if_missing(path: Path, content: str, *, force: bool = False) -> bool:
    if path.exists() and not force:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return True


def scaffold_starter_artifacts(
    target_dir: Path,
    *,
    template: str,
    goal: str,
    force: bool = False,
) -> list[str]:
    """Create initial domain starter files so persona agents can start immediately from just an idea."""
    created: list[str] = []
    idea_md = target_dir / "IDEA.md"
    if _write_if_missing(
        idea_md,
        f"# Project Idea\n\n"
        f"**Raw Idea / Direction:** {goal.strip()}\n\n"
        f"**Selected Scenario Template:** `{template}`\n\n"
        f"## Notes & Constraints\n"
        f"- Acceptance criteria live in `PROJECT.yaml`.\n"
        f"- Live multi-agent progress is tracked automatically in `BOARD.md`.\n",
        force=force,
    ):
        created.append(str(idea_md))

    if template == "paper-iteration":
        paper_tex = target_dir / "paper" / "main.tex"
        if _write_if_missing(
            paper_tex,
            "\\documentclass[11pt]{article}\n"
            "\\title{" + goal.strip().replace("_", "\\_") + "}\n"
            "\\author{Anonymous Submission}\n"
            "\\begin{document}\n"
            "\\maketitle\n"
            "\\begin{abstract}\n"
            "Draft abstract for: " + goal.strip() + "\n"
            "\\end{abstract}\n"
            "\\section{Introduction}\n"
            "TODO: Populate motivation, hypotheses, and controlled experimental results.\n"
            "\\end{document}\n",
            force=force,
        ):
            created.append(str(paper_tex))
    elif template == "auto-research":
        protocol = target_dir / "PROTOCOL.md"
        if _write_if_missing(
            protocol, f"# {goal.strip()}\n\n## Hypothesis and falsifier\n\n"
            "## Control, seeds and equal budget\n\n## Held-out check and stop rule\n",
            force=force,
        ):
            created.append(str(protocol))
    elif template == "research-team":
        pitch = target_dir / "pitch_v1.md"
        if _write_if_missing(
            pitch,
            f"# Research Pitch (v1)\n\n## Core Idea\n{goal.strip()}\n\n## Falsifiable Hypothesis\n- TBD during persona triage.\n",
            force=force,
        ):
            created.append(str(pitch))
    elif template in ("software-dev", "code-review", "rsi-library-dev"):
        spec = target_dir / "SPEC.md"
        if _write_if_missing(
            spec,
            f"# Engineering Spec\n\n## Objective\n{goal.strip()}\n\n## Scope & Verification\n- All acceptance criteria are tracked in `PROJECT.yaml`.\n- Zero silent fallbacks; verify changes with automated tests.\n",
            force=force,
        ):
            created.append(str(spec))
    elif template == "gtm-brand":
        for fname, body in (
            ("draft.md", f"# GTM Draft\n\n## Core Angle\n{goal.strip()}\n"),
            ("audience_profile.md", "# Target ICP / Audience Profile\n\n- Technical decision-makers skeptical of generic AI hype.\n"),
            ("brand_kit.md", "# Brand Voice & Guardrails\n\n- Concrete evidence over buzzwords.\n"),
        ):
            fp = target_dir / fname
            if _write_if_missing(fp, body, force=force):
                created.append(str(fp))
    elif template == "content-creator":
        for fname, body in (
            ("script.md", f"# Script Draft\n\n## Hook (0-5s)\n{goal.strip()}\n"),
            ("creative_brief.md", f"# Creative Brief\n\n- Topic: {goal.strip()}\n- Goal: High retention and distinctive voice.\n"),
        ):
            fp = target_dir / fname
            if _write_if_missing(fp, body, force=force):
                created.append(str(fp))
    return created


def install_agent_skill(
    dest: Path | None = None,
    *,
    all_hosts: bool = False,
    hosts: list[str] | None = None,
    home_dir: Path | None = None,
    force: bool = True,
) -> dict[str, Any]:
    if not BUNDLED_SKILL_PATH.is_file():
        raise FileNotFoundError(f"Bundled SKILL.md missing at {BUNDLED_SKILL_PATH}")
    base_home = (home_dir or Path.home()).expanduser().resolve()
    targets: list[tuple[str, Path]] = []
    if hosts:
        selected = INSTALL_HOSTS if "all" in hosts else dict.fromkeys(hosts)
        for host in selected:
            targets.append((host, base_home / INSTALL_HOSTS[host] / "persona-org" / "SKILL.md"))
    elif dest is not None:
        targets.append(("custom", dest.expanduser().resolve()))
    elif all_hosts:
        for host_name, parts in HOST_SKILL_PATHS.items():
            targets.append((host_name, base_home.joinpath(*parts)))
    else:
        targets.append(("antigravity", base_home.joinpath(*HOST_SKILL_PATHS["antigravity"])))

    installed: list[dict[str, str]] = []
    companion_installed: list[dict[str, str]] = []
    skills_root = BUNDLED_SKILL_PATH.parent
    companion_skills = sorted(
        (p.parent.name, p)
        for p in skills_root.glob("*/SKILL.md")
        if p.is_file()
    )
    # Check the entire selection before writing, including companion shortcuts.
    copies = []
    for host_name, target in targets:
        installed.append({"host": host_name, "path": str(target)})
        copies.append((BUNDLED_SKILL_PATH, target))
        if dest is None:
            for sk_name, sk_src in companion_skills:
                sk_dst = target.parent.parent / sk_name / "SKILL.md"
                copies.append((sk_src, sk_dst))
                companion_installed.append({"host": host_name, "skill": sk_name, "path": str(sk_dst)})

    pending = []
    for src, dst in copies:
        if hosts and any(p.is_symlink() for p in (dst, dst.parent, dst.parent.parent)):
            raise ValueError(f"Refusing to replace a linked skill at {dst}")
        if hosts and dst.parent.exists() and not dst.parent.is_dir():
            raise NotADirectoryError(str(dst.parent))
        content = src.read_bytes()
        if dst.exists():
            if hosts and dst.is_file() and dst.read_bytes() == content:
                continue
            if not force or not dst.is_file():
                raise FileExistsError(f"Skill already exists at {dst}. Back it up before replacing it.")
        pending.append((content, dst))
    for content, dst in pending:
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open("wb" if force else "xb") as out:
            out.write(content)

    mcp_snippet = {
        "mcpServers": {
            "persona-org": {
                "command": "persona-org",
                "args": ["mcp"],
            }
        }
    }
    return {
        "status": "installed" if pending else "up_to_date",
        "skill_path": installed[0]["path"],
        "installed_hosts": installed,
        "installed_companion_skills": companion_installed,
        "mcp_config": mcp_snippet,
    }


def quick_new_project(
    goal: str,
    *,
    dest: Path | None = None,
    template: str | None = None,
    domain: str | None = None,
    budget_usd: float = 25.0,
    force: bool = False,
) -> dict[str, Any]:
    inferred_tmpl, inferred_dom = infer_template_for_goal(goal, domain_hint=domain)
    chosen_tmpl = template or inferred_tmpl
    chosen_dom = domain or inferred_dom
    pid = slugify(goal)
    target_dir = (dest or (Path.cwd() / pid)).resolve()
    title = goal.strip().rstrip(".")
    if len(title) > 72:
        title = title[:69].rstrip() + "..."
    res = scaffold_project(
        dest=target_dir,
        project_id=pid,
        name=title,
        goal_statement=goal.strip(),
        template=chosen_tmpl,
        domain=chosen_dom,
        max_total_usd=budget_usd,
        force=force,
    )
    starter_files = scaffold_starter_artifacts(
        target_dir,
        template=chosen_tmpl,
        goal=goal.strip(),
        force=force,
    )
    # Emit initial live BOARD.md right away
    sched = TaskScheduler(target_dir, workspace_root=target_dir)
    from .board import write_board_markdown
    board_path = write_board_markdown(sched)

    res["project_dir"] = str(target_dir)
    res["starter_files"] = starter_files
    res["board_path"] = str(board_path)
    res["acceptance_criteria"] = list(sched.project.spec.goal.get("acceptance_criteria") or []) if sched.project else []
    res["next_commands"] = [
        f"cd {target_dir}",
        "porg board --web   # open live Kanban board",
        "porg go --rounds 2",
    ]
    return res


def _auto_staff_project(sched: TaskScheduler) -> dict[str, str]:
    """Zero-copy auto-assignment: pick the highest-fit calibrated active Person per role using task relevance + Bayesian calibration."""
    if sched.project is None:
        return {}
    assigned: dict[str, str] = dict(sched.project.spec.assignments or {})
    all_people = sched.people.list_all(include_inactive=False)
    sp = sched.project.spec
    goal = sp.goal or {}
    # Generated scaffolding text has no bearing on the fit of a specialist.
    criteria = " ".join(str(c) for c in (goal.get("acceptance_criteria") or ()) if c not in DEFAULT_CRITERIA)
    description = "" if sp.description.startswith("Auto-generated persona-org project using template") else sp.description
    tags = " ".join(f"{k} {v}" for k, v in (sp.tags or {}).items())
    task_text = " ".join(
        part for part in (sp.name, description, str(goal.get("statement") or ""), criteria, tags) if part
    )
    for role in sched.team.roster:
        if role in assigned:
            continue
        pspec = sched.personas.get(role)
        pref_skills = tuple(pspec.skills) if pspec is not None else ()
        pref_skills += planning.SKILLS.get(sched.team.name, {}).get(role) or review_skills(role)
        candidates = review_candidates(role, all_people) if role + "_review" in sched.team.task_routes else all_people
        if role + "_review" in sched.team.task_routes and pref_skills:
            specialists = [p for p in candidates if p["persona"] == role and set(pref_skills).intersection(p["skills"])]
            candidates = specialists or candidates
        best_cand = sched.people.select_best(
            role,
            task_text=task_text,
            domain=sp.domain,
            preferred_skills=pref_skills,
            people_cache=candidates,
        )
        if best_cand is None:
            continue
        best = best_cand["person_id"]
        sched.project.assign_person(role, best)
        assigned[role] = best
    return assigned


def compute_next_action(sched: TaskScheduler) -> dict[str, Any]:
    """Deterministic state-machine guide (`porg next`) so any coding agent knows the exact next step."""
    state = sched.load_state()
    from .organization import read, validate
    delegation = read(sched)
    if delegation:
        from .project_runtime import handover_action
        handover = handover_action(sched, delegation)
        if handover:
            return handover
        try:
            validate(sched, delegation)
        except ValueError as exc:
            return {"action": "CHECK_DELEGATION", "status": delegation["status"], "reason": str(exc)}
        if delegation.get("hold"):
            return {"action": delegation["hold"], "reason": "See project govern for observation and request IDs"}
    inbox = collect_inbox(sched)
    st = str(state.get("status") or "IDLE")
    route = pick_primary_route(sched)

    def dispatch_limit():
        if sched.project:
            try:
                sched.project.check_budget()
            except BudgetExceededError as exc:
                return {"action": "BUDGET_LIMIT", "reason": str(exc)}
        return None

    checkpoint = None
    if "sequence" in sched.team.task_routes[route]:
        from .durable import sequence_path
        from .sync_graph import SyncGraph
        checkpoint = SyncGraph(sequence_path(sched)).state
        if checkpoint.get("intent"):
            return {"action": "RECONCILE_REQUIRED", "reason": "Interrupted dispatch"}
        correcting = checkpoint.get("reason") == "BUDGET_LIMIT" and state.get("decision_evidence")
        if not correcting and checkpoint.get("reason") in {
            "KILL", "GATE_FAIL", "ROUND_LIMIT", "HUMAN_OVERRIDE", "REVIEW_REQUIRED",
            "RECONCILE_REQUIRED", "BUDGET_LIMIT", "PLAN_CHANGED", "PIVOT_REQUIRED",
        }:
            return {"action": "REVIEW_REQUIRED", "reason": checkpoint["reason"]}

    pending_runs = [str(r) for r in (state.get("pending_run_ids") or []) if r]
    if not pending_runs and state.get("pending_run_id"):
        pending_runs = [str(state["pending_run_id"])]
    if st == "RUNNING" and pending_runs:
        feedback = state.get("decision_evidence", {})
        rid = next((run for run in pending_runs if run in feedback), pending_runs[0])
        ppath = sched.bb.bundles_dir / rid / "prompt.md"
        res_pending: dict[str, Any] = {
            "action": "INGEST_PENDING_RUN",
            "run_id": rid,
            "pending_run_ids": pending_runs,
            "prompt_path": str(ppath) if ppath.is_file() else None,
            "reason": (
                f"{len(pending_runs)} parallel bundle(s) in flight ({', '.join(pending_runs)}); "
                "complete and ingest them before bundling another step."
                if len(pending_runs) > 1
                else f"A bundle ({rid}) is currently in flight; complete or ingest it before bundling another step."
            ),
            "command": f"porg --workspace {sched.workspace_root} ingest --run-id {rid} --response <response.json> --model-family <family>",
        }
        if rid in feedback:
            if limit := dispatch_limit():
                return {**limit, "run_id": rid, "pending_run_ids": pending_runs,
                        "reason": f"{limit['reason']}. Keep the pending run and obtain explicit budget "
                                  "approval before submitting corrected decision evidence.",
                        "missing_evidence": feedback[rid]["reason"]}
            res_pending.update(action="REQUEST_DECISION_EVIDENCE", reason=feedback[rid]["reason"])
        return res_pending

    if st == "AWAITING_HUMAN_DECISION" or inbox["total_actionable"] > 0:
        return {
            "action": "ASK_HUMAN_HITL",
            "reason": "Pending human approval in HITL inbox.",
            "pending_decisions": inbox["pending_decisions"],
            "pending_memory_proposals": inbox["pending_memory_proposals"],
            "queued_approvals": inbox["queued_approvals"],
            "command": f"porg --workspace {sched.workspace_root} status --inbox --json",
        }

    if st == "CIRCUIT_BROKEN_PIVOT_REQUIRED":
        if limit := dispatch_limit():
            return limit
        trip_p = sched.team.circuit_breakers["on_trip_persona"]
        return {
            "action": "CIRCUIT_BROKEN_PIVOT",
            "persona": trip_p,
            "reason": f"Circuit breaker tripped ({state.get('rejected_rounds')} rejected rounds); only `{trip_p}` may authorize pivot.",
            "command": f"porg --workspace {sched.workspace_root} bundle --task {pick_primary_route(sched)} --persona {trip_p} --prompt \"Authorize pivot or kill\"",
        }

    if sched.project is not None:
        sched.project.reload()
        gstatus = sched.project.spec.goal.get("status")
        if gstatus == "proposed":
            return {
                "action": "CONFIRM_CRITERIA",
                "reason": "Project goal is still `proposed`. Confirm acceptance criteria with user (and/or run confirm_goal).",
                "acceptance_criteria": list(sched.project.spec.goal.get("acceptance_criteria") or []),
                "pending_confirmers": inbox["pending_goal_confirmers"],
                "has_confirm_goal_route": "confirm_goal" in sched.team.task_routes,
                "command": (
                    f"porg --workspace {sched.workspace_root} go --rounds 1"
                    if "confirm_goal" in sched.team.task_routes
                    else f"porg --workspace {sched.workspace_root} project activate --yes"
                ),
            }
        if gstatus == "confirmed":
            return {
                "action": "ACTIVATE_PROJECT",
                "reason": "Goal is confirmed by personas; awaiting human sign-off to activate.",
                "command": f"porg --workspace {sched.workspace_root} project activate",
            }
        if gstatus in ("achieved", "killed"):
            return {"action": "DONE", "reason": f"Project goal status is `{gstatus}`."}

        if (sched.project.team_dir / "readme-studio.enabled").is_file() and readme_studio.is_redesign(sched.project.spec.goal["statement"]):
            from .host_receipts import next_action
            return next_action(sched)

    if checkpoint is not None:
        if checkpoint.get("status") == "done":
            if sched.team.task_routes[route].get("retrospect"):
                from .workflow_contract import validate_workflow
                try:
                    validate_workflow(sched, route, "run")
                except (ValueError, OSError, KeyError, TypeError) as exc:
                    return {"action": "RECONCILE_REQUIRED", "reason": str(exc)}
            return {"action": "DONE", "reason": "Sequence complete"}
        if checkpoint.get("reason") == "RETROSPECT_NEEDS_EVIDENCE":
            from .growth import _workspace_trace_digest
            if checkpoint.get("skipped_trace") == _workspace_trace_digest(sched.workspace_root):
                return {"action": "RETROSPECT_NEEDS_EVIDENCE",
                        "reason": "Await an observed outcome before resuming the retrospective."}
        return {"action": "RESUME_SEQUENCE", "route": route,
                "reason": checkpoint.get("reason") or "Advance the compiled Sequence",
                "command": f"porg --workspace {sched.workspace_root} run --resume"}
    steps = sched.team.task_routes[route]["steps"]
    decisions = [r for r in sched.bb.read_decisions() if r.get("record_type") == "DECISION"]

    def _step_actor(st: dict[str, Any]) -> str:
        return (
            f"gate:{st['gate']}"
            if (st.get("protocol") == "GATE" or st.get("gate"))
            else str(st.get("persona"))
        )

    def _build_single_step_action(st: dict[str, Any]) -> dict[str, Any]:
        if st.get("protocol") == "GATE" or st.get("gate"):
            gname = str(st["gate"])
            return {
                "action": "RUN_GATE",
                "route": route,
                "gate": gname,
                "persona": f"gate:{gname}",
                "person_id": None,
                "protocol": "GATE",
                "isolation": "deterministic_local",
                "command": f"porg --workspace {sched.workspace_root} run --gate {gname}",
            }
        spec = sched.personas[st["persona"]]
        person = sched.resolve_person_for_role(spec.name)
        is_blind = bool(spec.context_contract.get("anonymize_sources"))
        action_kind = (
            "DISPATCH_BLIND_SUBAGENT"
            if is_blind
            else ("DISPATCH_BUILDER" if spec.role_type in ("builder", "worker") else "DISPATCH_ADVISOR")
        )
        return {
            "action": action_kind,
            "route": route,
            "persona": spec.name,
            "person_id": person.spec.person_id if person is not None else None,
            "protocol": st["protocol"],
            "isolation": "cold_read_only_anonymized" if is_blind else spec.tools["mode"],
            "command": (
                f"porg --workspace {sched.workspace_root} bundle --task {route} "
                f"--persona {spec.name} --protocol {st['protocol']} --prompt \"Advance {route}\""
            ),
        }

    if delegation:
        from .coverage import reconcile
        report = reconcile(sched)
        if report["issues"]:
            return {"action": "RECONCILE_REQUIRED", "reason": str(report["issues"])}
        for duty in report["duties"]:
            if duty["status"] == "executed":
                continue
            if duty["status"] == "planned":
                step = {"persona": duty["role"], "protocol": duty["protocol"]}
                return dispatch_limit() or {**_build_single_step_action(step), "duty": duty["id"]}
            return {"action": "REPAIR_REQUIRED" if duty["status"] in ("rejected", "stale", "missing_evidence")
                    else "RECONCILE_REQUIRED", "reason": duty["status"], "duty": duty["id"],
                    "missing": duty.get("missing", [])}
        return {"action": "REVIEW_OUTCOME", "acceptance": report["acceptance"]}

    # Group consecutive parallel_group steps just like TaskScheduler.run_loop()
    batches: list[list[dict[str, Any]]] = []
    idx = 0
    while idx < len(steps):
        pg = steps[idx].get("parallel_group")
        if pg:
            grp = [steps[idx]]
            j = idx + 1
            while j < len(steps) and steps[j].get("parallel_group") == pg:
                grp.append(steps[j])
                j += 1
            batches.append(grp)
            idx = j
        else:
            batches.append([steps[idx]])
            idx += 1

    # Forward-simulate route progress across recorded decisions so duplicate actors
    # and single-batch parallel wrap-arounds advance deterministically without looping or round-bleed.
    b_idx = 0
    done_in_batch: set[int] = set()
    for dec in decisions:
        dp = str(dec.get("persona") or "")
        dproto = str(dec.get("protocol") or "")
        cur_batch = batches[b_idx]
        matched_pos: int | None = None
        for pos, st in enumerate(cur_batch):
            if pos in done_in_batch:
                continue
            if _step_actor(st) == dp and (not dproto or str(st.get("protocol") or "") == dproto):
                matched_pos = pos
                break
        if matched_pos is None:
            # Fallback: allow actor match if protocol differs only on legacy manually-ingested records
            for pos, st in enumerate(cur_batch):
                if pos in done_in_batch:
                    continue
                if _step_actor(st) == dp:
                    matched_pos = pos
                    break
        if matched_pos is None:
            # Out-of-order / non-route decision (e.g., confirm_goal): ignore without corrupting cursor
            continue
        done_in_batch.add(matched_pos)
        if len(done_in_batch) >= len(cur_batch):
            b_idx = (b_idx + 1) % len(batches)
            done_in_batch = set()

    target_batch = batches[b_idx]
    pending_in_batch = [st for pos, st in enumerate(target_batch) if pos not in done_in_batch]

    if any(not step.get("gate") for step in pending_in_batch):
        if limit := dispatch_limit():
            return limit
    if len(pending_in_batch) >= 2 and target_batch[0].get("parallel_group"):
        pg_name = str(target_batch[0]["parallel_group"])
        return {
            "action": "DISPATCH_PARALLEL",
            "route": route,
            "parallel_group": pg_name,
            "branches": [_build_single_step_action(s) for s in pending_in_batch],
        }

    return _build_single_step_action(pending_in_batch[0])


def start_project(
    idea: str,
    *,
    dest: Path | None = None,
    template: str | None = None,
    domain: str | None = None,
    budget_usd: float = 25.0,
    auto_approve_criteria: bool = False,
    rounds: int = 2,
    provider: str = "auto",
    provider_map: dict[str, str] | None = None,
    assignments: dict[str, str] | None = None,
    auto_staff: bool = False,
    sync_pool_from: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    context_tags: dict[str, str] | None = None,
    dry_run_fixtures: dict[str, Any] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """One-command Idea -> Criteria Confirmation -> Auto-Scaffold/Resume -> Zero-Copy Staffing -> Launch Agents + Live Board."""
    inferred_tmpl, inferred_dom = infer_template_for_goal(idea, domain_hint=domain)
    if sync_pool_from is not None and not auto_staff:
        raise ValueError("--sync-pool requires --auto-staff")
    if auto_staff and template is None and domain is None and (
        readme_studio.is_redesign(idea)
        or (inferred_tmpl in {"gtm-brand", "content-creator"} and visual_surface(idea))
    ):
        inferred_tmpl, inferred_dom = "software-dev", "coding-software"
    pid_guess = slugify(idea)
    cand_dir = (dest or (Path.cwd() / pid_guess)).resolve()
    resumed_existing = (cand_dir / "PROJECT.yaml").is_file() and not force

    if resumed_existing:
        target_dir = cand_dir
        sched = TaskScheduler(target_dir, workspace_root=target_dir)
        assert sched.project is not None
        created = {
            "project_id": sched.project.spec.project_id,
            "project_dir": str(target_dir),
            "template": sched.project.spec.team,
            "domain": sched.project.spec.domain,
            "acceptance_criteria": list(sched.project.spec.goal.get("acceptance_criteria") or []),
            "starter_files": [],
        }
    else:
        created = quick_new_project(
            idea,
            dest=dest,
            template=template or inferred_tmpl,
            domain=domain or inferred_dom,
            budget_usd=budget_usd,
            force=force,
        )
        target_dir = Path(created["project_dir"])
        sched = TaskScheduler(target_dir, workspace_root=target_dir)

    # Zero-copy explicit `--assign role=person_id` and/or `--auto-staff`
    final_assignments: dict[str, str] = dict(sched.project.spec.assignments) if sched.project else {}
    goal = sched.project.spec.goal
    saved_goal = str(goal["statement"]).strip()
    mismatch = resumed_existing and saved_goal != idea.strip()
    pool_source = sync_pool_from or os.environ.get("PORG_POOL_REPO")
    pool_report = None
    if auto_staff and not mismatch and pool_source:
        from .pool_sync import sync_pool
        pool_report = sync_pool(pool_source, sched.people)
    if assignments and not mismatch:
        for role, person_id in assignments.items():
            rt = sched.people.require(person_id)
            if rt.spec.persona != role:
                raise ValueError(
                    f"Person {person_id!r} instantiates persona {rt.spec.persona!r}, cannot assign to role {role!r}"
                )
            sched.project.assign_person(role, person_id)
            final_assignments[role] = person_id
    existing = final_assignments.copy()
    planned = auto_staff or (sched.project.team_dir / "workflow-proposal.json").is_file()
    needs = review_needs(" ".join([saved_goal, *map(str, created["acceptance_criteria"])])) if planned else {}
    if planned and needs_organization_research(sched):
        needs["research_scientist"] = "Compare organization alternatives and replay historical failures"
    from .staffing import TRACE_DELIVERY, needs_trace
    if planned and needs_trace(sched):
        needs.update({r: desc for r, (_, desc) in TRACE_DELIVERY.items()})
    if auto_staff and not mismatch:
        sched = prepare_reviews(sched, needs)
        final_assignments = _auto_staff_project(sched)

    from .board import write_board_markdown

    out: dict[str, Any] = {
        "status": "AWAITING_CRITERIA_CONFIRMATION",
        "resumed": resumed_existing,
        "project_id": created["project_id"],
        "project_dir": str(target_dir),
        "template": created["template"],
        "domain": created["domain"],
        "goal": saved_goal,
        "team_plan": team_summary(sched, needs, existing, pick_primary_route(sched)),
        "acceptance_criteria": created["acceptance_criteria"],
        "assignments": final_assignments,
        "starter_files": created["starter_files"],
        "board_path": str(target_dir / "BOARD.md"),
        "confirm_result": None,
        "run_result": None,
    }

    marker = sched.project.team_dir / "readme-studio.enabled"
    studio = (auto_staff or marker.is_file()) and readme_studio.is_redesign(saved_goal) and sched.team.name == "software-dev"
    if studio:
        out["team_plan"]["readme_studio"] = readme_studio.plan()
    if pool_report is not None:
        out["team_plan"]["pool_sync"] = pool_report
    if mismatch:
        out["next_step"] = "Goal mismatch. Review the saved goal or use a fresh project directory."
        return out
    if planned or studio:
        out["team_plan"]["workflow"] = planning.propose(
            sched, out["team_plan"], pick_primary_route(sched), rounds
        )
    changed = refresh_proposal(sched, out["team_plan"])
    if (planned or studio) and (changed or (not auto_approve_criteria and goal["status"] == "proposed")):
        team = out["team_plan"]
        intro = (readme_studio.first_response(saved_goal, team) if studio
                 else readme_studio.team_table(saved_goal, team))
        out["first_response"] = intro + "\n\n" + planning.render(team)
    if studio and not marker.exists():
        marker.touch(exist_ok=False)
    if changed:
        out["plan_changed"] = True
        out["next_step"] = "The goal, team or budget changed. Confirm the revised proposal before launch."
        write_board_markdown(sched)
        return out
    invalid = [gap for gap in out["team_plan"]["gaps"]
               if not gap["advisory"] and (gap["person_id"] or needs_organization_research(sched))]
    if invalid:
        write_board_markdown(sched)
        out["next_step"] = "Resolve unavailable primary assignments before launching the team."
        return out
    if studio:
        if auto_approve_criteria and goal.get("status") in ("proposed", "confirmed"):
            sched.project.set_goal_status("active")
        write_board_markdown(sched)
        out["studio_next"] = compute_next_action(sched)
        out["next_step"] = "Use the README Studio skill and status --next. The host coordinates independent work."
        if auto_approve_criteria:
            out["status"] = out["studio_next"]["action"]
        return out
    if not auto_approve_criteria:
        write_board_markdown(sched)
        staffing_flag = " --auto-staff" if auto_staff else ""
        out["next_step"] = (
            "Review the goal, team, gaps and budget before launch. After approval use "
            f"`porg start {shlex.quote(saved_goal)} --dir {shlex.quote(str(target_dir))}{staffing_flag} --yes --rounds {rounds}` "
            f"or `porg --workspace {shlex.quote(str(target_dir))} next`."
        )
        return out

    # Auto-approve criteria: activate project goal & launch primary persona cycle immediately
    if sched.project is not None:
        sched.project.set_goal_status("active")

    if dry_run_fixtures is not None:
        from .providers import DryRunProvider
        dry = DryRunProvider(dry_run_fixtures)
        resolver = lambda spec, disallowed: dry  # noqa: E731
    else:
        reg = ProviderRegistry()
        cfg = target_dir / "providers.yaml"
        if cfg.is_file():
            reg.load_config(cfg)
        pmap = provider_map or {}
        resolver = lambda spec, disallowed: sched.resolve_provider(  # noqa: E731
            reg,
            spec,
            disallowed_families=disallowed,
            explicit_provider=provider,
            provider_map=pmap,
            model=model,
            base_url=base_url,
        )

    route = pick_primary_route(sched)
    try:
        run_res = sched.run_loop(
            route,
            provider_resolver=resolver,
            task_prompt=idea.strip() + (
                "\n" + out["team_plan"]["workflow"]["evidence"] if planned else ""
            ),
            max_rounds=rounds,
            context_tags=context_tags or {},
        )
        out["status"] = str(run_res.get("status") or "RUNNING")
        out["phase"] = route
        out["run_result"] = run_res
    except ProviderError as exc:
        out["status"] = "READY_NO_PROVIDER"
        out["phase"] = route
        out["provider_notice"] = str(exc)
    write_board_markdown(sched)
    return out


def _decision_lines(d):
    lines = [f"[DECISION] {d['id']} | {d['persona']} -> {d['verdict']}"]
    if d.get("rationale"):
        lines.append(f"  Reason: {d['rationale']}")
    if d.get("evidence_status") in ("MISSING", "UNVERIFIED"):
        lines.append(f"  Evidence {d['evidence_status']}. Historical rejection requires individual review.")
    for item in d.get("verified_defects", []):
        if isinstance(item, dict):
            lines.append(f"  Requirement: {item.get('requirement')} | Counterexample: {item.get('counterexample')}")
            lines.append(f"  Evidence [{item.get('slot')}]: {item.get('quote')}")
    lines.extend(f"  Suggestion: {step}" for step in d.get("suggestions", []))
    return lines


def format_pretty(kind: str, payload: dict[str, Any]) -> str:
    """Clean, concise human-readable terminal formatting for everyday porcelain commands."""
    if kind == "new":
        lines = [
            f"Created project `{payload['project_id']}` ({payload['template']} / {payload['domain']})",
            f"  Location:   {Path(payload['project_path']).parent}",
            f"  Goal state: {payload['goal_status']} (confirmers: {', '.join(payload['required_confirmers']) or 'none'})",
            "  Next steps:",
            *[f"    $ {cmd}" for cmd in payload.get("next_commands", [])],
        ]
        return "\n".join(lines)

    if kind == "doctor":
        ws = payload["workspace"]
        pj = payload["project"]
        lines = ["persona-org Doctor", "-" * 40]
        if ws.get("detected"):
            status_s = "OK" if ws.get("valid") else f"ERROR: {ws.get('error')}"
            lines.append(f"Workspace:  {ws['path']} [{status_s}]")
            if ws.get("team"):
                lines.append(f"Team:       {ws['team']} ({', '.join(ws.get('personas', []))})")
        else:
            lines.append("Workspace:  (none detected in current directory tree)")
        if pj.get("detected"):
            if "error" in pj:
                lines.append(f"Project:    ERROR: {pj['error']}")
            else:
                b = pj["budget"]
                b_str = (
                    f"${b['spent_usd']:.4f}/unlimited {b['currency']}"
                    if b.get("max_total_usd") is None
                    else f"${b['remaining_usd']:.2f}/${b['max_total_usd']:.2f} {b['currency']}"
                )
                lines.append(
                    f"Project:    {pj['project_id']} | goal={pj['goal_status']} | "
                    f"budget={b_str} "
                    f"(iter {b['iterations']}/{b['max_iterations']})"
                )
        lines.append(f"Cloud APIs: {', '.join(payload['ready_api_providers']) or '(none configured)'}")
        lines.append(f"Local CLIs: {', '.join(payload['ready_cli_providers']) or '(none on PATH)'}")
        lines.append(f"Local HTTP: {', '.join(payload['local_endpoints'] if 'local_endpoints' in payload else payload['local_openai_endpoints']) or '(none running)'}")
        if payload["hints"]:
            lines.append("Hints:")
            for h in payload["hints"]:
                lines.append(f"  * {h}")
        return "\n".join(lines)

    if kind == "inbox":
        lines = [
            f"Inbox — {payload['team']} ({payload['work_dir']})",
            f"State: {payload['state_status']} | Goal: {payload['goal_status'] or 'N/A'}",
            "-" * 40,
        ]
        if payload["pending_goal_confirmers"]:
            lines.append(
                f"Pending goal confirmers: {', '.join(payload['pending_goal_confirmers'])} (run `porg go`)"
            )
        if not payload["pending_decisions"] and not payload["pending_memory_proposals"] and not payload.get("queued_approvals"):
            lines.append("No pending HITL approvals.")
        for d in payload["pending_decisions"]:
            lines.extend(_decision_lines(d))
        for m in payload["pending_memory_proposals"]:
            lines.append(f"[{m['kind'].upper()}] {m['id']} | {m['persona']} -> {m['summary'][:120]}")
        for q in payload.get("queued_approvals") or []:
            lines.append(f"[QUEUED:{q.get('type', 'hitl')}] {q.get('decision_id') or q.get('summary') or q.get('id', 'item')}")
        if payload["total_actionable"] > 0:
            lines.append("Review each pending item before deciding.")
        return "\n".join(lines)

    if kind == "approve":
        if not payload["approved"]:
            return "Nothing pending to approve."
        lines = [f"Approved {payload['count']} item(s):"]
        for it in payload["approved"]:
            lines.append(f"  - [{it['kind']}] {it['id']} -> {it['status']}")
        return "\n".join(lines)

    if kind == "goal-prompt":
        return str(payload["goal_prompt"])

    if kind == "install":
        lines = [f"  {h['host']}  {Path(h['path']).parent.parent}" for h in payload["installed_hosts"]]
        starters = payload["starters"]
        lines.append(f"Starter profiles added {len(starters['people_installed'])}, kept {len(starters['people_skipped'])}.")
        lines.append("Start a new agent session and ask it to use the porg skill.")
        return "\n".join(["Ready • persona-org, porg, forge-person", *lines])

    if kind == "setup-agent":
        hosts = payload.get("installed_hosts") or [{"host": "default", "path": payload["skill_path"]}]
        lines = ["Installed Agent Skill:"]
        for h in hosts:
            lines.append(f"  - [{h['host']}] {h['path']}")
        lines.extend(
            [
                "",
                "Optional MCP config (Claude Code / Cursor / Codex / Antigravity):",
                json.dumps(payload["mcp_config"], indent=2),
            ]
        )
        return "\n".join(lines)

    if kind == "start":
        lines = [
            f"persona-org Start -> {payload['status']}",
            f"  Project:  {payload['project_id']} ({payload['template']} / {payload['domain']})",
            f"  Location: {payload['project_dir']}",
            f"  Board:    {payload['board_path']}  (Web UI: porg --workspace {payload['project_dir']} board --web)",
            f"  Goal: {payload.get('goal', '')}",
            "  Acceptance Criteria:",
        ]
        for idx, ac in enumerate(payload.get("acceptance_criteria") or [], 1):
            lines.append(f"    {idx}. {ac}")
        if plan := payload.get("team_plan"):
            if report := plan.get("pool_sync"):
                lines.append(f"  Pool {report['branch']} @ {report['commit'][:8]}: "
                             f"{len(report['installed'])} added, {len(report['preserved'])} preserved")
                for person, reason in report["rejected"].items():
                    lines.append(f"    Rejected {person}: {reason}")
                for draft in report["drafts"]:
                    names = ", ".join(draft["studios"] + draft["people"])
                    lines.append(f"    Draft only ({draft['branch']}): {names}")
            if proposal := payload.get("first_response"):
                lines.append(proposal)
            else:
                if studio := plan.get("readme_studio"):
                    lines.append("  README Studio (host-led): " + " → ".join(stage["name"] for stage in studio["stages"]))
                    lines.append(f"  Three independent concepts, blind comparison, minimum {studio['minimum_score']}/100.")
                lines.append("  Proposed team:")
                for m in plan["members"]:
                    lines.append(f"    {m['role']} = {m['person_id']} ({m['name']}) — {m['reason']}")
                    lines.append(f"      {m['responsibility']}")
                    lines.append(f"      Skills: {', '.join(m['skills']) or 'none equipped'}")
                    if m["review_route"]:
                        lines.append(f"      Separate review route: {m['review_route']}")
                for gap in plan["gaps"]:
                    lines.append(f"    Gap: {gap['role']} ({gap['reason']}) — {gap['responsibility']}")
                budget = plan["budget"]
                total, single = budget["max_total_usd"], budget["max_per_run_usd"]
                lines.append(f"  Budget caps (USD): total {total}, per run {single}")
        elif payload.get("assignments"):
            pairs = ", ".join(f"{r}={p}" for r, p in sorted(payload["assignments"].items()))
            lines.append(f"  Staffed People: {pairs}")
        if payload.get("starter_files"):
            lines.append(f"  Starter files: {', '.join(Path(x).name for x in payload['starter_files'])}")
        if payload.get("run_result"):
            for step in payload["run_result"].get("history") or []:
                lines.append(
                    f"  R{step['round']} {step['persona']} ({step['protocol']}) -> {step.get('verdict') or step['status']}"
                )
        if payload.get("provider_notice"):
            lines.append(f"  Provider notice: {payload['provider_notice']}")
        if payload.get("next_step"):
            lines.append(f"  Next: {payload['next_step']}")
        return "\n".join(lines)

    if kind == "skills-list":
        if not payload["skills"]:
            return "No skills discovered across project, ~/.persona-org, ~/.agents, ~/.claude, or ~/.codex."
        lines = [f"Discoverable Skills ({payload['count']}):", "-" * 60]
        for s in payload["skills"]:
            lines.append(f"  - {s['name']:<24} [{s['source_host']:<11}] {s['description'][:64]}")
        return "\n".join(lines)

    if kind == "people-create":
        sk = ", ".join(payload.get("skills") or []) or "(none)"
        return (
            f"Created Person `{payload['person_id']}` ({payload['display_name']}) = new Persona(`{payload['persona']}`)\n"
            f"  Scope:    {payload['scope']} ({payload['root_dir']})\n"
            f"  Binding:  provider={payload['model_binding'].get('provider') or 'auto'} | model={payload['model_binding'].get('model') or 'default'}\n"
            f"  Skills:   {sk}"
        )

    if kind == "people-list":
        if not payload["people"]:
            return "No People instantiated yet. Create one with: `porg people create prof_zhang --persona professor`"
        lines = [f"People Talent Pool ({payload['count']} active):", "-" * 56]
        for p in payload["people"]:
            cal = p["calibration"]
            sk_n = len(p.get("skills") or [])
            lines.append(
                f"  - {p['person_id']:<16} ({p['display_name']}) | persona={p['persona']:<14} | "
                f"{p['scope']:<6} | steps={cal['total_steps']} cards={cal['active_cards']} skills={sk_n}"
            )
        return "\n".join(lines)

    if kind == "people-show":
        cal = payload["calibration"]
        sk = ", ".join(payload.get("skills") or []) or "(none)"
        lines = [
            f"Person: {payload['display_name']} (`{payload['person_id']}` = new Persona(`{payload['persona']}`))",
            f"  Scope:       {payload['scope']} ({payload['root_dir']})",
            f"  Model:       provider={payload['model_binding'].get('provider') or 'auto'} | model={payload['model_binding'].get('model') or 'default'}",
            f"  Skills:      {sk}",
            f"  Calibration: steps={cal['total_steps']} | projects={cal['projects_count']} | "
            f"validator_pass={cal['validator_pass_rate']:.0%} | human_approval={cal['human_approval_rate'] if cal['human_approval_rate'] is not None else 'N/A'}",
            f"  Cards:       {len(payload['cards'])} active",
        ]
        for c in payload["cards"][:8]:
            lines.append(f"    * [{c['id']}] ({c['kind']}, +{c['helpful']}/-{c['unhelpful']}) {c['title']}")
        return "\n".join(lines)

    if kind == "people-assign":
        return (
            f"Assigned `{payload['person_id']}` -> role `{payload['role']}` in project `{payload['project_id']}`\n"
            f"  Active assignments: {json.dumps(payload['assignments'], ensure_ascii=False)}"
        )

    if kind == "people-pack":
        sk = ", ".join(payload.get("skills_bundled") or []) or "(none)"
        miss = ", ".join(payload.get("missing_skills") or [])
        lines = [
            f"Packed Person `{payload['person_id']}` ({payload['visibility']}, {payload['format']})",
            f"  Output:   {payload['out_path']}",
            f"  SHA-256:  {payload['bundle_sha256']}",
            f"  Contents: {payload['files_count']} files | {payload['cards_count']} cards | skills={sk}",
        ]
        if miss:
            lines.append(f"  Missing:  {miss}")
        return "\n".join(lines)

    if kind == "people-verify":
        status = "PASS" if payload.get("ok") else "FAIL"
        lines = [
            f"Verify Person Bundle [{status}]: {payload.get('person_id') or '(unknown)'}",
            f"  Path:    {payload.get('bundle_path')}",
            f"  SHA-256: {payload.get('bundle_sha256') or 'N/A'} | files={payload.get('files_count', 0)}",
        ]
        for err in payload.get("errors") or []:
            lines.append(f"  ERROR:   {err}")
        for warn in payload.get("warnings") or []:
            lines.append(f"  WARN:    {warn}")
        return "\n".join(lines)

    if kind == "people-export":
        if payload.get("out_path"):
            return (
                f"Exported Person `{payload['person_id']}` -> `{payload['target']}` ({payload['bytes']} bytes)\n"
                f"  File:    {payload['out_path']}\n"
                f"  SHA-256: {payload['bundle_sha256']}"
            )
        return str(payload.get("content") or "").rstrip("\n")

    if kind == "people-pull":
        sk = ", ".join(payload.get("skills_installed") or []) or "(none)"
        skipped = ", ".join(payload.get("skills_skipped_existing") or [])
        lines = [
            f"Pulled Person `{payload['person_id']}` ({payload['display_name']}, persona={payload['persona']})",
            f"  Source:   {payload.get('source')}",
            f"  Dest:     {payload['scope']} ({payload['root_dir']})",
            f"  SHA-256:  {payload.get('bundle_sha256')}",
            f"  Contents: {payload['cards_installed']} cards | skills installed={sk}",
        ]
        if skipped:
            lines.append(f"  Skipped existing skills: {skipped}")
        return "\n".join(lines)

    if kind == "up":
        ver = payload.get("verification") or {}
        ver_status = "PASS" if ver.get("ok") else "FAIL"
        run = payload.get("run_result") or {}
        lines = [
            f"Mission `{payload.get('project_id')}` [{payload.get('status')}] (domain={payload.get('domain')})",
            f"  Workspace: {payload.get('project_dir')}",
            f"  Goal:      {payload.get('goal')}",
            f"  Verify:    {ver_status} ({len(ver.get('checks') or [])} checks, {len(ver.get('errors') or [])} errors, {len(ver.get('warnings') or [])} warnings)",
        ]
        for chk in ver.get("checks") or []:
            lines.append(f"    [{str(chk.get('status') or '').upper():<4}] {chk.get('label')}: {chk.get('detail')}")
        if run:
            lines.append(f"  Run:       status={run.get('status')} | board={payload.get('board_path')}")
        if payload.get("dashboard_url"):
            lines.append(f"  Dashboard: {payload['dashboard_url']}")
        return "\n".join(lines)

    if kind == "evolve-outcome":
        lines = [
            f"Recorded objective outcome `{payload['outcome_id']}` [{payload['result'].upper()}] (source={payload['source']})",
            f"  Summary: {payload['summary']}",
        ]
        ref = payload.get("growth_reflection")
        if isinstance(ref, dict):
            n_props = len(ref.get("new_proposals") or [])
            lines.append(f"  GrowthDirector: [{ref.get('status')}] {n_props} new proposal(s)")
        if payload.get("growth_reflection_error"):
            lines.append(f"  Reflection error: {payload['growth_reflection_error']}")
        safe = payload.get("auto_applied_safe")
        if isinstance(safe, dict):
            lines.append(
                f"  Safe auto-approved: {safe.get('applied_count', 0)} applied | "
                f"{safe.get('skipped_hitl_count', 0)} held for HITL"
            )
            for err in safe.get("errors") or []:
                lines.append(f"  Safe apply error ({err.get('proposal_id')}): {err.get('error')}")
        if payload.get("auto_apply_safe_error"):
            lines.append(f"  Safe auto-approve error: {payload['auto_apply_safe_error']}")
        return "\n".join(lines)

    if kind == "evolve-reflect":
        props = payload.get("new_proposals") or []
        lines = [
            f"GrowthDirector Reflect `{payload.get('project_id')}` [{payload.get('status')}]",
            f"  New proposals: {len(props)} | Card feedback applied: {len(payload.get('card_feedback_applied') or [])}",
        ]
        if payload.get("reason"):
            lines.append(f"  Note: {payload['reason']}")
        for p in props:
            lines.append(f"    * [{p['proposal_id']}] {p['kind']} -> `{p['target_id']}`: {p['evidence']}")
        if isinstance(payload.get("auto_applied"), dict):
            aa = payload["auto_applied"]
            lines.append(f"  Auto-approved all: {aa.get('applied_count', 0)} applied ({len(aa.get('errors') or [])} errors)")
        if isinstance(payload.get("auto_applied_safe"), dict):
            safe = payload["auto_applied_safe"]
            lines.append(
                f"  Safe auto-approved: {safe.get('applied_count', 0)} applied | "
                f"{safe.get('skipped_hitl_count', 0)} held for HITL"
            )
            for err in safe.get("errors") or []:
                lines.append(f"  Safe apply error ({err.get('proposal_id')}): {err.get('error')}")
        return "\n".join(lines)

    if kind == "evolve-install-hooks":
        lines = [
            f"Evolution Hooks [{payload.get('status')}] ({payload.get('repo_root')})",
        ]
        for tgt in payload.get("installed") or []:
            lines.append(f"  Installed [{tgt}]: {(payload.get('paths') or {}).get(tgt)}")
        for tgt in payload.get("skipped") or []:
            lines.append(f"  Up-to-date [{tgt}]: {(payload.get('paths') or {}).get(tgt)} (pass --force to overwrite)")
        return "\n".join(lines)

    if kind == "schema":
        return str(payload.get("markdown") or "").rstrip("\n")

    if kind == "evolve-growth":
        if payload.get("markdown"):
            return str(payload["markdown"]).rstrip("\n")
        props = payload.get("proposals") or []
        lines = [f"Global Growth Proposals ({len(props)}):"]
        for p in props:
            lines.append(f"  - [{p['status'].upper():<8}] {p['proposal_id']} | {p['kind']} -> `{p['target_id']}` | {p['evidence']}")
        return "\n".join(lines)

    if kind == "compile":
        lines = [
            f"Compiled org.py -> `{payload['project_id']}` ({payload['team']})",
            f"  Location:      {payload['project_dir']}",
            f"  Reused People: {', '.join(payload.get('reused_people') or []) or '(none)'}",
            f"  New People:    {', '.join(payload.get('created_people') or []) or '(none)'}",
            f"  Slots:         {', '.join(payload.get('slots') or []) or '(none)'}",
            f"  Live Board:    {payload['board_path']}",
        ]
        return "\n".join(lines)

    if kind == "next":
        lines = [f"Next Action -> {payload['action']}"]
        for d in payload.get("pending_decisions", []):
            lines.extend(_decision_lines(d))
        if "recorded" in payload and "total" in payload:
            lines.append(f"  Host receipts {payload['recorded']}/{payload['total']}")
            for role, person in payload.get("assignees", {}).items():
                lines.append(f"    {person or 'unfilled'} — {role}")
            if payload.get("requests"):
                lines.append("  Fill requests from status --next --json and use project receipt --request <file.json>")
        if payload.get("evidence_dir"):
            lines.append(f"  Evidence: {payload['evidence_dir']}")
            lines.extend(f"    Missing: {name}" for name in payload.get("missing", []))
        if payload.get("parallel_group"):
            lines.append(f"  Group:     {payload['parallel_group']} ({len(payload.get('branches') or [])} concurrent branches)")
            for br in payload.get("branches") or []:
                who = f" ({br['person_id']})" if br.get("person_id") else ""
                lines.append(f"    * {br['action']}: {br.get('persona')}{who} | protocol={br.get('protocol')} | $ {br.get('command')}")
        if payload.get("persona"):
            who = f" ({payload['person_id']})" if payload.get("person_id") else ""
            lines.append(f"  Target:    {payload['persona']}{who} | protocol={payload.get('protocol')} | isolation={payload.get('isolation')}")
        if payload.get("reason"):
            lines.append(f"  Reason:    {payload['reason']}")
        if payload.get("command"):
            lines.append(f"  Command:   $ {payload['command']}")
        return "\n".join(lines)

    if kind == "go":
        lines = [
            f"porg go [{payload.get('phase')}] -> {payload.get('status')}",
        ]
        for step in payload.get("history") or []:
            lines.append(
                f"  R{step['round']} {step['persona']} ({step['protocol']}) -> {step.get('verdict') or step['status']}"
            )
        if payload.get("status") == "AWAITING_HUMAN_DECISION":
            lines.append("Paused for human review. Run `porg status --inbox`.")
        elif payload.get("status") == "AWAITING_SUBAGENT_DISPATCH":
            lines.append("Dispatched to interactive subagent bridge (see dispatch.json / prompt.md).")
        return "\n".join(lines)

    return json.dumps(payload, indent=2, ensure_ascii=False)
