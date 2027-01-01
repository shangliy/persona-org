"""Regression tests for direct Human-to-Team chat (`porg chat` + Web Meeting Room API)."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import urllib.request

import pytest

from persona_org.board import serve_board_web
from persona_org.org_dsl import compile_org_source
from persona_org.scheduler import TaskScheduler
from persona_org.team_chat import read_chat_history, resolve_target_roles, send_team_message


def _make_chat_workspace(tmp_path: Path) -> TaskScheduler:
    org_src = """
project = Project("Direct team chat test", project_id="chat-demo", domain="software-dev")
arch = Person("arch_demo", Persona.architect, name="Lead Architect")
eng = Person("eng_demo", Persona.engineer, name="Systems Builder", write=True)
rev = Person("rev_demo", Persona.blind_reviewer, name="Cold Auditor", blind=True, distinct_from=[eng])
spec_slot = Slot("spec", "SPEC.md", write=[arch], read=[arch, eng, rev])
notes_slot = Slot("secret_notes", "secret_notes.md", write=[arch, eng], read=[arch, eng], blind_hidden=True)
g = Gate("unit_gate", cmd="python3 -c 'print(\\\"GATE_OK_123\\\")'")
workflow = Loop(name="main", steps=[
    arch.verdict(reads=[spec_slot, notes_slot, "decisions"]),
    eng.evidence_rebuttal(reads=[spec_slot, notes_slot], must_modify=[spec_slot]),
    g.check(),
    rev.blind_review(reads=[spec_slot]),
])
"""
    compile_org_source(org_src, tmp_path, people_scope="local", force=True)
    (tmp_path / "secret_notes.md").write_text("TOP_SECRET_INTERNAL_NOTE_XYZ\n", encoding="utf-8")
    return TaskScheduler(tmp_path, workspace_root=tmp_path)


def test_direct_chat_routing_blind_isolation_and_live_gate(tmp_path: Path) -> None:
    sched = _make_chat_workspace(tmp_path)
    seen_prompts: dict[str, str] = {}

    def _mock_backend(prompt: str, meta: dict) -> dict:
        seen_prompts[meta["role"]] = prompt
        return {
            "reply": f"Reply from {meta['role']} (blind={meta['blind']})",
            "provider": "mock",
            "model_id": "mock-v1",
            "tokens": 42,
            "cost_usd": 0.001,
            "elapsed_s": 0.05,
        }

    # 1. Message non-blind architect first (persists to chat_history.jsonl)
    r1 = send_team_message(sched, "@architect SECRET_CHAT_LINE_777 explain current plan", backend=_mock_backend)
    assert r1["replies"][0]["role"] == "architect"
    assert "TOP_SECRET_INTERNAL_NOTE_XYZ" in seen_prompts["architect"]

    # 2. Message blind reviewer: MUST NOT see chat_history OR blind_hidden secret_notes.md!
    r2 = send_team_message(sched, "@rev_demo audit SPEC.md", backend=_mock_backend)
    assert r2["replies"][0]["role"] == "blind_reviewer"
    assert r2["replies"][0]["blind"] is True
    assert "SECRET_CHAT_LINE_777" not in seen_prompts["blind_reviewer"]
    assert "TOP_SECRET_INTERNAL_NOTE_XYZ" not in seen_prompts["blind_reviewer"]

    # 3. @all roundtable hits all 3 roles while still keeping blind_reviewer isolated
    seen_prompts.clear()
    r3 = send_team_message(sched, "@all status check", backend=_mock_backend)
    assert {x["role"] for x in r3["replies"]} == {"architect", "engineer", "blind_reviewer"}
    assert "SECRET_CHAT_LINE_777" in seen_prompts["engineer"]
    assert "SECRET_CHAT_LINE_777" not in seen_prompts["blind_reviewer"]

    # 4. /gate executes declared deterministic Gate live and logs into chat_history
    r4 = send_team_message(sched, "/gate unit_gate", backend=_mock_backend)
    assert r4["gate_report"]["verdict"] == "GATE_PASS"
    assert "GATE_OK_123" in r4["replies"][0]["text"]
    assert len(read_chat_history(sched)) >= 6


def test_web_meeting_room_api_and_csrf_protection(tmp_path: Path) -> None:
    sched = _make_chat_workspace(tmp_path)

    def _mock_backend(prompt: str, meta: dict) -> dict:
        return {"reply": f"Web reply from {meta['role']}", "provider": "mock", "model_id": "m1", "tokens": 10, "cost_usd": 0.0, "elapsed_s": 0.01}

    srv = serve_board_web(sched, host="127.0.0.1", port=0, chat_backend=_mock_backend)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        # GET /api/chat returns targets & gates
        with urllib.request.urlopen(f"{base}/api/chat", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert len(data["targets"]) == 3
        assert "unit_gate" in data["gates"]

        # POST /api/chat without CSRF MUST fail with 403
        req_bad = urllib.request.Request(
            f"{base}/api/chat",
            data=json.dumps({"message": "hi", "target": "architect"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as ei:
            urllib.request.urlopen(req_bad, timeout=5)
        assert ei.value.code == 403

        # POST /api/chat WITH CSRF succeeds and persists history
        req_ok = urllib.request.Request(
            f"{base}/api/chat",
            data=json.dumps({"message": "hello team", "target": "architect"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Persona-Org-CSRF": srv.csrf_token},
            method="POST",
        )
        with urllib.request.urlopen(req_ok, timeout=5) as resp:
            out = json.loads(resp.read().decode("utf-8"))
        assert out["replies"][0]["text"] == "Web reply from architect"
        for payload in [{"message": "/gate unit_gate"}, {"message": "edit", "allow_write": True}]:
            req_ok.data = json.dumps(payload).encode("utf-8")
            with pytest.raises(urllib.error.HTTPError) as denied:
                urllib.request.urlopen(req_ok, timeout=5)
            assert denied.value.code == 400
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("cli", ["claude", "codex"])
def test_cli_consultation_uses_temporary_directory_and_stdin(tmp_path, monkeypatch, cli):
    import subprocess
    from persona_org.team_chat import _default_cli_chat_backend

    def reply(argv, *, cwd, input, **kwargs):
        assert Path(cwd) != tmp_path and not list(Path(cwd).iterdir())
        assert input == "Please review" and input not in argv
        if cli == "claude":
            assert argv[argv.index("--tools") + 1] == ""
            answer = json.dumps({"result": "OK", "total_cost_usd": 0.01})
        else:
            assert argv[argv.index("--sandbox") + 1] == "read-only"
            assert "--ignore-user-config" in argv
            answer = json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "OK"}})
        return subprocess.CompletedProcess(argv, 0, stdout=answer)

    monkeypatch.setattr(subprocess, "run", reply)
    assert _default_cli_chat_backend("Please review", {"provider": cli, "timeout_sec": 5})["reply"] == "OK"


def test_regular_board_does_not_expose_chat(tmp_path):
    sched = _make_chat_workspace(tmp_path)
    srv = serve_board_web(sched, host="127.0.0.1", port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/chat"
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(url, timeout=5)
        assert exc.value.code == 404
    finally:
        srv.shutdown()
        srv.server_close()
