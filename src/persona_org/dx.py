"""Ergonomic porcelain helpers: workspace auto-discovery, slugify, inbox aggregation, doctor, goal-prompt, and skill installer."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
from typing import Any

from .project import ProjectRuntime, infer_template_for_goal
from .providers import ProviderRegistry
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


def install_agent_skill(dest: Path | None = None, *, force: bool = True) -> dict[str, Any]:
    target = (dest or (Path.home() / ".agents" / "skills" / "persona-org" / "SKILL.md")).expanduser().resolve()
    if not BUNDLED_SKILL_PATH.is_file():
        raise FileNotFoundError(f"Bundled SKILL.md missing at {BUNDLED_SKILL_PATH}")
    if target.exists() and not force:
        raise FileExistsError(f"Skill already exists at {target}; pass --force to overwrite")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(BUNDLED_SKILL_PATH, target)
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
        "skill_path": str(target),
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
    res["next_commands"] = [
        f"cd {target_dir}",
        "porg doctor",
        "porg go",
    ]
    return res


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
        lines = [
            f"Installed Agent Skill to: {payload['skill_path']}",
            "",
            "Optional MCP config (Claude Code / Cursor / Codex / Antigravity):",
            json.dumps(payload["mcp_config"], indent=2),
        ]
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
