"""Exercise handoff, dispatch and corrected artifacts. All responses are test data."""

import json
from pathlib import Path

import pytest

from persona_org.cli import main
from persona_org.coverage import reconcile
from persona_org.project_runtime import resume_project
from test_delivery_coverage import project, scheduler, plan
from test_organization import call, deadline

PATCH = dict(verdict="PATCH_READY", changes_summary="sample", tests_run=["fixture"], remaining_risks=[])
PASS = dict(verdict="APPROVE", severity="none", findings=[], required_fixes=[])
FIX = dict(verdict="FIX_PLAN", verified_defects=[], dismissed_nitpicks=[], action_plan=["fix"],
           rationale="Improve consistency")


def advance(root):
    return resume_project(scheduler(root), "dev_cycle")


def reply(root, payload, expected):
    action = advance(root)
    assert action["action"] == "INGEST_PENDING_RUN", action
    assert advance(root)["run_id"] == action["run_id"]
    sched = scheduler(root)
    packet = json.loads((Path(action["prompt_path"]).parent / "context_bundle.json").read_text())
    assert packet["persona"] == expected
    if expected == "engineer":
        (root/"changes.diff").write_text("+new implementation " + action["run_id"])
        (root/"test_report.txt").write_text("passed")
    sched.ingest_response(action["run_id"], payload, provider_name="fixture",
                          model_family="qwen" if expected == "blind_reviewer" else "openai")
    return action


def grant(root):
    s = scheduler(root)
    action = advance(root)
    assert action["action"] == "OFFER_HANDOVER", action
    rev = action["revision"]
    call(s, "offer", "p_architect", revision=rev, leader="p_architect", reason="Bounded test", unknowns=[])
    assert advance(root)["action"] == "LEADER_REVIEW"
    call(s, "accept", revision=rev, reason="I can deliver")
    assert advance(root)["action"] == "AUTHORIZE_PLAN"
    call(s, "grant", "user", revision=rev, methods=["primary", "alternative"], expires=deadline())


def test_standard_plan_feedback_and_final_review(project, capsys):
    plan(project, "Fix only a typo in porg architecture")
    assert advance(project)["action"] == "CONFIRM_CRITERIA"
    scheduler(project).project.set_goal_status("active")
    grant(project)
    assert main(["--workspace", str(project), "run", "--resume", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["action"] == "INGEST_PENDING_RUN"
    reply(project, PASS, "blind_reviewer")
    reply(project, FIX, "architect")
    reply(project, PATCH, "engineer")
    rejection = dict(verdict="REQUEST_CHANGES", severity="high", findings=["missing test"],
                     required_fixes=["Add a duplicate submission check."],
                     rationale="The patch does not test duplicate work.",
                     verified_defects=[dict(requirement="Settle only once", slot="diff",
                                            quote="new implementation", counterexample="Repeated work is paid twice.")])
    reply(project, rejection, "blind_reviewer")
    assert advance(project)["action"] == "REPAIR_REQUIRED"
    call(scheduler(project), "repair", reason="Test duplicate work")
    reply(project, PATCH, "engineer")
    reply(project, PASS, "blind_reviewer")
    result = advance(project)
    assert result["action"] == "REVIEW_OUTCOME" and result["attempt"] == 2
    assert result["acceptance"] == "unverified"
    assert advance(project) == result
    cmd = ["--workspace", str(project), "project", "finish", "--delivery", result["delivery"],
           "--result", "partial", "--summary", "The test fixture lacks independent review.", "--json"]
    assert main(cmd) != 0
    capsys.readouterr()
    for _ in range(2):
        assert main([*cmd, "--operator"]) == 0
        feedback = json.loads(capsys.readouterr().out)
        assert feedback["organizer"] == "p_architect" and feedback["attempts"] == 2
    assert advance(project)["action"] == "OUTCOME_RECORDED"
    assert len((project/".team/outcomes.jsonl").read_text().splitlines()) == 1
    assert scheduler(project).project.budget_summary()["iterations"] == 6
    (project/"changes.diff").write_text("not reviewed")
    assert advance(project)["action"] == "REPAIR_REQUIRED"


def test_dual_delivery_requires_real_intake_before_offer(project):
    plan(project)
    scheduler(project).project.set_goal_status("active")
    for role in ("principal_architect", "research_scientist"):
        reply(project, dict(verdict="PASS", findings=["boundary"]), role)
    reply(project, FIX, "architect")
    assert advance(project)["action"] == "OFFER_HANDOVER"
    assert advance(project)["organizer"] == "p_principal_architect"
    assert scheduler(project).project.budget_summary()["iterations"] == 3
