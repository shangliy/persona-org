"""Regression probes for the isolated self-improvement trial."""

import json
from dataclasses import replace

import pytest

from persona_org import OrgDSLCompileError, parse_org_dsl, record_outcome
from persona_org.cli import main
from persona_org.durable import _next, _receipts, sequence_path
from persona_org.workflow_contract import check_bundle, director, validate_workflow
from test_workflow_contract import PASS, PATCH, SOURCE, approve, resume, setup_project, submit

SINGLE = """
project = Project("Check the minimum")
worker = Person("a", "worker", verdicts=["PASS"], required_fields=["verdict"])
demo = Sequence(name="demo", steps=[
    Loop(min_rounds=2, max_rounds=3, stop_on=["PASS"], steps=[worker.handoff()]),
])
"""


def test_minimum_delays_success_only():
    route = {"sequence": parse_org_dsl(SINGLE).loop.sequence, "steps": [{}]}
    passed = {"verdicts": ["PASS"]}
    assert _next(route, [passed], set()).key == "0.2.0"
    assert _next(route, [passed, passed], set()).reason == "SEQUENCE_COMPLETE"
    for stop in ("KILL", "GATE_FAIL"):
        assert _next(route, [{"verdicts": [stop]}], set()).reason == stop


@pytest.mark.parametrize("minimum", [0, -1, True, 1.5, "2", 4])
def test_minimum_bounds(minimum):
    with pytest.raises(OrgDSLCompileError, match="min_rounds"):
        parse_org_dsl(SINGLE.replace("min_rounds=2", f"min_rounds={minimum!r}"))


def test_veto_at_minimum_equal_to_limit():
    phase = parse_org_dsl(SINGLE.replace("min_rounds=2", "min_rounds=3")).loop.sequence
    route = {"sequence": phase, "steps": [{}]}
    history = [{"verdicts": ["PASS"]}] * 2
    assert _next(route, history, set()).key == "0.3.0"
    assert _next(route, history + [{"verdicts": ["GATE_FAIL"]}], set()).reason == "GATE_FAIL"


def test_wrong_future_reviewer_blocks_first_dispatch(tmp_path):
    sched = setup_project(tmp_path)
    sched.project.assign_person("critic", "writer")
    with pytest.raises(ValueError, match="assignment"):
        validate_workflow(sched, "delivery", "plan")
    with pytest.raises(ValueError, match="assignment"):
        resume(tmp_path)
    assert not sched.load_state().get("pending_run_ids")


def test_matching_decision_and_bundle_must_also_match_assignment(tmp_path):
    sched = setup_project(tmp_path)
    submit(tmp_path, PATCH)
    row, = sched.bb.read_decisions()
    check_bundle(sched, "delivery", row)
    sched.project.assign_person("author", "reader")
    with pytest.raises(ValueError, match="assignment"):
        check_bundle(sched, "delivery", row)


def test_same_author_wrong_team(tmp_path):
    sched = setup_project(tmp_path)
    submit(tmp_path, PATCH)
    row, = sched.bb.read_decisions()
    sched.team = replace(sched.team, name="another-team")
    with pytest.raises(ValueError, match="bundle"):
        check_bundle(sched, "delivery", row)


@pytest.mark.parametrize("order", [(1, 0), (0, 1, 1)])
def test_early_or_duplicate_authorization_on_resume(tmp_path, order):
    sched = setup_project(tmp_path, SOURCE.replace('human_gate=["APPROVE"]', 'human_gate=["PATCH_READY"]'))
    submit(tmp_path, PATCH)
    assert resume(tmp_path)["reason"] == "ASK_HUMAN_HITL"
    approve(sched)
    path = sched.bb.decisions_path
    rows = path.read_text().splitlines(keepends=True)
    path.write_text("".join(rows[i] for i in order))
    assert resume(tmp_path)["reason"] == "RECONCILE_REQUIRED"
    assert not sched.load_state().get("pending_run_ids")


def test_late_authorization_in_replay(tmp_path):
    sched = setup_project(tmp_path, SOURCE.replace('human_gate=["APPROVE"]', 'human_gate=["PATCH_READY"]'))
    submit(tmp_path, PATCH)
    approve(sched)
    submit(tmp_path, PASS)
    patch, approval, review = sched.bb.read_decisions()
    refs = [{"decision_id": patch["decision_id"]}]
    assert _receipts(sched, refs)["verdicts"] == ["PATCH_READY"]
    late = _receipts(sched, refs, decisions=[patch, review, approval])
    assert late.reason == "RECONCILE_REQUIRED"
    siblings = refs + [{"decision_id": review["decision_id"]}]
    together = _receipts(sched, siblings, decisions=[patch, review, approval])
    assert together["verdicts"] == ["PATCH_READY", "APPROVE"]


@pytest.mark.parametrize("field", ["objective_signals", "proposal_ids"])
def test_receipt_must_match_actual_reflection(tmp_path, field):
    sched = setup_project(tmp_path)
    submit(tmp_path, PATCH)
    submit(tmp_path, PASS)
    approve(sched)
    assert resume(tmp_path)["status"] == "done"
    validate_workflow(sched, "delivery", "run")
    checkpoint = sequence_path(sched)
    state = json.loads(checkpoint.read_text())
    receipt = state["retrospect"]
    if field == "objective_signals":
        receipt[field]["human_resolutions"] += 1
    else:
        receipt[field].append("gp-unknown")
    checkpoint.write_text(json.dumps(state))
    with pytest.raises(ValueError, match="retrospective"):
        validate_workflow(sched, "delivery", "run")
    with pytest.raises(ValueError, match="retrospective"):
        resume(tmp_path)


def test_proposal_disappears_after_reflection(tmp_path):
    sched = setup_project(tmp_path)
    submit(tmp_path, PATCH)
    submit(tmp_path, PASS)
    approve(sched)
    record_outcome(tmp_path, result="fail", summary="Broken example", source="fixture")
    assert resume(tmp_path)["status"] == "done"
    report = validate_workflow(sched, "delivery", "run")
    assert report["receipt"]["proposal_ids"]
    director(sched).proposals_path.write_text("[]")
    with pytest.raises(ValueError, match="retrospective"):
        validate_workflow(sched, "delivery", "run")
    with pytest.raises(ValueError, match="retrospective"):
        resume(tmp_path)


@pytest.mark.parametrize(("minimum", "maximum"), [(5, 5), (2, 4)])
def test_round_audit_from_resumed_batches(tmp_path, capsys, minimum, maximum):
    source = SOURCE.replace("max_iterations=4", "max_iterations=10")
    source = source.replace("max_rounds=2", f"min_rounds={minimum}, max_rounds={maximum}")
    sched = setup_project(tmp_path, source)
    for n in range(1, minimum + 1):
        assert submit(tmp_path, PATCH) == f"0.{n}.0"
        assert submit(tmp_path, PASS) == f"0.{n}.1"
        assert resume(tmp_path)["reason"] == "ASK_HUMAN_HITL"
        approve(sched)
    assert resume(tmp_path)["status"] == "done"
    assert resume(tmp_path)["status"] == "done"
    assert main(["--workspace", str(tmp_path), "validate", "--workflow", "run", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["batches"] == 2 * minimum
    assert result["rounds"] == [{"phase": 0, "min": minimum, "max": maximum, "completed": minimum}]
    assert result["participants"] == {
        "author": {"person_id": "writer", "runs": minimum},
        "critic": {"person_id": "reader", "runs": minimum},
    }
    assert result["receipt"]["objective_signals"]["human_resolutions"] == minimum
    assert result["effectiveness"] == "unassessed"


def test_two_loops_exclude_prefix_and_gate(tmp_path):
    source = SOURCE.replace("max_iterations=4", "max_iterations=5")
    source = source.replace("delivery = ", 'check = Gate("nonempty", "test -s README.md")\ndelivery = ')
    source = source.replace("    Loop(", "    author.handoff(),\n    Loop(")
    source = source.replace("    Retrospect(),", """
    check.check(),
    Loop(max_rounds=2, stop_on=["APPROVE"], steps=[reviewer.blind_review(reads=[page])]),
    Retrospect(),""")
    sched = setup_project(tmp_path, source)
    for response in (PATCH, PATCH, PASS, PASS):
        submit(tmp_path, response)
        if response == PASS:
            approve(sched)
    assert resume(tmp_path)["status"] == "done"
    report = validate_workflow(sched, "delivery", "run")
    assert report["batches"] == 5
    assert report["rounds"] == [
        {"phase": 1, "min": 1, "max": 2, "completed": 1},
        {"phase": 3, "min": 1, "max": 2, "completed": 1},
    ]
    assert set(report["participants"]) == {"author", "critic"}
    assert report["participants"]["author"]["runs"] == 2


def test_old_receipt_requires_one_corresponding_event(tmp_path):
    sched = setup_project(tmp_path)
    submit(tmp_path, PATCH)
    submit(tmp_path, PASS)
    approve(sched)
    record_outcome(tmp_path, result="fail", summary="Broken example", source="fixture")
    assert resume(tmp_path)["status"] == "done"
    growth = director(sched)
    state = json.loads(growth.state_path.read_text())
    saved = state["workspaces"][str(tmp_path)]
    assert saved.pop("new_proposal_ids")
    growth.state_path.write_text(json.dumps(state))
    assert validate_workflow(sched, "delivery", "run")["status"] == "valid"
    assert resume(tmp_path)["status"] == "done"
    event, = [e for e in growth.read_ledger() if e["event"] == "reflection_completed"]
    for events in ([], [event, event], [dict(event, project_id="other")],
                   [dict(event, at="2000-01-01T00:00:00+00:00")], [dict(event, new_proposals=[])]):
        growth.ledger_path.write_text("".join(json.dumps(e) + "\n" for e in events))
        with pytest.raises(ValueError, match="retrospective"):
            validate_workflow(sched, "delivery", "run")
