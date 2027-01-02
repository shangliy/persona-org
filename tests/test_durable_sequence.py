"""Exercise the real compiler, bundle, decision ledger and restart boundary offline."""
import json
from pathlib import Path

import pytest

from persona_org import (
    OrgDSLCompileError, TaskScheduler, compile_org_source, decompile_project_to_org_py,
    parse_org_dsl,
)
from persona_org.cli import main
from persona_org.durable import run_sequence, writer
from persona_org.dx import compute_next_action

SOURCE = (Path(__file__).parents[1] / "examples/readme_sequence.org.py").read_text()
HANDOFF = {"verdict": "TASK_DONE", "summary": "README brief"}
PATCH = {"verdict": "PATCH_READY", "changes_made": ["intro"], "verification_summary": "checked"}
APPROVE = {"verdict": "APPROVE", "severity": "none", "findings": [], "required_fixes": []}
REVISE = {**APPROVE, "verdict": "REQUEST_CHANGES", "required_fixes": ["add one example"],
          "rationale": "An example is missing from the revision.",
          "verified_defects": [dict(requirement="Show installation", slot="page", quote="Example",
                                    counterexample="A new reader cannot find a command to run.")]}


def load(path):
    return TaskScheduler(path, workspace_root=path)


def setup_project(path, source=SOURCE):
    compile_org_source(source, path, people_scope="local")
    (path / "README.md").write_text("Example")
    sched = load(path)
    sched.project.set_goal_status("active")
    return sched


def advance(path):
    return run_sequence(load(path), "delivery")


def submit(path, payload, index=0):
    sched = load(path)
    run = sched.load_state()["pending_run_ids"][index]
    family = "openai" if "findings" in payload else "anthropic"
    sched.ingest_response(run, payload, model_family=family, cost_usd=0)
    return run


def test_restart_and_revision(tmp_path, capsys):
    sched = setup_project(tmp_path)
    assert decompile_project_to_org_py(tmp_path) == SOURCE
    assert compute_next_action(sched)["action"] == "RESUME_SEQUENCE"
    assert main(["--workspace", str(tmp_path), "run", "--resume", "--json"]) == 0
    initial = json.loads(capsys.readouterr().out)
    assert initial["reason"] == "INGEST_PENDING_RUN"
    assert advance(tmp_path) == initial
    for response in [HANDOFF, PATCH, REVISE, PATCH, APPROVE, HANDOFF]:
        rid = submit(tmp_path, response)
        with pytest.raises(ValueError, match="already resolved"):
            load(tmp_path).ingest_response(rid, response, model_family="openai")
        result = advance(tmp_path)
    assert result["status"] == "done"
    assert result["accepted_batches"] == 6
    assert advance(tmp_path) == result
    assert compute_next_action(sched)["action"] == "DONE"
    assert [r["persona"] for r in sched.bb.read_decisions()] == [
        "planner", "author", "critic", "author", "critic", "editor",
    ]
    assert sched.project.budget_summary()["iterations"] == 6
    assert sched.project.budget_summary()["spent_usd"] == 0


def test_parallel_barrier_and_budget(tmp_path):
    source = SOURCE.replace("lead.handoff(),", "Parallel(lead.handoff(), editor.handoff()),")
    sched = setup_project(tmp_path, source.replace("max_iterations=6", "max_iterations=2"))
    ids = advance(tmp_path)["pending_run_ids"]
    assert len(ids) == 2
    submit(tmp_path, HANDOFF, 1)
    assert advance(tmp_path)["pending_run_ids"] == ids[:1]
    submit(tmp_path, HANDOFF)
    assert advance(tmp_path)["reason"] == "BUDGET_LIMIT"
    assert len(sched.bb.read_decisions()) == 2


@pytest.mark.parametrize("action", ["approve", "override"])
def test_human_guard(tmp_path, action):
    sched = setup_project(tmp_path, SOURCE.replace('name="delivery"', 'name="delivery", human_gate=["APPROVE"]'))
    for payload in [HANDOFF, PATCH, APPROVE]:
        advance(tmp_path)
        submit(tmp_path, payload)
    assert advance(tmp_path)["reason"] == "ASK_HUMAN_HITL"
    sched.resolve_human_decision(sched.load_state()["pending_decision_id"], action=action, reason="fixture")
    expected = "HUMAN_OVERRIDE" if action == "override" else "INGEST_PENDING_RUN"
    assert advance(tmp_path)["reason"] == expected


def test_limit_is_not_success(tmp_path):
    setup_project(tmp_path, SOURCE.replace("max_rounds=2", "max_rounds=1"))
    for payload in [HANDOFF, PATCH, REVISE]:
        advance(tmp_path)
        submit(tmp_path, payload)
    assert advance(tmp_path)["reason"] == "ROUND_LIMIT"
    assert not advance(tmp_path)["pending_run_ids"]


def test_interrupted_dispatch_is_not_reissued(tmp_path, monkeypatch):
    sched = setup_project(tmp_path)
    prepare = sched.prepare_step

    def crash(*args, **kwargs):
        prepare(*args, **kwargs)
        raise OSError("lost acknowledgment")

    monkeypatch.setattr(sched, "prepare_step", crash)
    with pytest.raises(OSError):
        run_sequence(sched, "delivery")
    assert advance(tmp_path)["reason"] == "RECONCILE_REQUIRED"
    assert len(list(sched.bb.bundles_dir.iterdir())) == 1


def test_plan_change_and_legacy_dispatch(tmp_path):
    sched = setup_project(tmp_path)
    with pytest.raises(ValueError, match="resume"):
        sched.prepare_step("delivery", task_prompt="skip")
    with pytest.raises(ValueError, match="resume"):
        sched.run_loop("delivery", provider_resolver=None, task_prompt="skip")
    with writer(sched), pytest.raises(RuntimeError, match="busy"):
        advance(tmp_path)
    advance(tmp_path)
    submit(tmp_path, HANDOFF)
    with sched.team.source_path.open("a") as f:
        f.write("\n# changed\n")
    assert advance(tmp_path)["reason"] == "PLAN_CHANGED"


@pytest.mark.parametrize("cmd,reason", [("true", "INGEST_PENDING_RUN"), ("false", "GATE_FAIL")])
def test_local_gate(tmp_path, cmd, reason):
    source = SOURCE.replace("delivery = ", f'check = Gate("verify", "{cmd}")\ndelivery = ')
    sched = setup_project(tmp_path, source.replace("lead.handoff(),", "check.check(), lead.handoff(),"))
    assert advance(tmp_path)["reason"] == reason
    assert advance(tmp_path)["reason"] == reason
    assert len(sched.bb.read_decisions()) == 1


def test_bad_loop_rejected():
    with pytest.raises(OrgDSLCompileError, match="stop_on"):
        parse_org_dsl(SOURCE.replace('stop_on=["APPROVE"],', ''))


def test_missing_checkpoint_and_tampered_receipt(tmp_path):
    sched = setup_project(tmp_path)
    result = advance(tmp_path)
    submit(tmp_path, HANDOFF)
    ledger = sched.bb.decisions_path
    ledger.write_text(ledger.read_text().replace("TASK_DONE", "KILL"))
    assert advance(tmp_path)["reason"] == "RECONCILE_REQUIRED"
    Path(result["checkpoint"]).unlink()
    assert advance(tmp_path)["reason"] == "RECONCILE_REQUIRED"


def test_inactive_and_malformed_plan(tmp_path):
    sched = setup_project(tmp_path)
    sched.project.set_goal_status("proposed")
    assert advance(tmp_path)["reason"] == "PROJECT_INACTIVE"
    assert not sched.load_state().get("pending_run_id")
    team = sched.team.source_path
    team.write_text(team.read_text().replace("end: 4", "end: 3"))
    with pytest.raises(ValueError, match="boundary"):
        load(tmp_path)


@pytest.mark.parametrize("reverse", [True, False])
def test_parallel_rejection_counted_once_regardless_of_order(tmp_path, reverse):
    source = SOURCE.replace('editor = Person', 'peer = Person("peer", "peer", blind=True)\neditor = Person')
    source = source.replace("critic.blind_review(reads=[page]),",
                            "Parallel(critic.blind_review(reads=[page]), peer.blind_review()),")
    sched = setup_project(tmp_path, source)
    for payload in [HANDOFF, PATCH]:
        advance(tmp_path)
        submit(tmp_path, payload)
    assert len(advance(tmp_path)["pending_run_ids"]) == 2
    submit(tmp_path, APPROVE if reverse else REVISE, int(reverse))
    assert sched.load_state()["rejected_rounds"] == 0
    submit(tmp_path, REVISE if reverse else APPROVE)
    assert sched.load_state()["rejected_rounds"] == 1
    assert advance(tmp_path)["node"] == "1.2.0"


def test_parallel_family_separation(tmp_path):
    source = SOURCE.replace('Person("editor", "editor")', 'Person("editor", "editor", distinct_from=[lead])')
    source = source.replace("lead.handoff(),", "Parallel(lead.handoff(), editor.handoff()),")
    sched = setup_project(tmp_path, source)
    pending = advance(tmp_path)["pending_run_ids"]
    submit(tmp_path, HANDOFF, 1)
    with pytest.raises(ValueError, match="distinct_family_from"):
        submit(tmp_path, HANDOFF)
    assert sched.project.budget_summary()["iterations"] == 1
    sched.ingest_response(pending[0], HANDOFF, model_family="openai")
    assert advance(tmp_path)["node"] == "1.1.0"
