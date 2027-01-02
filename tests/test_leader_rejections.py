"""A leader's empty rejection must stay a request for evidence, never a decision."""
from dataclasses import replace
import json

import pytest

from persona_org.dx import collect_inbox, compute_next_action, format_pretty
from persona_org.protocols import ValidatorViolationError
from test_delivery_coverage import plan, project, scheduler


EMPTY = dict(verdict="REJECT_DESIGN", verified_defects=[], dismissed_nitpicks=[],
             action_plan=[], rationale="Design does not meet the requirements of the project.")
REASON = "A late response can change an already revoked decision."
STEP = "Quarantine the response and rerun the revoked dispatch case."
DEFECT = dict(requirement="Revoked work stays unaccepted", slot="test_report",
              quote="late response was accepted", counterexample="Revoke, restart and return the old result.")
VALID = {**EMPTY, "rationale": REASON, "action_plan": [STEP], "verified_defects": [DEFECT]}


@pytest.fixture
def review(project):
    plan(project)
    (project/"SPEC.md").write_text("Revoked work stays unaccepted\n")
    (project/"test_report.txt").write_text("FAIL: late response was accepted\n")
    sched = scheduler(project)
    packet = sched.prepare_step("dev_cycle", persona_name="architect", protocol="VERDICT",
                                task_prompt="Check the original plan")
    return sched, packet


def test_observed_empty_vote_is_returned_and_correction_preserves_the_human_gate(review):
    sched, packet = review
    run = packet["run_id"]
    with pytest.raises(ValidatorViolationError, match="action_plan"):
        sched.ingest_response(run, EMPTY, model_family="meta")
    restored = scheduler(sched.workspace_root)
    assert not restored.bb.read_decisions()
    assert restored.project.budget_summary()["iterations"] == 1
    assert not collect_inbox(restored)["pending_decisions"]
    info = compute_next_action(restored)
    assert info["action"] == "REQUEST_DECISION_EVIDENCE" and info["run_id"] == run
    assert "verified_defects" in info["reason"]
    assert "action_plan" in info["reason"]
    assert restored.load_state()["rejected_rounds"] == 0
    restored.ingest_response(run, VALID, model_family="meta")
    info = compute_next_action(restored)
    assert info["action"] == "ASK_HUMAN_HITL"
    assert len(restored.bb.read_decisions()) == 1
    assert restored.project.budget_summary()["iterations"] == 2
    assert "--all" not in info["command"]
    assert info["pending_decisions"][0]["suggestions"] == [STEP]
    for kind, view in (("inbox", collect_inbox(restored)), ("next", info)):
        visible = format_pretty(kind, view)
        assert STEP in visible and REASON in visible and DEFECT["quote"] in visible


@pytest.mark.parametrize("invalid", [
    dict(rationale="   "), dict(rationale=False), dict(action_plan=[""]), dict(action_plan=[None]),
    dict(action_plan=["N/A"]), dict(action_plan=[REASON]), dict(action_plan="just fix"),
    dict(verified_defects=[]), dict(verified_defects=[dict(DEFECT, quote="invented")]),
    dict(verified_defects=[dict(DEFECT, slot="decisions")]),
    dict(verified_defects=[dict(DEFECT, requirement="")]),
    dict(verified_defects=[dict(DEFECT, counterexample=" ")]),
])
def test_invalid_reason_action_or_evidence_never_counts_as_a_vote(review, invalid):
    sched, packet = review
    with pytest.raises(ValidatorViolationError):
        sched.ingest_response(packet["run_id"], dict(VALID, **invalid), model_family="meta")
    assert not sched.bb.read_decisions()


def test_changed_input_does_not_support_a_rejection(review):
    sched, packet = review
    (sched.workspace_root/"test_report.txt").write_text("previously: late response was accepted\nnow: fixed")
    with pytest.raises(ValidatorViolationError, match="changed"):
        sched.ingest_response(packet["run_id"], VALID, model_family="meta")


def test_non_software_leader_and_custom_negative_verdict(review):
    sched, packet = review
    persona = sched.personas["architect"]
    advisor = replace(persona, decision_contract=dict(persona.decision_contract,
        verdicts=["KILL_ANGLE", "READY"], required_fields=["verdict","rationale","revision_plan"]))
    vote = dict(verdict="KILL_ANGLE", rationale="The landing page advertises an unsupported claim.",
                revision_plan=[])
    with pytest.raises(ValidatorViolationError, match="revision_plan"):
        sched.protocols.validate_response(advisor, "VERDICT", vote)
    vote["revision_plan"] = ["Remove the claim and verify the remaining copy against the source."]
    vote["verified_defects"] = [dict(requirement="Only advertise supported claims", slot="page",
                                     quote="100% effective", counterexample="Try a case where the tool failed.")]
    assert sched.protocols.validate_response(advisor, "VERDICT", vote) == vote
    regular = dict(verdict="READY", rationale="", revision_plan=[])
    assert sched.protocols.validate_response(advisor, "VERDICT", regular) == regular


def test_rejected_attempt_cannot_be_skipped_or_duplicate_a_vote(review):
    from pathlib import Path
    sched, packet = review
    run = packet["run_id"]
    prompt = Path(packet["prompt_path"]).read_text()
    assert "counterexample, slot and quote" in prompt and "Supply action_plan" in prompt
    with pytest.raises(ValidatorViolationError):
        sched.ingest_response(run, EMPTY, model_family="meta")
    with pytest.raises(RuntimeError, match="REQUEST_DECISION_EVIDENCE"):
        sched.prepare_step("dev_cycle", task_prompt="Skip to engineer", persona_name="engineer")
    sched.ingest_response(run, VALID, model_family="meta")
    with pytest.raises(ValueError, match="already resolved"):
        sched.ingest_response(run, VALID, model_family="meta")
    assert len(sched.bb.read_decisions()) == 1
    assert sched.project.budget_summary()["iterations"] == 2


def test_existing_vote_stays_pending_and_is_marked_without_writing(review):
    sched, packet = review
    log = sched.bb.decisions_path
    row = dict(record_type="DECISION", decision_id="old", persona="architect",
               role_type="advisor", payload=EMPTY, verdict=EMPTY["verdict"])
    log.write_text(json.dumps(row) + "\n")
    sched._save_state(dict(sched.load_state(), status="AWAITING_HUMAN_DECISION",
                           pending_decision_id="old", pending_run_ids=[], pending_run_id=None))
    original = log.read_bytes(), sched.bb.state_path.read_bytes()
    info = compute_next_action(sched)
    assert info["pending_decisions"][0]["evidence_status"] == "MISSING"
    assert "MISSING" in format_pretty("next", info) and "--all" not in info["command"]
    assert original == (log.read_bytes(), sched.bb.state_path.read_bytes())


def test_delegated_leader_and_custom_negative_verdict(review):
    sched, packet = review
    engine = sched.protocols
    persona = replace(sched.personas["architect"], role_type="worker", decision_contract=dict(
        verdicts=["STOP_TRIAL"], required_fields=["verdict", "summary", "falsifier"]))
    engine.team = replace(engine.team, circuit_breakers=dict(negative_verdicts=["STOP_TRIAL"]))
    vote = dict(verdict="STOP_TRIAL", summary="Control group overlaps the treatment group.",
                falsifier="Disjoint samples")
    assert engine.validate_response(persona, "VERDICT", vote) == vote
    with pytest.raises(ValidatorViolationError, match="suggestions"):
        engine.validate_response(persona, "VERDICT", vote, bundle={"team_leader": True})
    vote.update(summary=REASON, suggestions=[STEP], verified_defects=[DEFECT])
    assert engine.validate_response(persona, "VERDICT", vote, bundle=dict(packet, team_leader=True)) == vote


@pytest.mark.parametrize("limit", [1, 6])
def test_sequence_awaits_evidence_without_dispatching_new_work(tmp_path, limit):
    from test_durable_sequence import SOURCE, setup_project, submit, advance
    source = SOURCE.replace('"planner"', '"advisor"').replace("lead.handoff()", "lead.verdict()")
    sched = setup_project(tmp_path, source.replace("max_iterations=6", f"max_iterations={limit}"))
    original = advance(tmp_path)
    vote = dict(EMPTY, verdict="KILL")
    with pytest.raises(ValidatorViolationError):
        submit(tmp_path, vote)
    next_status = advance(tmp_path)
    expected = "BUDGET_LIMIT" if limit == 1 else "REQUEST_DECISION_EVIDENCE"
    assert next_status["reason"] == expected
    assert compute_next_action(sched)["action"] == expected
    assert next_status["pending_run_ids"] == original["pending_run_ids"]
    assert not sched.bb.read_decisions()


@pytest.mark.parametrize("team,role,verdict,reason,actions", [
    ("auto-research", "research_scientist", "KILL", "summary", "suggestions"),
    ("paper-iteration", "professor", "KILL", "rationale", "revision_plan"),
    ("gtm-brand", "brand_strategist", "KILL_ANGLE", "rationale", "revision_plan"),
    ("research-team", "advisor", "KILL", "rationale", "killer_control_required"),
    ("content-creator", "creative_director", "SCRAP_CONCEPT", "rationale", "revision_plan"),
    ("rsi-library-dev", "principal_architect", "GOAL_REJECTED", "rationale", "next_actions"),
    ("software-dev", "architect", "REJECT_DESIGN", "rationale", "action_plan"),
    ("code-review", "architect", "REJECT_DESIGN", "rationale", "action_plan"),
])
def test_shipped_advisors_require_feedback(tmp_path, team, role, verdict, reason, actions):
    from pathlib import Path
    from persona_org import TaskScheduler, scaffold_workspace
    scaffold_workspace(team, tmp_path)
    slot, filename = {
        "auto-research": ("protocol", "PROTOCOL.md"), "paper-iteration": ("manuscript", "paper/main.tex"),
        "gtm-brand": ("draft", "draft.md"), "research-team": ("pitch", "pitch.md"),
        "content-creator": ("script", "script.md"), "rsi-library-dev": ("harness_diff", "harness.diff"),
    }.get(team, ("test_report", "test_report.txt"))
    artifact = tmp_path / filename
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("FAIL: late response was accepted")
    sched = TaskScheduler(tmp_path, workspace_root=tmp_path)
    route = next(name for name, route in sched.team.task_routes.items()
                 if any(step.get("persona") == role for step in route["steps"]))
    step = next(s for s in sched.team.task_routes[route]["steps"] if s.get("persona") == role)
    packet = sched.prepare_step(route, task_prompt="Review", persona_name=role, protocol=step["protocol"])
    assert f"Supply {actions}" in Path(packet["prompt_path"]).read_text()
    persona = sched.personas[role]
    vote = dict.fromkeys(persona.decision_contract["required_fields"], [])
    vote.update(verdict=verdict)
    with pytest.raises(ValidatorViolationError, match=actions):
        sched.protocols.validate_response(persona, packet["protocol"], vote, bundle=packet)
    vote.update({reason: REASON, actions: [STEP], "verified_defects": [dict(DEFECT, slot=slot)]})
    assert sched.protocols.validate_response(persona, packet["protocol"], vote, bundle=packet) == vote


def test_full_history_preserves_returns_without_creating_extra_votes(review):
    from persona_org.consolidation import consolidate, trajectory
    from persona_org.coverage import reconcile
    from persona_org.spec import canonical_sha256

    sched, packet = review
    root = sched.workspace_root
    project_id = sched.project.spec.project_id
    run = packet["run_id"]
    unsupported = dict(EMPTY, rationale="private unverified response")
    for _ in range(2):
        with pytest.raises(ValidatorViolationError):
            scheduler(root).ingest_response(run, unsupported, model_family="meta")
    assert not sched.bb.read_decisions()
    assert next(d for d in reconcile(sched)["duties"] if d.get("run_id") == run)["status"] == "awaiting_evidence"
    before = consolidate([root])
    assert before["by_project"][project_id]["review_returns"] == {
        "attempts": 2, "runs": 1, "with_later_decision": 0}
    scheduler(root).ingest_response(run, VALID, model_family="meta")
    report = consolidate([root])
    assert consolidate([root])["report_id"] == report["report_id"]
    stats = report["by_project"][project_id]
    assert stats["review_returns"] == {"attempts": 2, "runs": 1, "with_later_decision": 1}
    assert stats["decisions"] == 1 and report["verdicts"] == {"REJECT_DESIGN": 1}
    events = trajectory(project_id)["events"]
    returned = [e["data"] for e in events if e["source"] == "review_returns.jsonl"]
    assert len(returned) == 2
    assert all(r["response_sha256"] == canonical_sha256(unsupported) for r in returned)
    assert all(r["bundle_sha256"] == packet["bundle_sha256"] for r in returned)
    assert all("action_plan" in r["reason"] for r in returned)
    assert "private unverified response" not in json.dumps(events)
    charges = [e["data"] for e in events if e["source"] == "budget_ledger.jsonl"]
    assert [r["charge_at"] for r in returned] == [r["recorded_at"] for r in charges[:2]]


def test_damaged_return_never_enters_history(review):
    from persona_org.consolidation import consolidate
    sched, packet = review
    with pytest.raises(ValidatorViolationError):
        sched.ingest_response(packet["run_id"], EMPTY, model_family="meta")
    log = sched.bb.team_dir / "review_returns.jsonl"
    assert log.stat().st_mode & 0o077 == 0
    row = json.loads(log.read_text())
    log.write_text(json.dumps(dict(row, reason="made up")))
    with pytest.raises(ValueError, match="Damaged review return"):
        consolidate([sched.workspace_root])


def test_override_is_a_separate_human_action_never_a_second_vote(review):
    from persona_org.consolidation import consolidate
    sched, packet = review
    row = sched.ingest_response(packet["run_id"], VALID, model_family="meta")["decision"]
    sched.resolve_human_decision(row["decision_id"], action="override", reason="Check new evidence")
    report = consolidate([sched.workspace_root])
    stats = report["by_project"][sched.project.spec.project_id]
    assert stats["decisions"] == stats["human_resolutions"] == 1
    assert report["records"]["decisions.jsonl"] == 2
    assert report["verdicts"] == {"REJECT_DESIGN": 1}


def test_correction_at_limit_preserves_request_without_ingest_command(review):
    from persona_org.project import BudgetExceededError

    sched, packet = review
    run = packet["run_id"]
    for i in range(sched.project.spec.budget["max_iterations"] - 1):
        sched.project.record_spend(run_id=f"attempt-{i}", persona="engineer", provider="fixture")
    with pytest.raises(ValidatorViolationError):
        sched.ingest_response(run, EMPTY, model_family="meta")
    restored = scheduler(sched.workspace_root)
    info = compute_next_action(restored)
    assert info["action"] == "BUDGET_LIMIT" and info["run_id"] == run
    assert "command" not in info and "approval" in info["reason"]
    assert info["pending_run_ids"] == [run]
    with pytest.raises(BudgetExceededError):
        restored.ingest_response(run, VALID, model_family="meta")
    assert not restored.bb.read_decisions()
