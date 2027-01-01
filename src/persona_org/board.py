"""Live Project Status Board: auto-updated BOARD.md, terminal dashboard (`porg board --watch`), and Looseleaf Web Kanban (`porg board --web`)."""

from __future__ import annotations

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import html
import json
from pathlib import Path
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlparse

from .dx import approve_inbox_items, collect_inbox
from .rsi_archive import ParetoArchive
from .scheduler import TaskScheduler


def collect_board_data(sched: TaskScheduler) -> dict[str, Any]:
    """Assemble a complete live snapshot of project goals, agents, kanban columns, budget, and archive."""
    state = sched.load_state()
    inbox = collect_inbox(sched)
    all_rows = sched.bb.read_decisions()
    decisions = [r for r in all_rows if r.get("record_type") == "DECISION"]
    resolutions = {
        r["target_decision_id"]: r
        for r in all_rows
        if r.get("record_type") == "HUMAN_RESOLUTION"
    }

    last_by_persona: dict[str, dict[str, Any]] = {}
    for d in decisions:
        last_by_persona[str(d.get("persona"))] = d

    proj_info: dict[str, Any] = {
        "has_project": False,
        "project_id": sched.work_dir.name,
        "name": f"{sched.team.name} ({sched.work_dir.name})",
        "domain": "general",
        "goal_status": "active",
        "goal_statement": sched.team.description,
        "target_benchmark": "",
        "acceptance_criteria": [],
        "required_confirmers": [],
        "confirmed_by": [],
    }
    budget: dict[str, Any] = {
        "currency": "USD",
        "spent_usd": 0.0,
        "max_total_usd": 0.0,
        "spent_tokens": 0,
        "max_total_tokens": 0,
        "iterations": len(decisions),
        "max_iterations": 0,
    }
    if sched.project is not None:
        sched.project.reload()
        sp = sched.project.spec
        g = sp.goal
        proj_info = {
            "has_project": True,
            "project_id": sp.project_id,
            "name": sp.name,
            "domain": sp.domain,
            "goal_status": str(g.get("status") or "proposed"),
            "goal_statement": str(g.get("statement") or ""),
            "target_benchmark": str(g.get("target_benchmark") or ""),
            "acceptance_criteria": list(g.get("acceptance_criteria") or []),
            "required_confirmers": list(g.get("required_confirmers") or []),
            "confirmed_by": list(g.get("confirmed_by") or []),
        }
        budget = sched.project.budget_summary()

    confirmed_set = {c.get("persona") for c in proj_info["confirmed_by"]}
    pending_run = state.get("pending_run_id") or ""

    roster_cards: list[dict[str, Any]] = []
    board_warnings: list[str] = []
    for pname in sched.team.roster:
        pspec = sched.personas[pname]
        last_d = last_by_persona.get(pname)
        assigned_person: dict[str, Any] | None = None
        try:
            p_rt = sched.resolve_person_for_role(pname)
            if p_rt is not None:
                cal = p_rt.calibration_summary()
                assigned_person = {
                    "person_id": p_rt.spec.person_id,
                    "display_name": p_rt.spec.display_name,
                    "scope": p_rt.spec.scope,
                    "skills": list(p_rt.spec.skills),
                    "active_cards": cal["active_cards"],
                    "total_steps": cal["total_steps"],
                    "human_approval_rate": cal["human_approval_rate"],
                    "validator_pass_rate": cal["validator_pass_rate"],
                }
        except Exception as exc:
            board_warnings.append(f"Assigned person error for {pname}: {exc}")
            assigned_person = None
        is_running = bool(pending_run and f"-{pname}-" in pending_run)
        if is_running:
            agent_status = "WORKING"
        elif proj_info["goal_status"] == "proposed" and pname in proj_info["required_confirmers"] and pname not in confirmed_set:
            agent_status = "AWAITING_GOAL_CONFIRM"
        elif last_d is not None:
            agent_status = "DONE_LAST_STEP"
        else:
            agent_status = "STANDBY"
        roster_cards.append(
            {
                "name": pname,
                "role_type": pspec.role_type,
                "tools_mode": pspec.tools["mode"],
                "anonymized": bool(pspec.context_contract["anonymize_sources"]),
                "memory_mode": pspec.memory_policy["mode"],
                "status": agent_status,
                "assigned_person": assigned_person,
                "last_verdict": last_d.get("verdict") if last_d else None,
                "last_family": last_d.get("model_family") if last_d else (state.get("last_model_by_persona") or {}).get(pname),
                "last_isolation": last_d.get("isolation_mode") if last_d else None,
                "last_at": last_d.get("recorded_at") if last_d else None,
            }
        )

    # Optional Pareto archive runs
    archive_runs: list[dict[str, Any]] = []
    adb = sched.bb.team_dir / "eval_archive.db"
    if adb.is_file():
        try:
            arc = ParetoArchive(adb)
            archive_runs = arc.list_candidates()[-10:]
        except Exception:
            archive_runs = []

    recent_decisions = [
        {
            "decision_id": d["decision_id"],
            "persona": d["persona"],
            "person_id": d.get("person_id"),
            "person_display_name": d.get("person_display_name"),
            "role_type": d.get("role_type"),
            "protocol": d.get("protocol"),
            "verdict": d["verdict"],
            "model_family": d.get("model_family"),
            "isolation_mode": d.get("isolation_mode"),
            "recorded_at": d.get("recorded_at"),
            "human_resolution": (resolutions.get(d["decision_id"]) or {}).get("action"),
            "requires_human_confirm": bool(d.get("requires_human_confirm")),
        }
        for d in reversed(decisions[-16:])
    ]

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "workspace": str(sched.workspace_root),
        "work_dir": str(sched.work_dir),
        "team": sched.team.name,
        "state_status": state.get("status") or "IDLE",
        "active_route": state.get("active_route"),
        "pending_run_id": state.get("pending_run_id"),
        "rejected_rounds": int(state.get("rejected_rounds") or 0),
        "project": proj_info,
        "budget": budget,
        "roster": roster_cards,
        "inbox": inbox,
        "recent_decisions": recent_decisions,
        "archive_runs": archive_runs,
        "warnings": board_warnings,
    }


def _bar(value: float, total: float, width: int = 16) -> str:
    if total <= 0:
        return "[" + "-" * width + "]"
    ratio = max(0.0, min(1.0, value / total))
    filled = int(round(ratio * width))
    return "[" + "#" * filled + "." * (width - filled) + f"] {int(round(ratio * 100))}%"


def render_board_markdown(data: dict[str, Any]) -> str:
    """Render a clean Markdown Kanban board (auto-written to BOARD.md)."""
    p = data["project"]
    b = data["budget"]
    inb = data["inbox"]
    lines = [
        f"# Live Project Board — {p['name']}",
        "",
        f"> **Team:** `{data['team']}` | **State:** `{data['state_status']}` | **Goal Status:** `{p['goal_status']}` | **Updated:** `{data['generated_at']}`",
        "",
        "## 1. Goal & Acceptance Criteria",
        "",
        f"**Goal:** {p['goal_statement']}",
        "",
    ]
    if p["acceptance_criteria"]:
        for idx, ac in enumerate(p["acceptance_criteria"], 1):
            mark = "x" if p["goal_status"] == "achieved" else " "
            lines.append(f"- [{mark}] **AC{idx}:** {ac}")
    else:
        lines.append("- _(No acceptance criteria defined yet.)_")

    lines.extend(["", "## 2. Budget & Resource Meter", ""])
    if b.get("max_total_usd") is None:
        lines.append(
            f"- **Spend:** `${b['spent_usd']:.4f}` / unlimited {b['currency']}"
        )
    elif b.get("max_total_usd", 0) > 0 or p.get("has_project"):
        lines.append(
            f"- **Spend:** `${b['spent_usd']:.4f}` / `${b['max_total_usd']:.2f}` {b['currency']} `{_bar(b['spent_usd'], b['max_total_usd'])}`"
        )
    if b.get("max_total_tokens", 0) > 0:
        lines.append(
            f"- **All-In Tokens:** `{b['spent_tokens']:,}` / `{b['max_total_tokens']:,}` `{_bar(b['spent_tokens'], b['max_total_tokens'])}`"
        )
    lines.append(
        f"- **Iterations:** `{b['iterations']}` / `{b.get('max_iterations') or 'inf'}` | **Rejected Rounds:** `{data['rejected_rounds']}`"
    )

    lines.extend(
        [
            "",
            "## 3. Agent Roster Status",
            "",
            "| Persona | Assigned Person | Role | Mode | Isolation | Status | Last Verdict | Model |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for r in data["roster"]:
        iso = "blind-anon" if r["anonymized"] else "standard"
        ap = r.get("assigned_person")
        person_cell = f"{ap['display_name']} (`{ap['person_id']}` · {ap['scope']})" if ap else "-"
        lines.append(
            f"| `{r['name']}` | {person_cell} | {r['role_type']} | {r['tools_mode']} | {iso} | **{r['status']}** | `{r['last_verdict'] or '-'}` | `{r['last_family'] or '-'}` |"
        )

    lines.extend(["", "## 4. Pending Human Approvals (HITL Inbox)", ""])
    if inb["total_actionable"] == 0 and not inb["pending_goal_confirmers"]:
        lines.append("_Nothing pending human approval._")
    else:
        if inb["pending_goal_confirmers"]:
            lines.append(f"- **Pending Goal Confirmers:** `{', '.join(inb['pending_goal_confirmers'])}`")
        for d in inb["pending_decisions"]:
            lines.append(f"- **[DECISION]** `{d['id']}` — `{d['persona']}` -> **{d['verdict']}** ({d.get('rationale', '')[:120]})")
        for m in inb["pending_memory_proposals"]:
            lines.append(f"- **[{m['kind'].upper()}]** `{m['id']}` — `{m['persona']}`: {m['summary'][:120]}")
        for q in inb.get("queued_approvals") or []:
            qid = q.get("decision_id") or q.get("id") or "queued"
            lines.append(f"- **[QUEUED:{q.get('type', 'hitl')}]** `{qid}` — {str(q.get('summary') or '')[:120]}")

    lines.extend(["", "## 5. Recent Decisions Timeline", ""])
    if not data["recent_decisions"]:
        lines.append("_No decisions recorded yet._")
    else:
        for d in data["recent_decisions"][:10]:
            hr = f" (human: {d['human_resolution']})" if d.get("human_resolution") else ""
            lines.append(
                f"- `{d['decision_id']}` | **{d['persona']}** (`{d['protocol']}`) -> `{d['verdict']}`{hr} @ `{d['recorded_at']}`"
            )
    return "\n".join(lines).strip() + "\n"


def write_board_markdown(sched: TaskScheduler) -> Path:
    data = collect_board_data(sched)
    out = sched.work_dir / "BOARD.md"
    out.write_text(render_board_markdown(data), encoding="utf-8")
    return out


def render_board_terminal(data: dict[str, Any]) -> str:
    """Compact, readable terminal Kanban summary for `porg board` / `porg board --watch`."""
    p = data["project"]
    b = data["budget"]
    inb = data["inbox"]
    sep = "=" * 72
    budget_str = (
        f"${b['spent_usd']:.4f}/unlimited {b['currency']}"
        if b.get("max_total_usd") is None
        else f"${b['spent_usd']:.4f}/${b['max_total_usd']:.2f} {b['currency']} {_bar(b['spent_usd'], b['max_total_usd'], 12)}"
    )
    lines = [
        sep,
        f"PERSONA-ORG LIVE BOARD  |  {p['name']}",
        f"Team: {data['team']}  |  State: {data['state_status']}  |  Goal: {p['goal_status']}",
        sep,
        f"Goal:   {p['goal_statement'][:180]}",
        f"Budget: {budget_str}"
        f"  |  Tokens: {b['spent_tokens']:,}  |  Iter: {b['iterations']}/{b.get('max_iterations') or '-'}",
        "-" * 72,
        "AGENTS:",
    ]
    for r in data["roster"]:
        blind = " [BLIND]" if r["anonymized"] else ""
        ap = r.get("assigned_person")
        who = f" -> {ap['display_name']} ({ap['person_id']})" if ap else ""
        lines.append(
            f"  - {r['name']:<20} ({r['role_type']:<7}){blind:<8} | {r['status']:<21} | last={r['last_verdict'] or '-'}{who}"
        )
    lines.append("-" * 72)
    lines.append(f"HITL INBOX ({inb['total_actionable']} pending):")
    if inb["pending_goal_confirmers"]:
        lines.append(f"  * Waiting for goal confirmation: {', '.join(inb['pending_goal_confirmers'])}")
    if not inb["pending_decisions"] and not inb["pending_memory_proposals"] and not (inb.get("queued_approvals") or []):
        lines.append("  (empty)")
    for d in inb["pending_decisions"]:
        lines.append(f"  ! [DECISION] {d['id']} {d['persona']} -> {d['verdict']}")
    for m in inb["pending_memory_proposals"]:
        lines.append(f"  ! [{m['kind'].upper()}] {m['id']} {m['persona']}: {m['summary'][:70]}")
    for q in inb.get("queued_approvals") or []:
        qid = q.get("decision_id") or q.get("id") or "queued"
        lines.append(f"  ! [QUEUED:{q.get('type', 'hitl')}] {qid}: {str(q.get('summary') or '')[:70]}")
    lines.append("-" * 72)
    lines.append("RECENT DECISIONS:")
    if not data["recent_decisions"]:
        lines.append("  (none yet)")
    for d in data["recent_decisions"][:6]:
        lines.append(
            f"  * {d['decision_id']} | {d['persona']:<19} | {d['protocol']:<17} -> {d['verdict']}"
        )
    lines.append(sep)
    return "\n".join(lines)


def render_board_html(initial_data: dict[str, Any], *, csrf_token: str = "", enable_chat: bool = False) -> str:
    """Render a tactile Looseleaf Paper-and-Ink live Kanban web dashboard (zero third-party runtime deps)."""
    title = html.escape(str(initial_data["project"]["name"]))
    boot_json = json.dumps(initial_data, ensure_ascii=False).replace("</", "<\\/")
    csrf_json = json.dumps(csrf_token)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>persona-org Board — {title}</title>
  <style>
    :root {{
      --sage: #A5C0B4;
      --paper: #F6F1E6;
      --paper-hi: #FCFAF4;
      --ink: #1E2421;
      --ink-body: #3F4944;
      --terracotta: #D96F3C;
      --terracotta-hi: #C25B2B;
      --blue: #2A5CA8;
      --forest: #3B6E4B;
      --forest-wash: #E8F2EA;
      --red: #C44536;
      --red-wash: #FDF1EF;
      --chalk: #1F2623;
      --shadow: 0 10px 26px rgba(26, 42, 35, 0.16);
      --mono: "IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      --sans: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      min-height: 100%;
      color: var(--ink);
      font-family: var(--sans);
      background-color: var(--sage);
      background-image:
        radial-gradient(rgba(30, 36, 33, 0.08) 1px, transparent 1px),
        radial-gradient(rgba(255, 255, 255, 0.18) 1px, transparent 1px);
      background-size: 20px 20px;
      background-position: 0 0, 10px 10px;
      overflow-x: hidden;
    }}
    .wrap {{
      max-width: 1280px;
      margin: 0 auto;
      padding: 20px 16px 48px;
    }}
    .topbar {{
      background: var(--paper-hi);
      border: 1.6px solid var(--ink);
      box-shadow: var(--shadow);
      padding: 14px 18px;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      margin-bottom: 20px;
    }}
    .brand {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px 10px;
      min-width: 0;
      flex: 1 1 320px;
    }}
    .brand h1 {{
      margin: 0;
      font-size: 1.2rem;
      line-height: 1.25;
      letter-spacing: -0.01em;
      overflow-wrap: anywhere;
    }}
    .stamp {{
      font-family: var(--mono);
      font-size: 0.72rem;
      font-weight: 700;
      text-transform: uppercase;
      padding: 3px 8px;
      border: 1.4px solid var(--ink);
      background: var(--forest-wash);
      color: var(--forest);
      white-space: nowrap;
    }}
    .stamp.warn {{
      background: var(--red-wash);
      color: var(--red);
      border-color: var(--red);
    }}
    .controls {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
      min-width: 0;
      max-width: 100%;
    }}
    .btn {{
      font-family: var(--mono);
      font-size: 0.78rem;
      font-weight: 700;
      padding: 7px 12px;
      border: 1.6px solid var(--ink);
      background: var(--paper);
      color: var(--ink);
      box-shadow: 2.5px 2.5px 0 var(--ink);
      cursor: pointer;
    }}
    .btn.primary {{
      background: var(--terracotta);
      color: #fff;
    }}
    .btn.primary:hover {{ background: var(--terracotta-hi); }}
    .btn:active {{ transform: translate(1.5px, 1.5px); box-shadow: 1px 1px 0 var(--ink); }}
    .section-title {{
      margin: 18px 0 10px;
      font-size: 0.88rem;
      font-family: var(--mono);
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--ink);
    }}
    .grid-top {{
      display: grid;
      grid-template-columns: 1.6fr 1fr;
      gap: 16px;
      margin-bottom: 16px;
    }}
    .kanban {{
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 16px;
      align-items: start;
    }}
    .sheet {{
      background: var(--paper);
      border: 1.6px solid var(--ink);
      box-shadow: var(--shadow);
      padding: 16px;
      min-width: 0;
    }}
    .sheet.ruled {{
      background: var(--paper-hi);
      border-top: 4px solid var(--red);
    }}
    .sheet h2 {{
      margin: 0 0 10px;
      font-size: 0.96rem;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      border-bottom: 1.2px dashed rgba(30, 36, 33, 0.35);
      padding-bottom: 6px;
    }}
    .goal-text {{
      margin: 0 0 10px;
      color: var(--ink-body);
      font-size: 0.92rem;
      line-height: 1.5;
      overflow-wrap: anywhere;
    }}
    .ac-list {{
      margin: 0;
      padding-left: 18px;
      color: var(--ink-body);
      font-size: 0.84rem;
      line-height: 1.45;
    }}
    .ac-list li {{ margin-bottom: 5px; overflow-wrap: anywhere; }}
    .meter-row {{
      margin-bottom: 10px;
      font-family: var(--mono);
      font-size: 0.8rem;
    }}
    .meter-label {{
      display: flex;
      justify-content: space-between;
      gap: 8px;
      margin-bottom: 4px;
      font-variant-numeric: tabular-nums;
    }}
    .meter-track {{
      height: 10px;
      border: 1.4px solid var(--ink);
      background: var(--paper-hi);
    }}
    .meter-fill {{
      height: 100%;
      background: var(--forest);
      width: 0%;
      transition: width 0.25s ease;
    }}
    .card {{
      background: var(--paper-hi);
      border: 1.4px solid var(--ink);
      padding: 10px 12px;
      margin-bottom: 10px;
      min-width: 0;
    }}
    .card.hitl {{
      background: var(--red-wash);
      border-color: var(--red);
    }}
    .card-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 6px;
      margin-bottom: 5px;
      flex-wrap: wrap;
    }}
    .card-title {{
      font-family: var(--mono);
      font-weight: 700;
      font-size: 0.82rem;
      color: var(--ink);
      overflow-wrap: anywhere;
    }}
    .pill {{
      font-family: var(--mono);
      font-size: 0.7rem;
      padding: 2px 6px;
      border: 1.2px solid var(--ink);
      background: var(--paper);
      white-space: nowrap;
    }}
    .pill.blind {{ color: var(--blue); border-color: var(--blue); }}
    .pill.ok {{ color: var(--forest); border-color: var(--forest); background: var(--forest-wash); }}
    .pill.alert {{ color: var(--red); border-color: var(--red); background: var(--red-wash); }}
    .meta {{
      font-family: var(--mono);
      font-size: 0.75rem;
      color: var(--ink-body);
      line-height: 1.4;
      white-space: pre-wrap;
      word-break: break-word;
    }}
    .empty {{
      font-family: var(--mono);
      font-size: 0.8rem;
      color: var(--ink-body);
      padding: 10px 0;
      font-style: italic;
    }}
    .footer {{
      margin-top: 24px;
      font-family: var(--mono);
      font-size: 0.74rem;
      color: var(--ink);
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 8px;
    }}
    .footer span {{
      min-width: 0;
      overflow-wrap: anywhere;
    }}
    .status-banner {{
      display: none;
      margin-bottom: 14px;
      padding: 10px 14px;
      border: 1.6px solid var(--red);
      background: var(--red-wash);
      color: var(--red);
      font-family: var(--mono);
      font-size: 0.8rem;
    }}
    .chat-sheet {{
      background: var(--paper-hi);
      border: 1.6px solid var(--ink);
      border-top: 4px solid var(--terracotta);
      box-shadow: var(--shadow);
      padding: 16px;
      margin-bottom: 18px;
      min-width: 0;
    }}
    .chat-header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      border-bottom: 1.2px dashed rgba(30, 36, 33, 0.35);
      padding-bottom: 8px;
      margin-bottom: 10px;
    }}
    .chat-header h2 {{
      margin: 0;
      font-size: 0.98rem;
      border: none;
      padding: 0;
    }}
    .chip-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 10px;
    }}
    .chip {{
      font-family: var(--mono);
      font-size: 0.74rem;
      font-weight: 700;
      padding: 5px 9px;
      border: 1.4px solid var(--ink);
      background: var(--paper);
      color: var(--ink);
      cursor: pointer;
    }}
    .chip.active {{
      background: var(--terracotta);
      color: #fff;
      box-shadow: 2px 2px 0 var(--ink);
    }}
    .chip.blind-chip {{
      border-color: var(--blue);
      color: var(--blue);
    }}
    .chip.blind-chip.active {{
      background: var(--blue);
      color: #fff;
    }}
    .chat-log {{
      max-height: 360px;
      overflow-y: auto;
      background: var(--paper);
      border: 1.4px solid var(--ink);
      padding: 10px 12px;
      margin-bottom: 10px;
      min-width: 0;
    }}
    .msg {{
      padding: 9px 11px;
      margin-bottom: 9px;
      border: 1.2px solid rgba(30, 36, 33, 0.35);
      background: var(--paper-hi);
      min-width: 0;
    }}
    .msg.user {{
      background: var(--forest-wash);
      border-color: var(--forest);
    }}
    .msg.gate {{
      background: var(--chalk);
      color: #F6F1E6;
      border-color: var(--ink);
    }}
    .msg-head {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 6px;
      font-family: var(--mono);
      font-size: 0.73rem;
      margin-bottom: 4px;
    }}
    .msg-body {{
      font-size: 0.88rem;
      line-height: 1.5;
      white-space: pre-wrap;
      word-break: break-word;
      overflow-wrap: anywhere;
    }}
    .msg.gate .msg-body {{
      font-family: var(--mono);
      font-size: 0.78rem;
    }}
    .chat-composer {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: stretch;
    }}
    .chat-input {{
      flex: 1 1 260px;
      min-width: 0;
      min-height: 44px;
      max-height: 140px;
      padding: 9px 11px;
      font-family: var(--sans);
      font-size: 0.9rem;
      color: var(--ink);
      background: var(--paper);
      border: 1.6px solid var(--ink);
      resize: vertical;
    }}
    .chat-select {{
      font-family: var(--mono);
      font-size: 0.76rem;
      padding: 6px 8px;
      border: 1.4px solid var(--ink);
      background: var(--paper);
      color: var(--ink);
    }}
    .chat-tools {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }}
    @media (max-width: 960px) {{
      .grid-top {{ grid-template-columns: 1fr; }}
      .kanban {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="topbar">
      <div class="brand">
        <h1 id="proj-title">{title}</h1>
        <span id="state-badge" class="stamp">IDLE</span>
        <span id="goal-badge" class="stamp">PROPOSED</span>
      </div>
      <div class="controls">
        <span id="updated-at" class="meta">live</span>
        <button class="btn" id="btn-refresh" type="button">Refresh</button>
        <button class="btn primary" id="btn-approve-all" type="button" style="display:none;">Approve Pending HITL</button>
      </div>
    </header>

    <div id="status-banner" class="status-banner" role="alert"></div>

    <section style="display:{'block' if enable_chat else 'none'}" class="chat-sheet" aria-label="Direct Team Meeting Room">
      <div class="chat-header">
        <h2>Team chat</h2>
        <span class="meta">Sends context to your selected CLI. Provider charges may apply.</span>
        <div class="chat-tools">
          <label class="meta" for="chat-provider">Provider:</label>
          <select id="chat-provider" class="chat-select">
            <option value="auto">auto (claude/codex)</option>
            <option value="claude">claude</option>
            <option value="codex">codex (openai)</option>
          </select>
        </div>
      </div>
      <div id="chat-chips" class="chip-bar"></div>
      <div id="chat-log" class="chat-log">
        <div class="empty">Select a teammate chip above (or type @role / @all) to talk directly to your Team.</div>
      </div>
      <div class="chat-composer">
        <textarea id="chat-input" class="chat-input" rows="2" placeholder="Message your teammate directly (Enter to send, Shift+Enter for newline; prefix @role or @all)..."></textarea>
        <button class="btn primary" id="btn-send-chat" type="button">Send</button>
      </div>
    </section>

    <section class="grid-top">
      <article class="sheet">
        <h2><span>Goal &amp; Acceptance Criteria</span><span id="team-pill" class="pill">team</span></h2>
        <p id="goal-statement" class="goal-text"></p>
        <ol id="ac-list" class="ac-list"></ol>
      </article>

      <article class="sheet">
        <h2><span>Budget &amp; Safety Ledger</span><span id="iter-pill" class="pill">0/0</span></h2>
        <div class="meter-row">
          <div class="meter-label"><span>USD Spend</span><span id="usd-text">$0.00 / $0.00</span></div>
          <div class="meter-track"><div id="usd-bar" class="meter-fill"></div></div>
        </div>
        <div class="meter-row">
          <div class="meter-label"><span>All-In Tokens</span><span id="tok-text">0 / 0</span></div>
          <div class="meter-track"><div id="tok-bar" class="meter-fill"></div></div>
        </div>
        <div id="budget-extra" class="meta"></div>
      </article>
    </section>

    <div class="section-title">Live Multi-Agent Kanban</div>
    <section class="kanban">
      <div class="sheet">
        <h2><span>Agents Roster</span><span id="roster-count" class="pill">0</span></h2>
        <div id="col-roster"></div>
      </div>

      <div class="sheet ruled">
        <h2><span>Awaiting Human (HITL)</span><span id="hitl-count" class="pill alert">0</span></h2>
        <div id="col-hitl"></div>
      </div>

      <div class="sheet">
        <h2><span>Verified Decisions &amp; Archive</span><span id="dec-count" class="pill ok">0</span></h2>
        <div id="col-decisions"></div>
      </div>
    </section>

    <footer class="footer">
      <span>persona-org local live board (127.0.0.1 only, auto-refresh 2.5s)</span>
      <span id="workdir-foot"></span>
    </footer>
  </div>

  <script>
    const INITIAL_DATA = {boot_json};
    const CSRF_TOKEN = {csrf_json};

    function esc(s) {{
      return String(s ?? "").replace(/[&<>"']/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[c]));
    }}

    function pct(val, max) {{
      if (!max || max <= 0) return 0;
      return Math.max(0, Math.min(100, Math.round((val / max) * 100)));
    }}

    function render(d) {{
      const p = d.project || {{}};
      const b = d.budget || {{}};
      const inb = d.inbox || {{}};

      document.getElementById("proj-title").textContent = p.name || d.team;
      const sb = document.getElementById("state-badge");
      sb.textContent = d.state_status || "IDLE";
      sb.className = "stamp" + (d.state_status === "AWAITING_HUMAN_DECISION" || d.state_status === "CIRCUIT_BROKEN_PIVOT_REQUIRED" ? " warn" : "");

      const gb = document.getElementById("goal-badge");
      gb.textContent = "GOAL: " + (p.goal_status || "active");
      gb.className = "stamp" + (p.goal_status === "proposed" ? " warn" : "");

      document.getElementById("team-pill").textContent = d.team || "";
      document.getElementById("goal-statement").textContent = p.goal_statement || "";
      document.getElementById("updated-at").textContent = "synced " + (d.generated_at || "").slice(11, 19) + "Z";
      document.getElementById("workdir-foot").textContent = d.work_dir || "";

      const acEl = document.getElementById("ac-list");
      const acs = p.acceptance_criteria || [];
      acEl.innerHTML = acs.length
        ? acs.map(x => `<li>${{esc(x)}}</li>`).join("")
        : `<li class="empty">No acceptance criteria defined yet.</li>`;

      document.getElementById("iter-pill").textContent = `iter ${{b.iterations || 0}}/${{b.max_iterations || "-"}}`;
      const isUnlimitedUsd = (b.max_total_usd === null);
      document.getElementById("usd-text").textContent = isUnlimitedUsd
        ? `$${{Number(b.spent_usd || 0).toFixed(4)}} / unlimited ${{b.currency || "USD"}}`
        : `$${{Number(b.spent_usd || 0).toFixed(4)}} / $${{Number(b.max_total_usd || 0).toFixed(2)}} ${{b.currency || "USD"}}`;
      document.getElementById("usd-bar").style.width = isUnlimitedUsd ? "0%" : (pct(b.spent_usd, b.max_total_usd) + "%");
      document.getElementById("tok-text").textContent = `${{Number(b.spent_tokens || 0).toLocaleString()}} / ${{Number(b.max_total_tokens || 0).toLocaleString()}}`;
      document.getElementById("tok-bar").style.width = pct(b.spent_tokens, b.max_total_tokens) + "%";
      const isRsi = (p.domain === "rsi-benchmark") || ((d.archive_runs || []).length > 0);
      document.getElementById("budget-extra").textContent = isRsi
        ? `Inference: $${{Number(b.inference_usd || 0).toFixed(4)}} (${{Number(b.inference_tokens || 0).toLocaleString()}} tok) | RSI Search: $${{Number(b.rsi_search_usd || 0).toFixed(4)}} (${{Number(b.rsi_search_tokens || 0).toLocaleString()}} tok)`
        : (isUnlimitedUsd
          ? `Remaining: unlimited ${{b.currency || "USD"}} | Cached tokens: ${{Number(b.cached_tokens || 0).toLocaleString()}}`
          : `Remaining: $${{Number(b.remaining_usd ?? 0).toFixed(4)}} ${{b.currency || "USD"}} | Cached tokens: ${{Number(b.cached_tokens || 0).toLocaleString()}}`);
      if ((d.warnings || []).length) {{
        showBanner("Warnings: " + d.warnings.join(" | "));
      }}

      const roster = d.roster || [];
      document.getElementById("roster-count").textContent = String(roster.length);
      document.getElementById("col-roster").innerHTML = roster.map(r => {{
        const ap = r.assigned_person;
        const skText = ap && ap.skills && ap.skills.length ? ` | skills=${{esc(ap.skills.join(", "))}}` : "";
        const personLine = ap
          ? `<div class="meta" style="color:var(--blue);margin-bottom:3px;">Person: ${{esc(ap.display_name)}} (${{esc(ap.person_id)}} · ${{esc(ap.scope)}}) | steps=${{esc(ap.total_steps)}} · cards=${{esc(ap.active_cards)}}${{skText}}</div>`
          : "";
        return `
        <div class="card">
          <div class="card-head">
            <span class="card-title">${{esc(r.name)}}</span>
            <span>
              ${{r.anonymized ? '<span class="pill blind">BLIND</span> ' : ''}}
              <span class="pill ${{r.status === 'WORKING' ? 'alert' : 'ok'}}">${{esc(r.status)}}</span>
            </span>
          </div>
          ${{personLine}}
          <div class="meta">role=${{esc(r.role_type)}} | tools=${{esc(r.tools_mode)}} | family=${{esc(r.last_family || "-")}}
last_verdict=${{esc(r.last_verdict || "none")}}</div>
        </div>
      `;
      }}).join("");

      const pendingD = inb.pending_decisions || [];
      const pendingM = inb.pending_memory_proposals || [];
      const pendingG = inb.pending_goal_confirmers || [];
      const queuedA = inb.queued_approvals || [];
      const actionable = pendingD.length + pendingM.length + queuedA.length + (p.goal_status === "confirmed" ? 1 : 0);
      document.getElementById("hitl-count").textContent = String(actionable);
      const approveBtn = document.getElementById("btn-approve-all");
      approveBtn.style.display = actionable > 0 ? "inline-block" : "none";

      let hitlHtml = "";
      if (pendingG.length) {{
        hitlHtml += `<div class="card hitl"><div class="card-head"><span class="card-title">Goal Confirmation Pending</span><span class="pill alert">CONFIRM</span></div><div class="meta">Awaiting personas: ${{esc(pendingG.join(", "))}}</div></div>`;
      }}
      if (p.goal_status === "confirmed") {{
        hitlHtml += `<div class="card hitl"><div class="card-head"><span class="card-title">Goal Confirmed — Ready to Activate</span><span class="pill ok">ACTIVATE</span></div><div class="meta">Click Approve Pending HITL to move project to active.</div></div>`;
      }}
      for (const item of pendingD) {{
        hitlHtml += `<div class="card hitl"><div class="card-head"><span class="card-title">${{esc(item.id)}}</span><span class="pill alert">${{esc(item.verdict)}}</span></div><div class="meta">${{esc(item.persona)}}: ${{esc((item.rationale || "").slice(0, 220))}}</div></div>`;
      }}
      for (const m of pendingM) {{
        hitlHtml += `<div class="card hitl"><div class="card-head"><span class="card-title">${{esc(m.id)}}</span><span class="pill alert">${{esc(m.kind)}}</span></div><div class="meta">${{esc(m.persona)}}: ${{esc((m.summary || "").slice(0, 180))}}</div></div>`;
      }}
      for (const q of queuedA) {{
        hitlHtml += `<div class="card hitl"><div class="card-head"><span class="card-title">${{esc(q.decision_id || q.id || "queued")}}</span><span class="pill alert">${{esc(q.type || "QUEUED")}}</span></div><div class="meta">${{esc((q.summary || "").slice(0, 180))}}</div></div>`;
      }}
      if (!hitlHtml) {{
        hitlHtml = `<div class="empty">No pending human decisions. Agents are clear to proceed.</div>`;
      }}
      document.getElementById("col-hitl").innerHTML = hitlHtml;

      const decs = d.recent_decisions || [];
      const arch = d.archive_runs || [];
      document.getElementById("dec-count").textContent = String(decs.length + arch.length);
      let decHtml = decs.slice(0, 10).map(x => `
            <div class="card">
              <div class="card-head">
                <span class="card-title">${{esc(x.person_display_name ? `${{x.person_display_name}} (${{x.persona}})` : x.persona)}}</span>
                <span class="pill ok">${{esc(x.verdict)}}</span>
              </div>
              <div class="meta">${{esc(x.decision_id)}} | ${{esc(x.protocol)}} | ${{esc(x.model_family || "-")}}${{x.human_resolution ? " | human=" + esc(x.human_resolution) : ""}}</div>
            </div>
          `).join("");
      if (arch.length) {{
        decHtml += arch.slice(-4).reverse().map(a => `
            <div class="card">
              <div class="card-head">
                <span class="card-title">ARCHIVE: ${{esc(a.candidate_id || a.id || "run")}}</span>
                <span class="pill ok">score=${{esc(a.score ?? "-")}}</span>
              </div>
              <div class="meta">tokens=${{esc(a.all_in_tokens ?? "-")}} | cost=$${{esc(a.cost_usd ?? "-")}} | split=${{esc(a.split || "dev")}}</div>
            </div>
          `).join("");
      }}
      document.getElementById("col-decisions").innerHTML = decHtml
        || `<div class="empty">No verified decisions recorded yet. Run <code>porg start</code> or <code>porg go</code>.</div>`;
    }}

    function showBanner(msg) {{
      const el = document.getElementById("status-banner");
      if (!msg) {{
        el.style.display = "none";
        el.textContent = "";
      }} else {{
        el.style.display = "block";
        el.textContent = msg;
      }}
    }}

    async function refreshBoard() {{
      try {{
        const res = await fetch("/api/board", {{ cache: "no-store" }});
        if (!res.ok) throw new Error("HTTP " + res.status);
        showBanner("");
        render(await res.json());
      }} catch (e) {{
        showBanner("Live board sync failed: " + (e && e.message ? e.message : String(e)));
      }}
    }}

    let ACTIVE_TARGET = "auto";
    let CHAT_BUSY = false;

    function renderChatChips(targets) {{
      const el = document.getElementById("chat-chips");
      if (!targets || !targets.length) {{
        el.innerHTML = "";
        return;
      }}
      if (ACTIVE_TARGET === "auto") {{
        const pref = targets.find(t => t.role === "storyteller") || targets.find(t => t.role === "architect") || targets[0];
        if (pref) ACTIVE_TARGET = pref.role;
      }}
      const items = targets.map(t => {{
        const cls = "chip" + (t.blind ? " blind-chip" : "") + (ACTIVE_TARGET === t.role ? " active" : "");
        const tag = t.blind ? " [BLIND]" : "";
        return `<button type="button" class="${{cls}}" data-target="${{esc(t.role)}}">@${{esc(t.role)}} · ${{esc(t.person_id)}}${{tag}}</button>`;
      }});
      items.push(`<button type="button" class="chip${{ACTIVE_TARGET === "all" ? " active" : ""}}" data-target="all">@all (roundtable)</button>`);
      el.innerHTML = items.join("");
      el.querySelectorAll("button[data-target]").forEach(btn => {{
        btn.addEventListener("click", () => {{
          ACTIVE_TARGET = btn.getAttribute("data-target") || "auto";
          renderChatChips(targets);
          document.getElementById("chat-input").focus();
        }});
      }});
    }}

    function renderChatHistory(history) {{
      const el = document.getElementById("chat-log");
      if (!history || !history.length) {{
        el.innerHTML = `<div class="empty">No messages yet. Pick a teammate above (e.g. @architect, @storyteller, @all) and talk directly to your Team.</div>`;
        return;
      }}
      const atBottom = (el.scrollHeight - el.scrollTop - el.clientHeight) < 80;
      el.innerHTML = history.map(m => {{
        const k = m.kind || "agent";
        const who = m.display_name || m.sender || "agent";
        const sub = k === "user"
          ? `to ${{esc(m.target || "")}}`
          : (k === "gate"
            ? `${{esc(m.verdict || "")}}`
            : `@${{esc(m.role || "")}}${{m.blind ? " [BLIND]" : ""}} · ${{esc(m.provider || "")}} · ${{esc(m.elapsed_s ?? 0)}}s · $${{Number(m.cost_usd || 0).toFixed(4)}}`);
        const ts = String(m.timestamp || "").slice(11, 19);
        return `<div class="msg ${{esc(k)}}"><div class="msg-head"><strong>${{esc(who)}}</strong><span>${{sub}} ${{ts ? "· " + esc(ts) + "Z" : ""}}</span></div><div class="msg-body">${{esc(m.text || "")}}</div></div>`;
      }}).join("");
      if (atBottom) el.scrollTop = el.scrollHeight;
    }}

    async function refreshChat() {{
      if (!{json.dumps(enable_chat)}) return;
      try {{
        const res = await fetch("/api/chat", {{ cache: "no-store" }});
        if (!res.ok) return;
        const data = await res.json();
        renderChatChips(data.targets || []);
        renderChatHistory(data.history || []);
      }} catch (_e) {{}}
    }}

    async function sendChat(overrideMsg) {{
      if (CHAT_BUSY) return;
      const inputEl = document.getElementById("chat-input");
      const msg = (overrideMsg !== undefined ? overrideMsg : inputEl.value).trim();
      if (!msg) return;
      CHAT_BUSY = true;
      const sendBtn = document.getElementById("btn-send-chat");
      sendBtn.disabled = true;
      sendBtn.textContent = "Thinking...";
      if (overrideMsg === undefined) inputEl.value = "";
      try {{
        const res = await fetch("/api/chat", {{
          method: "POST",
          headers: {{
            "Content-Type": "application/json",
            "X-Persona-Org-CSRF": CSRF_TOKEN,
          }},
          body: JSON.stringify({{
            message: msg,
            target: ACTIVE_TARGET,
            provider: document.getElementById("chat-provider").value,
          }}),
        }});
        const payload = await res.json();
        if (!res.ok) {{
          throw new Error(payload.error || ("HTTP " + res.status));
        }}
        showBanner("");
        await refreshChat();
        await refreshBoard();
      }} catch (e) {{
        showBanner("Chat error: " + (e && e.message ? e.message : String(e)));
      }} finally {{
        CHAT_BUSY = false;
        sendBtn.disabled = false;
        sendBtn.textContent = "Send";
      }}
    }}

    document.getElementById("btn-send-chat").addEventListener("click", () => sendChat());
    document.getElementById("chat-input").addEventListener("keydown", (ev) => {{
      if (ev.key === "Enter" && !ev.shiftKey) {{
        ev.preventDefault();
        sendChat();
      }}
    }});
    document.getElementById("btn-refresh").addEventListener("click", () => {{ refreshBoard(); refreshChat(); }});
    document.getElementById("btn-approve-all").addEventListener("click", async () => {{
      try {{
        const res = await fetch("/api/approve", {{
          method: "POST",
          headers: {{
            "Content-Type": "application/json",
            "X-Persona-Org-CSRF": CSRF_TOKEN,
          }},
          body: JSON.stringify({{ approve_all: true }}),
        }});
        if (!res.ok) {{
          const err = await res.text();
          throw new Error(err || ("HTTP " + res.status));
        }}
        showBanner("");
        await refreshBoard();
      }} catch (e) {{
        showBanner("Approval failed: " + (e && e.message ? e.message : String(e)));
      }}
    }});

    render(INITIAL_DATA);
    refreshChat();
    setInterval(() => {{ refreshBoard(); if (!CHAT_BUSY) refreshChat(); }}, 2500);
  </script>
</body>
</html>
"""


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_MAX_POST_BODY_BYTES = 65536


def serve_board_web(
    sched: TaskScheduler,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    allow_non_local: bool = False,
    chat_backend: Any | None = None,
    enable_chat: bool = False,
) -> ThreadingHTTPServer:
    """Create a CSRF-protected localhost live Kanban HTTP server for `porg board --web`."""
    if host not in _LOOPBACK_HOSTS and not allow_non_local:
        raise ValueError(
            f"Refusing to bind Web Kanban to non-loopback host {host!r} without allow_non_local=True"
        )
    enable_chat = (enable_chat or chat_backend is not None) and host in _LOOPBACK_HOSTS
    csrf_token = secrets.token_urlsafe(24)
    write_lock = threading.Lock()

    class BoardHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                # The client closed the tab while the response was in flight.
                return

        def _check_origin_and_csrf(self) -> str | None:
            token = (self.headers.get("X-Persona-Org-CSRF") or "").strip()
            if not token or not secrets.compare_digest(token, csrf_token):
                return "Missing or invalid X-Persona-Org-CSRF token"
            ctype = (self.headers.get("Content-Type") or "").lower()
            if "application/json" not in ctype:
                return "Content-Type must be application/json"
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                parsed = urlparse(origin)
                if parsed.hostname not in _LOOPBACK_HOSTS:
                    return f"Rejected cross-origin request from {origin!r}"
            host_hdr = (self.headers.get("Host") or "").strip()
            if host_hdr:
                h_only = urlparse(f"//{host_hdr}").hostname or ""
                if host in _LOOPBACK_HOSTS and h_only not in _LOOPBACK_HOSTS:
                    return f"Rejected non-loopback Host header {host_hdr!r}"
            return None

        def do_GET(self) -> None:
            if enable_chat and urlparse("//" + self.headers.get("Host", "")).hostname not in _LOOPBACK_HOSTS:
                self.send_error(403)
                return
            if self.path in ("/", "/index.html"):
                data = collect_board_data(sched)
                html_doc = render_board_html(data, csrf_token=csrf_token, enable_chat=enable_chat).encode("utf-8")
                self._send(200, html_doc, "text/html; charset=utf-8")
                return
            if self.path == "/api/board":
                data = collect_board_data(sched)
                self._send(200, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json")
                return
            if enable_chat and self.path == "/api/chat":
                from .team_chat import list_chat_targets, read_chat_history
                payload = {
                    "targets": list_chat_targets(sched),
                    "gates": sorted((getattr(sched.team, "gates", None) or {}).keys()),
                    "history": read_chat_history(sched, limit=60),
                }
                self._send(200, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json")
                return
            self._send(404, b'{"error":"not found"}', "application/json")

        def do_POST(self) -> None:
            if enable_chat and self.path == "/api/chat":
                auth_err = self._check_origin_and_csrf()
                if auth_err:
                    self._send(403, json.dumps({"error": auth_err}).encode("utf-8"), "application/json")
                    return
                try:
                    raw_len = self.headers.get("Content-Length")
                    length = int(raw_len) if raw_len is not None else 0
                    if length <= 0 or length > _MAX_POST_BODY_BYTES:
                        raise ValueError(f"POST /api/chat requires JSON payload (1..{_MAX_POST_BODY_BYTES} bytes)")
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    if not isinstance(body, dict):
                        raise ValueError("JSON body must be an object")
                    msg = str(body.get("message") or "").strip()
                    if not msg:
                        raise ValueError("message must be non-empty")
                    if msg.split()[0] == "/gate" or body.get("allow_write"):
                        raise ValueError("Browser chat only supports consultations")
                    from .team_chat import send_team_message
                    res = send_team_message(
                        sched,
                        msg,
                        target=str(body.get("target") or "auto"),
                        provider=str(body.get("provider") or "auto"),
                        model=str(body.get("model") or "") or None,
                        backend=chat_backend,
                    )
                    self._send(200, json.dumps(res, ensure_ascii=False).encode("utf-8"), "application/json")
                except Exception as exc:
                    self._send(
                        400,
                        json.dumps({"error": str(exc), "type": type(exc).__name__}).encode("utf-8"),
                        "application/json",
                    )
                return
            if self.path == "/api/approve":
                auth_err = self._check_origin_and_csrf()
                if auth_err:
                    self._send(403, json.dumps({"error": auth_err}).encode("utf-8"), "application/json")
                    return
                try:
                    raw_len = self.headers.get("Content-Length")
                    length = int(raw_len) if raw_len is not None else 0
                    if length <= 0 or length > _MAX_POST_BODY_BYTES:
                        raise ValueError(
                            f"POST /api/approve requires explicit JSON payload (1..{_MAX_POST_BODY_BYTES} bytes)"
                        )
                    raw_body = self.rfile.read(length)
                    body = json.loads(raw_body.decode("utf-8"))
                    if not isinstance(body, dict):
                        raise ValueError("JSON body must be an object")
                    item_id = body.get("item_id")
                    approve_all = body.get("approve_all") is True
                    if not item_id and not approve_all:
                        raise ValueError("Specify `item_id` or explicit `approve_all: true`")
                    with write_lock:
                        res = approve_inbox_items(
                            sched,
                            item_id=str(item_id) if item_id else None,
                            approve_all=approve_all and not bool(item_id),
                            note=str(body.get("note") or "Approved via porg web board"),
                        )
                        write_board_markdown(sched)
                    self._send(200, json.dumps(res, ensure_ascii=False).encode("utf-8"), "application/json")
                except Exception as exc:
                    self._send(
                        400,
                        json.dumps({"error": str(exc), "type": type(exc).__name__}).encode("utf-8"),
                        "application/json",
                    )
                return
            self._send(404, b'{"error":"not found"}', "application/json")

    srv = ThreadingHTTPServer((host, port), BoardHandler)
    srv.csrf_token = csrf_token  # type: ignore[attr-defined]
    return srv


def watch_board_terminal(sched: TaskScheduler, *, interval_sec: float = 2.0) -> None:
    """Continuously redraw the live terminal board until Ctrl-C."""
    try:
        while True:
            data = collect_board_data(sched)
            print("\033[2J\033[H" + render_board_terminal(data), flush=True)
            time.sleep(interval_sec)
    except KeyboardInterrupt:
        return
