from pathlib import Path

import pytest
import yaml

from persona_org import PeopleRegistry, start_project
from persona_org.dx import format_pretty
from persona_org.scheduler import TaskScheduler

GOAL = "优化https://github.com/shangliy/persona-org的readme 设计"


@pytest.fixture
def pool(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "pool"))
    reg = PeopleRegistry()
    reg.create("my_writer", persona="engineer", skills=["writing"], scope="global")
    reg.create(
        "devrel", persona="brand_strategist", skills=["positioning"], scope="global"
    )
    return reg


def test_readme_plan_and_repeat(tmp_path: Path, pool):
    dest = tmp_path / "docs"
    pool.create(
        "visual", persona="reader_critic", skills=["pub-figures"], scope="global"
    )
    first = start_project(
        GOAL,
        dest=dest,
        auto_staff=True,
        assignments={"engineer": "my_writer"},
        budget_usd=4,
    )
    assert first["assignments"]["brand_strategist"] == "devrel"
    assert first["assignments"]["reader_critic"] == "visual"
    assert "dx_product_critic" not in first["assignments"]
    assert first["run_result"] is None
    display = format_pretty("start", first)
    for term in (
        GOAL,
        "my_writer",
        "writing",
        "First-screen readability",
        "pub-figures",
        "reader_critic_review",
        "Gap: architect",
        "total 4.0",
    ):
        assert term in display
    files = [dest / "teams/software-dev/TEAM.yaml", dest / "PROJECT.yaml"]
    before = [p.read_bytes() for p in files]
    second = start_project(GOAL, dest=dest, auto_staff=True)
    assert second["assignments"] == first["assignments"]
    assert [p.read_bytes() for p in files] == before
    sched = TaskScheduler(dest)
    assert sched.team.roster.count("reader_critic") == 1
    assert sched.personas["reader_critic"].tools["mode"] == "read_only"
    assert len(sched.team.task_routes["dev_cycle"]["steps"]) == 3
    assert "visual" in (dest / "BOARD.md").read_text()


def test_advisory_gap_and_revised_criteria(tmp_path, pool):
    dest = tmp_path / "docs"
    result = start_project(GOAL, dest=dest, auto_staff=True)
    assert "reader_critic" in {g["role"] for g in result["team_plan"]["gaps"]}
    assert "reader_critic" not in result["assignments"]
    pool.create("reader", persona="reader_critic", scope="global")
    pool.create("tester", persona="dx_product_critic", scope="global")
    sched = TaskScheduler(dest)
    sched.project.record_goal_confirmation(
        persona="architect",
        verdict="GOAL_REVISE",
        revised_criteria=["Verify onboarding"],
        decision_id="revision",
    )
    revised = start_project(GOAL, dest=dest, auto_staff=True)
    assert revised["assignments"]["dx_product_critic"] == "tester"
    assert revised["assignments"]["reader_critic"] == "reader"
    assert revised["status"] == "AWAITING_CRITERIA_CONFIRMATION"
    assert TaskScheduler(dest).project.spec.goal["confirmed_by"] == []


def test_custom_team_and_goal_mismatch(tmp_path, pool):
    dest = tmp_path / "docs"
    start_project(GOAL, dest=dest)
    team = dest / "teams/software-dev/TEAM.yaml"
    custom = team.read_text() + "\n# local policy\n"
    team.write_text(custom)
    result = start_project(GOAL, dest=dest, auto_staff=True)
    assert team.read_text() == custom
    assert "brand_strategist" in {g["role"] for g in result["team_plan"]["gaps"]}
    mismatched = start_project(
        "Different project", dest=dest, auto_staff=True, auto_approve_criteria=True
    )
    assert mismatched["goal"] == GOAL
    assert mismatched["run_result"] is None
    assert "mismatch" in mismatched["next_step"]


@pytest.mark.parametrize("goal, auto", [("Fix auth retry", True), (GOAL, False)])
def test_no_unrequested_specialists(tmp_path, pool, goal, auto):
    dest = tmp_path / "docs"
    result = start_project(goal, dest=dest, auto_staff=auto)
    assert "brand_strategist" not in result["assignments"]
    assert (
        len(
            yaml.safe_load((dest / "teams/software-dev/TEAM.yaml").read_text())[
                "roster"
            ]
        )
        == 4
    )


def test_new_specialist_invalidates_old_approval(tmp_path, pool):
    dest = tmp_path / "docs"
    start_project(GOAL, dest=dest, auto_staff=True)
    sched = TaskScheduler(dest)
    sched.project.record_goal_confirmation(
        persona="architect", verdict="GOAL_CONFIRMED", decision_id="old"
    )
    pool.create("reader", persona="reader_critic", scope="global")
    proposal = start_project(
        GOAL, dest=dest, auto_staff=True, auto_approve_criteria=True
    )
    assert proposal["plan_changed"] and proposal["run_result"] is None
    assert TaskScheduler(dest).project.spec.goal["confirmed_by"] == []
    assert not start_project(GOAL, dest=dest, auto_staff=True).get("plan_changed")


def test_unavailable_named_primary_blocks_launch(tmp_path, pool):
    dest = tmp_path / "docs"
    start_project(GOAL, dest=dest, auto_staff=True)
    person = pool.require("my_writer").spec.source_path
    person.write_text(person.read_text().replace("status: active", "status: benched"))
    for _ in range(2):
        result = start_project(
            GOAL, dest=dest, auto_staff=True, auto_approve_criteria=True
        )
        assert result["run_result"] is None
        assert result["assignments"]["engineer"] == "my_writer"
    assert "unavailable primary" in result["next_step"]


def test_manual_reassignment_resets_confirmation(tmp_path, pool):
    dest = tmp_path / "manual"
    pool.create("other", persona="engineer", scope="global")
    start_project("Fix auth", dest=dest, assignments={"engineer": "my_writer"})
    TaskScheduler(dest).project.record_goal_confirmation(
        persona="architect", verdict="GOAL_CONFIRMED", decision_id="old"
    )
    new = start_project(
        "Fix auth",
        dest=dest,
        assignments={"engineer": "other"},
        auto_approve_criteria=True,
    )
    assert new["plan_changed"] and new["run_result"] is None
    assert TaskScheduler(dest).project.spec.goal["confirmed_by"] == []


def test_specialist_in_primary_cycle_is_required(tmp_path, pool):
    dest = tmp_path / "custom"
    start_project(GOAL, dest=dest, auto_staff=True)
    path = dest / "teams/software-dev/TEAM.yaml"
    team = yaml.safe_load(path.read_text())
    team["task_routes"]["dev_cycle"]["steps"].append(
        {"persona": "brand_strategist", "protocol": "HANDOFF"}
    )
    path.write_text(yaml.safe_dump(team))
    person = pool.require("devrel").spec.source_path
    person.write_text(person.read_text().replace("status: active", "status: benched"))
    start_project(GOAL, dest=dest)
    result = start_project(GOAL, dest=dest, auto_approve_criteria=True)
    assert "unavailable primary" in result["next_step"]
    assert result["run_result"] is None


def test_changed_responsibility_requires_new_confirmation(tmp_path, pool):
    dest = tmp_path / "docs"
    start_project(GOAL, dest=dest, auto_staff=True)
    TaskScheduler(dest).project.record_goal_confirmation(
        persona="architect", verdict="GOAL_CONFIRMED", decision_id="old"
    )
    path = dest / "personas/brand_strategist/PERSONA.md"
    _, header, body = path.read_text().split("---", 2)
    spec = yaml.safe_load(header)
    spec["description"] = "Review licensing only"
    path.write_text("---\n" + yaml.safe_dump(spec) + "---" + body)
    changed = start_project(
        GOAL, dest=dest, auto_staff=True, auto_approve_criteria=True
    )
    assert changed["plan_changed"] and changed["run_result"] is None
    assert TaskScheduler(dest).project.spec.goal["confirmed_by"] == []
