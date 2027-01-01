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


def test_creative_studio_composes_real_specialists(tmp_path, pool):
    for person, role, skill in [
        ("sound", "art_director", "game-art-bible-and-playtest"),
        ("illustrator", "art_director", "pub-figures"),
        ("spatial", "creative_director", "linear-3d-motion-and-reactive-sound"),
        ("film", "video_producer", "adal-launch-video-craft"),
        ("critic", "fe_taste_critic", "frontend-taste-and-shaders"),
        ("interaction", "fe_motion_engineer", "frontend-motion-and-microinteractions"),
    ]:
        pool.create(person, persona=role, skills=[skill], scope="global")
    goal = "改进首页UI与介绍页，加入像素风插画、3D 运镜、交互回放和 demo video"
    dest = tmp_path / "studio"
    result = start_project(goal, dest=dest, auto_staff=True)
    assignments = result["assignments"]
    assert assignments["art_director"] == "illustrator"
    assert assignments["creative_director"] == "spatial"
    assert assignments["video_producer"] == "film"
    assert assignments["fe_motion_engineer"] == "interaction"
    routes = TaskScheduler(dest, workspace_root=dest).team.task_routes
    assert routes["fe_taste_critic_review"]["steps"][0]["protocol"] == "BLIND_REVIEW"
    assert "art_director_review" in routes
    assert start_project(goal, dest=dest, auto_staff=True)["assignments"] == assignments


def test_illustration_reports_gap_when_only_audio_available(tmp_path, pool):
    pool.create("audio", persona="art_director", skills=["game-art-bible-and-playtest"], scope="global")
    result = start_project("landing page mascot", dest=tmp_path / "demo", auto_staff=True)
    assert "art_director" not in result["assignments"]
    assert any(g["role"] == "art_director" and g["reason"] == "No active assignment"
               for g in result["team_plan"]["gaps"])


def test_creative_studio_scopes_review_by_medium():
    from persona_org.staffing import review_needs

    needs = review_needs("Dashboard UI")
    assert set(needs) == {"fe_art_director", "fe_ui_engineer", "fe_taste_critic"}
    demo = review_needs("官网和介绍页的交互演示")
    assert {"brand_strategist", "reader_critic", "storyteller",
            "dx_product_critic", "fe_motion_engineer"} <= demo.keys()
    assert "video_producer" not in demo
    assert not review_needs("optimize 3D vector math for an audio library")
    assert not review_needs("首页只改错别字")


def test_linked_aesthetic_review_without_ui_keywords():
    from persona_org.staffing import review_needs

    links = "https://shangliy.github.io/persona-org/ https://shangliy.github.io/persona-org/intro/"
    assert set(review_needs(f"@team {links}, 你看看这些符合审美吗")) == {
        "fe_art_director", "fe_ui_engineer", "fe_taste_critic",
        "brand_strategist", "reader_critic", "dx_product_critic",
    }
    assert not review_needs(f"check HTTP status of {links}")
    assert "fe_motion_engineer" in review_needs("build an interactive demo")
