"""Simulate the receipt protocol. No real reviewer is represented by these tests."""

import pytest

from persona_org.coverage import reconcile
from persona_org.dx import compute_next_action
from persona_org.spec import canonical_sha256, file_sha256
from test_delivery_coverage import ROLES, plan, project, scheduler
from test_organization import call, handover


def exercise(project, *, trace="Redacted chronology: resume old request 37 after restart.",
             omit=None, stop_after=None):
    # Use synthetic identities and model labels to exercise the assessor, including
    # its positive branch. A passing assertion is never a real acceptance result.
    plan(project)
    (project / "SPEC.md").write_text("Verify patch and development history")
    s = scheduler(project)
    s.project.set_goal_status("active")
    for role in ROLES:
        if role == "engineer":
            handover(s)
        step = next(row for row in s.team.task_routes["dev_cycle"]["steps"] if row["persona"] == role)
        packet = s.prepare_step("dev_cycle", persona_name=role, task_prompt="Review evidence",
                                protocol=step["protocol"], requested_slots=["spec"] if role == omit else None)
        if role == "engineer":
            (project / "changes.diff").write_text("+reconcile requests")
            (project / "test_report.txt").write_text("1 passed")
            if trace is not None:
                (project / "development-trace.md").write_text(trace)
        payload = {
            "architect": dict(verdict="FIX_PLAN", verified_defects=[], dismissed_nitpicks=[],
                              action_plan=["implement"], rationale="Verify outputs"),
            "engineer": dict(verdict="PATCH_READY", changes_summary="resume", tests_run=["pytest"],
                             remaining_risks=[]),
            "qa_scout": dict(verdict="TRIAGED_OK", compressed_brief="test", failing_tests=[]),
            "blind_reviewer": dict(verdict="APPROVE", severity="none", findings=[], required_fixes=[]),
        }.get(role, dict(verdict="PASS", findings=["restart"]))
        payload.update(criteria_sha256=canonical_sha256(s.project.spec.goal["acceptance_criteria"]),
                       counterexample="Retry after interruption may dispatch twice")
        s.ingest_response(packet["run_id"], payload, model_family="openai" if role == "engineer" else "meta",
                          provider_name="contract-test")
        if role == stop_after:
            break
    return s


@pytest.mark.parametrize("trace", [None, "", "  \n"])
def test_missing_trajectory_requires_repair_not_pass(project, trace):
    s = exercise(project, trace=trace, stop_after="engineer")
    result = reconcile(s)
    assert result["duties"][3]["status"] == "missing_evidence"
    assert result["duties"][3]["missing"] == ["development_trace"]
    assert compute_next_action(s)["action"] == "REPAIR_REQUIRED"
    with pytest.raises(ValueError):
        s.prepare_step("dev_cycle", persona_name="qa_scout", protocol="HANDOFF", task_prompt="skip")
    call(s, "repair", reason="Record the missing development history")
    assert compute_next_action(s)["persona"] == "engineer"


@pytest.mark.parametrize("role", ["blind_reviewer", "dx_product_critic", "qa_scout", "scout"])
def test_shared_spec_alone_is_not_evidence_of_review(project, role):
    s = exercise(project, omit=role, stop_after=role)
    result = reconcile(s)
    assert result["acceptance"] == "unverified"
    duty = next(d for d in result["duties"] if d["role"] == role)
    assert duty["status"] == "missing_evidence"


def test_both_deliverables_are_bound_and_replacing_only_trace_invalidates_acceptance(project):
    s = exercise(project)
    result = reconcile(s)
    assert result["acceptance"] == "independent_artifact_review"
    trace = project / "development-trace.md"
    duty = result["duties"][-1]
    assert duty["inputs"]["development_trace"] == file_sha256(trace)
    prompt = (s.bb.bundles_dir / duty["run_id"] / "prompt.md").read_text()
    assert "resume old request 37" in prompt
    assert "development_trace" not in result["duties"][5]["inputs"]
    assert "development-trace.md" in (s.bb.bundles_dir / result["duties"][3]["run_id"] / "prompt.md").read_text()
    trace.write_text("different chronology")
    changed = reconcile(scheduler(project))
    assert changed["acceptance"] == "unverified"
    assert changed["duties"][-1]["status"] == "stale"
    assert compute_next_action(s)["action"] == "REPAIR_REQUIRED"


def test_plain_patch_has_no_trace_requirement(project):
    plan(project, "Fix only this Python typo")
    s = scheduler(project)
    assert "development_trace" not in s.bb.slot_defs


def test_copying_the_patch_does_not_supply_history(project):
    s = exercise(project, trace="+reconcile requests", stop_after="engineer")
    assert reconcile(s)["duties"][3]["missing"] == ["development_trace"]


def test_proposal_identifies_three_distinct_review_duties(project):
    workflow = plan(project)["workflow"]
    assert {d["role"] for d in workflow["independent_reviewers"]} == {
        "blind_reviewer", "dx_product_critic", "scout"
    }
    assert workflow["requirements"][-1]["required_inputs"] == ["development_trace"]


def test_trace_auditor_receives_runtime_index_even_if_chronology_omits_a_failed_attempt(project):
    from test_delivery_coverage import deliver
    s = exercise(project, stop_after="qa_scout")
    failed = s.prepare_step("dev_cycle", persona_name="blind_reviewer",
                            protocol="BLIND_REVIEW", task_prompt="Review")
    s.ingest_response(failed["run_id"], dict(verdict="REQUEST_CHANGES", severity="high",
                      findings=["private reviewer statement"], required_fixes=["Add a duplicate submission check."],
                          rationale="The patch does not test duplicate work.",
                          verified_defects=[dict(requirement="Settle only once", slot="diff",
                                                 quote="+reconcile requests", counterexample="Submit the same job twice.")]),
                      model_family="qwen", provider_name="fixture")
    call(s, "repair", reason="missing control")
    for role in ROLES[3:-1]:
        deliver(s, role)
    assert failed["run_id"] not in (project / "development-trace.md").read_text()
    packet = deliver(s, "scout")
    prompt = (s.bb.bundles_dir / packet["run_id"] / "prompt.md").read_text()
    assert "Runtime evidence index" in prompt
    assert failed["bundle_sha256"] in prompt
    assert '"superseded": true' in prompt
    assert "private reviewer statement" not in prompt and "REQUEST_CHANGES" not in prompt
    assert "p_engineer" not in prompt
    assert "cost_usd" in prompt and "artifacts" in prompt


@pytest.fixture
def cancellation(project):
    from datetime import datetime, timedelta, timezone

    s = exercise(project)
    before = s.project.budget_summary()["iterations"]
    work = dict(amount=0, deliverable="run summary", reason="verify",
                deadline=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat())
    cancel = dict(key="first", spent=0, outcome="cancelled", external_receipt="provider-42",
                  artifact="e"*64, reason="did not start")
    return s, before, work, cancel


def test_cancelled_reservation_requires_same_work_after_restart(project, cancellation):
    s, before, work, cancel = cancellation
    call(s, "reserve", **work, key="first")
    state = call(s, "reconcile", "user", **cancel)
    s = scheduler(project)
    assert call(s, "reconcile", "user", **cancel) == state
    assert state["jobs"]["first"]["status"] == "cancelled"
    assert reconcile(s)["acceptance"] == "unverified"
    retry = dict(work, key="retry", replaces="first")
    with pytest.raises(ValueError):
        call(s, "reserve", **dict(retry, deliverable="different"))
    call(s, "reserve", **retry)
    assert reconcile(scheduler(project))["acceptance"] == "unverified"
    done = dict(key="retry", remote_id="43", spent=0, artifact="a"*64, reason="received")
    state = call(s, "complete", **done)
    assert state["jobs"]["first"]["superseded_by"] == "retry"
    assert state["jobs"]["first"]["artifact"] == cancel["artifact"]
    s = scheduler(project)
    assert call(s, "complete", **done) == state
    with pytest.raises(ValueError):
        call(s, "reserve", **dict(retry, key="extra"))
    assert s.project.budget_summary()["iterations"] == before + 2
    assert reconcile(s)["acceptance"] == "independent_artifact_review"


def test_reservation_does_not_accept_unproven_cancellation(cancellation):
    s, before, work, cancel = cancellation
    with pytest.raises(ValueError):
        call(s, "reserve", **work, key="bad", superseded_by="invented")
    call(s, "reserve", **work, key="first")
    with pytest.raises(ValueError):
        call(s, "reconcile", **cancel)
    for invalid in (dict(spent=1), dict(external_receipt=" "), dict(artifact=""), dict(outcome="done")):
        with pytest.raises(ValueError):
            call(s, "reconcile", "user", **{**cancel, **invalid})
    assert s.project.budget_summary()["iterations"] == before
    cancel.pop("outcome")
    state = call(s, "reconcile", "user", **cancel)
    assert state["jobs"]["first"]["status"] == "reconciled"
    with pytest.raises(ValueError):
        call(s, "reserve", **work, key="retry", replaces="first")
    assert reconcile(s)["acceptance"] == "unverified"
