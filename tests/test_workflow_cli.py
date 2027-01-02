"""Offline acceptance through fresh CLI processes. All judgments and approvals are fixtures."""

import json
import os
from pathlib import Path
import subprocess
import sys

from test_workflow_contract import PASS, PATCH, REVISE, SOURCE


def test_five_rounds_across_cli_restarts(tmp_path):
    root = tmp_path / "project"
    env = dict(os.environ, HOME=str(tmp_path), PERSONA_ORG_HOME=str(tmp_path / "profiles"))
    env.pop("PORG_POOL_REPO", None)
    src = Path(__file__).resolve().parents[1] / "src"
    env["PYTHONPATH"] = os.pathsep.join([str(src), env.get("PYTHONPATH", "")])

    def cli(*args, fail=False):
        proc = subprocess.run(
            [sys.executable, "-m", "persona_org.cli", "--workspace", str(root), *args, "--json"],
            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30,
        )
        assert (proc.returncode != 0) == fail, (args, proc.stdout, proc.stderr)
        if fail:
            return proc.stdout + proc.stderr
        return json.loads(proc.stdout)

    source = tmp_path / "fixture.org.py"
    source.write_text(SOURCE.replace("max_iterations=4", "max_iterations=10").replace(
        "max_rounds=2", "min_rounds=5, max_rounds=5"))
    created = cli("new", "--from", str(source), "--dest", str(root), "--people-scope", "local")
    assert created["assignments"] == {"author": "writer", "critic": "reader"}
    assert cli("validate", "--workflow", "plan")["retrospect"]
    assert "incomplete" in cli("validate", "--workflow", "run", fail=True)
    assert cli("project", "activate", "--yes")["goal_status"] == "active"

    def resume():
        return cli("run", "--resume")

    run_ids = set()
    page = root / "README.md"
    for n in range(1, 6):
        for index, (role, response) in enumerate([("author", PATCH), ("critic", REVISE if n == 1 else PASS)]):
            task = resume()
            assert task["node"] == f"0.{n}.{index}"
            assert task["reason"] == "INGEST_PENDING_RUN"
            rid, = task["pending_run_ids"]
            assert rid not in run_ids
            run_ids.add(rid)
            if n == 2 and role == "author":
                assert resume() == task  # restart before completing this assignment
                prompt = Path(cli("status", "--next")["prompt_path"]).read_text()
                assert REVISE["required_fixes"][0] in prompt
            if role == "author":
                page.write_text(f"Revision {n}\n" + ("Example: porg status\n" if n > 1 else ""))
            payload = tmp_path / f"{n}-{role}.json"
            payload.write_text(json.dumps(response))
            ingest = ["ingest", "--run-id", rid, "--response", str(payload), "--model-family", f"fixture-{role}"]
            result = cli(*ingest)
            assert result["decision"]["persona"] == role
            if n == 1 and role == "author":
                assert "already resolved" in cli(*ingest, fail=True)
        if n > 1:
            assert resume()["reason"] == "ASK_HUMAN_HITL"
            cli("decide", "--decision-id", result["decision"]["decision_id"],
                "--action", "approve", "--reason", "Simulated approval in an offline test")
        print("Round", n, result["decision"]["verdict"], "unique assignments", len(run_ids))

    done = resume()
    assert done["status"] == "done"
    assert done["retrospect"]["status"] == "REFLECTED"
    assert resume() == done
    assert cli("status", "--next")["action"] == "DONE"
    report = cli("validate", "--workflow", "run")
    assert report["rounds"] == [{"phase": 0, "min": 5, "max": 5, "completed": 5}]
    assert report["receipt"]["objective_signals"]["human_resolutions"] == 4
    assert report["participants"] == {
        "author": {"person_id": "writer", "runs": 5},
        "critic": {"person_id": "reader", "runs": 5},
    }
    charges = [json.loads(row) for row in (root / ".team/budget_ledger.jsonl").read_text().splitlines()]
    assert len(charges) == 10 and {row["run_id"] for row in charges} == run_ids
    assert all(row["cost_usd"] == 0 for row in charges)
    page.write_text("A different README")
    assert cli("status", "--next")["action"] == "RECONCILE_REQUIRED"
    assert "page" in cli("validate", "--workflow", "run", fail=True)
    print("Verified retrospective, 10 settlements, zero spend, and stale review rejection")
