"""Tests for 1-command `porg start`, multi-host `setup-agent --all-hosts`, and live `porg board` (CLI, BOARD.md, Web Kanban)."""

from __future__ import annotations

import json
from pathlib import Path
import threading
from urllib.request import Request, urlopen

from persona_org import (
    TaskScheduler,
    collect_board_data,
    install_agent_skill,
    render_board_html,
    render_board_markdown,
    render_board_terminal,
    serve_board_web,
    start_project,
)
from persona_org.cli import main as cli_main


def test_start_project_scaffolds_paper_starters_and_board(tmp_path: Path) -> None:
    dest = tmp_path / "sigir-paper"
    res = start_project(
        "Write a SIGIR paper on verifiable retrieval-augmented decoding",
        dest=dest,
        budget_usd=18.0,
        auto_approve_criteria=False,
    )
    assert res["status"] == "AWAITING_CRITERIA_CONFIRMATION"
    assert res["template"] == "paper-iteration"
    assert (dest / "PROJECT.yaml").is_file()
    assert (dest / "IDEA.md").is_file()
    assert (dest / "paper" / "main.tex").is_file()
    assert (dest / "BOARD.md").is_file()
    board_md = (dest / "BOARD.md").read_text(encoding="utf-8")
    assert "Live Project Board" in board_md
    assert "verifiable retrieval-augmented decoding" in board_md


def test_start_project_yes_runs_dry_run_and_updates_board(tmp_path: Path) -> None:
    dest = tmp_path / "fastapi-auth"
    fixtures = {
        "blind_reviewer": {
            "verdict": "APPROVE",
            "severity": "none",
            "findings": [],
            "required_fixes": [],
        },
        "architect": {
            "verdict": "APPROVE_MERGE",
            "verified_defects": [],
            "dismissed_nitpicks": [],
            "action_plan": ["Merge after human confirmation"],
            "rationale": "All acceptance criteria satisfied with zero silent fallbacks.",
        },
    }
    res = start_project(
        "Build FastAPI JWT auth and per-user rate limiting",
        dest=dest,
        template="software-dev",
        auto_approve_criteria=True,
        rounds=1,
        dry_run_fixtures=fixtures,
    )
    assert res["status"] == "AWAITING_HUMAN_DECISION"
    assert (dest / "SPEC.md").is_file()
    assert (dest / "IDEA.md").is_file()
    board_md = (dest / "BOARD.md").read_text(encoding="utf-8")
    assert "AWAITING_HUMAN_DECISION" in board_md
    assert "APPROVE_MERGE" in board_md


def test_web_board_api_and_approve_flow(tmp_path: Path) -> None:
    dest = tmp_path / "web-board-demo"
    fixtures = {
        "blind_reviewer": {
            "verdict": "APPROVE",
            "severity": "none",
            "findings": [],
            "required_fixes": [],
        },
        "architect": {
            "verdict": "APPROVE_MERGE",
            "verified_defects": [],
            "dismissed_nitpicks": [],
            "action_plan": ["Merge after human confirmation"],
            "rationale": "Ready to ship after human confirmation.",
        },
    }
    start_project(
        "Build a zero-bloat CLI Kanban board with strict mobile responsive layout",
        dest=dest,
        template="software-dev",
        auto_approve_criteria=True,
        rounds=1,
        dry_run_fixtures=fixtures,
    )
    sched = TaskScheduler(dest, workspace_root=dest)
    data = collect_board_data(sched)
    assert data["state_status"] == "AWAITING_HUMAN_DECISION"
    assert len(data["inbox"]["pending_decisions"]) == 1
    assert "PERSONA-ORG LIVE BOARD" in render_board_terminal(data)
    assert "Live Project Board" in render_board_markdown(data)
    assert "Looseleaf" not in render_board_html(data) or "persona-org" in render_board_html(data)

    srv = serve_board_web(sched, host="127.0.0.1", port=0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 1. GET / returns HTML
        with urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
            assert r.status == 200
            html_body = r.read().decode("utf-8")
            assert "Live Multi-Agent Kanban" in html_body
            assert "APPROVE_MERGE" in html_body

        # 2. GET /api/board returns JSON snapshot
        with urlopen(f"http://127.0.0.1:{port}/api/board", timeout=5) as r:
            assert r.status == 200
            snap = json.loads(r.read().decode("utf-8"))
            assert snap["state_status"] == "AWAITING_HUMAN_DECISION"
            assert snap["inbox"]["total_actionable"] == 1

        # 3. POST /api/approve requires CSRF token + explicit approve_all: true
        csrf = getattr(srv, "csrf_token")
        req = Request(
            f"http://127.0.0.1:{port}/api/approve",
            data=json.dumps({"approve_all": True}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Persona-Org-CSRF": csrf,
            },
            method="POST",
        )
        with urlopen(req, timeout=5) as r:
            assert r.status == 200
            approved = json.loads(r.read().decode("utf-8"))
            assert approved["count"] >= 1

        with urlopen(f"http://127.0.0.1:{port}/api/board", timeout=5) as r:
            after = json.loads(r.read().decode("utf-8"))
            assert after["state_status"] == "IDLE"
            assert after["inbox"]["total_actionable"] == 0
            assert after["inbox"]["pending_goal_confirmers"] == []
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)


def test_setup_agent_all_hosts_installs_three_hosts(tmp_path: Path) -> None:
    res = install_agent_skill(all_hosts=True, home_dir=tmp_path, force=True)
    assert res["status"] == "installed"
    hosts = {h["host"]: Path(h["path"]) for h in res["installed_hosts"]}
    assert set(hosts.keys()) == {"antigravity", "claude-code", "codex"}
    for p in hosts.values():
        assert p.is_file()
        txt = p.read_text(encoding="utf-8")
        assert "porg start" in txt
        assert "porg board --web" in txt
    companions = {(c["host"], c["skill"]): Path(c["path"]) for c in res.get("installed_companion_skills", [])}
    for host in ("antigravity", "claude-code", "codex"):
        assert (host, "forge-person") in companions
        assert companions[(host, "forge-person")].is_file()


def test_cli_start_and_board_json(tmp_path: Path, capsys) -> None:
    dest = tmp_path / "cli-start-demo"
    rc = cli_main(["--json", "start", "Write a short video script on multi-agent systems", "--dir", str(dest)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["template"] == "content-creator"
    assert (dest / "script.md").is_file()
    assert (dest / "BOARD.md").is_file()

    rc2 = cli_main(["--workspace", str(dest), "--json", "board", "--write-md"])
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)
    assert out2["team"] == "content-creator"
    assert Path(out2["board_md"]).is_file()
