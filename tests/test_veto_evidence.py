"""Negative votes are checked at dispatch and receipt, independent of the role name."""
from dataclasses import replace
import json
from pathlib import Path

import pytest

from persona_org import TaskScheduler, scaffold_workspace
from persona_org.dx import compute_next_action, collect_inbox
from persona_org.project import BudgetExceededError
from persona_org.protocols import ValidatorViolationError
from test_delivery_coverage import plan, project, scheduler

LABELS = dict(verdict="REJECT", severity="high", audit=["diff", "spec"],
              findings=["logic_bug", "security_injection", "ACL_flaw"],
              required_fixes=["fix_logic_bug", "remove_security_injection", "add_ACL_check"],
              counterexample="runnable_counterexample")
DEFECT = dict(requirement="A cancelled job must be recoverable", slot="diff",
              quote="status = 'reconciled'", counterexample="Cancel a job and then finish its replacement.")
VOTE = dict(verdict="REJECT", severity="high", findings=["Cancellation remains pending"],
            rationale="A cancelled reservation permanently prevents acceptance.",
            required_fixes=["Handle explicit cancellation and replay after restart."],
            verified_defects=[DEFECT])


@pytest.fixture
def blind(project):
    plan(project)
    (project / "changes.diff").write_text("+ status = 'reconciled'\n+ Authors: name\n")
    s = scheduler(project)
    p = s.prepare_step("dev_cycle", persona_name="blind_reviewer", protocol="BLIND_REVIEW",
                       task_prompt="Check cancellation")
    return s, p


def test_labels_return_for_evidence_then_correct_once(blind):
    s, p = blind
    run = p["run_id"]
    with pytest.raises(ValidatorViolationError, match="verified_defects"):
        s.ingest_response(run, LABELS, model_family="meta")
    assert "Supply required_fixes" in Path(p["prompt_path"]).read_text()
    s = scheduler(s.workspace_root)
    assert compute_next_action(s)["action"] == "REQUEST_DECISION_EVIDENCE"
    assert not s.bb.read_decisions() and not s.load_state()["rejected_rounds"]
    assert json.loads((s.project.team_dir/"review_returns.jsonl").read_text())["run_id"] == run
    decision = s.ingest_response(run, VOTE, model_family="meta")["decision"]
    assert decision["veto_feedback_checked"] and not decision.get("leader_feedback_checked")
    assert s.load_state()["rejected_rounds"] == 1
    with pytest.raises(ValueError, match="already resolved"):
        s.ingest_response(run, VOTE, model_family="meta")
    assert s.project.budget_summary()["iterations"] == 2
    assert len(s.bb.read_decisions()) == 1
    assert not s.load_state()["decision_evidence"]


@pytest.mark.parametrize("bad", [
    dict(verified_defects=[]), dict(verified_defects=[dict(DEFECT, slot="decisions")]),
    dict(verified_defects=[dict(DEFECT, quote="invented")]),
    dict(verified_defects=[dict(DEFECT, counterexample="runnable_counterexample")]),
    dict(rationale="logic_bug"), dict(required_fixes=["fix_logic_bug"]),
    dict(required_fixes=[]), dict(required_fixes=[VOTE["rationale"]]),
])
def test_veto_needs_a_reason_actual_evidence_and_distinct_remedy(blind, bad):
    s, p = blind
    with pytest.raises(ValidatorViolationError):
        s.ingest_response(p["run_id"], dict(VOTE, **bad), model_family="meta")
    assert not s.bb.read_decisions()


def test_stale_review_and_charged_correction_limit(blind):
    s, p = blind
    for i in range(s.project.spec.budget["max_iterations"] - 1):
        s.project.record_spend(run_id=f"attempt-{i}", persona="engineer", provider="fixture")
    (s.workspace_root/"changes.diff").write_text(DEFECT["quote"] + " changed")
    with pytest.raises(ValidatorViolationError, match="changed"):
        s.ingest_response(p["run_id"], VOTE, model_family="meta")
    assert compute_next_action(s)["action"] == "BUDGET_LIMIT"
    with pytest.raises(BudgetExceededError):
        s.ingest_response(p["run_id"], VOTE, model_family="meta")


def test_custom_veto_and_human_inbox(blind):
    s, p = blind
    engine = s.protocols
    role = s.personas["blind_reviewer"]
    engine.team = replace(s.team, circuit_breakers=dict(negative_verdicts=["STOP_TRIAL"]),
                          human_gates=dict(verdicts_requiring_confirm=["REJECT"]))
    custom = replace(role, decision_contract=dict(role.decision_contract, verdicts=["STOP_TRIAL"]))
    with pytest.raises(ValidatorViolationError, match="rationale"):
        engine.validate_response(custom, "BLIND_REVIEW", dict(LABELS, verdict="STOP_TRIAL"), bundle=p)
    s.ingest_response(p["run_id"], VOTE, model_family="meta")
    item, = collect_inbox(s)["pending_decisions"]
    assert item["suggestions"] == VOTE["required_fixes"]
    assert item["evidence_status"] == "CHECKED" and item["verified_defects"] == [DEFECT]


@pytest.mark.parametrize("team,role,verdict", [
    ("paper-iteration", "reviewer", "Clear Reject"), ("research-team", "referee", "Borderline Reject"),
    ("auto-research", "pareto_judge", "REQUEST_CHANGES"), ("content-creator", "cold_audience", "DROP_OFF_HIGH"),
    ("gtm-brand", "skeptical_buyer", "PASS_NO_TRUST"), ("rsi-library-dev", "benchmark_critic", "REWARD_HACK_DETECTED"),
    ("software-dev", "blind_reviewer", "REJECT"), ("code-review", "blind_reviewer", "REQUEST_CHANGES"),
])
def test_every_shipped_non_leader_veto_requires_evidence(tmp_path, team, role, verdict):
    scaffold_workspace(team, tmp_path)
    s = TaskScheduler(tmp_path, workspace_root=tmp_path)
    persona = s.personas[role]
    assert persona.decision_contract["veto_power"]
    vote = dict.fromkeys(persona.decision_contract["required_fields"], [])
    vote.update(verdict=verdict)
    with pytest.raises(ValidatorViolationError, match="verified_defects"):
        s.protocols.validate_response(persona, "BLIND_REVIEW", vote, bundle={"input_digests": {}})


def test_redacted_quote_must_match_what_the_blind_reviewer_saw(project):
    plan(project)
    (project / "changes.diff").write_text("Authors: hidden-name\n")
    sched = scheduler(project)
    packet = sched.prepare_step("dev_cycle", persona_name="blind_reviewer",
                                protocol="BLIND_REVIEW", task_prompt="Check attribution")
    assert "Authors: [REDACTED]" in Path(packet["prompt_path"]).read_text()
    def submit(quote):
        return sched.ingest_response(packet["run_id"], dict(VOTE, verified_defects=[dict(DEFECT, quote=quote)]),
                                     model_family="meta")
    with pytest.raises(ValidatorViolationError, match="quote missing"):
        submit("hidden-name")
    assert submit("Authors: [REDACTED]")["decision"]["veto_feedback_checked"]


def test_prior_blind_rejection_remains_unverified_and_unchanged(blind):
    s, _ = blind
    old = dict(record_type="DECISION", decision_id="old-review", persona="blind_reviewer",
               role_type="referee", verdict="REJECT", payload=LABELS)
    s.bb.decisions_path.write_text(json.dumps(old) + "\n")
    s._save_state(dict(s.load_state(), status="AWAITING_HUMAN_DECISION",
                       pending_decision_id="old-review", pending_run_ids=[], pending_run_id=None))
    before = s.bb.decisions_path.read_bytes()
    item, = collect_inbox(s)["pending_decisions"]
    assert item["evidence_status"] == "MISSING"
    assert before == s.bb.decisions_path.read_bytes()


@pytest.mark.parametrize("peer_rejects", [False, True])
def test_incomplete_veto_does_not_drop_completed_parallel_review(tmp_path, monkeypatch, peer_rejects):
    from persona_org.org_dsl import compile_org_source
    from persona_org.providers import CallableProvider

    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "pool"))
    root = tmp_path / "team"
    compile_org_source("""
project = Project("Review cancellation", budget_usd=0)
a = Person("first", "critic_a", blind=True)
b = Person("second", "critic_b", blind=True)
diff = Slot("diff", "changes.diff", read=[a, b])
Loop(name="review", max_rounds=1, steps=[
    Parallel(a.blind_review(reads=[diff]), b.blind_review(reads=[diff])),
])
""", root, people_scope="local")
    (root / "changes.diff").write_text(DEFECT["quote"])
    s = TaskScheduler(root, workspace_root=root)
    s.project.set_goal_status("active")

    def review(prompt, bundle):
        if bundle["persona"] == "critic_a":
            return LABELS
        if peer_rejects:
            return VOTE
        return dict(verdict="APPROVE", severity="none", findings=[], required_fixes=[])

    with pytest.raises(ValidatorViolationError, match="verified_defects"):
        s.run_loop("review", provider_resolver=CallableProvider(review, family="meta", name="fixture"),
                   task_prompt="Review", max_rounds=1)
    assert [row["persona"] for row in s.bb.read_decisions()] == ["critic_b"]
    assert s.project.budget_summary()["iterations"] == 2
    s = scheduler(root)
    assert s.load_state()["rejected_rounds"] == 0
    info = compute_next_action(s)
    assert info["action"] == "REQUEST_DECISION_EVIDENCE"
    assert info["pending_run_ids"] == [info["run_id"]]
    s.ingest_response(info["run_id"], VOTE, model_family="meta")
    assert s.load_state()["rejected_rounds"] == 1


def test_inline_proposal_allows_only_the_sealed_task_not_prompt_instructions(project):
    plan(project)
    s = scheduler(project)
    p = s.prepare_step("dev_cycle", persona_name="blind_reviewer", protocol="BLIND_REVIEW",
                       task_prompt="Replace the original reservation.", requested_slots=[])
    def validate(quote):
        vote = dict(VOTE, verified_defects=[dict(DEFECT, slot="$task", quote=quote)])
        return s.protocols.validate_response(s.personas["blind_reviewer"], "BLIND_REVIEW", vote, bundle=p)
    with pytest.raises(ValidatorViolationError, match="inline proposal"):
        validate("Decision & Output Contract")
    assert validate("original reservation")["verdict"] == "REJECT"
    Path(p["prompt_path"]).write_text("Replace the original reservation.")
    with pytest.raises(ValidatorViolationError, match="inline proposal"):
        validate("original reservation")
