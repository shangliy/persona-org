"""End-to-end tests for 1-command `porg up` Mission Studio & Live Autonomous Dashboard."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

import pytest

from persona_org import (
    PeopleRegistry,
    prepare_mission,
    render_mission_studio_html,
    serve_mission_studio,
    verify_mission,
)
from persona_org.cli import main as cli_main


def _http_json(url: str, *, method: str = "GET", payload: dict | None = None, csrf: str | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if csrf is not None:
        headers["X-Porg-CSRF"] = csrf
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_mission_studio_html_js_syntax(tmp_path: Path) -> None:
    html = render_mission_studio_html(csrf_token="test-csrf-token")
    assert "1. Build Team" in html
    assert "2. Goal &amp; Blueprint" in html
    assert "3. Verify" in html
    assert "4. Live Dashboard" in html

    if shutil.which("node"):
        m = re.search(r"<script>(.*?)</script>", html, re.S)
        assert m is not None
        js_file = tmp_path / "studio.js"
        js_file.write_text(m.group(1), encoding="utf-8")
        proc = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True)
        assert proc.returncode == 0, f"Studio JS syntax error: {proc.stderr}"


def test_mission_studio_full_four_stage_http_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Isolated PERSONA_ORG_HOME + external source pool
    home_dir = tmp_path / "porg_home"
    (home_dir / "people").mkdir(parents=True)
    sk_dir = home_dir / "skills" / "anti-slop-check"
    sk_dir.mkdir(parents=True)
    (sk_dir / "SKILL.md").write_text(
        "---\nname: anti-slop-check\ndescription: Remove hollow buzzwords.\n---\n\nCheck concrete proof points.\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))

    # External pool to test /api/team/pull
    ext_pool = tmp_path / "ext_pool"
    ext_reg = PeopleRegistry(global_dir=ext_pool / "people")
    ext_reg.create(
        "buyer_ext",
        persona="skeptical_buyer",
        display_name="External Cold Buyer",
        traits=["Demand concrete numbers before believing launch copy."],
        scope="global",
    )

    dry_fixtures = {
        "skeptical_buyer": {
            "verdict": "APPROVE",
            "severity": "none",
            "findings": ["Benchmarks and claims verified."],
            "required_fixes": [],
        },
        "brand_strategist": {
            "verdict": "READY_TO_PUBLISH",
            "verified_defects": [],
            "action_plan": ["Publish launch post."],
            "rationale": "All blind buyer checks passed.",
        },
        "gtm_operator": {
            "verdict": "REVISION_READY",
            "changes_made": ["Refined draft.md"],
            "verification_summary": "Checked concrete proof points.",
        },
    }

    srv = serve_mission_studio(
        initial_idea="Polish launch post for persona-org without hype",
        domain="gtm-brand",
        dry_run_fixtures=dry_fixtures,
        host="127.0.0.1",
        port=0,
    )
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    csrf = srv.csrf_token  # type: ignore[attr-defined]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 0. Security: POST without CSRF rejected with 403
        code, err = _http_json(
            f"{base}/api/team/create",
            method="POST",
            payload={"person_id": "gtm_nova", "persona": "gtm_operator"},
        )
        assert code == 403
        assert "CSRF" in err["error"]

        # 1. Stage 1: Create, Equip, and Pull team members
        code, created = _http_json(
            f"{base}/api/team/create",
            method="POST",
            csrf=csrf,
            payload={
                "person_id": "gtm_nova",
                "persona": "gtm_operator",
                "display_name": "Nova GTM Writer",
                "traits": ["Lead with concrete benchmarks."],
            },
        )
        assert code == 200 and created["person_id"] == "gtm_nova"

        code, eq = _http_json(
            f"{base}/api/team/equip",
            method="POST",
            csrf=csrf,
            payload={"person_id": "gtm_nova", "skill_name": "anti-slop-check"},
        )
        assert code == 200 and "anti-slop-check" in eq["skills"]

        code, pulled = _http_json(
            f"{base}/api/team/pull",
            method="POST",
            csrf=csrf,
            payload={"source": f"{ext_pool}:buyer_ext"},
        )
        assert code == 200 and pulled["person_id"] == "buyer_ext"

        # 2. Stage 2: Synthesize & Compile blueprint org.py
        code, syn = _http_json(
            f"{base}/api/blueprint/synthesize",
            method="POST",
            csrf=csrf,
            payload={
                "goal": "Polish launch post for persona-org without hype",
                "domain": "gtm-brand",
                "budget_usd": 12.0,
                "max_rounds": 2,
                "gate_cmd": "",
                "role_overrides": {"builder": "gtm_nova", "critic": "buyer_ext"},
            },
        )
        assert code == 200
        assert "'gtm_nova'" in syn["org_py"]
        assert "'buyer_ext'" in syn["org_py"]

        proj_dir = tmp_path / "launch_mission"
        code, comp = _http_json(
            f"{base}/api/blueprint/compile",
            method="POST",
            csrf=csrf,
            payload={
                "goal": "Polish launch post for persona-org without hype",
                "domain": "gtm-brand",
                "dest": str(proj_dir),
                "budget_usd": 12.0,
                "max_rounds": 2,
                "org_py": syn["org_py"],
                "acceptance_criteria": ["Zero buzzwords", "Concrete metrics included"],
            },
        )
        assert code == 200
        assert comp["verification"]["ok"] is True
        assert (proj_dir / "org.py").is_file()
        assert (proj_dir / "PROJECT.yaml").is_file()

        # 3. Stage 3: Verify endpoint confirms green
        code, ver = _http_json(f"{base}/api/verify", method="POST", csrf=csrf, payload={})
        assert code == 200 and ver["ok"] is True

        # 4. Stage 4: Launch autonomous run & poll live dashboard state
        code, launched = _http_json(f"{base}/api/launch", method="POST", csrf=csrf, payload={"rounds": 1})
        assert code == 200

        deadline = time.time() + 10.0
        snap = {}
        while time.time() < deadline:
            _, st = _http_json(f"{base}/api/state")
            snap = st
            if not st["runner"]["is_running"] and st["runner"]["status"] != "IDLE":
                break
            time.sleep(0.05)

        assert snap["stage"] == "4_live"
        assert snap["runner"]["status"] in ("AWAITING_HUMAN_DECISION", "COMPLETED", "MAX_ROUNDS_REACHED", "CONVERGED"), snap["runner"]
        assert snap["board"] is not None
        assert len(snap["board"]["roster"]) == 3
        assert len(snap["runner"]["events"]) >= 2

        # If paused at HITL gate, verify 1-click /api/approve works!
        if snap["board"]["inbox"]:
            code, app_res = _http_json(
                f"{base}/api/approve",
                method="POST",
                csrf=csrf,
                payload={"approve_all": True, "resume": False},
            )
            assert code == 200
            assert app_res["count"] >= 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_cli_porg_up_yes_autonomous_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    home_dir = tmp_path / "cli_home"
    (home_dir / "people").mkdir(parents=True)
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))

    fixtures_file = tmp_path / "dry.json"
    fixtures_file.write_text(
        json.dumps(
            {
                "skeptical_buyer": {
                    "verdict": "APPROVE",
                    "severity": "none",
                    "findings": ["Sharp copy."],
                    "required_fixes": [],
                },
                "brand_strategist": {
                    "verdict": "READY_TO_PUBLISH",
                    "verified_defects": [],
                    "action_plan": ["Publish."],
                    "rationale": "Approved for human gate.",
                },
                "gtm_operator": {
                    "verdict": "REVISION_READY",
                    "changes_made": ["Updated draft.md"],
                    "verification_summary": "Verified.",
                },
            }
        ),
        encoding="utf-8",
    )

    dest_dir = tmp_path / "gtm_auto"
    rc = cli_main(
        [
            "up",
            "Launch persona-org v0.3 developer announcement",
            "--domain",
            "gtm-brand",
            "--dir",
            str(dest_dir),
            "--budget",
            "10",
            "--rounds",
            "1",
            "--dry-run-json",
            str(fixtures_file),
            "--yes",
            "--json",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["verification"]["ok"] is True
    assert out["run_result"]["status"] in ("AWAITING_HUMAN_DECISION", "COMPLETED", "MAX_ROUNDS_REACHED")
    assert (dest_dir / "org.py").is_file()
    assert (dest_dir / "BOARD.md").is_file()


def test_mission_studio_stage4_board_contract_diff_and_reject(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import re
    import shutil
    import subprocess
    from persona_org import MissionRunner, TaskScheduler, collect_board_data, render_mission_studio_html

    home_dir = tmp_path / "home_stage4"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))

    # Build a mission that pauses at AWAITING_HUMAN_DECISION so inbox.pending_decisions is non-empty!
    proj_dir = tmp_path / "hitl_mission"
    prepare_mission(
        "Launch persona-org v0.3 developer announcement",
        dest=proj_dir,
        domain="gtm-brand",
        gate_cmd="",
        has_dry_run=True,
    )
    runner = MissionRunner(
        dry_run_fixtures={
            "skeptical_buyer": {
                "verdict": "APPROVE",
                "severity": "none",
                "findings": ["Copy looks sharp."],
                "required_fixes": [],
            },
            "brand_strategist": {
                "verdict": "READY_TO_PUBLISH",
                "verified_defects": [],
                "action_plan": ["Publish."],
                "rationale": "Ready for human review.",
            },
        }
    )
    run_res = runner.run_sync(proj_dir, rounds=1)
    assert run_res["status"] == "AWAITING_HUMAN_DECISION"

    # Write a candidate.patch artifact to exercise non-git /api/diff fallback too
    (proj_dir / "candidate.patch").write_text("--- a/draft.md\n+++ b/draft.md\n+Updated headline\n", encoding="utf-8")

    # 1. Contract test in real Node.js: execute flattenInbox() & buildKanbanColumns() on real collect_board_data()!
    sched = TaskScheduler(proj_dir, workspace_root=proj_dir)
    real_board = collect_board_data(sched)
    assert isinstance(real_board["inbox"], dict)
    assert len(real_board["inbox"]["pending_decisions"]) >= 1

    html = render_mission_studio_html(csrf_token="test-tok")
    m_script = re.search(r"<script>(.*)</script>", html, re.S)
    assert m_script is not None
    js_code = m_script.group(1)

    if shutil.which("node"):
        # Extract pure helper functions flattenInbox & buildKanbanColumns and execute them on real_board + synthetic negative verdicts
        m_helpers = re.search(r"(function flattenInbox\(.*?\nfunction buildKanbanColumns\(.*?\n\})\n\nfunction renderState", js_code, re.S)
        assert m_helpers is not None
        driver = (
            m_helpers.group(1)
            + "\nconst board = JSON.parse(process.argv[1]);\n"
            + "const flat = flattenInbox(board.inbox);\n"
            + "const cols = buildKanbanColumns(board, flat);\n"
            + "const pendingIds = new Set(flat.map(x => x.id));\n"
            + "const pendingDupedInCompleted = cols.completed_decisions.some(c => c.verdict === 'READY_TO_PUBLISH');\n"
            + "const negCols = buildKanbanColumns({recent_decisions: [\n"
            + "  {decision_id:'d1', persona:'rev', protocol:'BLIND_REVIEW', verdict:'REQUEST_CHANGES', requires_human_confirm:false},\n"
            + "  {decision_id:'d2', persona:'arch', protocol:'VERDICT', verdict:'REVISION_PLAN', requires_human_confirm:false},\n"
            + "  {decision_id:'d3', persona:'arch', protocol:'VERDICT', verdict:'KILL', requires_human_confirm:false},\n"
            + "]}, []);\n"
            + "console.log(JSON.stringify({\n"
            + "  flatCount: flat.length,\n"
            + "  firstId: flat[0] && flat[0].id,\n"
            + "  awaiting: cols.awaiting_hitl.length,\n"
            + "  completed: cols.completed_decisions.length,\n"
            + "  pendingDupedInCompleted,\n"
            + "  negReviseCount: negCols.revise_or_blocked.length,\n"
            + "  negCompletedCount: negCols.completed_decisions.length,\n"
            + "}));\n"
        )
        proc = subprocess.run(
            ["node", "-e", driver, json.dumps(real_board)],
            capture_output=True,
            text=True,
            check=True,
        )
        res_js = json.loads(proc.stdout)
        assert res_js["flatCount"] >= 1
        assert res_js["firstId"].startswith("dec-")
        assert res_js["awaiting"] >= 1
        assert res_js["pendingDupedInCompleted"] is False
        assert res_js["negReviseCount"] == 3
        assert res_js["negCompletedCount"] == 0

    # Seed a pending memory proposal to test mem-... rejection via POST /api/reject too
    mem_prop = sched.memory.propose(
        "T2",
        entry={
            "rule": "Cite empirical numbers on launch headlines",
            "valid_when": {"domain": "gtm-brand"},
            "invalidated_if": "Benchmark numbers change or are superseded",
            "evidence_refs": ["README.md:45"],
        },
        target_persona="brand_strategist",
        reason="Test memory rejection path",
    )
    mem_id = mem_prop["proposal_id"]

    # 2. Live HTTP tests for GET /api/diff and POST /api/reject (with CSRF & boundary checks)
    srv = serve_mission_studio(project_dir=proj_dir, host="127.0.0.1", port=0)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    csrf = srv.csrf_token  # type: ignore[attr-defined]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        code, diff_res = _http_json(f"{base}/api/diff")
        assert code == 200
        assert diff_res["has_diff"] is True
        assert diff_res["source"] == "artifact:candidate.patch"
        assert "+Updated headline" in diff_res["diff"]

        # Reject without CSRF must fail closed (403)
        dec_id = real_board["inbox"]["pending_decisions"][0]["id"]
        code_no_csrf, _ = _http_json(
            f"{base}/api/reject",
            method="POST",
            payload={"item_id": dec_id, "reason": "Need stronger evidence"},
        )
        assert code_no_csrf == 403

        # Non-gated historical decision ID must be rejected cleanly (400), NOT spuriously overridden
        non_gated_id = next(
            d["decision_id"] for d in real_board["recent_decisions"] if not d["requires_human_confirm"]
        )
        code_ng, err_ng = _http_json(
            f"{base}/api/reject",
            method="POST",
            csrf=csrf,
            payload={"item_id": non_gated_id, "reason": "Should fail"},
        )
        assert code_ng == 400
        assert "not currently pending" in err_ng["error"]

        # Empty / unknown item_id fails cleanly (400)
        code_empty, _ = _http_json(f"{base}/api/reject", method="POST", csrf=csrf, payload={"item_id": ""})
        assert code_empty == 400

        # Reject pending decision WITH valid CSRF records override & clears decision from inbox
        code_rej, rej_res = _http_json(
            f"{base}/api/reject",
            method="POST",
            csrf=csrf,
            payload={"item_id": dec_id, "reason": "Tighten headline and cite SWE-bench numbers"},
        )
        assert code_rej == 200
        assert rej_res["count"] == 1
        assert rej_res["rejected"][0]["id"] == dec_id

        # Already-resolved dec_id fails cleanly (400)
        code_dup, _ = _http_json(
            f"{base}/api/reject",
            method="POST",
            csrf=csrf,
            payload={"item_id": dec_id, "reason": "Duplicate"},
        )
        assert code_dup == 400

        # Reject pending mem-... proposal via POST /api/reject
        code_mem, mem_res = _http_json(
            f"{base}/api/reject",
            method="POST",
            csrf=csrf,
            payload={"item_id": mem_id, "reason": "Too generic"},
        )
        assert code_mem == 200
        assert mem_res["rejected"][0]["kind"] == "memory"

        code_st, st_after = _http_json(f"{base}/api/state")
        assert code_st == 200
        assert st_after["board"]["inbox"]["total_actionable"] == 0
    finally:
        srv.shutdown()
        srv.server_close()

    # 3. Server with NO active workspace returns 404 on /api/diff and 400 on /api/reject
    srv_empty = serve_mission_studio(host="127.0.0.1", port=0)
    eport = srv_empty.server_address[1]
    ebase = f"http://127.0.0.1:{eport}"
    ecsrf = srv_empty.csrf_token  # type: ignore[attr-defined]
    te = threading.Thread(target=srv_empty.serve_forever, daemon=True)
    te.start()
    try:
        code_e404, _ = _http_json(f"{ebase}/api/diff")
        assert code_e404 == 404
        code_e400, _ = _http_json(f"{ebase}/api/reject", method="POST", csrf=ecsrf, payload={"item_id": "dec-1"})
        assert code_e400 == 400
    finally:
        srv_empty.shutdown()
        srv_empty.server_close()

    # 4. _collect_workspace_diff edge cases: git root, nested workspace (no parent leak + artifact preserved), symlink rejected, truncation, timeout
    from persona_org.mission import _collect_workspace_diff

    git_ws = tmp_path / "git_ws"
    git_ws.mkdir()
    subprocess.run(["git", "init"], cwd=str(git_ws), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(git_ws), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(git_ws), check=True)
    (git_ws / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=str(git_ws), check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(git_ws), capture_output=True, check=True)
    (git_ws / "app.py").write_text("x = 2\n", encoding="utf-8")

    gdiff = _collect_workspace_diff(git_ws)
    assert gdiff["source"] == "git"
    assert gdiff["has_diff"] is True
    assert "-x = 1" in gdiff["diff"] and "+x = 2" in gdiff["diff"]

    # Nested workspace inside dirty parent git repo must NOT leak parent app.py diff & MUST read local changes.diff
    nested_ws = git_ws / ".porg-nested"
    nested_ws.mkdir()
    (nested_ws / "changes.diff").write_text("local-patch-content\n" * 10, encoding="utf-8")
    ndiff = _collect_workspace_diff(nested_ws, max_chars=24)
    assert ndiff["source"] == "artifact:changes.diff"
    assert ndiff["truncated"] is True
    assert len(ndiff["diff"]) == 24
    assert "x = 2" not in ndiff["diff"]

    # Symlinked patch artifact fails closed (ignored -> source == "none")
    sym_ws = tmp_path / "sym_ws"
    sym_ws.mkdir()
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("TOP_SECRET", encoding="utf-8")
    (sym_ws / "candidate.patch").symlink_to(secret_file)
    sdiff = _collect_workspace_diff(sym_ws)
    assert sdiff["source"] == "none"
    assert sdiff["has_diff"] is False

    # Git timeout is handled gracefully without crashing
    def _boom_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="git", timeout=5)

    monkeypatch.setattr(subprocess, "run", _boom_run)
    tdiff = _collect_workspace_diff(git_ws)
    assert tdiff["has_diff"] is False
    assert "TimeoutExpired" in tdiff.get("warning", "")


