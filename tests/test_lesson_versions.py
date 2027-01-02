from pathlib import Path
import json

import pytest

from persona_org import PeopleRegistry
from test_delivery_coverage import deliver
from test_organization import call, handover, plan, project, scheduler


def create(project):
    plan(project)
    sched = scheduler(project)
    sched.project.set_goal_status("active")
    handover(sched)
    return sched


def propose(sched):
    packet = sched.bb.read_decisions()[0]
    state = call(sched, "propose", "p_engineer", component="Team", target="software-dev",
                 rule="Compare held-out tasks against the starting version.",
                 expected="Fewer missing controls", counterexample="typo-only work",
                 source_run=packet["run_id"], review_after=3)
    return next(iter(state["lessons"]))


def test_real_context_has_only_authorized_local_lessons(project):
    from persona_org.lessons import relevant
    sched = create(project)
    key = propose(sched)
    assert not relevant(sched, call(sched, "status"), "architect")
    with pytest.raises(ValueError):
        call(sched, "trial", "p_engineer", proposal=key, reason="author")
    trial = call(sched, "trial", proposal=key, reason="project experiment")
    assert relevant(sched, trial, "architect")
    assert not relevant(sched, trial, "blind_reviewer")
    packet = deliver(sched, "engineer")
    assert "Compare held-out tasks" in Path(packet["prompt_path"]).read_text()
    other = create(project.parent / "other")
    assert not relevant(other, call(other, "status"), "architect")
    state = call(sched, "withdraw", proposal=key, reason="conflicting observation")
    assert not relevant(sched, state, "architect")
    assert state["lessons"][key]["source_run"]
    with pytest.raises(ValueError):
        call(sched, "promote", "user", proposal=key, reason="no independent data")


def test_pinned_identity_and_isolation(project):
    sched = create(project)
    local = sched.people.require("p_engineer")
    assert local.spec.scope == "local"
    PeopleRegistry().require("p_engineer").equip_skill("different")
    assert "different" not in sched.resolve_person_for_role("engineer").spec.skills
    assert sched.people.require("p_engineer").spec.root_dir.is_relative_to(project)
    other = create(project.parent / "another")
    assert "different" in other.resolve_person_for_role("engineer").spec.skills


def test_proposal_cannot_supply_its_own_review(project):
    sched = create(project)
    from persona_org.coverage import reconcile
    with pytest.raises(ValueError, match="field"):
        call(sched, "propose", "p_engineer", component="Team", target="software-dev",
             rule="Check evidence", expected="coverage", counterexample="typo", review_after=2,
             source_run=reconcile(sched)["duties"][0].get("run_id"), evaluation="injected")


@pytest.mark.parametrize("provider", ["synthetic", "dry-run", "Fixture", " MOCK "])
def test_simulated_review_never_qualifies_a_method_for_publication(project, provider):
    sched = create(project)
    key = propose(sched)
    call(sched, "trial", proposal=key, reason="test a local rule")
    deliver(sched, "engineer")
    deliver(sched, "qa_scout")
    review = sched.prepare_step("dev_cycle", persona_name="blind_reviewer",
                                protocol="BLIND_REVIEW", task_prompt="Compare")
    vote = dict(verdict="APPROVE", severity="none", findings=[], required_fixes=[],
                proposal_sha256=key, pairs=[dict(case="one", before=0, after=1, held_out=True,
                                                same_budget=True, same_model=True)])
    sched.ingest_response(review["run_id"], vote, model_family="qwen", provider_name=provider)
    with pytest.raises(ValueError, match="No independent review"):
        call(sched, "evaluate", "p_blind_reviewer", reason="reviewed", review_run=review["run_id"],
             proposal=key)
    with pytest.raises(ValueError):
        call(sched, "promote", "user", proposal=key, reason="simulated")
