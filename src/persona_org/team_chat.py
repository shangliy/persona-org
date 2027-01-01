"""Team conversations using each role's context bundle and local chat history."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable
import uuid

from .scheduler import TaskScheduler

ChatBackendFn = Callable[[str, dict[str, Any]], dict[str, Any]]

_MENTION_RE = re.compile(r"^\s*@([a-zA-Z0-9_-]+)\s+(.*)$", re.S)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def chat_history_path(sched: TaskScheduler) -> Path:
    return sched.bb.team_dir / "chat_history.jsonl"


def read_chat_history(sched: TaskScheduler, *, limit: int = 50) -> list[dict[str, Any]]:
    p = chat_history_path(sched)
    if p.is_symlink() or not p.is_file():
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
        except json.JSONDecodeError:
            continue
    return rows[-limit:] if limit > 0 else rows


def append_chat_entry(sched: TaskScheduler, entry: dict[str, Any]) -> dict[str, Any]:
    sched.bb.ensure_dirs(sched.team.roster)
    p = chat_history_path(sched)
    rec = {
        "id": entry.get("id") or f"msg-{uuid.uuid4().hex[:10]}",
        "timestamp": entry.get("timestamp") or _now_iso(),
        **entry,
    }
    if p.is_symlink():
        raise ValueError("Chat history cannot be a symlink")
    fd = os.open(p, os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def list_chat_targets(sched: TaskScheduler) -> list[dict[str, Any]]:
    """Return structured teammate metadata for UI chips and CLI `/roles`."""
    out: list[dict[str, Any]] = []
    for role in sched.team.roster:
        pspec = sched.personas[role]
        person = sched.resolve_person_for_role(role)
        out.append(
            {
                "role": role,
                "person_id": person.spec.person_id if person else role,
                "display_name": person.spec.display_name if person else role,
                "role_type": pspec.role_type,
                "blind": bool(pspec.context_contract.get("anonymize_sources")),
                "write": pspec.tools.get("mode") in ("workspace_write", "sandbox_exec"),
                "skills": list(person.spec.skills) if person else list(pspec.skills),
            }
        )
    return out


def default_chat_role(sched: TaskScheduler) -> str:
    """Pick the most helpful default conversational teammate (storyteller -> architect/advisor -> first role)."""
    for pref in ("storyteller", "architect", "principal_architect", "professor", "advisor"):
        if pref in sched.personas:
            return pref
    for role in sched.team.roster:
        if not sched.personas[role].context_contract.get("anonymize_sources"):
            return role
    return sched.team.roster[0]


def resolve_target_roles(
    sched: TaskScheduler,
    message: str,
    *,
    explicit_target: str | None = None,
) -> tuple[list[str], str]:
    """Parse optional leading `@target` mention and resolve to concrete roster role name(s) + cleaned message."""
    raw_msg = (message or "").strip()
    target_token = (explicit_target or "").strip()
    m = _MENTION_RE.match(raw_msg)
    if m:
        target_token = m.group(1).strip()
        raw_msg = m.group(2).strip()

    if not target_token or target_token.lower() in ("auto", "default"):
        return [default_chat_role(sched)], raw_msg

    tl = target_token.lower()
    if tl in ("all", "team", "everyone"):
        # Roundtable: all non-blind roles first, then blind roles (each isolated!)
        non_blind = [r for r in sched.team.roster if not sched.personas[r].context_contract.get("anonymize_sources")]
        blind = [r for r in sched.team.roster if sched.personas[r].context_contract.get("anonymize_sources")]
        return (non_blind + blind), raw_msg

    # Match exact role name, assigned person_id, or unambiguous prefix
    for role in sched.team.roster:
        if role.lower() == tl:
            return [role], raw_msg
        person = sched.resolve_person_for_role(role)
        if person and person.spec.person_id.lower() == tl:
            return [role], raw_msg
    matches = [
        role
        for role in sched.team.roster
        if role.lower().startswith(tl)
        or (
            (p := sched.resolve_person_for_role(role)) is not None
            and p.spec.person_id.lower().startswith(tl)
        )
    ]
    if len(matches) == 1:
        return matches, raw_msg
    if len(matches) > 1:
        raise ValueError(f"Ambiguous teammate @{target_token}; matches: {matches}")
    valid_names = [
        f"@{r}" + (f" (@{p.spec.person_id})" if (p := sched.resolve_person_for_role(r)) and p.spec.person_id != r else "")
        for r in sched.team.roster
    ]
    raise ValueError(f"Unknown teammate @{target_token}. Available: {', '.join(valid_names)}, @all")


def _default_cli_chat_backend(prompt: str, meta: dict[str, Any]) -> dict[str, Any]:
    """Consult a CLI in a fresh directory. Never grant chat turns workspace writes."""
    provider = meta["provider"]
    if provider == "auto":
        provider = next((p for p in ("claude", "codex") if shutil.which(p)), "")
    model = meta.get("model")
    if provider == "claude":
        cmd = ["claude", "-p", "--tools", "", "--max-turns", "1", "--no-session-persistence",
               "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--output-format", "json"]
    elif provider == "codex":
        cmd = ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "--json",
               "--sandbox", "read-only", "--ignore-user-config", "--disable", "shell_tool",
               "--web-search", "disabled", "--no-read-memories", "--no-subagents"]
    else:
        raise ValueError("Choose an installed chat CLI (claude or codex)")
    if model:
        cmd.extend(["--model", model])
    if provider == "codex":
        cmd.append("-")

    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="porg_chat_") as td:
        proc = subprocess.run(
            cmd, cwd=td, input=prompt, capture_output=True, text=True, timeout=meta["timeout_sec"]
        )
    if proc.returncode:
        raise RuntimeError(f"{provider} chat failed with exit code {proc.returncode}")
    cost = 0.0
    reply = ""
    usage = {}
    if provider == "claude":
        result = json.loads(proc.stdout)
        reply = result.get("result") or ""
        cost = float(result.get("total_cost_usd") or 0)
        usage = result.get("usage") or {}
    else:
        for line in proc.stdout.splitlines():
            if not line.startswith("{"):
                continue
            event = json.loads(line)
            item = event.get("item") or {}
            if event.get("type") == "item.completed" and item.get("type") == "agent_message":
                reply = item.get("text") or ""
            if event.get("type") == "turn.completed":
                usage = event.get("usage") or {}
    if not reply.strip():
        raise RuntimeError(f"{provider} returned no message")
    return {
        "reply": reply.strip(), "provider": provider, "model_id": model or provider,
        "tokens": sum(int(usage.get(key) or 0) for key in (
            "input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"
        )),
        "cost_usd": cost, "elapsed_s": round(time.monotonic() - start, 2),
    }


def _build_conversational_prompt(
    sched: TaskScheduler,
    role: str,
    user_message: str,
    *,
    recent_chat: list[dict[str, Any]],
) -> tuple[str, dict[str, Any]]:
    pspec = sched.personas[role]
    person = sched.resolve_person_for_role(role)
    is_blind = bool(pspec.context_contract.get("anonymize_sources"))

    # Compile a real context bundle through ContextAssembler to honor ALL slot permissions,
    # blind anonymization, progressive skill disclosure, and FTS5 Person battle-scar cards!
    bundle = sched.assembler.compile(
        pspec,
        task_route="direct_chat",
        task_prompt=user_message,
        domain=(sched.project.spec.domain if sched.project else "general"),
        person=person,
        project_id=(sched.project.spec.project_id if sched.project else None),
    )
    base_context = Path(bundle["prompt_path"]).read_text(encoding="utf-8")

    # Non-blind roles see recent team conversation for natural multi-turn continuity;
    # Blind critics NEVER see prior team chat history!
    history_block = ""
    if not is_blind and recent_chat:
        lines = []
        for item in recent_chat[-10:]:
            speaker = item.get("display_name") or item.get("sender") or "unknown"
            txt = str(item.get("text") or "").strip()
            if len(txt) > 600:
                txt = txt[:600] + "…"
            lines.append(f"- **{speaker}**: {txt}")
        history_block = "\n\n## Recent Team Conversation\n" + "\n".join(lines)

    display_name = person.spec.display_name if person else role
    direct_instructions = (
        "\n\n---\n"
        f"## DIRECT HUMAN-TO-TEAM CONVERSATION MODE\n"
        f"You are speaking **directly** to the human project owner as **{display_name}** (role: `{role}`, blind={is_blind}).\n"
        "This is a read-only consultation. Do not claim to have edited files.\n"
        "- Respond directly in clear, natural prose (match the user's language, e.g., Chinese if the user writes Chinese). "
        "Do NOT wrap your reply in a JSON envelope unless the user explicitly asks for JSON.\n"
        "- Ground every claim in the exact blackboard slots, files, receipts, and skills provided in your context above. "
        "Be brutally honest about gaps, blockers, and concrete next actions.\n"
        "- Keep your reply concise, structured, and immediately actionable.\n"
        + history_block
        + f"\n\n## User Message to @{role}\n{user_message}\n"
    )
    return base_context + direct_instructions, {
        "role": role,
        "person_id": person.spec.person_id if person else role,
        "display_name": display_name,
        "blind": is_blind,
        "bundle_run_id": bundle["run_id"],
        "included_slots": bundle.get("included_slots", []),
        "expanded_skills": bundle.get("expanded_skills", []),
        "work_dir": str(sched.work_dir),
    }


def send_team_message(
    sched: TaskScheduler,
    message: str,
    *,
    target: str | None = None,
    provider: str = "auto",
    model: str | None = None,
    timeout_sec: int = 120,
    backend: ChatBackendFn | None = None,
) -> dict[str, Any]:
    """Send a direct user message to one teammate (`@role`) or the whole team (`@all`), persist history, and return replies."""
    raw = (message or "").strip()
    if not raw:
        raise ValueError("Message cannot be empty")

    # Built-in slash command: `/gate [gate_name]` executes a declared deterministic Gate live!
    if raw.split()[0] == "/gate":
        parts = raw.split()
        gates = getattr(sched.team, "gates", None) or {}
        if not gates:
            raise ValueError("No deterministic Gate(...) declared in this team's org.py / TEAM.yaml")
        if len(parts) != 2:
            raise ValueError("Specify a gate name with /gate NAME")
        gname = parts[1]
        if gname not in gates:
            raise ValueError(f"Unknown gate {gname!r}. Available: {sorted(gates.keys())}")
        user_entry = append_chat_entry(
            sched,
            {"kind": "user", "sender": "user", "display_name": "You", "target": f"gate:{gname}", "text": raw},
        )
        rep = sched.run_gate(gname)
        tail = ((rep.get("cmd_result") or {}).get("output_tail") or "").strip()[-600:]
        summary_txt = (
            f"Gate `{gname}` -> **{rep['verdict']}** "
            f"(diff_bytes={rep.get('diff_bytes', 0)}, sha={str(rep.get('diff_sha256') or '')[:12]})\n"
            + (f"\n```\n{tail}\n```" if tail else "")
        )
        gate_entry = append_chat_entry(
            sched,
            {
                "kind": "gate",
                "sender": f"gate:{gname}",
                "role": f"gate:{gname}",
                "display_name": f"Gate: {gname}",
                "verdict": rep["verdict"],
                "text": summary_txt,
                "gate_report": rep,
            },
        )
        return {"user_message": user_entry, "replies": [gate_entry], "gate_report": rep}

    roles, clean_msg = resolve_target_roles(sched, raw, explicit_target=target)
    if not clean_msg:
        raise ValueError("Message text after @mention cannot be empty")

    recent = read_chat_history(sched, limit=20)
    user_entry = append_chat_entry(
        sched,
        {
            "kind": "user",
            "sender": "user",
            "display_name": "You",
            "target": "@all" if len(roles) > 1 else f"@{roles[0]}",
            "text": raw,
        },
    )

    run_fn = backend or _default_cli_chat_backend

    def _ask_one(role: str) -> dict[str, Any]:
        prompt_text, pmeta = _build_conversational_prompt(
            sched, role, clean_msg, recent_chat=recent
        )
        call_meta = {
            **pmeta,
            "provider": provider,
            "model": model or "",
            "allow_write": False,
            "timeout_sec": timeout_sec,
        }
        if sched.project:
            sched.project.check_budget()
        res = run_fn(prompt_text, call_meta)
        if sched.project:
            sched.project.record_spend(
                run_id=pmeta["bundle_run_id"], persona=role, provider=str(res.get("provider") or provider),
                input_tokens=int(res.get("tokens") or 0), cost_usd=float(res.get("cost_usd") or 0),
                category="direct_chat",
            )
        return {
            "kind": "agent",
            "sender": pmeta["person_id"],
            "role": role,
            "person_id": pmeta["person_id"],
            "display_name": pmeta["display_name"],
            "blind": pmeta["blind"],
            "text": str(res.get("reply") or "").strip(),
            "provider": str(res.get("provider") or provider),
            "model_id": str(res.get("model_id") or ""),
            "tokens": int(res.get("tokens") or 0),
            "cost_usd": float(res.get("cost_usd") or 0.0),
            "elapsed_s": float(res.get("elapsed_s") or 0.0),
            "included_slots": pmeta["included_slots"],
            "expanded_skills": pmeta["expanded_skills"],
        }

    if len(roles) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(roles))) as pool:
            raw_replies = list(pool.map(_ask_one, roles))
    else:
        raw_replies = [_ask_one(roles[0])]

    saved_replies = [append_chat_entry(sched, r) for r in raw_replies]
    return {"user_message": user_entry, "replies": saved_replies}


def run_chat_repl(
    sched: TaskScheduler,
    *,
    initial_role: str | None = None,
    provider: str = "auto",
    model: str | None = None,
) -> int:
    """Interactive terminal REPL (`porg chat`) to talk directly to your Team."""
    active_role = initial_role or default_chat_role(sched)
    if active_role not in sched.personas:
        roles, _ = resolve_target_roles(sched, f"@{active_role} ping")
        active_role = "all" if len(roles) > 1 else roles[0]

    proj_name = sched.project.spec.name if sched.project else sched.team.name
    targets = list_chat_targets(sched)
    print("=" * 72)
    print(f" persona-org Direct Team Chat — {proj_name}")
    print(f" Workspace: {sched.work_dir}")
    print(" Teammates:")
    for t in targets:
        b = " [BLIND]" if t["blind"] else ""
        print(f"   @{t['role']:<16} ({t['display_name']} / {t['person_id']}){b}")
    print("-" * 72)
    print(" Commands: @<role> <msg> | @all <msg> | /to <role> | /gate NAME | /history | /exit")
    print("=" * 72, flush=True)

    while True:
        try:
            line = input(f"\n[{sched.work_dir.name}] (@{active_role}) > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye.")
            return 0

        if not line:
            continue
        if line in ("/exit", "/quit", "exit", "quit"):
            print("Bye.")
            return 0
        if line == "/roles":
            for t in list_chat_targets(sched):
                print(f"  @{t['role']:<16} {t['display_name']} ({t['person_id']}) skills={t['skills']}")
            continue
        if line.startswith("/to "):
            nxt = line[4:].strip().lstrip("@")
            try:
                resolved, _ = resolve_target_roles(sched, f"@{nxt} hi")
                active_role = "all" if len(resolved) > 1 else resolved[0]
                print(f"Switched default teammate to @{active_role}")
            except Exception as exc:
                print(f"[error] {exc}")
            continue
        if line == "/history":
            for h in read_chat_history(sched, limit=15):
                print(f"[{str(h.get('timestamp',''))[11:19]}] {h.get('display_name') or h.get('sender')}: {h.get('text')}")
            continue

        try:
            res = send_team_message(
                sched,
                line,
                target=None if (line.startswith("@") or line.startswith("/gate")) else active_role,
                provider=provider,
                model=model,
            )
            for rep in res["replies"]:
                hdr = f"{rep.get('display_name')} (@{rep.get('role')})"
                meta = ""
                if rep.get("kind") == "agent":
                    meta = f"  [{rep.get('provider')}/{rep.get('model_id')} · {rep.get('elapsed_s', 0)}s · ${rep.get('cost_usd', 0):.4f}]"
                print(f"\n--- {hdr}{meta} ---")
                print(rep.get("text") or "(empty reply)", flush=True)
        except Exception as exc:
            print(f"[error] {exc}", file=sys.stderr, flush=True)
