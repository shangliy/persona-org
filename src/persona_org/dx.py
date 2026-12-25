"""Ergonomic porcelain helpers: workspace auto-discovery, slugify, inbox aggregation, doctor, goal-prompt, and skill installer."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
from typing import Any

from .project import ProjectRuntime, infer_template_for_goal
from .providers import ProviderError, ProviderRegistry
from .scheduler import TaskScheduler
from .spec import discover_teams, validate_organization
from .templates import scaffold_project


PRIMARY_CYCLE_ROUTES: dict[str, str] = {
    "paper-iteration": "paper_iteration",
    "research-team": "idea_triage",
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
    pid = state.get("pending_decision_id")
    if pid:
        for row in sched.bb.read_decisions():
            if row.get("record_type") == "DECISION" and row.get("decision_id") == pid:
                pending_decisions.append(
                    {
                        "id": pid,
                        "kind": "decision",
                        "persona": row.get("persona"),
                        "verdict": row.get("verdict"),
                        "rationale": (row.get("payload") or {}).get("rationale", ""),
                        "recorded_at": row.get("recorded_at"),
                    }
                )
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
    if qpath.is_file():
        queued_approvals = [
            q for q in json.loads(qpath.read_text(encoding="utf-8"))
            if q.get("status", "pending") == "pending"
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
        for d in inbox["pending_decisions"]:
            res = sched.resolve_human_decision(d["id"], action="approve", reason=note)
            approved.append({"id": d["id"], "kind": "decision", "status": res["state"]["status"]})
        for m in inbox["pending_memory_proposals"]:
            res = sched.memory.approve(m["id"], note=note)
            approved.append({"id": m["id"], "kind": m["kind"], "status": res["resolution"]})
        if sched.project is not None and sched.project.spec.goal.get("status") == "confirmed":
            act = sched.project.set_goal_status("active")
            approved.append({"id": sched.project.spec.project_id, "kind": "project_activate", "status": act["goal_status"]})
        return {"approved": approved, "count": len(approved)}

    if not item_id:
        raise ValueError("Provide an item ID (e.g. dec-... or mem-...) or pass --all")

    if item_id.startswith("dec-"):
        res = sched.resolve_human_decision(item_id, action="approve", reason=note)
        return {"approved": [{"id": item_id, "kind": "decision", "status": res["state"]["status"]}], "count": 1}
    if item_id.startswith("mem-"):
        res = sched.memory.approve(item_id, note=note)
        return {"approved": [{"id": item_id, "kind": "memory", "status": res["resolution"]}], "count": 1}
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
    local_endpoints = [p["name"] for p in provs if p["name"] in ("ollama", "vllm")]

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
    home_dir: Path | None = None,
    force: bool = True,
) -> dict[str, Any]:
    if not BUNDLED_SKILL_PATH.is_file():
        raise FileNotFoundError(f"Bundled SKILL.md missing at {BUNDLED_SKILL_PATH}")
    base_home = (home_dir or Path.home()).expanduser().resolve()
    targets: list[tuple[str, Path]] = []
    if dest is not None:
        targets.append(("custom", dest.expanduser().resolve()))
    elif all_hosts:
        for host_name, parts in HOST_SKILL_PATHS.items():
            targets.append((host_name, base_home.joinpath(*parts)))
    else:
        targets.append(("antigravity", base_home.joinpath(*HOST_SKILL_PATHS["antigravity"])))

    installed: list[dict[str, str]] = []
    for host_name, target in targets:
        if target.exists() and not force:
            raise FileExistsError(f"Skill already exists at {target}; pass --force to overwrite")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(BUNDLED_SKILL_PATH, target)
        installed.append({"host": host_name, "path": str(target)})

    mcp_snippet = {
        "mcpServers": {
            "persona-org": {
                "command": "persona-org",
                "args": ["mcp"],
            }
        }
    }
    return {
        "status": "installed",
        "skill_path": installed[0]["path"],
        "installed_hosts": installed,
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
    model: str | None = None,
    base_url: str | None = None,
    context_tags: dict[str, str] | None = None,
    dry_run_fixtures: dict[str, Any] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """One-command Idea -> Criteria Confirmation -> Auto-Scaffold -> Multi-Agent Launch + Live Board."""
    created = quick_new_project(
        idea,
        dest=dest,
        template=template,
        domain=domain,
        budget_usd=budget_usd,
        force=force,
    )
    target_dir = Path(created["project_dir"])
    sched = TaskScheduler(target_dir, workspace_root=target_dir)
    from .board import write_board_markdown

    out: dict[str, Any] = {
        "status": "AWAITING_CRITERIA_CONFIRMATION",
        "project_id": created["project_id"],
        "project_dir": str(target_dir),
        "template": created["template"],
        "domain": created["domain"],
        "goal": idea.strip(),
        "acceptance_criteria": created["acceptance_criteria"],
        "starter_files": created["starter_files"],
        "board_path": str(target_dir / "BOARD.md"),
        "confirm_result": None,
        "run_result": None,
    }

    if not auto_approve_criteria:
        write_board_markdown(sched)
        out["next_step"] = (
            "Review acceptance criteria above (or edit PROJECT.yaml), then launch agents with "
            f"`porg --workspace {target_dir} go --rounds {rounds}` (or re-run `porg start ... --yes`)."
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
        resolver = lambda spec, disallowed: reg.resolve_for_persona(  # noqa: E731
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
            task_prompt=idea.strip(),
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
                lines.append(
                    f"Project:    {pj['project_id']} | goal={pj['goal_status']} | "
                    f"budget=${b['remaining_usd']:.2f}/${b['max_total_usd']:.2f} {b['currency']} "
                    f"(iter {b['iterations']}/{b['max_iterations']})"
                )
        lines.append(f"Cloud APIs: {', '.join(payload['ready_api_providers']) or '(none configured)'}")
        lines.append(f"Local CLIs: {', '.join(payload['ready_cli_providers']) or '(none on PATH)'}")
        lines.append(f"Local HTTP: {', '.join(payload['local_openai_endpoints'])}")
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
            lines.append(f"[DECISION] {d['id']} | {d['persona']} -> {d['verdict']}")
            if d.get("rationale"):
                lines.append(f"           {d['rationale'][:140]}")
        for m in payload["pending_memory_proposals"]:
            lines.append(f"[{m['kind'].upper()}] {m['id']} | {m['persona']} -> {m['summary'][:120]}")
        for q in payload.get("queued_approvals") or []:
            lines.append(f"[QUEUED:{q.get('type', 'hitl')}] {q.get('decision_id') or q.get('summary') or q.get('id', 'item')}")
        if payload["total_actionable"] > 0:
            lines.append("Approve with: `porg approve <id>` or `porg approve --all`")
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
            "  Acceptance Criteria:",
        ]
        for idx, ac in enumerate(payload.get("acceptance_criteria") or [], 1):
            lines.append(f"    {idx}. {ac}")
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

    if kind == "go":
        lines = [
            f"porg go [{payload.get('phase')}] -> {payload.get('status')}",
        ]
        for step in payload.get("history") or []:
            lines.append(
                f"  R{step['round']} {step['persona']} ({step['protocol']}) -> {step.get('verdict') or step['status']}"
            )
        if payload.get("status") == "AWAITING_HUMAN_DECISION":
            lines.append("Paused for human approval. Run `porg inbox` then `porg approve --all`.")
        elif payload.get("status") == "AWAITING_SUBAGENT_DISPATCH":
            lines.append("Dispatched to interactive subagent bridge (see dispatch.json / prompt.md).")
        return "\n".join(lines)

    return json.dumps(payload, indent=2, ensure_ascii=False)
