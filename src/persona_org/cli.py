"""CLI entrypoint for `persona-org` (`porg`)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from .board import (
    collect_board_data,
    render_board_html,
    render_board_markdown,
    render_board_terminal,
    serve_board_web,
    watch_board_terminal,
    write_board_markdown,
)
from .daemon import OvernightDaemon
from .dx import (
    approve_inbox_items,
    build_goal_prompt,
    collect_inbox,
    compute_next_action,
    format_pretty,
    install_agent_skill,
    pick_primary_route,
    quick_new_project,
    resolve_workspace_and_workdir,
    run_doctor,
    start_project,
)
from .mcp_server import PersonaMCPServer
from .org_dsl import compile_org_source, decompile_project_to_org_py
from .org_synth import OrgArchive, diagnose_project_org, synthesize_org
from .people import PeopleRegistry, VALID_CARD_KINDS
from .project import ProjectRuntime, load_project
from .providers import DryRunProvider, ProviderRegistry
from .scheduler import TaskScheduler
from .skills_engine import default_org_skills_dir, discover_skills
from .spec import validate_organization
from .templates import describe_templates, list_templates, scaffold_project, scaffold_workspace


def _emit(payload: dict[str, Any], code: int = 0, *, pretty_kind: str | None = None, as_json: bool = True) -> int:
    if pretty_kind and not as_json:
        print(format_pretty(pretty_kind, payload))
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    return code


def _parse_kv_pairs(raw: str | None, *, flag: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not raw:
        return out
    for item in raw.split(","):
        s = item.strip()
        if not s:
            continue
        if "=" not in s:
            raise ValueError(f"Invalid {flag} entry {s!r}; expected key=value")
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _parse_provider_map(raw: str | None) -> dict[str, str]:
    return _parse_kv_pairs(raw, flag="--provider-map")


def _make_registry(workspace: Path | None, providers_config: Path | None) -> ProviderRegistry:
    reg = ProviderRegistry()
    cfg = providers_config or (workspace / "providers.yaml" if workspace else None)
    if cfg and cfg.is_file():
        reg.load_config(cfg)
    return reg


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="persona-org",
        description="Declarative multi-agent persona organization with isolated blackboards, HITL gates, and multi-provider adapters.",
    )
    ap.add_argument("--workspace", type=Path, default=None, help="Workspace root containing PROJECT.yaml or teams/ (auto-detected upward if omitted)")
    ap.add_argument("--team", default=None, help="Team name under teams/<team>/TEAM.yaml (auto-detected if omitted)")
    ap.add_argument("--providers-config", type=Path, default=None, help="Optional providers.yaml path")
    ap.add_argument("--json", dest="as_json", action="store_true", help="Force raw JSON output for porcelain commands")
    sub = ap.add_subparsers(dest="action", required=True)

    # --- Everyday zero-friction porcelain commands ---
    p_start = sub.add_parser(
        "start",
        help='1-command Idea -> Acceptance Criteria -> Auto-Scaffold -> Launch Agents + Live Board (`porg start "Write a paper on ..."`)',
    )
    p_start.add_argument("idea", help="Plain-language idea or rough direction")
    p_start.add_argument("--dir", dest="dest", type=Path, default=None, help="Target directory (defaults to ./<slug>)")
    p_start.add_argument("--template", choices=list_templates(), default=None)
    p_start.add_argument("--domain", default=None)
    p_start.add_argument("--budget", type=float, default=25.0, help="Hard USD budget cap")
    p_start.add_argument("--yes", "-y", dest="auto_yes", action="store_true", help="Confirm criteria immediately and launch persona agents")
    p_start.add_argument("--rounds", type=int, default=2)
    p_start.add_argument("--provider", default="auto")
    p_start.add_argument("--provider-map", default=None)
    p_start.add_argument("--assign", default=None, help="Zero-copy global person assignments, e.g. reviewer=rev_strict,professor=prof_zhang")
    p_start.add_argument("--auto-staff", action="store_true", help="Automatically assign the highest-calibrated People from ~/.persona-org/people/")
    p_start.add_argument("--model", default=None)
    p_start.add_argument("--base-url", default=None)
    p_start.add_argument("--tags", default=None)
    p_start.add_argument("--dry-run-json", type=Path, default=None)
    p_start.add_argument("--force", action="store_true")

    p_next = sub.add_parser("next", help="Deterministic state-machine guide telling coding agents/users the exact next step")
    p_next.add_argument("--work-dir", type=Path, default=None)

    # --- Org-as-Code DSL (`org.py`) compiler, synthesizer, and Pareto Org Archive ---
    p_syn = sub.add_parser("synth", help='Synthesize a statically verified minimal `org.py` from an idea (recruiting top global People + Skills)')
    p_syn.add_argument("idea", help="Plain-language project idea")
    p_syn.add_argument("--domain", default=None)
    p_syn.add_argument("--budget", type=float, default=25.0)
    p_syn.add_argument("--out", type=Path, default=None, help="Optional path to write synthesized org.py")
    p_syn.add_argument("--compile-dir", type=Path, default=None, help="Immediately compile synthesized org.py into target project directory")
    p_syn.add_argument("--people-scope", choices=("global", "local"), default="global")
    p_syn.add_argument("--force", action="store_true")

    p_cmp = sub.add_parser("compile", help="Safely AST-compile an `org.py` program into PROJECT.yaml + TEAM.yaml + PERSONA.md + BOARD.md")
    p_cmp.add_argument("org_file", type=Path, help="Path to org.py OrgDSL file")
    p_cmp.add_argument("--dest", type=Path, default=None, help="Target project directory (defaults to org_file parent)")
    p_cmp.add_argument("--people-scope", choices=("global", "local"), default="global")
    p_cmp.add_argument("--force", action="store_true")

    p_dec_org = sub.add_parser("decompile", help="Decompile an existing project into a clean 25-line `org.py` OrgDSL program")
    p_dec_org.add_argument("--out", type=Path, default=None, help="Optional file path to write decompiled org.py")

    p_orgs = sub.add_parser("orgs", help="Manage the Global Org Pareto Archive (~/.persona-org/orgs) & trace-driven diagnosis")
    orgs_sub = p_orgs.add_subparsers(dest="orgs_action", required=True)
    orgs_ls = orgs_sub.add_parser("list", help="List archived org.py blueprints")
    orgs_ls.add_argument("--domain", default=None)
    orgs_fr = orgs_sub.add_parser("frontier", help="Show non-dominated Pareto-optimal org.py blueprints (score vs cost vs roles)")
    orgs_fr.add_argument("--domain", default=None)
    orgs_rec = orgs_sub.add_parser("record", help="Archive the current project's org.py with its empirical score and spend")
    orgs_rec.add_argument("--org-id", required=True)
    orgs_rec.add_argument("--score", type=float, required=True)
    orgs_rec.add_argument("--org-file", type=Path, default=None, help="Path to org.py (auto-decompiles current workspace if omitted)")
    orgs_rec.add_argument("--cost-usd", type=float, default=None)
    orgs_rec.add_argument("--notes", default="")
    orgs_sub.add_parser("diagnose", help="Trace-driven fault attribution recommending surgical mutations to current org.py")

    p_board = sub.add_parser("board", help="Live project status board (terminal summary, --watch live refresh, --web Kanban UI, or --write-md)")
    p_board.add_argument("--work-dir", type=Path, default=None)
    p_board.add_argument("--watch", action="store_true", help="Continuously refresh terminal board")
    p_board.add_argument("--interval", type=float, default=2.0, help="Refresh interval in seconds for --watch")
    p_board.add_argument("--web", action="store_true", help="Launch local Looseleaf Paper-and-Ink Web Kanban UI (127.0.0.1)")
    p_board.add_argument("--host", default="127.0.0.1")
    p_board.add_argument("--allow-non-local", action="store_true", help="Explicit opt-in to bind Web Kanban outside loopback")
    p_board.add_argument("--port", type=int, default=8765)
    p_board.add_argument("--write-md", action="store_true", help="Write/refresh BOARD.md in the project directory")

    p_new = sub.add_parser("new", help='Create a new project from one plain-language goal (e.g. `porg new "Polish launch post"`)')
    p_new.add_argument("goal", help="Plain-language project goal")
    p_new.add_argument("--dir", dest="dest", type=Path, default=None, help="Target directory (defaults to ./<slug>)")
    p_new.add_argument("--template", choices=list_templates(), default=None)
    p_new.add_argument("--domain", default=None)
    p_new.add_argument("--budget", type=float, default=25.0, help="Hard USD budget cap")
    p_new.add_argument("--force", action="store_true")

    p_go = sub.add_parser("go", help="Smart autopilot: confirms proposed goal if needed, then runs the primary persona cycle")
    p_go.add_argument("--work-dir", type=Path, default=None)
    p_go.add_argument("--rounds", type=int, default=2)
    p_go.add_argument("--prompt", default=None, help="Optional override prompt (defaults to PROJECT.yaml goal)")
    p_go.add_argument("--provider", default="auto")
    p_go.add_argument("--provider-map", default=None)
    p_go.add_argument("--model", default=None)
    p_go.add_argument("--base-url", default=None)
    p_go.add_argument("--tags", default=None)
    p_go.add_argument("--dry-run-json", type=Path, default=None)

    p_inb = sub.add_parser("inbox", help="Show all pending HITL approvals (decisions, goal confirmers, and memory proposals)")
    p_inb.add_argument("--work-dir", type=Path, default=None)

    p_app = sub.add_parser("approve", help="Approve pending HITL decisions or memory proposals (`porg approve <id>` or `--all`)")
    p_app.add_argument("item_id", nargs="?", default=None)
    p_app.add_argument("--all", dest="approve_all", action="store_true")
    p_app.add_argument("--note", default="Approved via porg approve")
    p_app.add_argument("--work-dir", type=Path, default=None)

    sub.add_parser("doctor", help="1-second environment & workspace health check (APIs, CLIs, PROJECT.yaml, hints)")

    p_gp = sub.add_parser("goal-prompt", help="Generate a ready-to-paste `/goal ...` prompt from the current PROJECT.yaml")
    p_gp.add_argument("--work-dir", type=Path, default=None)

    p_dae = sub.add_parser("daemon", help="Run crash-safe resumable overnight loop with backoff retry, approval queue, and OVERNIGHT_REPORT.md")
    p_dae.add_argument("--work-dir", type=Path, default=None)
    p_dae.add_argument("--task", default=None, help="Task route (defaults to team primary cycle)")
    p_dae.add_argument("--prompt", default=None)
    p_dae.add_argument("--rounds", type=int, default=5)
    p_dae.add_argument("--max-retries", type=int, default=3)
    p_dae.add_argument("--backoff-sec", type=float, default=2.0)
    p_dae.add_argument("--no-resume", action="store_true")
    p_dae.add_argument("--webhook-url", default=None)
    p_dae.add_argument("--provider", default="auto")
    p_dae.add_argument("--provider-map", default=None)
    p_dae.add_argument("--model", default=None)
    p_dae.add_argument("--base-url", default=None)
    p_dae.add_argument("--tags", default=None)
    p_dae.add_argument("--dry-run-json", type=Path, default=None)

    p_sa = sub.add_parser("setup-agent", help="Install the bundled persona-org Agent Skill and print MCP host configuration")
    p_sa.add_argument("--dest", type=Path, default=None, help="Target SKILL.md path (defaults to ~/.agents/skills/persona-org/SKILL.md)")
    p_sa.add_argument("--all-hosts", action="store_true", help="Install SKILL.md for Antigravity (~/.agents), Claude Code (~/.claude), and Codex (~/.codex)")
    p_sa.add_argument("--no-overwrite", action="store_true")

    # --- First-class People (`person = new Persona()`) talent pool ---
    p_ppl = sub.add_parser("people", help="Manage concrete Person instances (`person = new Persona()`) with cross-project FTS5 memory & calibration")
    ppl_sub = p_ppl.add_subparsers(dest="ppl_action", required=True)

    ppl_cr = ppl_sub.add_parser("create", help="Instantiate a new concrete Person from a Persona class")
    ppl_cr.add_argument("person_id", help="Unique lowercase slug, e.g. prof_zhang or rev_strict")
    ppl_cr.add_argument("--persona", required=True, help="Persona class name to instantiate (e.g. professor, reviewer, architect)")
    ppl_cr.add_argument("--name", dest="display_name", default=None, help="Human-friendly display name")
    ppl_cr.add_argument("--provider", default=None, help="Optional bound provider (e.g. anthropic, openai, claude-cli)")
    ppl_cr.add_argument("--model", default=None, help="Optional bound model ID")
    ppl_cr.add_argument("--trait", action="append", default=[], help="Personal cognitive/style trait (repeatable)")
    ppl_cr.add_argument("--skill", action="append", default=[], help="Equip a Skill by name (repeatable; auto-discovered across project/org/Antigravity/Claude/Codex)")
    ppl_cr.add_argument("--mount", action="append", default=[], help="Read-only Markdown KB directory mount (e.g. ~/Documents/SecondBrain/kb/cards)")
    ppl_cr.add_argument("--scope", choices=("global", "local"), default="global", help="Store in ~/.persona-org/people (global) or <workspace>/people (local)")
    ppl_cr.add_argument("--force", action="store_true")

    ppl_ls = ppl_sub.add_parser("list", help="List available People across local and global talent pools")
    ppl_ls.add_argument("--persona", default=None, help="Filter by Persona class")
    ppl_ls.add_argument("--all", dest="include_inactive", action="store_true")

    ppl_sh = ppl_sub.add_parser("show", help="Inspect a Person's profile, calibration dossier, and learned FTS5 memory cards")
    ppl_sh.add_argument("person_id")

    ppl_lrn = ppl_sub.add_parser("learn", help="Add a learned experience/skill card to a Person's FTS5 memory")
    ppl_lrn.add_argument("person_id")
    ppl_lrn.add_argument("--id", dest="card_id", required=True)
    ppl_lrn.add_argument("--title", required=True)
    ppl_lrn.add_argument("--body", required=True)
    ppl_lrn.add_argument("--kind", choices=sorted(VALID_CARD_KINDS), default="lesson")
    ppl_lrn.add_argument("--general", action="store_true", help="Mark as Answer-Guard-verified general rule usable even in blind referee mode")
    ppl_lrn.add_argument("--tags", default="")
    ppl_lrn.add_argument("--sources", default="")
    ppl_lrn.add_argument("--project-origin", default="")

    ppl_fb = ppl_sub.add_parser("feedback", help="Record helpful/unhelpful utility feedback on a Person's memory card")
    ppl_fb.add_argument("person_id")
    ppl_fb.add_argument("card_id")
    fb_grp = ppl_fb.add_mutually_exclusive_group(required=True)
    fb_grp.add_argument("--helpful", action="store_true")
    fb_grp.add_argument("--unhelpful", action="store_true")

    ppl_ev = ppl_sub.add_parser("evolve", help="Audit or apply memory eviction (negative-utility / stale cards) for a Person")
    ppl_ev.add_argument("person_id")
    ppl_ev.add_argument("--stale-days", type=int, default=30)
    ppl_ev.add_argument("--apply", action="store_true")

    ppl_as = ppl_sub.add_parser("assign", help="Assign a concrete Person to a Persona role in current PROJECT.yaml")
    ppl_as.add_argument("role", help="Persona role name in TEAM.yaml (e.g. professor, reviewer)")
    ppl_as.add_argument("person_id", help="Concrete Person ID to assign")
    ppl_as.add_argument("--project", type=Path, default=None)

    ppl_eq = ppl_sub.add_parser("equip", help="Equip a Skill onto a concrete Person")
    ppl_eq.add_argument("person_id")
    ppl_eq.add_argument("skill_name")

    ppl_ueq = ppl_sub.add_parser("unequip", help="Remove a Skill from a concrete Person")
    ppl_ueq.add_argument("person_id")
    ppl_ueq.add_argument("skill_name")

    ppl_grad = ppl_sub.add_parser("graduate", help="Distill a Person's verified high-utility cards into a reusable organization SKILL.md")
    ppl_grad.add_argument("person_id")
    ppl_grad.add_argument("--to-skill", required=True, help="Target lowercase skill slug")
    ppl_grad.add_argument("--cards", default=None, help="Comma-separated card IDs (defaults to all helpful>=min-helpful & unhelpful==0 cards)")
    ppl_grad.add_argument("--min-helpful", type=int, default=1)
    ppl_grad.add_argument("--description", default=None)
    ppl_grad.add_argument("--scope", choices=("global", "local"), default="global", help="Write to ~/.persona-org/skills (global) or <workspace>/skills (local)")
    ppl_grad.add_argument("--force", action="store_true")

    sub.add_parser("skills", help="List all discoverable Skills across project, ~/.persona-org, Antigravity, Claude Code, and Codex")

    # --- Plumbing / scripting commands ---

    sub.add_parser("templates", help="List built-in scenario templates across research, coding, GTM, and content creation")

    p_init = sub.add_parser("init", help="Scaffold a ready-to-use multi-persona workspace from a built-in template")
    p_init.add_argument("--template", choices=list_templates(), default="paper-iteration")
    p_init.add_argument("--dest", type=Path, default=Path.cwd())
    p_init.add_argument("--force", action="store_true", help="Overwrite existing files")

    p_val = sub.add_parser("validate", help="Fail-closed validation of personas/, memory.yaml, and TEAM.yaml")
    p_val.add_argument("--strict-skills", action="store_true")

    sub.add_parser("providers", help="Inspect available LLM APIs, local OpenAI-compatible servers, and coding CLIs")

    p_stat = sub.add_parser("status", help="Inspect .team state machine, decisions, and pending memory proposals")
    p_stat.add_argument("--work-dir", type=Path, default=None)

    p_bun = sub.add_parser("bundle", help="Compile a SHA-256 sealed, isolated context_bundle.json + prompt.md")
    p_bun.add_argument("--work-dir", type=Path, default=None)
    p_bun.add_argument("--task", required=True)
    p_bun.add_argument("--prompt", required=True)
    p_bun.add_argument("--persona", default=None)
    p_bun.add_argument("--protocol", default=None)
    p_bun.add_argument("--domain", default="general")
    p_bun.add_argument("--tags", default=None, help="Comma-separated context tags for T2 memory filtering, e.g. channel=linkedin,format=short_video")

    p_run = sub.add_parser("run", help="Run one persona step via any configured provider (API, CLI, subagent, dry-run)")
    p_run.add_argument("--work-dir", type=Path, default=None)
    p_run.add_argument("--task", required=True)
    p_run.add_argument("--prompt", required=True)
    p_run.add_argument("--persona", default=None)
    p_run.add_argument("--protocol", default=None)
    p_run.add_argument("--domain", default="general")
    p_run.add_argument("--tags", default=None, help="Comma-separated context tags for T2 memory filtering")
    p_run.add_argument("--provider", default="auto", help="auto | openai | anthropic | gemini | deepseek | openrouter | groq | together | siliconflow | ollama | vllm | claude-cli | codex-cli | gemini-cli | litellm | subagent | dry-run")
    p_run.add_argument("--model", default=None, help="Optional model ID override")
    p_run.add_argument("--base-url", default=None, help="Optional custom OpenAI-compatible/Anthropic/Gemini base URL")
    p_run.add_argument("--dry-run-json", type=Path, default=None)

    p_loop = sub.add_parser("loop", help="Run an automated multi-round cycle across a team task_route")
    p_loop.add_argument("--work-dir", type=Path, default=None)
    p_loop.add_argument("--task", required=True)
    p_loop.add_argument("--prompt", required=True)
    p_loop.add_argument("--max-rounds", type=int, default=3)
    p_loop.add_argument("--domain", default="general")
    p_loop.add_argument("--tags", default=None, help="Comma-separated context tags for T2 memory filtering")
    p_loop.add_argument("--provider", default="auto")
    p_loop.add_argument("--provider-map", default=None, help="Comma-separated persona=provider bindings, e.g. reviewer=anthropic,professor=openai,phd_student=claude-cli")
    p_loop.add_argument("--model", default=None)
    p_loop.add_argument("--base-url", default=None)
    p_loop.add_argument("--dry-run-json", type=Path, default=None)

    p_ing = sub.add_parser("ingest", help="Validate and ingest a persona JSON response for a dispatched run_id")
    p_ing.add_argument("--work-dir", type=Path, default=None)
    p_ing.add_argument("--run-id", required=True)
    p_ing.add_argument("--response", type=Path, required=True)
    p_ing.add_argument("--model-family", required=True)
    p_ing.add_argument("--protocol", default=None)
    p_ing.add_argument("--waive-heterogeneity-reason", default=None, help="Explicit auditable waiver for single-host offline subagent sessions")

    p_dec = sub.add_parser("decide", help="Human-in-the-loop approval or override of a pending gated decision")
    p_dec.add_argument("--work-dir", type=Path, default=None)
    p_dec.add_argument("--decision-id", required=True)
    p_dec.add_argument("--action", dest="decision_action", choices=("approve", "override"), required=True)
    p_dec.add_argument("--reason", default="")

    p_mem = sub.add_parser("memory", help="Manage T2/T3 long-term memory proposals and anti-rot consolidation")
    mem_sub = p_mem.add_subparsers(dest="mem_action", required=True)

    pm_ls = mem_sub.add_parser("list")
    pm_ls.add_argument("--work-dir", type=Path, default=None)
    pm_ls.add_argument("--status", default=None)

    pm_prop = mem_sub.add_parser("propose")
    pm_prop.add_argument("--work-dir", type=Path, default=None)
    pm_prop.add_argument("--tier", choices=("T2", "T3"), required=True)
    pm_prop.add_argument("--persona", default=None)
    pm_prop.add_argument("--entry-json", required=True)
    pm_prop.add_argument("--reason", default="")

    pm_app = mem_sub.add_parser("approve")
    pm_app.add_argument("--work-dir", type=Path, default=None)
    pm_app.add_argument("--proposal-id", required=True)
    pm_app.add_argument("--note", default="")

    pm_rej = mem_sub.add_parser("reject")
    pm_rej.add_argument("--work-dir", type=Path, default=None)
    pm_rej.add_argument("--proposal-id", required=True)
    pm_rej.add_argument("--reason", required=True)

    pm_con = mem_sub.add_parser("consolidate")
    pm_con.add_argument("--work-dir", type=Path, default=None)
    pm_con.add_argument("--persona", required=True)

    p_proj = sub.add_parser("project", help="Manage declarative Projects (PROJECT.yaml): auto-generate, goal confirmation, budget, credentials")
    proj_sub = p_proj.add_subparsers(dest="proj_action", required=True)

    pp_gen = proj_sub.add_parser("generate", help="Auto-generate a Project (PROJECT.yaml + team personas) from a goal")
    pp_gen.add_argument("--dest", type=Path, required=True)
    pp_gen.add_argument("--project-id", required=True)
    pp_gen.add_argument("--name", required=True)
    pp_gen.add_argument("--goal", required=True)
    pp_gen.add_argument("--template", choices=list_templates(), default=None)
    pp_gen.add_argument("--domain", default=None)
    pp_gen.add_argument("--benchmark", default="")
    pp_gen.add_argument("--target-metric", default="")
    pp_gen.add_argument("--budget-usd", type=float, default=25.0)
    pp_gen.add_argument("--max-per-run-usd", type=float, default=2.0)
    pp_gen.add_argument("--max-iterations", type=int, default=20)
    pp_gen.add_argument("--tags", default=None)
    pp_gen.add_argument("--force", action="store_true")

    pp_st = proj_sub.add_parser("status", help="Inspect PROJECT.yaml goal status, budget remaining, credentials, and databases")
    pp_st.add_argument("--project", type=Path, default=None, help="Path to PROJECT.yaml (defaults to <workspace>/PROJECT.yaml)")

    pp_act = proj_sub.add_parser("activate", help="Human sign-off to move a confirmed project goal to active")
    pp_act.add_argument("--project", type=Path, default=None)

    pp_bud = proj_sub.add_parser("budget", help="Inspect project spend ledger and remaining budget")
    pp_bud.add_argument("--project", type=Path, default=None)

    sub.add_parser("mcp", help="Run the zero-dependency JSON-RPC 2.0 MCP stdio server")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.action == "mcp":
            PersonaMCPServer().serve_stdio()
            return 0

        if args.action == "start":
            dry_fixtures = (
                json.loads(args.dry_run_json.read_text(encoding="utf-8"))
                if args.dry_run_json
                else None
            )
            res = start_project(
                args.idea,
                dest=args.dest,
                template=args.template,
                domain=args.domain,
                budget_usd=args.budget,
                auto_approve_criteria=args.auto_yes,
                rounds=args.rounds,
                provider=args.provider,
                provider_map=_parse_provider_map(args.provider_map),
                assignments=_parse_kv_pairs(args.assign, flag="--assign"),
                auto_staff=args.auto_staff,
                model=args.model,
                base_url=args.base_url,
                context_tags=_parse_kv_pairs(args.tags, flag="--tags"),
                dry_run_fixtures=dry_fixtures,
                force=args.force,
            )
            return _emit(res, pretty_kind="start", as_json=args.as_json)

        if args.action == "new":
            res = quick_new_project(
                args.goal,
                dest=args.dest,
                template=args.template,
                domain=args.domain,
                budget_usd=args.budget,
                force=args.force,
            )
            return _emit(res, pretty_kind="new", as_json=args.as_json)

        if args.action == "doctor":
            res = run_doctor(args.workspace, providers_config=args.providers_config)
            return _emit(res, pretty_kind="doctor", as_json=args.as_json)

        if args.action == "setup-agent":
            res = install_agent_skill(
                args.dest,
                all_hosts=args.all_hosts,
                force=not args.no_overwrite,
            )
            return _emit(res, pretty_kind="setup-agent", as_json=args.as_json)

        if args.action == "templates":
            return _emit({"templates": describe_templates()})

        if args.action == "synth":
            ws_syn, _ = resolve_workspace_and_workdir(args.workspace, None)
            has_ws = (ws_syn / "PROJECT.yaml").is_file() or (ws_syn / "teams").is_dir() or (ws_syn / "skills").is_dir()
            res = synthesize_org(
                args.idea,
                workspace_root=(ws_syn if has_ws else None),
                domain=args.domain,
                budget_usd=args.budget,
            )
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(res["org_py"], encoding="utf-8")
                res["written_to"] = str(args.out.resolve())
            if args.compile_dir:
                res["compiled"] = compile_org_source(
                    res["org_py"],
                    args.compile_dir,
                    people_scope=args.people_scope,
                    force=args.force,
                )
            if args.as_json:
                return _emit(res)
            print(res["org_py"], end="")
            if res.get("compiled"):
                print(f"\nCompiled to: {res['compiled']['project_dir']} (BOARD.md ready)")
            return 0

        if args.action == "compile":
            src = args.org_file.read_text(encoding="utf-8")
            dest = args.dest or args.org_file.resolve().parent
            res = compile_org_source(
                src,
                dest,
                people_scope=args.people_scope,
                force=args.force,
            )
            return _emit(res, pretty_kind="compile", as_json=args.as_json)

        if args.action == "decompile":
            ws_d, _ = resolve_workspace_and_workdir(args.workspace, None)
            src = decompile_project_to_org_py(ws_d, team_name=args.team)
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(src, encoding="utf-8")
            if args.as_json:
                return _emit({"workspace": str(ws_d), "org_py": src, "out": str(args.out) if args.out else None})
            print(src, end="")
            return 0

        if args.action == "orgs":
            arc = OrgArchive()
            if args.orgs_action == "list":
                rows = arc.list_all(domain=args.domain)
                return _emit({"blueprints": rows, "count": len(rows)})
            if args.orgs_action == "frontier":
                rows = arc.pareto_frontier(domain=args.domain)
                return _emit({"frontier": rows, "count": len(rows)})
            ws_o, wd_o = resolve_workspace_and_workdir(args.workspace, None)
            sched_o = TaskScheduler(wd_o, workspace_root=ws_o, team_name=args.team)
            if args.orgs_action == "diagnose":
                return _emit(diagnose_project_org(sched_o))
            if args.orgs_action == "record":
                org_src = (
                    args.org_file.read_text(encoding="utf-8")
                    if args.org_file
                    else (
                        (ws_o / "org.py").read_text(encoding="utf-8")
                        if (ws_o / "org.py").is_file()
                        else decompile_project_to_org_py(ws_o, team_name=args.team)
                    )
                )
                bsum = sched_o.project.budget_summary() if sched_o.project else {"spent_usd": 0.0, "spent_tokens": 0}
                cost = float(args.cost_usd) if args.cost_usd is not None else float(bsum["spent_usd"])
                return _emit(
                    arc.record(
                        org_id=args.org_id,
                        org_py_source=org_src,
                        score=args.score,
                        cost_usd=cost,
                        tokens=int(bsum["spent_tokens"]),
                        notes=args.notes,
                    )
                )

        if args.action == "skills":
            ws_sk, _ = resolve_workspace_and_workdir(args.workspace, None)
            has_ws = (ws_sk / "PROJECT.yaml").is_file() or (ws_sk / "teams").is_dir() or (ws_sk / "skills").is_dir()
            found = discover_skills(ws_sk if has_ws else None)
            uniq: dict[str, dict[str, str]] = {}
            for doc in found.values():
                uniq[doc.name] = {
                    "name": doc.name,
                    "source_host": doc.source_host,
                    "description": doc.description,
                    "path": str(doc.path),
                }
            items = [uniq[k] for k in sorted(uniq.keys())]
            return _emit({"skills": items, "count": len(items)}, pretty_kind="skills-list", as_json=args.as_json)

        if args.action == "people":
            ws_ppl, _ = resolve_workspace_and_workdir(args.workspace, None)
            reg_ppl = PeopleRegistry(ws_ppl if (ws_ppl / "PROJECT.yaml").is_file() or (ws_ppl / "teams").is_dir() else None)
            if args.ppl_action == "create":
                if args.scope == "local":
                    reg_ppl = PeopleRegistry(ws_ppl)
                mounts = [{"path": m, "tags": [], "read_only": True, "max_cards": 4} for m in (args.mount or [])]
                rt = reg_ppl.create(
                    args.person_id,
                    persona=args.persona,
                    display_name=args.display_name,
                    provider=args.provider,
                    model=args.model,
                    traits=args.trait,
                    skills=args.skill,
                    knowledge_mounts=mounts,
                    scope=args.scope,
                    force=args.force,
                )
                return _emit(
                    {
                        "status": "created",
                        "person_id": rt.spec.person_id,
                        "display_name": rt.spec.display_name,
                        "persona": rt.spec.persona,
                        "scope": rt.spec.scope,
                        "root_dir": str(rt.spec.root_dir),
                        "model_binding": rt.spec.model_binding,
                        "traits": list(rt.spec.traits),
                        "skills": list(rt.spec.skills),
                    },
                    pretty_kind="people-create",
                    as_json=args.as_json,
                )
            if args.ppl_action == "list":
                items = reg_ppl.list_all(persona=args.persona, include_inactive=args.include_inactive)
                return _emit({"people": items, "count": len(items)}, pretty_kind="people-list", as_json=args.as_json)
            if args.ppl_action == "show":
                rt = reg_ppl.require(args.person_id)
                cards = [
                    {
                        "id": c.id,
                        "title": c.title,
                        "kind": c.kind,
                        "general": c.general,
                        "uses": c.uses,
                        "helpful": c.helpful,
                        "unhelpful": c.unhelpful,
                    }
                    for c in rt.list_cards(include_inactive=False)
                ]
                return _emit(
                    {
                        "person_id": rt.spec.person_id,
                        "display_name": rt.spec.display_name,
                        "persona": rt.spec.persona,
                        "status": rt.spec.status,
                        "scope": rt.spec.scope,
                        "model_binding": rt.spec.model_binding,
                        "traits": list(rt.spec.traits),
                        "skills": list(rt.spec.skills),
                        "knowledge_mounts": list(rt.spec.knowledge_mounts),
                        "calibration": rt.calibration_summary(),
                        "cards": cards,
                        "root_dir": str(rt.spec.root_dir),
                    },
                    pretty_kind="people-show",
                    as_json=args.as_json,
                )
            if args.ppl_action == "learn":
                rt = reg_ppl.require(args.person_id)
                card = rt.add_card(
                    card_id=args.card_id,
                    title=args.title,
                    body=args.body,
                    kind=args.kind,
                    general=args.general,
                    tags=[t.strip() for t in args.tags.split(",") if t.strip()],
                    sources=[s.strip() for s in args.sources.split(",") if s.strip()],
                    project_origin=args.project_origin,
                )
                return _emit(
                    {
                        "status": "learned",
                        "person_id": rt.spec.person_id,
                        "card_id": card.id,
                        "title": card.title,
                        "kind": card.kind,
                        "general": card.general,
                    }
                )
            if args.ppl_action == "feedback":
                rt = reg_ppl.require(args.person_id)
                card = rt.record_card_use(args.card_id, helpful=args.helpful)
                return _emit(
                    {
                        "status": "updated",
                        "person_id": rt.spec.person_id,
                        "card_id": card.id,
                        "uses": card.uses,
                        "helpful": card.helpful,
                        "unhelpful": card.unhelpful,
                    }
                )
            if args.ppl_action == "evolve":
                rt = reg_ppl.require(args.person_id)
                cands = rt.evict_cards(stale_days=args.stale_days, apply=args.apply)
                return _emit(
                    {
                        "person_id": rt.spec.person_id,
                        "applied": args.apply,
                        "eviction_candidates": cands,
                        "calibration": rt.calibration_summary(),
                    }
                )
            if args.ppl_action == "assign":
                rt = reg_ppl.require(args.person_id)
                if rt.spec.persona != args.role:
                    raise ValueError(
                        f"Person {args.person_id!r} instantiates persona {rt.spec.persona!r}, "
                        f"cannot assign to role {args.role!r}"
                    )
                p_path = (args.project or (ws_ppl / "PROJECT.yaml")).resolve()
                proj = ProjectRuntime(p_path)
                res = proj.assign_person(args.role, args.person_id)
                try:
                    sched_sync = TaskScheduler(p_path.parent, workspace_root=p_path.parent)
                    write_board_markdown(sched_sync)
                except Exception:
                    pass
                return _emit(res, pretty_kind="people-assign", as_json=args.as_json)
            if args.ppl_action == "equip":
                rt = reg_ppl.require(args.person_id)
                return _emit(rt.equip_skill(args.skill_name))
            if args.ppl_action == "unequip":
                rt = reg_ppl.require(args.person_id)
                return _emit(rt.unequip_skill(args.skill_name))
            if args.ppl_action == "graduate":
                rt = reg_ppl.require(args.person_id)
                card_ids = [c.strip() for c in args.cards.split(",") if c.strip()] if args.cards else None
                dest_root = (ws_ppl / "skills") if args.scope == "local" else default_org_skills_dir()
                res = rt.graduate_to_skill(
                    args.to_skill,
                    card_ids=card_ids,
                    min_helpful=args.min_helpful,
                    description=args.description,
                    dest_root=dest_root,
                    force=args.force,
                )
                return _emit(res)

        ws, resolved_wd = resolve_workspace_and_workdir(
            args.workspace, getattr(args, "work_dir", None)
        )

        if args.action == "project":
            if args.proj_action == "generate":
                return _emit(
                    scaffold_project(
                        dest=args.dest,
                        project_id=args.project_id,
                        name=args.name,
                        goal_statement=args.goal,
                        template=args.template,
                        domain=args.domain,
                        target_benchmark=args.benchmark,
                        target_metric=args.target_metric,
                        max_total_usd=args.budget_usd,
                        max_per_run_usd=args.max_per_run_usd,
                        max_iterations=args.max_iterations,
                        tags=_parse_kv_pairs(args.tags, flag="--tags"),
                        force=args.force,
                    )
                )
            p_path = (args.project or (ws / "PROJECT.yaml")).resolve()
            rt = ProjectRuntime(p_path)
            if args.proj_action == "status":
                return _emit(
                    {
                        "project_id": rt.spec.project_id,
                        "name": rt.spec.name,
                        "domain": rt.spec.domain,
                        "team": rt.spec.team,
                        "goal": rt.spec.goal,
                        "budget": rt.budget_summary(),
                        "credentials": rt.inspect_credentials(),
                        "databases": rt.spec.context.get("databases") or [],
                        "tags": rt.spec.tags,
                        "sha256": rt.spec.sha256,
                    }
                )
            if args.proj_action == "activate":
                rt.require_confirmed_goal()
                return _emit(rt.set_goal_status("active"))
            if args.proj_action == "budget":
                return _emit(rt.budget_summary())

        if args.action == "init":
            res = scaffold_workspace(args.template, args.dest, force=args.force)
            return _emit(res)

        if args.action == "providers":
            reg = _make_registry(ws, args.providers_config)
            return _emit({"providers": reg.detect_available(), "persona_bindings": reg.persona_bindings})

        if args.action == "validate":
            return _emit(
                validate_organization(
                    ws,
                    team_name=args.team,
                    strict_skills=args.strict_skills,
                )
            )

        if args.action == "goal-prompt":
            res = build_goal_prompt(ws, resolved_wd, team=args.team)
            return _emit(res, pretty_kind="goal-prompt", as_json=args.as_json)

        work_dir = resolved_wd
        sched = TaskScheduler(
            work_dir,
            workspace_root=ws,
            team_name=args.team,
        )

        if args.action == "next":
            return _emit(compute_next_action(sched), pretty_kind="next", as_json=args.as_json)

        if args.action == "board":
            if args.write_md:
                md_path = write_board_markdown(sched)
                data = collect_board_data(sched)
                data["board_md"] = str(md_path)
                if args.as_json:
                    return _emit(data)
                print(render_board_terminal(data))
                print(f"Wrote live board to: {md_path}")
                return 0
            if args.watch:
                watch_board_terminal(sched, interval_sec=args.interval)
                return 0
            if args.web:
                srv = serve_board_web(
                    sched,
                    host=args.host,
                    port=args.port,
                    allow_non_local=args.allow_non_local,
                )
                actual_port = srv.server_address[1]
                print(
                    f"persona-org Live Kanban Board running at http://{args.host}:{actual_port}/ "
                    "(Ctrl-C to stop)",
                    flush=True,
                )
                try:
                    srv.serve_forever()
                except KeyboardInterrupt:
                    pass
                finally:
                    srv.server_close()
                return 0
            data = collect_board_data(sched)
            if args.as_json:
                return _emit(data)
            print(render_board_terminal(data))
            return 0

        if args.action == "inbox":
            return _emit(collect_inbox(sched), pretty_kind="inbox", as_json=args.as_json)

        if args.action == "approve":
            res = approve_inbox_items(
                sched,
                item_id=args.item_id,
                approve_all=args.approve_all,
                note=args.note,
            )
            return _emit(res, pretty_kind="approve", as_json=args.as_json)

        if args.action == "daemon":
            tags = _parse_kv_pairs(args.tags, flag="--tags")
            if args.provider == "dry-run":
                if not args.dry_run_json:
                    raise ValueError("--dry-run-json is required when --provider dry-run")
                fixtures = json.loads(args.dry_run_json.read_text(encoding="utf-8"))
                dry = DryRunProvider(fixtures)
                resolver = lambda spec, disallowed: dry  # noqa: E731
            else:
                reg = _make_registry(ws, args.providers_config)
                pmap = _parse_provider_map(args.provider_map)
                resolver = lambda spec, disallowed: sched.resolve_provider(  # noqa: E731
                    reg,
                    spec,
                    disallowed_families=disallowed,
                    explicit_provider=args.provider,
                    provider_map=pmap,
                    model=args.model,
                    base_url=args.base_url,
                )
            route = args.task or pick_primary_route(sched)
            default_prompt = (
                sched.project.spec.goal["statement"]
                if sched.project is not None
                else f"Advance team {sched.team.name}."
            )
            daemon = OvernightDaemon(
                sched,
                max_retries=args.max_retries,
                base_backoff_sec=args.backoff_sec,
                webhook_url=args.webhook_url,
            )
            out = daemon.run(
                route,
                provider_resolver=resolver,
                task_prompt=args.prompt or default_prompt,
                max_rounds=args.rounds,
                resume=not args.no_resume,
                context_tags=tags,
            )
            return _emit(out)

        if args.action == "go":
            tags = _parse_kv_pairs(args.tags, flag="--tags")
            if args.provider == "dry-run":
                if not args.dry_run_json:
                    raise ValueError("--dry-run-json is required when --provider dry-run")
                fixtures = json.loads(args.dry_run_json.read_text(encoding="utf-8"))
                dry = DryRunProvider(fixtures)
                resolver = lambda spec, disallowed: dry  # noqa: E731
            else:
                reg = _make_registry(ws, args.providers_config)
                pmap = _parse_provider_map(args.provider_map)
                resolver = lambda spec, disallowed: sched.resolve_provider(  # noqa: E731
                    reg,
                    spec,
                    disallowed_families=disallowed,
                    explicit_provider=args.provider,
                    provider_map=pmap,
                    model=args.model,
                    base_url=args.base_url,
                )
            default_prompt = (
                sched.project.spec.goal["statement"]
                if sched.project is not None
                else f"Advance team {sched.team.name} toward acceptance."
            )
            prompt = args.prompt or default_prompt
            # Smart phase selection: confirm proposed goal first if confirm_goal route exists
            if (
                sched.project is not None
                and sched.project.spec.goal.get("status") == "proposed"
                and "confirm_goal" in sched.team.task_routes
            ):
                out = sched.run_loop(
                    "confirm_goal",
                    provider_resolver=resolver,
                    task_prompt=f"Audit and confirm PROJECT.yaml goal: {prompt}",
                    max_rounds=1,
                    context_tags=tags,
                )
                return _emit({"phase": "confirm_goal", **out}, pretty_kind="go", as_json=args.as_json)

            route = pick_primary_route(sched)
            out = sched.run_loop(
                route,
                provider_resolver=resolver,
                task_prompt=prompt,
                max_rounds=args.rounds,
                context_tags=tags,
            )
            return _emit({"phase": route, **out}, pretty_kind="go", as_json=args.as_json)

        if args.action == "status":
            return _emit(
                {
                    "state": sched.load_state(),
                    "decisions_count": len(sched.bb.read_decisions()),
                    "pending_memory_proposals": len(
                        sched.memory.list_proposals(status="pending")
                    ),
                }
            )

        if args.action == "bundle":
            return _emit(
                sched.prepare_step(
                    args.task,
                    task_prompt=args.prompt,
                    persona_name=args.persona,
                    protocol=args.protocol,
                    domain=args.domain,
                    context_tags=_parse_kv_pairs(args.tags, flag="--tags"),
                )
            )

        if args.action == "run":
            tags = _parse_kv_pairs(args.tags, flag="--tags")
            if args.provider == "dry-run":
                if not args.dry_run_json:
                    raise ValueError("--dry-run-json is required when --provider dry-run")
                fixtures = json.loads(args.dry_run_json.read_text(encoding="utf-8"))
                prov: Any = DryRunProvider(fixtures)
            else:
                reg = _make_registry(ws, args.providers_config)
                spec, _ = sched._resolve_persona_and_protocol(
                    args.task, args.persona, args.protocol
                )
                disallowed = sched._disallowed_families(spec, sched.load_state())
                prov = sched.resolve_provider(
                    reg,
                    spec,
                    disallowed_families=disallowed,
                    explicit_provider=args.provider,
                    model=args.model,
                    base_url=args.base_url,
                )
            return _emit(
                sched.run_step(
                    args.task,
                    provider=prov,
                    task_prompt=args.prompt,
                    persona_name=args.persona,
                    protocol=args.protocol,
                    domain=args.domain,
                    context_tags=tags,
                )
            )

        if args.action == "loop":
            tags = _parse_kv_pairs(args.tags, flag="--tags")
            if args.provider == "dry-run":
                if not args.dry_run_json:
                    raise ValueError("--dry-run-json is required when --provider dry-run")
                fixtures = json.loads(args.dry_run_json.read_text(encoding="utf-8"))
                dry = DryRunProvider(fixtures)
                resolver = lambda spec, disallowed: dry  # noqa: E731
            else:
                reg = _make_registry(ws, args.providers_config)
                pmap = _parse_provider_map(args.provider_map)
                resolver = lambda spec, disallowed: sched.resolve_provider(  # noqa: E731
                    reg,
                    spec,
                    disallowed_families=disallowed,
                    explicit_provider=args.provider,
                    provider_map=pmap,
                    model=args.model,
                    base_url=args.base_url,
                )
            return _emit(
                sched.run_loop(
                    args.task,
                    provider_resolver=resolver,
                    task_prompt=args.prompt,
                    max_rounds=args.max_rounds,
                    domain=args.domain,
                    context_tags=tags,
                )
            )

        if args.action == "ingest":
            resp = json.loads(args.response.read_text(encoding="utf-8"))
            return _emit(
                sched.ingest_response(
                    args.run_id,
                    resp,
                    model_family=args.model_family,
                    protocol=args.protocol,
                    heterogeneity_waiver_reason=args.waive_heterogeneity_reason,
                )
            )

        if args.action == "decide":
            return _emit(
                sched.resolve_human_decision(
                    args.decision_id,
                    action=args.decision_action,
                    reason=args.reason,
                )
            )

        if args.action == "memory":
            if args.mem_action == "list":
                return _emit({"proposals": sched.memory.list_proposals(status=args.status)})
            if args.mem_action == "propose":
                entry = json.loads(args.entry_json)
                return _emit(
                    sched.memory.propose(
                        args.tier,
                        entry=entry,
                        target_persona=args.persona,
                        reason=args.reason,
                    )
                )
            if args.mem_action == "approve":
                return _emit(sched.memory.approve(args.proposal_id, note=args.note))
            if args.mem_action == "reject":
                return _emit(sched.memory.reject(args.proposal_id, reason=args.reason))
            if args.mem_action == "consolidate":
                return _emit(sched.memory.consolidate(args.persona))

        return _emit({"error": f"Unhandled action: {args.action}"}, code=2)
    except Exception as exc:
        return _emit({"error": str(exc), "type": type(exc).__name__}, code=1)


if __name__ == "__main__":
    raise SystemExit(main())
