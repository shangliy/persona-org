"""CLI entrypoint for `persona-org` (`porg`)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from .ablation import audit_prose_bloat, evaluate_blinded_ablation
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
    INSTALL_HOSTS,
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
from .erc import (
    build_erc8414_task_receipt,
    verify_erc8414_task_receipt,
    verify_erc8434_aid,
)
from .gate import verify_execution_proven_findings
from .growth import GrowthDaemon, GrowthDirector, install_evolution_hooks, record_outcome
from .handoff import DEFAULT_MAX_HANDOFF_BYTES, dispatch_cross_team_handoff
from .mcp_server import PersonaMCPServer
from .mission import MissionRunner, prepare_mission, serve_mission_studio
from .org_dsl import compile_org_source, decompile_project_to_org_py
from .org_synth import OrgArchive, diagnose_project_org, evolve_org_py, synthesize_org
from .people import PeopleRegistry, VALID_CARD_KINDS
from .portable import (
    EXPORT_TARGETS,
    export_person,
    install_starter_pack,
    pack_person,
    pull_person,
    verify_person_bundle,
)
from .project import ProjectRuntime, load_project
from .providers import DryRunProvider, ProviderRegistry
from .replay import export_replay_html, serve_replay_studio
from .scheduler import TaskScheduler
from .schema_doc import SCHEMA_TARGETS, render_schema_doc
from .skills_engine import default_org_skills_dir, discover_skills
from .spec import MAX_PERSONA_BODY_BYTES, validate_organization
from .team_builder import build_team, plan_team_blueprint
from .team_chat import run_chat_repl, send_team_message
from .templates import describe_templates, list_templates, scaffold_project, scaffold_workspace
from .triggers import (
    SUPPORTED_HOSTS,
    compile_host_triggers,
    discover_triggers,
    lint_triggers,
    parse_trigger_prompt,
)
from .benchmark import (
    ARMS as BENCH_ARMS,
    analyze_benchmark_traces,
    generate_n60_task_suite,
    load_task_suite,
    load_traces_jsonl,
    render_benchmark_markdown,
    run_ablation_benchmark,
)


def _load_strict_json(path: Path) -> Any:
    """Parse JSON file while rejecting non-finite NaN/Infinity constants."""
    def _reject_nonfinite(tok: str) -> Any:
        raise ValueError(f"Non-finite JSON constant disallowed: {tok!r}")

    return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_nonfinite)


def _usage_error(msg: str, *, as_json: bool) -> int:
    if as_json:
        return _emit({"error": msg, "type": "UsageError"}, code=2)
    print(f"Error: {msg}", file=sys.stderr)
    return 2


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


def _run_web_board_server(
    sched: TaskScheduler,
    *,
    host: str,
    port: int,
    allow_non_local: bool,
    enable_chat: bool = False,
) -> int:
    srv = serve_board_web(
        sched,
        enable_chat=enable_chat,
        host=host,
        port=port,
        allow_non_local=allow_non_local,
    )
    actual_port = srv.server_address[1]
    print(
        f"persona-org Live Kanban Board running at http://{host}:{actual_port}/ "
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


def _build_provider_resolver(
    sched: TaskScheduler,
    ws: Path,
    args: argparse.Namespace,
) -> Any:
    if args.provider == "dry-run":
        if not args.dry_run_json:
            raise ValueError("--dry-run-json is required when --provider dry-run")
        fixtures = json.loads(args.dry_run_json.read_text(encoding="utf-8"))
        dry = DryRunProvider(fixtures)
        return lambda spec, disallowed: dry
    reg = _make_registry(ws, args.providers_config)
    pmap = _parse_provider_map(getattr(args, "provider_map", None))
    return lambda spec, disallowed: sched.resolve_provider(
        reg,
        spec,
        disallowed_families=disallowed,
        explicit_provider=args.provider,
        provider_map=pmap,
        model=getattr(args, "model", None),
        base_url=getattr(args, "base_url", None),
    )


def build_parser() -> argparse.ArgumentParser:
    from . import __version__

    ap = argparse.ArgumentParser(
        prog="porg",
        description=(
            f"porg v{__version__} — Build reusable AI teams. Match people to roles, "
            "share skills and run workflows with independent review."
        ),
    )
    ap.add_argument("-V", "--version", action="version", version=f"porg {__version__}")
    ap.add_argument("--workspace", type=Path, default=None, help="Workspace root containing org.py / PROJECT.yaml / teams/ (auto-detected upward)")
    ap.add_argument("--team", default=None, help="Team name under teams/<team>/TEAM.yaml (auto-detected if omitted)")
    ap.add_argument("--providers-config", type=Path, default=None, help="Optional providers.yaml path")
    ap.add_argument("--json", dest="as_json", action="store_true", help="Force raw JSON output")
    sub = ap.add_subparsers(
        dest="action",
        required=True,
        title="commands",
        metavar="{install,up,new,run,chat,handoff,status,people,evolve,schema,mcp}",
    )

    # =========================================================================
    # PRIMARY COMMANDS (shown in `porg --help`)
    # =========================================================================

    # 0. `porg up`: 1-command Mission Studio (Build Team -> Goal & Blueprint -> Verify -> Autonomous Run + Live Dashboard)
    p_up = sub.add_parser(
        "up",
        help="1-command Mission Studio, Live Dashboard, or zero-API-key Replay Studio (`--replay`)",
    )
    p_up.add_argument("idea", nargs="?", default="", help="Optional task goal / idea (can also enter in Studio UI)")
    p_up.add_argument("--dir", "--dest", dest="dest", type=Path, default=None, help="Target project directory")
    p_up.add_argument("--domain", default=None, help="Domain blueprint (coding-software, research-paper, gtm-brand, content-creator, rsi-benchmark)")
    p_up.add_argument("--budget", type=float, default=25.0, help="Hard USD budget cap")
    p_up.add_argument("--rounds", type=int, default=3, help="Max autonomous loop rounds")
    p_up.add_argument("--gate-cmd", default=None, help="Optional deterministic Gate command (e.g. 'pytest -q')")
    p_up.add_argument("--pull", action="append", default=[], help="Pull Person (+ skills) before staffing (e.g. github:<owner>/<pool>/rev_code)")
    p_up.add_argument("--assign", default=None, help="Explicit role=person_id overrides (comma-separated)")
    p_up.add_argument("--provider", default="auto")
    p_up.add_argument("--provider-map", default=None)
    p_up.add_argument("--model", default=None)
    p_up.add_argument("--base-url", default=None)
    p_up.add_argument("--dry-run-json", type=Path, default=None)
    p_up.add_argument("--yes", "-y", dest="auto_yes", action="store_true", help="Run non-interactively: staff -> compile -> verify -> run autonomously")
    p_up.add_argument("--web", action="store_true", help="Serve the live Mission Studio & Dashboard alongside autonomous run")
    p_up.add_argument("--host", default="127.0.0.1")
    p_up.add_argument("--port", type=int, default=8765)
    p_up.add_argument("--allow-non-local", action="store_true")
    p_up.add_argument("--no-browser", action="store_true", help="Do not auto-open system browser")
    p_up.add_argument("--replay", action="store_true", help="Launch zero-API-key interactive Replay Studio (built-in benchmarks or local workspace trace)")
    p_up.add_argument("--scenario", default=None, help="Initial scenario ID for `--replay` (defaults to workspace-local if --dir/--workspace given, else swebench-blind-gate)")
    p_up.add_argument("--export", dest="export_replay", type=Path, default=None, help="Export standalone offline Replay Studio HTML to path (requires `--replay`)")
    p_up.add_argument("--people-scope", choices=("global", "local"), default="global")
    p_up.add_argument("--force", action="store_true")

    # 1. `porg new`: Create from idea / synthesize org.py / compile org.py / decompile
    p_new = sub.add_parser(
        "new",
        help='Create a project from an idea (`porg new "Build X"`), compile `--from org.py`, or `--decompile`',
    )
    p_new.add_argument("goal", nargs="?", default=None, help="Plain-language project idea or goal")
    p_new.add_argument("--from", dest="from_org", type=Path, default=None, help="Compile an existing org.py OrgDSL file")
    p_new.add_argument("--synth", action="store_true", help="Synthesize a minimal org.py (with native Gate) instead of legacy template")
    p_new.add_argument("--build-team", dest="build_team_mode", action="store_true", help="Auto-plan roles & skill gaps, search external skills + mine local memory, forge skills/People, and compile org.py")
    p_new.add_argument("--search-web", action="store_true", help="Query live external skill registries (skills.sh) during --build-team")
    p_new.add_argument("--install-external", action="store_true", help="Clone, security-audit, and install missing external skills during --build-team")
    p_new.add_argument("--mine-memory", dest="memory_roots", action="append", type=Path, default=[], help="Only these local memory/report/KB paths to mine during --build-team (repeatable)")
    p_new.add_argument("--no-storyteller", action="store_true", help="Omit the clarity storyteller role from --build-team")
    p_new.add_argument("--parallel", action="store_true", help="Include a parallel cross-family peer builder during --build-team")
    p_new.add_argument("--decompile", action="store_true", help="Decompile current workspace into a clean org.py")
    p_new.add_argument("--out", type=Path, default=None, help="Output path for --synth / --decompile")
    p_new.add_argument("--dir", "--dest", dest="dest", type=Path, default=None, help="Target project directory")
    p_new.add_argument("--template", choices=list_templates(), default=None)
    p_new.add_argument("--domain", default=None)
    p_new.add_argument("--budget", type=float, default=25.0, help="Hard USD budget cap")
    p_new.add_argument("--people-scope", choices=("global", "local"), default="global")
    p_new.add_argument("--force", action="store_true")

    # 2. `porg run`: Run a step, deterministic `--gate`, or multi-round `--loop`
    p_run = sub.add_parser(
        "run",
        help="Run a persona step, deterministic `--gate <name>`, `--verify-findings <json>`, or multi-round `--loop`",
    )
    p_run.add_argument("--work-dir", type=Path, default=None)
    p_run.add_argument("--gate", default=None, help="Execute a declared deterministic Gate from org.py / TEAM.yaml")
    p_run.add_argument("--prior-sha", default="", help="Optional prior diff SHA-256 for MUST_MODIFY gate check")
    p_run.add_argument("--verify-findings", dest="verify_findings", type=Path, default=None, help="Re-execute repro_cmd on critic JSON findings and keep only proven failures")
    p_run.add_argument("--verify-cwd", default=".", help="Relative workspace subdir for `--verify-findings`")
    p_run.add_argument("--verify-timeout", type=int, default=30, help="Per-finding repro timeout in seconds (1..300)")
    p_run.add_argument("--resume", action="store_true", help="Resume a project plan, README Studio or an explicit Sequence")
    p_run.add_argument("--loop", dest="run_loop_mode", action="store_true", help="Run cyclic multi-round loop")
    p_run.add_argument("--rounds", type=int, default=3, help="Max rounds for --loop")
    p_run.add_argument("--task", default=None, help="Task route (auto-detected if omitted)")
    p_run.add_argument("--prompt", default=None, help="Task prompt (defaults to PROJECT.yaml goal)")
    p_run.add_argument("--persona", default=None)
    p_run.add_argument("--protocol", default=None)
    p_run.add_argument("--domain", default="general")
    p_run.add_argument("--tags", default=None, help="Comma-separated context tags")
    p_run.add_argument("--provider", default="auto")
    p_run.add_argument("--provider-map", default=None)
    p_run.add_argument("--model", default=None)
    p_run.add_argument("--base-url", default=None)
    p_run.add_argument("--dry-run-json", type=Path, default=None)
    run_evo_grp = p_run.add_mutually_exclusive_group()
    run_evo_grp.add_argument(
        "--no-reflect",
        action="store_true",
        help="Skip automatic GrowthDirector reflection after --loop finishes",
    )
    run_evo_grp.add_argument(
        "--auto-approve-safe",
        "--auto-apply-safe",
        dest="auto_apply_safe",
        action="store_true",
        help="Auto-approve safe Person memory card proposals after --loop reflection (Skill/org upgrades remain HITL)",
    )

    # 2b. `porg chat`: Direct interactive Human-to-Team conversation (terminal REPL or --web Meeting Room)
    p_chat = sub.add_parser(
        "chat",
        help="Talk directly to your Team (`@architect`, `@engineer`, `@blind_reviewer`, `@storyteller`, `@all`, `/gate`)",
    )
    p_chat.add_argument("--work-dir", type=Path, default=None)
    p_chat.add_argument("--to", dest="chat_to", default=None, help="Initial teammate role or person_id (e.g. architect, storyteller, all)")
    p_chat.add_argument("--provider", default="auto", choices=("auto", "claude", "codex"), help="Local CLI provider for direct replies")
    p_chat.add_argument("--model", default=None, help="Optional model override")
    p_chat.add_argument("--once", default=None, help="Send a single message non-interactively and print reply")
    p_chat.add_argument("--web", action="store_true", help="Open localhost Looseleaf Team Meeting Room + Kanban web UI")
    p_chat.add_argument("--host", default="127.0.0.1")
    p_chat.add_argument("--port", type=int, default=8765)


    # 3. `porg status`: Unified board / next / inbox / approve / doctor
    p_stat = sub.add_parser(
        "status",
        help="Inspect state, live Kanban (`--board`/`--web`/`--watch`), `--next`, `--inbox`, `--approve`, or `--doctor`",
    )
    p_stat.add_argument("--work-dir", type=Path, default=None)
    p_stat.add_argument("--board", action="store_true", help="Render terminal Kanban board")
    p_stat.add_argument("--coverage", action="store_true", help="Reconcile planned duties with task receipts")
    p_stat.add_argument("--watch", action="store_true", help="Continuously refresh terminal board")
    p_stat.add_argument("--interval", type=float, default=2.0)
    p_stat.add_argument("--web", action="store_true", help="Launch local Looseleaf Web Kanban UI (127.0.0.1)")
    p_stat.add_argument("--host", default="127.0.0.1")
    p_stat.add_argument("--allow-non-local", action="store_true")
    p_stat.add_argument("--port", type=int, default=8765)
    p_stat.add_argument("--write-md", action="store_true", help="Write/refresh BOARD.md")
    p_stat.add_argument("--next", dest="show_next", action="store_true", help="Show deterministic next-step guidance")
    p_stat.add_argument("--inbox", dest="show_inbox", action="store_true", help="Show pending HITL approvals")
    p_stat.add_argument(
        "--approve",
        dest="approve_id",
        nargs="?",
        const="",
        default=None,
        help="Approve a specific HITL item ID (or pair with `--all`)",
    )
    p_stat.add_argument(
        "--all",
        dest="status_all",
        action="store_true",
        help="Modifier for `--approve --all` to approve all pending HITL items",
    )
    p_stat.add_argument("--approve-all", action="store_true", help="Approve all pending HITL items")
    p_stat.add_argument("--note", default="Approved via porg status")
    p_stat.add_argument("--doctor", dest="show_doctor", action="store_true", help="Run 1-second environment health check")

    # 4. `porg people`: Talent pool, FTS5 utility memory & Skills graduation
    p_ppl = sub.add_parser(
        "people",
        help="Manage concrete People (`person = new Persona()`), FTS5 utility memory, and graduated Skills",
    )
    ppl_sub = p_ppl.add_subparsers(dest="ppl_action", required=True)

    ppl_cr = ppl_sub.add_parser("create", help="Instantiate a new concrete Person from a Persona class")
    ppl_cr.add_argument("person_id")
    ppl_cr.add_argument("--persona", required=True)
    ppl_cr.add_argument("--name", dest="display_name", default=None)
    ppl_cr.add_argument("--provider", default=None)
    ppl_cr.add_argument("--model", default=None)
    ppl_cr.add_argument("--trait", action="append", default=[])
    ppl_cr.add_argument("--skill", action="append", default=[])
    ppl_cr.add_argument("--mount", action="append", default=[])
    ppl_cr.add_argument("--scope", choices=("global", "local"), default="global")
    ppl_cr.add_argument("--force", action="store_true")

    ppl_ls = ppl_sub.add_parser("list", help="List available People across local and global talent pools")
    ppl_ls.add_argument("--persona", default=None)
    ppl_ls.add_argument("--all", dest="include_inactive", action="store_true")

    ppl_sh = ppl_sub.add_parser("show", help="Inspect a Person's profile, calibration dossier, and FTS5 memory cards")
    ppl_sh.add_argument("person_id")

    ppl_lrn = ppl_sub.add_parser("learn", help="Add a learned experience/anti-pattern card to a Person's FTS5 memory")
    ppl_lrn.add_argument("person_id")
    ppl_lrn.add_argument("--id", dest="card_id", required=True)
    ppl_lrn.add_argument("--title", required=True)
    ppl_lrn.add_argument("--body", required=True)
    ppl_lrn.add_argument("--kind", choices=sorted(VALID_CARD_KINDS), default="lesson")
    ppl_lrn.add_argument("--general", action="store_true")
    ppl_lrn.add_argument("--tags", default="")
    ppl_lrn.add_argument("--sources", default="")
    ppl_lrn.add_argument("--project-origin", default="")

    ppl_fb = ppl_sub.add_parser("feedback", help="Record helpful/unhelpful utility feedback on a Person's memory card")
    ppl_fb.add_argument("person_id")
    ppl_fb.add_argument("card_id")
    fb_grp = ppl_fb.add_mutually_exclusive_group(required=True)
    fb_grp.add_argument("--helpful", action="store_true")
    fb_grp.add_argument("--unhelpful", action="store_true")

    ppl_ev = ppl_sub.add_parser("evolve", help="Preview or apply eviction of a specific card or stale/negative-utility cards")
    ppl_ev.add_argument("person_id")
    ev_target = ppl_ev.add_mutually_exclusive_group()
    ev_target.add_argument("--stale-days", type=int, default=30)
    ev_target.add_argument("--card", metavar="ID", help="Target only this active card, regardless of age or utility")
    ppl_ev.add_argument("--apply", action="store_true", help="Apply eviction (default: preview only)")

    ppl_as = ppl_sub.add_parser("assign", help="Assign a concrete Person to a Persona role in current PROJECT.yaml")
    ppl_as.add_argument("role")
    ppl_as.add_argument("person_id")
    ppl_as.add_argument("--project", type=Path, default=None)

    ppl_eq = ppl_sub.add_parser("equip", help="Equip a Skill onto a concrete Person")
    ppl_eq.add_argument("person_id")
    ppl_eq.add_argument("skill_name")

    ppl_ueq = ppl_sub.add_parser("unequip", help="Remove a Skill from a concrete Person")
    ppl_ueq.add_argument("person_id")
    ppl_ueq.add_argument("skill_name")

    ppl_grad = ppl_sub.add_parser("graduate", help="Distill a Person's verified cards into a shared SKILL.md")
    ppl_grad.add_argument("person_id")
    ppl_grad.add_argument("--to-skill", required=True)
    ppl_grad.add_argument("--cards", default=None)
    ppl_grad.add_argument("--min-helpful", type=int, default=1)
    ppl_grad.add_argument("--description", default=None)
    ppl_grad.add_argument("--scope", choices=("global", "local"), default="global")
    ppl_grad.add_argument("--force", action="store_true")

    ppl_sub.add_parser("skills", help="List all discoverable Skills across project, ~/.persona-org, and coding-agent hosts")

    ppl_pack = ppl_sub.add_parser(
        "pack",
        help="Pack a Person (+ cards + skills + MANIFEST.json SHA-256) into a portable bundle",
    )
    ppl_pack.add_argument("person_id")
    ppl_pack.add_argument("--out", type=Path, default=None, help="Output file (.person.tar.gz) or directory")
    ppl_pack.add_argument("--format", dest="pack_format", choices=("dir", "tar.gz"), default=None)
    ppl_pack.add_argument("--include-private", action="store_true", help="Include local mounts, private cards, and raw history")
    ppl_pack.add_argument("--no-skills", action="store_true", help="Do not bundle referenced skills/")
    ppl_pack.add_argument("--allow-skill-scripts", action="store_true", help="Allow trusted skills containing script files")
    ppl_pack.add_argument("--denylist", type=Path, default=None, help="Optional privacy denylist file (one forbidden term per line)")
    ppl_pack.add_argument("--force", action="store_true")

    ppl_ver = ppl_sub.add_parser("verify", help="Verify MANIFEST.json SHA-256 integrity and supply-chain safety of a Person Bundle")
    ppl_ver.add_argument("bundle_path", type=Path)
    ppl_ver.add_argument("--allow-skill-scripts", action="store_true")

    ppl_exp = ppl_sub.add_parser(
        "export",
        help="Export a Person to standalone SKILL.md, Claude subagent, Cursor rule, A2A agent.json, or prompt (zero porg dependency)",
    )
    ppl_exp.add_argument("person_id")
    ppl_exp.add_argument("--to", dest="export_target", choices=EXPORT_TARGETS, required=True)
    ppl_exp.add_argument("--out", type=Path, default=None, help="Write exported artifact to file instead of stdout")
    ppl_exp.add_argument("--include-private", action="store_true")
    ppl_exp.add_argument("--max-cards", type=int, default=8)
    ppl_exp.add_argument("--endpoint-url", default="", help="Optional endpoint URL for --to a2a")
    ppl_exp.add_argument("--denylist", type=Path, default=None, help="Optional privacy denylist file (one forbidden term per line)")

    ppl_pull = ppl_sub.add_parser(
        "pull",
        help="Install a Person (+ skills) from github:owner/repo/person_id, local bundle, pool dir, or https:// URL",
    )
    ppl_pull.add_argument("source", help="e.g. github:<owner>/<pool>/rev_code, ./rev_code.person.tar.gz, or https://...")
    ppl_pull.add_argument("--scope", choices=("global", "local"), default="global")
    ppl_pull.add_argument("--skills-dir", type=Path, default=None)
    ppl_pull.add_argument("--allow-skill-scripts", action="store_true")
    ppl_pull.add_argument("--force", action="store_true")

    ppl_init = ppl_sub.add_parser(
        "init-starters",
        help="Install the 3 built-in privacy-verified starter People (rev_code, eng_dev, prof_paper) + starter Skills",
    )
    ppl_init.add_argument("--scope", choices=("global", "local"), default="global")
    ppl_init.add_argument("--skills-dir", type=Path, default=None)
    ppl_init.add_argument("--force", action="store_true", help="Overwrite existing People with the same person_id")

    ppl_bt = ppl_sub.add_parser(
        "build-team",
        help="Plan roles & skills for a goal, search web + mine previous memory to build missing skills, and forge the team",
    )
    ppl_bt.add_argument("goal", help="Plain-language project goal or problem statement")
    ppl_bt.add_argument("--dest", "--dir", dest="dest", type=Path, default=None, help="Optional target directory to compile org.py + TEAM_BLUEPRINT.json")
    ppl_bt.add_argument("--domain", default=None)
    ppl_bt.add_argument("--budget", type=float, default=25.0)
    ppl_bt.add_argument("--search-web", action="store_true", help="Search live skills.sh registry for missing skills")
    ppl_bt.add_argument("--install-external", action="store_true", help="Clone, supply-chain audit, and install missing external skills")
    ppl_bt.add_argument("--mine-memory", dest="memory_roots", action="append", type=Path, default=[], help="Only these local memory/KB/project paths to mine")
    ppl_bt.add_argument("--no-storyteller", action="store_true")
    ppl_bt.add_argument("--parallel", action="store_true")
    ppl_bt.add_argument("--plan-only", action="store_true", help="Only inspect the role/skill blueprint without creating People or files")
    ppl_bt.add_argument("--scope", choices=("global", "local"), default="global")
    ppl_bt.add_argument("--force", action="store_true")

    # 5. `porg evolve`: Trace-driven diagnosis, AST org.py mutation & Pareto OrgArchive
    p_evo = sub.add_parser(
        "evolve",
        help="Trace diagnosis (`diagnose`), AST `org.py` mutation (`mutate`), prose audit (`audit-prose`), blinded ablation (`ablate`), `GrowthDirector` (`outcome`/`reflect`/`growth`/`watch`/`install-hooks`), & `receipt`",
    )
    evo_sub = p_evo.add_subparsers(dest="evo_action", required=True)
    evo_sub.add_parser("diagnose", help="Analyze blackboard/gate traces and recommend surgical org.py mutations")
    evo_mut = evo_sub.add_parser("mutate", help="Synthesize an AST-verified mutated org.py from real failure traces")
    evo_mut.add_argument("--gate-cmd", default="pytest -q", help="Deterministic verification command if injecting Gate")
    evo_mut.add_argument("--out", type=Path, default=None, help="Output path (defaults to org.evolved.py)")
    evo_mut.add_argument("--apply", action="store_true", help="Compile and activate the evolved org.py immediately")
    evo_rec = evo_sub.add_parser("record", help="Record current org.py + empirical score/cost into Pareto OrgArchive")
    evo_rec.add_argument("--org-id", required=True)
    evo_rec.add_argument("--score", type=float, required=True)
    evo_rec.add_argument("--org-file", type=Path, default=None)
    evo_rec.add_argument("--cost-usd", type=float, default=None)
    evo_rec.add_argument("--notes", default="")
    evo_fr = evo_sub.add_parser("frontier", help="Show Pareto-optimal org.py blueprints (score vs cost vs roles)")
    evo_fr.add_argument("--domain", default=None)
    evo_ls = evo_sub.add_parser("list", help="List archived org.py blueprints")
    evo_ls.add_argument("--domain", default=None)
    evo_out = evo_sub.add_parser("outcome", help="Record an objective real-world Outcome receipt (pass/fail/partial) for GrowthDirector")
    evo_out.add_argument("--result", choices=("pass", "fail", "partial"), required=True)
    evo_out.add_argument("--summary", required=True)
    evo_out.add_argument("--source", default="operator")
    evo_out.add_argument("--missed", action="append", default=[], help="Missed defect/issue (repeatable)")
    evo_out.add_argument("--fp", dest="false_positives", action="append", default=[], help="False positive raised by critic (repeatable)")
    evo_out.add_argument("--tags", default="", help="Comma-separated tags. Use topic:readme to limit card recall to prompts mentioning README.")
    out_evo_grp = evo_out.add_mutually_exclusive_group()
    out_evo_grp.add_argument(
        "--no-reflect",
        action="store_true",
        help="Record outcome only without triggering immediate GrowthDirector reflection",
    )
    out_evo_grp.add_argument(
        "--auto-approve-safe",
        "--auto-apply-safe",
        dest="auto_apply_safe",
        action="store_true",
        help="Auto-approve safe Person memory card proposals after reflection (Skill/org upgrades remain HITL)",
    )
    evo_ref = evo_sub.add_parser("reflect", help="Run Global GrowthDirector reflection on current workspace traces & outcomes")
    evo_ref.add_argument("--force", action="store_true")
    ref_evo_grp = evo_ref.add_mutually_exclusive_group()
    ref_evo_grp.add_argument("--auto-approve", action="store_true", help="Immediately apply all generated growth proposals")
    ref_evo_grp.add_argument(
        "--auto-approve-safe",
        "--auto-apply-safe",
        dest="auto_apply_safe",
        action="store_true",
        help="Immediately apply safe Person memory card proposals only (Skill/org remain HITL)",
    )
    evo_gr = evo_sub.add_parser("growth", help="Inspect/approve/reject global Growth Proposals or print Proof-of-Growth report")
    evo_gr.add_argument("--status", choices=("pending", "approved", "rejected"), default=None)
    gr_act_grp = evo_gr.add_mutually_exclusive_group()
    gr_act_grp.add_argument("--approve", default=None, help="Approve & apply a specific proposal_id")
    gr_act_grp.add_argument("--approve-all", action="store_true", help="Approve & apply all pending growth proposals")
    gr_act_grp.add_argument("--approve-safe", action="store_true", help="Approve & apply safe Person memory card proposals only (Skill/org remain HITL)")
    gr_act_grp.add_argument("--reject", default=None, help="Reject a specific proposal_id")
    gr_act_grp.add_argument("--report", action="store_true", help="Print shareable Proof-of-Growth Markdown report")
    evo_gr.add_argument("--note", default="Approved via porg evolve growth")
    evo_gr.add_argument(
        "--ablation-json",
        dest="ablation_json",
        type=Path,
        default=None,
        help="Optional blinded ablation report JSON (from `porg evolve ablate`) gating `--approve <id>`",
    )
    cycle = evo_sub.add_parser("consolidate", help="Archive trajectories and review staffing lessons")
    cycle.add_argument("--root", type=Path, action="append", help="Trusted project or direct parent (repeatable)")
    cycle.add_argument("--every", type=int, help="Analyze after this many new outcomes")
    actions = cycle.add_mutually_exclusive_group()
    actions.add_argument("--trajectory", metavar="PROJECT_ID", help="Read local archived events")
    for verb in ("review", "reject", "adopt", "withdraw"):
        actions.add_argument("--" + verb, metavar="ID", help=f"{verb.capitalize()} a staffing proposal")
    evo_w = evo_sub.add_parser("watch", help="Run always-on background GrowthDirector daemon watching workspaces for completed missions & outcomes")
    evo_w.add_argument(
        "--root",
        dest="root_dirs",
        action="append",
        default=[],
        help="Workspace or parent directory to watch (repeatable; safe for paths containing commas)",
    )
    evo_w.add_argument("--roots", default=None, help="Comma-separated workspace/parent directories to watch (defaults to cwd)")
    evo_w.add_argument("--consolidate-every", type=int, help="Also consolidate every N new outcomes")
    evo_w.add_argument("--interval", type=float, default=5.0, help="Polling interval in seconds")
    evo_w.add_argument("--once", action="store_true", help="Run a single sweep and exit")
    w_evo_grp = evo_w.add_mutually_exclusive_group()
    w_evo_grp.add_argument("--auto-approve", action="store_true", help="Automatically apply all new growth proposals")
    w_evo_grp.add_argument(
        "--auto-approve-safe",
        "--auto-apply-safe",
        dest="auto_apply_safe",
        action="store_true",
        help="Automatically apply safe Person memory card proposals only (Skill/org remain HITL)",
    )
    evo_hooks = evo_sub.add_parser(
        "install-hooks",
        help="Install non-destructive Git post-merge and/or GitHub Actions auto-evolution hooks",
    )
    evo_hooks.add_argument("--target", choices=("git", "github-ci", "all"), default="all")
    evo_hooks.add_argument("--dir", dest="repo_dir", type=Path, default=None, help="Target git repository root (defaults to cwd)")
    evo_hooks.add_argument("--force", action="store_true", help="Update existing persona-org hook block / workflow file")
    evo_rcpt = evo_sub.add_parser(
        "receipt",
        help="Generate or verify an offline ERC-8414 / ERC-8471 Task Completion & Dispute Evidence Receipt",
    )
    evo_rcpt.add_argument("--task-id", default="", help="Optional external task/bounty identifier")
    evo_rcpt.add_argument("--reward", default="", help="Optional reward hint (e.g. '50 USDC')")
    evo_rcpt.add_argument("--out", type=Path, default=None, help="Write receipt JSON to file")
    evo_rcpt.add_argument("--denylist", type=Path, default=None, help="Optional privacy denylist file")
    evo_rcpt.add_argument("--include-private", action="store_true", help="Disable public privacy firewall scan")
    evo_rcpt.add_argument("--verify", dest="verify_path", type=Path, default=None, help="Verify an existing receipt JSON offline")
    evo_audit = evo_sub.add_parser(
        "audit-prose",
        help="Audit AGENTS.md/SKILL.md/PERSONA.md/cards for mechanical rules masquerading as prose, drift, slop, and duplication",
    )
    evo_audit.add_argument("--path", dest="audit_path", type=Path, default=None, help="File or directory to audit (defaults to cwd)")
    evo_audit.add_argument("--max-bytes", type=int, default=MAX_PERSONA_BODY_BYTES, help="Per-file prose size cap in bytes")
    evo_abl = evo_sub.add_parser(
        "ablate",
        help="Evaluate a 3-arm blinded ablation JSON (`minimal` vs `domain_only` vs `full`) against a pre-registered prune bar",
    )
    evo_abl.add_argument("--results", dest="ablation_results", type=Path, required=True, help="JSON file with replicate scores (list or object with 'replicates')")
    evo_abl.add_argument("--min-replicates", type=int, default=3, help="Minimum replicates required (default: 3)")
    evo_abl.add_argument("--min-delta", type=float, default=0.05, help="Minimum mean score lift of full over minimal (default: 0.05)")
    evo_abl.add_argument("--max-regression-vs-domain", type=float, default=0.0, help="Max allowed regression vs domain_only arm")
    evo_abl.add_argument("--min-win-rate", type=float, default=0.5, help="Strict win-rate floor of full over minimal (default: 0.5)")
    evo_abl.add_argument("--judge-family", default="", help="Judge model family for cross-family contamination check")
    evo_abl.add_argument("--author-family", default="", help="Author model family for cross-family contamination check")
    evo_abl.add_argument("--target", dest="target_name", default="", help="Candidate skill/prose name")

    # 6. `porg schema`: Self-describing runtime schema inspector for coding agents
    p_schema = sub.add_parser(
        "schema",
        help="Print live runtime contracts (`list`, `org-dsl`, `ingest`, `persona`, `project`, `board`, `growth`, `all`)",
    )
    p_schema.add_argument(
        "target",
        nargs="?",
        default="list",
        choices=("list", "all", *SCHEMA_TARGETS),
        help="Schema target to inspect (default: list)",
    )

    p_install = sub.add_parser("install", help="Install agent skills and starter profiles for one or more CLIs")
    p_install.add_argument("hosts", nargs="+", choices=[*INSTALL_HOSTS, "all"])
    p_install.add_argument("--force", action="store_true", help="Replace existing host skill files, keeping starter profiles")

    # 7. `porg mcp`: MCP server + coding-agent host setup
    p_mcp = sub.add_parser("mcp", help="Run zero-dep JSON-RPC 2.0 MCP stdio server (or `--setup-all-hosts` to install Agent Skills)")
    p_mcp.add_argument("--setup-all-hosts", action="store_true", help="Install SKILL.md into Antigravity, Claude Code, and Codex")
    p_mcp.add_argument("--setup-dest", type=Path, default=None, help="Install SKILL.md to a specific path")
    p_mcp.add_argument("--no-overwrite", action="store_true")

    # 8. `porg trigger`: 5-layer cross-host Trigger Compiler & collision linter
    p_trig = sub.add_parser(
        "trigger",
        help="List, lint, resolve, and compile collision-free cross-host triggers (Claude /porg:, Codex $porg-, Cursor /porg-, Chat @@)",
    )
    trig_sub = p_trig.add_subparsers(dest="trigger_action", required=True)
    for sub_name, sub_help in (
        ("list", "List discovered canonical triggers and host-native sigils"),
        ("lint", "Audit triggers for fail-closed duplicate-slug and host-reserved collisions"),
    ):
        sp = trig_sub.add_parser(sub_name, help=sub_help)
        sp.add_argument("--pool-home", type=Path, default=None)
        sp.add_argument("--teams-only", action="store_true")
        if sub_name == "lint":
            sp.add_argument("--strict", action="store_true", help="Fail on host-reserved bare keyword warnings")
    trig_res = trig_sub.add_parser("resolve", help="Test Layer 2-4 prompt trigger lexer & fail-closed resolver")
    trig_res.add_argument("prompt", help="Raw prompt text to parse")
    trig_res.add_argument("--pool-home", type=Path, default=None)
    trig_res.add_argument("--teams-only", action="store_true")
    trig_cmp = trig_sub.add_parser("compile", help="Compile collision-free host trigger files after fail-closed lint")
    trig_cmp.add_argument("--host", choices=("all", *SUPPORTED_HOSTS), default="all")
    trig_cmp.add_argument("--dest", type=Path, default=Path("."))
    trig_cmp.add_argument("--pool-home", type=Path, default=None)
    trig_cmp.add_argument("--teams-only", action="store_true")
    trig_cmp.add_argument("--dry-run", action="store_true")
    trig_cmp.add_argument("--strict", action="store_true")

    # 9. `porg bench`: Open-trace N>=50 ablation benchmark runner & exact statistics
    p_bench = sub.add_parser(
        "bench",
        help="Run and analyze N>=50 open-trace multi-arm ablation benchmarks (Wilson CI, McNemar, Fisher, Replay export)",
    )
    bench_sub = p_bench.add_subparsers(dest="bench_action", required=True)
    b_list = bench_sub.add_parser("list-tasks", help="List executable benchmark defect tasks across all 6 families")
    b_list.add_argument("--n", type=int, default=60, help="Number of tasks to list (1..60, default 60)")
    b_list.add_argument("--suite", choices=("compact", "realistic"), default="compact", help="Task suite: compact or realistic multi-function PRs")

    b_run = bench_sub.add_parser("run", help="Run open-trace multi-arm ablation benchmark")
    b_run.add_argument("--n", type=int, default=60, help="Number of tasks to evaluate (1..60, default 60)")
    b_run.add_argument("--suite", choices=("compact", "realistic"), default="compact", help="Task suite: compact or realistic multi-function PRs")
    b_run.add_argument(
        "--mode",
        choices=("deterministic-harness", "live"),
        default="deterministic-harness",
        help="Execution mode: offline deterministic-harness (zero API keys) or live LLM providers",
    )
    b_run.add_argument(
        "--arms",
        default=",".join(BENCH_ARMS),
        help="Comma-separated arms to evaluate (default: all 4 arms)",
    )
    b_run.add_argument("--out", type=Path, default=None, help="Output directory for traces.jsonl, summary.json, REPORT.md")
    b_run.add_argument("--export-replay", type=Path, default=None, help="Export standalone interactive Replay Studio HTML")
    b_run.add_argument("--builder-provider", default=None, help="Live mode builder provider (e.g. anthropic, openai, gemini)")
    b_run.add_argument("--builder-model", default=None, help="Live mode builder model slug")
    b_run.add_argument("--critic-provider", default=None, help="Live mode critic provider (cross-family by default)")
    b_run.add_argument("--critic-model", default=None, help="Live mode critic model slug")
    b_run.add_argument(
        "--allow-same-family",
        action="store_true",
        help="Explicitly allow single-provider live runs (e.g., gemini-2.5-flash builder vs gemini-2.5-pro critic)",
    )
    b_run.add_argument(
        "--live-start-from",
        choices=("sycophancy", "base"),
        default="sycophancy",
        help="Live mode Round-1 starting state: controlled 'sycophancy' buggy patch or 'base' from scratch",
    )
    b_run.add_argument("--workers", type=int, default=4, help="Parallel worker threads (default 4)")

    b_an = bench_sub.add_parser("analyze", help="Analyze an existing traces.jsonl file with exact Wilson CI & McNemar tests")
    b_an.add_argument("traces_file", type=Path, help="Path to open-trace traces.jsonl")
    b_an.add_argument("--out-md", type=Path, default=None, help="Optional Markdown report output path")
    b_an.add_argument("--export-replay", type=Path, default=None, help="Optional Replay Studio HTML output path")

    # =========================================================================
    # BACKWARD-COMPATIBLE ALIASES & PLUMBING (hidden from clean `--help`)
    # =========================================================================
    p_start = sub.add_parser("start")
    p_start.add_argument("idea")
    p_start.add_argument("--dir", "--dest", dest="dest", type=Path, default=None)
    p_start.add_argument("--template", choices=list_templates(), default=None)
    p_start.add_argument("--domain", default=None)
    p_start.add_argument("--budget", type=float, default=25.0)
    p_start.add_argument("--yes", "-y", dest="auto_yes", action="store_true")
    p_start.add_argument("--rounds", type=int, default=2)
    p_start.add_argument("--provider", default="auto")
    p_start.add_argument("--provider-map", default=None)
    p_start.add_argument("--assign", default=None)
    p_start.add_argument("--auto-staff", action="store_true")
    p_start.add_argument("--sync-pool", help="Trusted HTTPS Git URL or local Git pool to sync before --auto-staff")
    p_start.add_argument("--model", default=None)
    p_start.add_argument("--base-url", default=None)
    p_start.add_argument("--tags", default=None)
    p_start.add_argument("--dry-run-json", type=Path, default=None)
    p_start.add_argument("--force", action="store_true")

    p_next = sub.add_parser("next")
    p_next.add_argument("--work-dir", type=Path, default=None)

    p_syn = sub.add_parser("synth")
    p_syn.add_argument("idea")
    p_syn.add_argument("--domain", default=None)
    p_syn.add_argument("--budget", type=float, default=25.0)
    p_syn.add_argument("--out", type=Path, default=None)
    p_syn.add_argument("--compile-dir", type=Path, default=None)
    p_syn.add_argument("--people-scope", choices=("global", "local"), default="global")
    p_syn.add_argument("--force", action="store_true")

    p_cmp = sub.add_parser("compile")
    p_cmp.add_argument("org_file", type=Path)
    p_cmp.add_argument("--dest", type=Path, default=None)
    p_cmp.add_argument("--people-scope", choices=("global", "local"), default="global")
    p_cmp.add_argument("--force", action="store_true")

    p_dec_org = sub.add_parser("decompile")
    p_dec_org.add_argument("--out", type=Path, default=None)

    p_orgs = sub.add_parser("orgs")
    orgs_sub = p_orgs.add_subparsers(dest="orgs_action", required=True)
    orgs_ls = orgs_sub.add_parser("list")
    orgs_ls.add_argument("--domain", default=None)
    orgs_fr = orgs_sub.add_parser("frontier")
    orgs_fr.add_argument("--domain", default=None)
    orgs_rec = orgs_sub.add_parser("record")
    orgs_rec.add_argument("--org-id", required=True)
    orgs_rec.add_argument("--score", type=float, required=True)
    orgs_rec.add_argument("--org-file", type=Path, default=None)
    orgs_rec.add_argument("--cost-usd", type=float, default=None)
    orgs_rec.add_argument("--notes", default="")
    orgs_sub.add_parser("diagnose")

    p_board = sub.add_parser("board")
    p_board.add_argument("--work-dir", type=Path, default=None)
    p_board.add_argument("--watch", action="store_true")
    p_board.add_argument("--interval", type=float, default=2.0)
    p_board.add_argument("--web", action="store_true")
    p_board.add_argument("--host", default="127.0.0.1")
    p_board.add_argument("--allow-non-local", action="store_true")
    p_board.add_argument("--port", type=int, default=8765)
    p_board.add_argument("--write-md", action="store_true")

    p_go = sub.add_parser("go")
    p_go.add_argument("--work-dir", type=Path, default=None)
    p_go.add_argument("--rounds", type=int, default=2)
    p_go.add_argument("--prompt", default=None)
    p_go.add_argument("--provider", default="auto")
    p_go.add_argument("--provider-map", default=None)
    p_go.add_argument("--model", default=None)
    p_go.add_argument("--base-url", default=None)
    p_go.add_argument("--tags", default=None)
    p_go.add_argument("--dry-run-json", type=Path, default=None)

    p_inb = sub.add_parser("inbox")
    p_inb.add_argument("--work-dir", type=Path, default=None)

    p_app = sub.add_parser("approve")
    p_app.add_argument("item_id", nargs="?", default=None)
    p_app.add_argument("--all", dest="approve_all", action="store_true")
    p_app.add_argument("--note", default="Approved via porg approve")
    p_app.add_argument("--work-dir", type=Path, default=None)

    sub.add_parser("doctor")

    p_gp = sub.add_parser("goal-prompt")
    p_gp.add_argument("--work-dir", type=Path, default=None)

    p_hnd = sub.add_parser("handoff", help="Deliver a ticket to a declared cross-team inbox")
    p_hnd.add_argument("--to", dest="target_workspace", type=Path, required=True)
    p_hnd.add_argument("--slot", required=True)
    p_hnd.add_argument("--message", default=None)
    p_hnd.add_argument("--file", dest="body_file", type=Path, default=None)
    p_hnd.add_argument("--ticket-id", default=None)
    p_hnd.add_argument("--evidence", action="append", default=[])
    p_hnd.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_HANDOFF_BYTES)
    p_hnd.add_argument("--target-team", default=None)

    p_dae = sub.add_parser("daemon")
    p_dae.add_argument("--work-dir", type=Path, default=None)
    p_dae.add_argument("--task", default=None)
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

    p_sa = sub.add_parser("setup-agent")
    p_sa.add_argument("--dest", type=Path, default=None)
    p_sa.add_argument("--all-hosts", action="store_true")
    p_sa.add_argument("--no-overwrite", action="store_true")

    sub.add_parser("skills")
    sub.add_parser("templates")

    p_init = sub.add_parser("init")
    p_init.add_argument("--template", choices=list_templates(), default="paper-iteration")
    p_init.add_argument("--dest", type=Path, default=Path.cwd())
    p_init.add_argument("--force", action="store_true")

    p_val = sub.add_parser("validate")
    p_val.add_argument("--strict-skills", action="store_true")
    p_val.add_argument("--workflow", choices=("plan", "run"), help="Verify a declared Loop and terminal Retrospect, optionally with execution evidence")

    sub.add_parser("providers")

    p_bun = sub.add_parser("bundle")
    p_bun.add_argument("--work-dir", type=Path, default=None)
    p_bun.add_argument("--task", required=True)
    p_bun.add_argument("--prompt", required=True)
    p_bun.add_argument("--persona", default=None)
    p_bun.add_argument("--protocol", default=None)
    p_bun.add_argument("--domain", default="general")
    p_bun.add_argument("--tags", default=None)

    p_loop = sub.add_parser("loop")
    p_loop.add_argument("--work-dir", type=Path, default=None)
    p_loop.add_argument("--task", required=True)
    p_loop.add_argument("--prompt", required=True)
    p_loop.add_argument("--max-rounds", type=int, default=3)
    p_loop.add_argument("--domain", default="general")
    p_loop.add_argument("--tags", default=None)
    p_loop.add_argument("--provider", default="auto")
    p_loop.add_argument("--provider-map", default=None)
    p_loop.add_argument("--model", default=None)
    p_loop.add_argument("--base-url", default=None)
    p_loop.add_argument("--dry-run-json", type=Path, default=None)

    p_ing = sub.add_parser("ingest")
    p_ing.add_argument("--work-dir", type=Path, default=None)
    p_ing.add_argument("--run-id", required=True)
    p_ing.add_argument("--response", type=Path, required=True)
    p_ing.add_argument("--model-family", required=True)
    p_ing.add_argument("--protocol", default=None)
    p_ing.add_argument("--waive-heterogeneity-reason", default=None)

    p_dec = sub.add_parser("decide")
    p_dec.add_argument("--work-dir", type=Path, default=None)
    p_dec.add_argument("--decision-id", required=True)
    p_dec.add_argument("--action", dest="decision_action", choices=("approve", "override"), required=True)
    p_dec.add_argument("--reason", default="")

    p_mem = sub.add_parser("memory")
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

    p_proj = sub.add_parser("project")
    proj_sub = p_proj.add_subparsers(dest="proj_action", required=True)
    pp_gen = proj_sub.add_parser("generate")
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
    lineage = proj_sub.add_parser("inherit", help="Preview a compatible Team upgrade or pin an explicit version")
    lineage.add_argument("--project", type=Path)
    lineage.add_argument("--base", type=Path, required=True)
    lineage.add_argument("--apply", metavar="VERSION")
    lineage.add_argument("--keep", action="append", default=[])
    lineage.add_argument("--take", action="append", default=[])
    finish = proj_sub.add_parser("finish", help="Bind an operator outcome to a delivery and return feedback to the Organizer")
    finish.add_argument("--project", type=Path)
    finish.add_argument("--delivery", required=True)
    finish.add_argument("--result", choices=("pass", "partial", "fail"), required=True)
    finish.add_argument("--summary", required=True)
    finish.add_argument("--operator", action="store_true")
    receipt = proj_sub.add_parser("receipt", help="Record host contributions to the current README stage")
    receipt.add_argument("--project", type=Path)
    receipt.add_argument("--request", type=Path, required=True)
    governance = proj_sub.add_parser("govern", help="Record or inspect a versioned delegation")
    governance.add_argument("--project", type=Path, default=None)
    governance.add_argument("--request", type=Path)
    governance.add_argument("--operator", action="store_true", help="Explicit local operator decision")
    pp_st = proj_sub.add_parser("status")
    pp_st.add_argument("--project", type=Path, default=None)
    pp_act = proj_sub.add_parser("activate")
    pp_act.add_argument("--project", type=Path, default=None)
    pp_act.add_argument("--yes", "-y", dest="auto_yes", action="store_true", help="Confirm operator-reviewed criteria and activate directly")
    pp_bud = proj_sub.add_parser("budget")
    pp_bud.add_argument("--project", type=Path, default=None)

    def _attach_trailing_json(parser: argparse.ArgumentParser) -> None:
        for act in parser._actions:
            if isinstance(act, argparse._SubParsersAction):
                for sp in act.choices.values():
                    if "--json" not in sp._option_string_actions:
                        sp.add_argument(
                            "--json",
                            dest="as_json",
                            action="store_true",
                            default=argparse.SUPPRESS,
                            help="Force raw JSON output",
                        )
                    _attach_trailing_json(sp)

    _attach_trailing_json(ap)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.action == "install":
            res = install_agent_skill(hosts=args.hosts, force=args.force)
            res["starters"] = install_starter_pack()
            if res["starters"]["people_installed"]:
                res["status"] = "installed"
            return _emit(res, pretty_kind="install", as_json=args.as_json)

        if args.action == "mcp":
            if getattr(args, "setup_all_hosts", False) or getattr(args, "setup_dest", None):
                res = install_agent_skill(
                    args.setup_dest,
                    all_hosts=args.setup_all_hosts,
                    force=not args.no_overwrite,
                )
                return _emit(res, pretty_kind="setup-agent", as_json=args.as_json)
            PersonaMCPServer().serve_stdio()
            return 0

        if args.action == "up":
            import webbrowser

            if (getattr(args, "export_replay", None) is not None or getattr(args, "scenario", None) is not None) and not getattr(
                args, "replay", False
            ):
                return _usage_error("--export / --scenario require `--replay`", as_json=getattr(args, "as_json", False))

            if getattr(args, "replay", False):
                raw_ws_replay = args.dest or args.workspace
                ws_replay = raw_ws_replay.expanduser().resolve() if raw_ws_replay else None
                if getattr(args, "export_replay", None) is not None:
                    res = export_replay_html(
                        args.export_replay,
                        default_scenario=args.scenario,
                        workspace_dir=ws_replay,
                    )
                    return _emit(res, as_json=args.as_json)

                def _bind_replay(**kwargs: Any):
                    try:
                        return serve_replay_studio(**kwargs)
                    except OSError:
                        if kwargs.get("port", 0) != 0:
                            kwargs["port"] = 0
                            return serve_replay_studio(**kwargs)
                        raise

                srv = _bind_replay(
                    default_scenario=args.scenario,
                    workspace_dir=ws_replay,
                    host=args.host,
                    port=args.port,
                    allow_non_local=args.allow_non_local,
                )
                actual_port = srv.server_address[1]
                url = f"http://{args.host}:{actual_port}"
                print(
                    f"porg up --replay · Zero-API-Key Replay Studio -> {url} (Ctrl-C to stop)",
                    flush=True,
                )
                if not args.no_browser:
                    try:
                        webbrowser.open(url)
                    except Exception:
                        pass
                try:
                    srv.serve_forever()
                except KeyboardInterrupt:
                    pass
                finally:
                    srv.server_close()
                return 0

            dry_fixtures = (
                json.loads(args.dry_run_json.read_text(encoding="utf-8"))
                if args.dry_run_json
                else None
            )
            role_ov = _parse_kv_pairs(args.assign, flag="--assign")
            pmap = _parse_kv_pairs(args.provider_map, flag="--provider-map")

            def _bind_studio(**kwargs: Any):
                try:
                    return serve_mission_studio(**kwargs)
                except OSError:
                    if kwargs.get("port", 0) != 0:
                        kwargs["port"] = 0
                        return serve_mission_studio(**kwargs)
                    raise

            if args.auto_yes:
                idea_txt = (args.idea or "").strip()
                if not idea_txt:
                    raise ValueError("`porg up --yes` requires an idea/goal argument (or omit `--yes` to use the interactive Studio)")
                prep = prepare_mission(
                    idea_txt,
                    dest=args.dest,
                    domain=args.domain,
                    budget_usd=args.budget,
                    max_rounds=args.rounds,
                    gate_cmd=args.gate_cmd,
                    pull_sources=args.pull or None,
                    role_overrides=role_ov or None,
                    people_scope=args.people_scope,
                    activate_goal=True,
                    force=args.force,
                    providers_config=args.providers_config,
                    has_dry_run=dry_fixtures is not None,
                )
                if not prep["verification"]["ok"]:
                    return _emit(prep, code=1, pretty_kind="up", as_json=args.as_json)

                runner = MissionRunner(
                    providers_config=args.providers_config,
                    dry_run_fixtures=dry_fixtures,
                )
                proj_path = Path(prep["project_dir"])
                if args.web:
                    runner.start_background(
                        proj_path,
                        prompt=idea_txt,
                        rounds=args.rounds,
                        provider=args.provider,
                        provider_map=pmap,
                        model=args.model,
                        base_url=args.base_url,
                    )
                    srv = _bind_studio(
                        initial_idea=idea_txt,
                        project_dir=proj_path,
                        domain=prep["domain"],
                        budget_usd=args.budget,
                        max_rounds=args.rounds,
                        gate_cmd=args.gate_cmd,
                        role_overrides=role_ov,
                        providers_config=args.providers_config,
                        dry_run_fixtures=dry_fixtures,
                        runner=runner,
                        initial_stage="4_live",
                        host=args.host,
                        port=args.port,
                        allow_non_local=args.allow_non_local,
                    )
                    actual_port = srv.server_address[1]
                    url = f"http://{args.host}:{actual_port}"
                    print(f"porg up · Live Autonomous Dashboard running at {url} (Ctrl-C to stop)", flush=True)
                    if not args.no_browser:
                        try:
                            webbrowser.open(url)
                        except Exception:
                            pass
                    try:
                        srv.serve_forever()
                    except KeyboardInterrupt:
                        runner.stop()
                    finally:
                        srv.server_close()
                    return 0

                run_res = runner.run_sync(
                    proj_path,
                    prompt=idea_txt,
                    rounds=args.rounds,
                    provider=args.provider,
                    provider_map=pmap,
                    model=args.model,
                    base_url=args.base_url,
                )
                prep["status"] = str(run_res.get("status") or prep["status"])
                prep["run_result"] = run_res
                return _emit(prep, pretty_kind="up", as_json=args.as_json)

            # Interactive 4-Stage Mission Studio + Live Dashboard
            if args.pull:
                reg_pre = PeopleRegistry(None)
                for src in args.pull:
                    pull_person(src, registry=reg_pre, scope=args.people_scope, force=True)

            srv = _bind_studio(
                initial_idea=(args.idea or "").strip(),
                project_dir=args.dest,
                domain=args.domain,
                budget_usd=args.budget,
                max_rounds=args.rounds,
                gate_cmd=args.gate_cmd,
                role_overrides=role_ov,
                providers_config=args.providers_config,
                dry_run_fixtures=dry_fixtures,
                host=args.host,
                port=args.port,
                allow_non_local=args.allow_non_local,
            )
            actual_port = srv.server_address[1]
            url = f"http://{args.host}:{actual_port}"
            print(
                f"porg up · Mission Studio & Live Dashboard -> {url}\n"
                "  1. Build Team (Recruit / Pull / Create / Equip) -> 2. Goal & Blueprint org.py -> 3. Verify -> 4. Launch Autonomous Run\n"
                "  Press Ctrl-C to stop.",
                flush=True,
            )
            if not args.no_browser:
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
            try:
                srv.serve_forever()
            except KeyboardInterrupt:
                srv.mission_runner.stop()  # type: ignore[attr-defined]
            finally:
                srv.server_close()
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
                sync_pool_from=args.sync_pool,
                model=args.model,
                base_url=args.base_url,
                context_tags=_parse_kv_pairs(args.tags, flag="--tags"),
                dry_run_fixtures=dry_fixtures,
                force=args.force,
            )
            return _emit(res, pretty_kind="start", as_json=args.as_json)

        if args.action == "schema":
            return _emit(
                render_schema_doc(args.target),
                pretty_kind="schema",
                as_json=args.as_json,
            )

        if args.action == "trigger":
            ws_opt = args.workspace if args.workspace else Path.cwd()
            pool_opt = getattr(args, "pool_home", None)
            inc_ppl = not getattr(args, "teams_only", False)
            entries = discover_triggers(workspace=ws_opt, pool_home=pool_opt, include_people=inc_ppl)
            if args.trigger_action == "list":
                payload = {
                    "count": len(entries),
                    "triggers": [e.to_dict() for e in entries],
                }
                if args.as_json:
                    return _emit(payload)
                for e in entries:
                    hb = e.host_bindings()
                    print(
                        f"{e.canonical_id:<32} [{e.scope}]  Claude: {hb['claude_code']}  "
                        f"Codex: {hb['codex']}  Cursor: {hb['cursor']}  Chat: {hb['chat_anchored']}"
                    )
                return 0
            if args.trigger_action == "lint":
                res = lint_triggers(entries, strict=args.strict)
                code = 0 if res["ok"] else 1
                if args.as_json:
                    return _emit(res, code=code)
                status = "PASS" if res["ok"] else "FAIL"
                print(
                    f"[trigger lint] {status} | total={res['total_triggers']} "
                    f"(teams={res['teams']} people={res['people']}) | "
                    f"errors={len(res['errors'])} warnings={len(res['warnings'])}"
                )
                for w in res["warnings"]:
                    print(f"  WARN [{w['code']}]: {w['message']}")
                for err in res["errors"]:
                    print(f"  ERROR [{err['code']}]: {err['message']}", file=sys.stderr)
                return code
            if args.trigger_action == "resolve":
                res = parse_trigger_prompt(args.prompt, entries)
                code = 0 if res["ok"] else 1
                return _emit(res, code=code)
            if args.trigger_action == "compile":
                res = compile_host_triggers(
                    entries,
                    host=args.host,
                    dest=args.dest,
                    dry_run=args.dry_run,
                    strict=args.strict,
                )
                code = 0 if res["ok"] else 1
                return _emit(res, code=code)
            raise ValueError("`porg trigger` requires subcommand: list, lint, resolve, or compile")

        if args.action == "bench":
            if args.bench_action == "list-tasks":
                tasks = load_task_suite(suite=args.suite, n=args.n)
                payload = {
                    "ok": True,
                    "suite": args.suite,
                    "count": len(tasks),
                    "families": sorted({t.family for t in tasks}),
                    "tasks": [t.to_metadata() for t in tasks],
                }
                if args.as_json:
                    return _emit(payload)
                for t in tasks:
                    print(f"  {t.task_id:18s} [{t.family:26s}] {t.title}")
                print(f"\nTotal: {len(tasks)} tasks ({args.suite}) across {len(payload['families'])} defect families.")
                return 0
            if args.bench_action == "run":
                arms_list = [a.strip() for a in str(args.arms).split(",") if a.strip()]
                res = run_ablation_benchmark(
                    n_tasks=args.n,
                    suite=args.suite,
                    mode=args.mode,
                    arms=arms_list,
                    out_dir=args.out,
                    builder_provider_name=args.builder_provider,
                    builder_model=args.builder_model,
                    critic_provider_name=args.critic_provider,
                    critic_model=args.critic_model,
                    export_replay_path=args.export_replay,
                    max_workers=args.workers,
                    allow_same_family=args.allow_same_family,
                    live_start_from=args.live_start_from,
                )
                if args.as_json:
                    return _emit(res)
                print(render_benchmark_markdown(res["summary"]))
                if res["written"]:
                    print("Written artifacts:")
                    for k, v in res["written"].items():
                        print(f"  - {k}: {v}")
                return 0
            if args.bench_action == "analyze":
                traces = load_traces_jsonl(args.traces_file)
                summary = analyze_benchmark_traces(traces)
                md = render_benchmark_markdown(summary)
                written: dict[str, str] = {}
                if args.out_md is not None:
                    args.out_md.parent.mkdir(parents=True, exist_ok=True)
                    args.out_md.write_text(md, encoding="utf-8")
                    written["report_md"] = str(args.out_md.resolve())
                if args.export_replay is not None:
                    from .replay import build_benchmark_replay_scenario

                    sc = build_benchmark_replay_scenario(summary, traces=traces)
                    rep = export_replay_html(
                        args.export_replay,
                        extra_scenarios=[sc],
                        default_scenario=sc["id"],
                    )
                    written["replay_html"] = str(rep["path"])
                if args.as_json:
                    return _emit({"ok": True, "traces_count": len(traces), "summary": summary, "written": written})
                print(md)
                return 0
            raise ValueError("`porg bench` requires subcommand: list-tasks, run, or analyze")

        if args.action == "new":
            if getattr(args, "decompile", False):
                ws_d, _ = resolve_workspace_and_workdir(args.workspace, None)
                src = decompile_project_to_org_py(ws_d, team_name=args.team)
                if args.out:
                    args.out.parent.mkdir(parents=True, exist_ok=True)
                    args.out.write_text(src, encoding="utf-8")
                if args.as_json:
                    return _emit({"workspace": str(ws_d), "org_py": src, "out": str(args.out) if args.out else None})
                print(src, end="")
                return 0
            if getattr(args, "from_org", None):
                src = args.from_org.read_text(encoding="utf-8")
                dest = args.dest or args.from_org.resolve().parent
                res = compile_org_source(src, dest, people_scope=args.people_scope, force=args.force)
                return _emit(res, pretty_kind="compile", as_json=args.as_json)
            if not args.goal:
                raise ValueError("`porg new` requires a goal string, `--from org.py`, or `--decompile`")
            if getattr(args, "build_team_mode", False):
                ws_bt, _ = resolve_workspace_and_workdir(args.workspace, None)
                has_ws = (ws_bt / "PROJECT.yaml").is_file() or (ws_bt / "teams").is_dir() or (ws_bt / "skills").is_dir()
                res = build_team(
                    args.goal,
                    dest=args.dest,
                    domain=args.domain,
                    include_storyteller=not getattr(args, "no_storyteller", False),
                    parallel_builders=bool(getattr(args, "parallel", False)),
                    search_web=bool(getattr(args, "search_web", False)),
                    install_external=bool(getattr(args, "install_external", False)),
                    mine_memory=bool(args.memory_roots),
                    memory_roots=getattr(args, "memory_roots", None) or (),
                    workspace_root=(ws_bt if has_ws else Path.cwd()),
                    budget_usd=args.budget,
                    people_scope=args.people_scope,
                    force=args.force,
                )
                if args.out:
                    args.out.parent.mkdir(parents=True, exist_ok=True)
                    args.out.write_text(res["blueprint"]["org_py"], encoding="utf-8")
                    res["written_to"] = str(args.out.resolve())
                return _emit(res)
            if getattr(args, "synth", False):
                ws_syn, _ = resolve_workspace_and_workdir(args.workspace, None)
                has_ws = (ws_syn / "PROJECT.yaml").is_file() or (ws_syn / "teams").is_dir() or (ws_syn / "skills").is_dir()
                res = synthesize_org(args.goal, workspace_root=(ws_syn if has_ws else None), domain=args.domain, budget_usd=args.budget)
                if args.out:
                    args.out.parent.mkdir(parents=True, exist_ok=True)
                    args.out.write_text(res["org_py"], encoding="utf-8")
                    res["written_to"] = str(args.out.resolve())
                if args.dest:
                    res["compiled"] = compile_org_source(res["org_py"], args.dest, people_scope=args.people_scope, force=args.force)
                if args.as_json:
                    return _emit(res)
                if args.dest and isinstance(res.get("compiled"), dict):
                    return _emit(res["compiled"], pretty_kind="compile", as_json=False)
                print(res["org_py"], end="")
                return 0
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

        if args.action in ("orgs", "evolve"):
            sub_act = args.evo_action if args.action == "evolve" else args.orgs_action
            arc = OrgArchive()
            if sub_act == "list":
                rows = arc.list_all(domain=args.domain)
                return _emit({"blueprints": rows, "count": len(rows)})
            if sub_act == "frontier":
                rows = arc.pareto_frontier(domain=args.domain)
                return _emit({"frontier": rows, "count": len(rows)})
            if sub_act == "growth":
                if getattr(args, "ablation_json", None) is not None and not args.approve:
                    return _usage_error(
                        "--ablation-json can only be used with `--approve <proposal_id>`",
                        as_json=getattr(args, "as_json", False),
                    )
                gd = GrowthDirector()
                if args.approve:
                    abl_rep = None
                    if getattr(args, "ablation_json", None) is not None:
                        abl_rep = _load_strict_json(args.ablation_json)
                    res = gd.apply_proposal(args.approve, note=args.note, ablation_report=abl_rep)
                    code = 1 if res.get("status") == "pruned_by_ablation" else 0
                    return _emit(res, code=code, as_json=args.as_json)
                if args.approve_all:
                    return _emit(gd.approve_all_pending(note=args.note), as_json=args.as_json)
                if getattr(args, "approve_safe", False):
                    return _emit(gd.approve_safe_pending(note=args.note), as_json=args.as_json)
                if args.reject:
                    return _emit(gd.reject_proposal(args.reject, note=args.note), as_json=args.as_json)
                if args.report:
                    return _emit(gd.growth_report(), pretty_kind="evolve-growth", as_json=args.as_json)
                props = gd.list_proposals(status=args.status)
                return _emit({"proposals": props, "count": len(props)}, pretty_kind="evolve-growth", as_json=args.as_json)
            if sub_act == "audit-prose":
                target_p = (args.audit_path or args.workspace or Path.cwd()).expanduser()
                res = audit_prose_bloat(target_p, max_bytes=args.max_bytes)
                return _emit(res, code=0 if res["clean"] else 1, as_json=args.as_json)
            if sub_act == "ablate":
                raw_abl = _load_strict_json(args.ablation_results)
                if isinstance(raw_abl, dict):
                    reps = raw_abl.get("replicates")
                    j_fam = args.judge_family or str(raw_abl.get("judge_family") or "")
                    a_fam = args.author_family or str(raw_abl.get("author_family") or "")
                    t_name = args.target_name or str(raw_abl.get("target") or "")
                elif isinstance(raw_abl, list):
                    reps = raw_abl
                    j_fam = args.judge_family
                    a_fam = args.author_family
                    t_name = args.target_name
                else:
                    raise ValueError("ablation results JSON must be a list of replicates or an object with 'replicates'")
                res = evaluate_blinded_ablation(
                    reps,
                    min_replicates=args.min_replicates,
                    min_delta_vs_minimal=args.min_delta,
                    max_regression_vs_domain=args.max_regression_vs_domain,
                    min_win_rate=args.min_win_rate,
                    judge_family=j_fam,
                    author_family=a_fam,
                    target_name=t_name,
                )
                return _emit(res, code=0 if res["ok"] else 1, as_json=args.as_json)
            if sub_act == "consolidate":
                from .consolidation import consolidate, decide, trajectory

                if args.trajectory:
                    if args.root or args.every is not None:
                        raise ValueError("Collect evidence separately before reading history")
                    return _emit(trajectory(args.trajectory))

                for verb in ("review", "reject", "adopt", "withdraw"):
                    if proposal := getattr(args, verb):
                        if args.root or args.every is not None:
                            raise ValueError("Collect evidence separately before reviewing proposals")
                        return _emit(decide(Path(args.workspace or ".").resolve(), verb, proposal))
                if args.every is not None and args.every < 1:
                    raise ValueError("--every must be positive")
                return _emit(consolidate(args.root or (), every=args.every or 0))
            if sub_act == "watch":
                raw_roots = [str(r).strip() for r in (getattr(args, "root_dirs", None) or []) if str(r).strip()]
                raw_roots.extend(r.strip() for r in (args.roots or "").split(",") if r.strip())
                roots = [Path(r) for r in raw_roots] if raw_roots else [Path.cwd()]
                daemon = GrowthDaemon(
                    roots,
                    interval_sec=args.interval,
                    consolidate_every=args.consolidate_every,
                    auto_approve=args.auto_approve,
                    auto_apply_safe=getattr(args, "auto_apply_safe", False),
                )
                if args.once:
                    swept = daemon.sweep_once()
                    report = swept.pop() if args.consolidate_every else {}
                    failed = report.get("status") == "ERROR"
                    return _emit({"status": "error" if failed else "swept", "workspaces": swept,
                                  "count": len(swept), **report}, code=int(failed), as_json=args.as_json)
                print(
                    f"porg evolve watch · Global GrowthDirector running (roots={[str(r) for r in daemon.watch_roots]}, interval={daemon.interval_sec}s, Ctrl-C to stop)",
                    flush=True,
                )
                daemon.serve_forever()
                return 0
            if sub_act == "install-hooks":
                tgt_choice = args.target
                targets = ("git", "github-ci") if tgt_choice == "all" else (tgt_choice,)
                repo_root = args.repo_dir or Path.cwd()
                res = install_evolution_hooks(repo_root, targets=targets, force=args.force)
                return _emit(res, pretty_kind="evolve-install-hooks", as_json=args.as_json)
            if sub_act == "receipt" and getattr(args, "verify_path", None) is not None:
                res = verify_erc8414_task_receipt(args.verify_path)
                return _emit(res, code=0 if res["ok"] else 1, as_json=args.as_json)
            ws_o, wd_o = resolve_workspace_and_workdir(args.workspace, None)
            if sub_act == "receipt":
                target_ws = ws_o if (ws_o / "PROJECT.yaml").is_file() else wd_o
                res = build_erc8414_task_receipt(
                    target_ws,
                    task_id=args.task_id,
                    reward_hint=args.reward,
                    public=not args.include_private,
                    denylist_path=args.denylist,
                )
                if args.out is not None:
                    out_file = args.out.expanduser().resolve()
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    out_file.write_text(res["content"], encoding="utf-8")
                    res = {k: v for k, v in res.items() if k != "content"}
                    res["out_path"] = str(out_file)
                return _emit(res, as_json=args.as_json)
            if sub_act == "outcome":
                target_ws = ws_o if (ws_o / "teams").is_dir() else wd_o
                res = record_outcome(
                    target_ws,
                    result=args.result,
                    summary=args.summary,
                    source=args.source,
                    missed_issues=args.missed,
                    false_positives=args.false_positives,
                    tags=[t.strip() for t in (args.tags or "").split(",") if t.strip()],
                )
                exit_code = 0
                if not getattr(args, "no_reflect", False):
                    gd = GrowthDirector()
                    ref: dict[str, Any] | None = None
                    try:
                        ref = gd.reflect(target_ws, force=True)
                        res["growth_reflection"] = ref
                    except Exception as exc:
                        err_msg = f"{type(exc).__name__}: {exc}"
                        res["growth_reflection_error"] = err_msg
                        print(f"Warning: GrowthDirector reflection failed ({err_msg})", file=sys.stderr)
                        if getattr(args, "auto_apply_safe", False):
                            exit_code = 1
                    if ref is not None and getattr(args, "auto_apply_safe", False):
                        pid = str(ref.get("project_id") or "").strip()
                        if pid:
                            try:
                                safe_res = gd.approve_safe_pending(
                                    note="Safe auto-applied via porg evolve outcome",
                                    workspace_project_id=pid,
                                )
                                res["auto_applied_safe"] = safe_res
                                if safe_res.get("errors"):
                                    exit_code = 1
                            except Exception as exc:
                                err_msg = f"{type(exc).__name__}: {exc}"
                                res["auto_apply_safe_error"] = err_msg
                                print(f"Warning: safe auto-approve failed ({err_msg})", file=sys.stderr)
                                exit_code = 1
                return _emit(res, code=exit_code, pretty_kind="evolve-outcome", as_json=args.as_json)
            if sub_act == "reflect":
                target_ws = ws_o if (ws_o / "teams").is_dir() else wd_o
                gd = GrowthDirector()
                res = gd.reflect(target_ws, force=args.force)
                exit_code = 0
                if args.auto_approve and res.get("new_proposals"):
                    res["auto_applied"] = gd.approve_all_pending(note="Auto-approved via porg evolve reflect")
                    if res["auto_applied"].get("errors"):
                        exit_code = 1
                elif getattr(args, "auto_apply_safe", False):
                    pid = str(res.get("project_id") or "").strip()
                    if pid:
                        res["auto_applied_safe"] = gd.approve_safe_pending(
                            note="Safe auto-applied via porg evolve reflect",
                            workspace_project_id=pid,
                        )
                        if res["auto_applied_safe"].get("errors"):
                            exit_code = 1
                return _emit(res, code=exit_code, pretty_kind="evolve-reflect", as_json=args.as_json)
            sched_o = TaskScheduler(wd_o, workspace_root=ws_o, team_name=args.team)
            if sub_act == "diagnose":
                return _emit(diagnose_project_org(sched_o))
            if sub_act == "mutate":
                return _emit(
                    evolve_org_py(
                        sched_o,
                        gate_cmd=args.gate_cmd,
                        apply=args.apply,
                        out_path=args.out,
                    )
                )
            if sub_act == "record":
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
            has_ppl_ws = (ws_ppl / "PROJECT.yaml").is_file() or (ws_ppl / "teams").is_dir() or (ws_ppl / "skills").is_dir()
            if args.ppl_action == "skills":
                found = discover_skills(ws_ppl if has_ppl_ws else None)
                uniq_sk: dict[str, dict[str, str]] = {}
                for doc in found.values():
                    uniq_sk[doc.name] = {
                        "name": doc.name,
                        "source_host": doc.source_host,
                        "description": doc.description,
                        "path": str(doc.path),
                    }
                items = [uniq_sk[k] for k in sorted(uniq_sk.keys())]
                return _emit({"skills": items, "count": len(items)}, pretty_kind="skills-list", as_json=args.as_json)
            if args.ppl_action == "build-team":
                ws_ref = ws_ppl if has_ppl_ws else Path.cwd()
                if args.plan_only:
                    bp = plan_team_blueprint(
                        args.goal,
                        domain=args.domain,
                        include_storyteller=not args.no_storyteller,
                        parallel_builders=args.parallel,
                        workspace_root=ws_ref,
                        memory_roots=args.memory_roots or (),
                        search_web=args.search_web,
                        mine_memory=bool(args.memory_roots),
                        budget_usd=args.budget,
                    )
                    return _emit(bp.to_dict())
                res = build_team(
                    args.goal,
                    dest=args.dest,
                    domain=args.domain,
                    include_storyteller=not args.no_storyteller,
                    parallel_builders=args.parallel,
                    search_web=args.search_web,
                    install_external=args.install_external,
                    mine_memory=bool(args.memory_roots),
                    memory_roots=args.memory_roots or (),
                    workspace_root=ws_ref,
                    budget_usd=args.budget,
                    people_scope=args.scope,
                    force=args.force,
                )
                return _emit(res)
            reg_ppl = PeopleRegistry(ws_ppl if has_ppl_ws else None)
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
                if args.card is not None:
                    if args.apply:
                        card = rt.evict_card(args.card)
                    else:
                        card = next((c for c in rt.list_cards() if c.id == args.card), None)
                        if card is None:
                            raise ValueError(f"Active card {args.card!r} not found on person {rt.spec.person_id!r}")
                    return _emit(
                        {
                            "person_id": rt.spec.person_id,
                            "scope": rt.spec.scope,
                            "card_id": card.id,
                            "title": card.title,
                            "applied": args.apply,
                            "status": card.status if args.apply else "preview",
                        }
                    )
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
            if args.ppl_action == "pack":
                rt = reg_ppl.require(args.person_id)
                default_out = (
                    Path(f"{rt.spec.person_id}.person")
                    if args.pack_format == "dir"
                    else Path(f"{rt.spec.person_id}.person.tar.gz")
                )
                res = pack_person(
                    rt,
                    args.out or default_out,
                    fmt=args.pack_format,
                    public=not args.include_private,
                    include_skills=not args.no_skills,
                    workspace_root=ws_ppl if has_ppl_ws else None,
                    allow_skill_scripts=args.allow_skill_scripts,
                    denylist_path=args.denylist,
                    force=args.force,
                )
                return _emit(res, pretty_kind="people-pack", as_json=args.as_json)
            if args.ppl_action == "verify":
                if args.bundle_path.is_file() and args.bundle_path.suffix.lower() == ".json":
                    res = verify_erc8434_aid(args.bundle_path)
                    return _emit(res, code=0 if res["ok"] else 1, as_json=args.as_json)
                res = verify_person_bundle(
                    args.bundle_path,
                    allow_skill_scripts=args.allow_skill_scripts,
                )
                return _emit(
                    res,
                    code=0 if res["ok"] else 1,
                    pretty_kind="people-verify",
                    as_json=args.as_json,
                )
            if args.ppl_action == "export":
                rt = reg_ppl.require(args.person_id)
                res = export_person(
                    rt,
                    target=args.export_target,
                    public=not args.include_private,
                    max_cards=args.max_cards,
                    workspace_root=ws_ppl if has_ppl_ws else None,
                    endpoint_url=args.endpoint_url,
                    denylist_path=args.denylist,
                )
                if args.out is not None:
                    out_file = args.out.expanduser().resolve()
                    out_file.parent.mkdir(parents=True, exist_ok=True)
                    out_file.write_text(res["content"], encoding="utf-8")
                    res = {k: v for k, v in res.items() if k != "content"}
                    res["out_path"] = str(out_file)
                return _emit(res, pretty_kind="people-export", as_json=args.as_json)
            if args.ppl_action == "pull":
                if args.scope == "local":
                    reg_ppl = PeopleRegistry(ws_ppl)
                res = pull_person(
                    args.source,
                    registry=reg_ppl,
                    scope=args.scope,
                    skills_dest_dir=args.skills_dir,
                    force=args.force,
                    allow_skill_scripts=args.allow_skill_scripts,
                )
                return _emit(res, pretty_kind="people-pull", as_json=args.as_json)
            if args.ppl_action == "init-starters":
                if args.scope == "local":
                    reg_ppl = PeopleRegistry(ws_ppl)
                res = install_starter_pack(
                    registry=reg_ppl,
                    scope=args.scope,
                    skills_dest_dir=args.skills_dir,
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
            if args.proj_action == "inherit":
                from .lineage import compare_team, inherit_team
                child = TaskScheduler(p_path.parent, workspace_root=p_path.parent)
                parent = TaskScheduler(args.base, workspace_root=args.base)
                if args.apply:
                    return _emit(inherit_team(child, parent, args.apply, keep=args.keep, take=args.take))
                return _emit(compare_team(child, parent))
            if args.proj_action == "finish":
                from .project_runtime import finish
                return _emit(finish(TaskScheduler(p_path.parent, workspace_root=p_path.parent), args.delivery,
                                    args.result, args.summary, operator=args.operator))
            if args.proj_action == "receipt":
                from .host_receipts import record
                request = json.loads(args.request.read_text(encoding="utf-8"))
                return _emit(record(TaskScheduler(p_path.parent, workspace_root=p_path.parent), request))
            if args.proj_action == "govern":
                from .organization import govern
                request = json.loads(args.request.read_text(encoding="utf-8")) if args.request else {"action": "status"}
                return _emit(govern(TaskScheduler(p_path.parent, workspace_root=p_path.parent),
                                    request, operator=args.operator))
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
                if not getattr(args, "auto_yes", False):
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
            if args.workflow:
                from .workflow_contract import validate_workflow
                scheduler = TaskScheduler(ws, workspace_root=ws, team_name=args.team,
                                          strict_skills=args.strict_skills)
                return _emit(validate_workflow(scheduler, pick_primary_route(scheduler), args.workflow))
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

        if args.action == "handoff":
            if bool(args.message) == bool(args.body_file):
                raise ValueError("`porg handoff` requires exactly one of `--message` or `--file`")
            if args.body_file is not None:
                if args.body_file.is_symlink() or not args.body_file.is_file():
                    raise ValueError(f"Handoff --file must be a regular file (not symlink): {args.body_file}")
                if args.body_file.stat().st_size > args.max_bytes:
                    raise ValueError(
                        f"Handoff --file size ({args.body_file.stat().st_size} bytes) exceeds --max-bytes ({args.max_bytes})"
                    )
                body_text = args.body_file.read_text(encoding="utf-8")
            else:
                body_text = str(args.message)
            res = dispatch_cross_team_handoff(
                ws,
                args.target_workspace,
                slot=args.slot,
                body=body_text,
                ticket_id=args.ticket_id,
                evidence_refs=args.evidence or (),
                max_bytes=args.max_bytes,
                source_team=args.team,
                target_team=args.target_team,
            )
            return _emit(res)

        if args.action == "status" and getattr(args, "show_doctor", False):
            res = run_doctor(args.workspace, providers_config=args.providers_config)
            return _emit(res, pretty_kind="doctor", as_json=args.as_json)

        if args.action == "run" and args.resume and (
            args.gate or args.run_loop_mode or args.verify_findings or args.persona or args.protocol
            or args.prompt or args.dry_run_json or args.provider != "auto"
        ):
            return _usage_error("--resume uses the compiled Sequence and external dispatch only", as_json=args.as_json)
        if args.action == "run" and getattr(args, "verify_findings", None) is not None:
            if (
                getattr(args, "gate", None)
                or getattr(args, "run_loop_mode", False)
                or getattr(args, "no_reflect", False)
                or getattr(args, "auto_apply_safe", False)
            ):
                return _usage_error(
                    "--verify-findings cannot be combined with --gate, --loop, --no-reflect, or --auto-approve-safe",
                    as_json=getattr(args, "as_json", False),
                )
            resp_obj = _load_strict_json(args.verify_findings)
            target_root = (args.work_dir or args.workspace or ws).expanduser().resolve()
            rep = verify_execution_proven_findings(
                target_root,
                resp_obj,
                cwd=args.verify_cwd,
                timeout_sec=args.verify_timeout,
                work_dir=resolved_wd,
                record_decision=(resolved_wd / ".team").is_dir(),
            )
            return _emit(rep, code=0 if rep["ok"] else 1, as_json=args.as_json)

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
                return _run_web_board_server(
                    sched,
                    host=args.host,
                    port=args.port,
                    allow_non_local=args.allow_non_local,
                )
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
            resolver = _build_provider_resolver(sched, ws, args)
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
            resolver = _build_provider_resolver(sched, ws, args)
            default_prompt = (
                sched.project.spec.goal["statement"]
                if sched.project is not None
                else f"Advance team {sched.team.name} toward acceptance."
            )
            prompt = args.prompt or default_prompt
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
            if args.coverage:
                from .coverage import reconcile
                return _emit(reconcile(sched))
            if getattr(args, "show_next", False):
                return _emit(compute_next_action(sched), pretty_kind="next", as_json=args.as_json)
            if getattr(args, "show_inbox", False):
                return _emit(collect_inbox(sched), pretty_kind="inbox", as_json=args.as_json)
            raw_approve = getattr(args, "approve_id", None)
            flag_all = bool(getattr(args, "status_all", False))
            flag_approve_all = bool(getattr(args, "approve_all", False))
            if raw_approve is not None or flag_all or flag_approve_all:
                if raw_approve is None and flag_all and not flag_approve_all:
                    raise ValueError("`--all` can only be used together with `--approve` (or use `--approve-all`)")
                if raw_approve and (flag_all or flag_approve_all):
                    raise ValueError("Cannot combine `--approve <id>` with `--all` or `--approve-all`")
                if raw_approve == "" and not (flag_all or flag_approve_all):
                    raise ValueError("`--approve` requires an item ID (e.g. dec-...) or `--all`")
                do_all = bool(flag_approve_all or (raw_approve == "" and flag_all))
                res = approve_inbox_items(
                    sched,
                    item_id=(None if do_all else raw_approve),
                    approve_all=do_all,
                    note=args.note,
                )
                return _emit(res, pretty_kind="approve", as_json=args.as_json)
            if getattr(args, "web", False):
                return _run_web_board_server(
                    sched,
                    host=args.host,
                    port=args.port,
                    allow_non_local=args.allow_non_local,
                )
            if getattr(args, "watch", False):
                watch_board_terminal(sched, interval_sec=args.interval)
                return 0
            if getattr(args, "write_md", False):
                p = write_board_markdown(sched)
                return _emit({"board_md": str(p), "status": "written"})
            if getattr(args, "board", False):
                data = collect_board_data(sched)
                if args.as_json:
                    return _emit(data)
                print(render_board_terminal(data))
                return 0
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
            if getattr(args, "gate", None) and getattr(args, "run_loop_mode", False):
                return _usage_error(
                    "--gate cannot be combined with --loop",
                    as_json=getattr(args, "as_json", False),
                )
            if (getattr(args, "no_reflect", False) or getattr(args, "auto_apply_safe", False)) and not getattr(
                args, "run_loop_mode", False
            ):
                return _usage_error(
                    "--auto-approve-safe / --no-reflect require --loop",
                    as_json=getattr(args, "as_json", False),
                )
            if args.resume:
                if (sched.project and (sched.project.team_dir / "readme-studio.enabled").is_file()
                        and args.task in (None, "readme_studio")):
                    return _emit(compute_next_action(sched))
                route = args.task or pick_primary_route(sched)
                if ("sequence" not in sched.team.task_routes.get(route, {}) and sched.project
                        and (sched.project.team_dir / "workflow-proposal.json").is_file()):
                    from .project_runtime import resume_project
                    return _emit(resume_project(sched, route))
                from .durable import run_sequence
                return _emit(run_sequence(sched, route))
            if getattr(args, "gate", None):
                rep = sched.run_gate(args.gate, prior_diff_sha256=args.prior_sha)
                return _emit(rep, code=0 if rep["ok"] else 1)
            tags = _parse_kv_pairs(args.tags, flag="--tags")
            route = args.task or pick_primary_route(sched)
            prompt = args.prompt or (
                sched.project.spec.goal["statement"]
                if sched.project is not None
                else f"Advance team {sched.team.name}."
            )
            resolver = _build_provider_resolver(sched, ws, args)
            if getattr(args, "run_loop_mode", False):
                loop_res = sched.run_loop(
                    route,
                    provider_resolver=resolver,
                    task_prompt=prompt,
                    max_rounds=args.rounds,
                    domain=args.domain,
                    context_tags=tags,
                )
                exit_code = 0
                if not getattr(args, "no_reflect", False):
                    target_ws = ws if (ws / "teams").is_dir() else work_dir
                    gd = GrowthDirector()
                    ref: dict[str, Any] | None = None
                    try:
                        ref = gd.reflect(target_ws)
                        loop_res["growth_reflection"] = ref
                    except Exception as exc:
                        err_msg = f"{type(exc).__name__}: {exc}"
                        loop_res["growth_reflection_error"] = err_msg
                        print(f"Warning: GrowthDirector reflection failed ({err_msg})", file=sys.stderr)
                        if getattr(args, "auto_apply_safe", False):
                            exit_code = 1
                    if ref is not None and getattr(args, "auto_apply_safe", False):
                        pid = str(ref.get("project_id") or "").strip()
                        if pid:
                            try:
                                safe_res = gd.approve_safe_pending(
                                    note="Safe auto-applied via porg run --loop",
                                    workspace_project_id=pid,
                                )
                                loop_res["auto_applied_safe"] = safe_res
                                if safe_res.get("errors"):
                                    exit_code = 1
                            except Exception as exc:
                                err_msg = f"{type(exc).__name__}: {exc}"
                                loop_res["auto_apply_safe_error"] = err_msg
                                print(f"Warning: safe auto-approve failed ({err_msg})", file=sys.stderr)
                                exit_code = 1
                return _emit(loop_res, code=exit_code)
            spec, _ = sched._resolve_persona_and_protocol(
                route, args.persona, args.protocol
            )
            disallowed = sched._disallowed_families(spec, sched.load_state())
            prov = resolver(spec, disallowed)
            return _emit(
                sched.run_step(
                    route,
                    provider=prov,
                    task_prompt=prompt,
                    persona_name=args.persona,
                    protocol=args.protocol,
                    domain=args.domain,
                    context_tags=tags,
                )
            )

        if args.action == "chat":
            if args.web:
                return _run_web_board_server(
                    sched,
                    host=args.host,
                    port=args.port,
                    allow_non_local=False,
                    enable_chat=True,
                )
            if args.once is not None:
                res = send_team_message(
                    sched,
                    args.once,
                    target=args.chat_to,
                    provider=args.provider,
                    model=args.model,
                )
                if args.as_json:
                    return _emit(res)
                for rep in res["replies"]:
                    print(f"=== {rep.get('display_name')} (@{rep.get('role')}) ===")
                    print(rep.get("text") or "")
                return 0
            return run_chat_repl(
                sched,
                initial_role=args.chat_to,
                provider=args.provider,
                model=args.model,
            )

        if args.action == "loop":
            tags = _parse_kv_pairs(args.tags, flag="--tags")
            resolver = _build_provider_resolver(sched, ws, args)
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
        if getattr(args, "as_json", False):
            return _emit({"error": str(exc), "type": type(exc).__name__}, code=1)
        print(f"Error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
