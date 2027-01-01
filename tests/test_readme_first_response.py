"""One short goal must produce the whole proposal before the user has to ask."""

import json

import pytest

from persona_org import PeopleRegistry, readme_studio
from persona_org.cli import main
from persona_org.dx import format_pretty
from persona_org.scheduler import TaskScheduler


# Independent examples from the pool, not a roster generated from production rules.
TEAM = {
    "architect": "arch_dev",
    "engineer": "eng_dev",
    "blind_reviewer": "rev_code",
    "qa_scout": "pa_dogfooder",
    "principal_architect": "pa_lead",
    "founder_twin": "me",
    "research_scientist": "research_scientist",
    "brand_strategist": "brand_lead",
    "storyteller": "story_teller",
    "geo_semantic_eng": "geo_semantic_eng",
    "gtm_operator": "gtm_operator",
    "fe_art_director": "fe_taste_director",
    "fe_ui_engineer": "fe_ui_engineer",
    "fe_motion_engineer": "fe_motion_engineer",
    "fe_taste_critic": "fe_taste_critic",
    "reader_critic": "rev_reader",
    "dx_product_critic": "dx_critic",
    "skeptical_buyer": "skeptic_dev",
}


@pytest.mark.parametrize("goal", ["优化readme", "@porg 优化这个 repo 的 README"])
def test_readme_first_response(goal, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("PORG_POOL_REPO", raising=False)
    people = PeopleRegistry()
    for role, person in TEAM.items():
        people.create(person, persona=role, skills=[f"{role}-skill"])

    dest = tmp_path / "project"
    # The host supplies --auto-staff, just as it does for the @porg shortcut.
    assert main(["start", goal, "--auto-staff", "--dest", str(dest), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["studio_next"]["action"] == "CONFIRM_CRITERIA"
    assert result["run_result"] is result["confirm_result"] is None
    team = result["team_plan"]
    assert not team["gaps"]
    assert result["assignments"] == TEAM
    assert {m["role"]: m["person_id"] for m in team["members"]} == TEAM
    text = result["first_response"]
    assert text in format_pretty("start", result)
    assert goal in text
    for member in team["members"]:
        role = member["role"]
        row = next(line for line in text.splitlines() if f"| {TEAM[role]} |" in line)
        for value in (
            role,
            f"{role}-skill",
            member["reason"],
            member["responsibility"],
        ):
            assert value and value in row
        if role not in {"architect", "engineer", "blind_reviewer", "qa_scout"}:
            assert member["review_route"] == f"{role}_review"
            assert member["review_route"] in row

    studio = team["readme_studio"]
    stages = {s["name"]: s for s in studio["stages"]}
    expected = {
        "DISCOVERY": {"pa_lead", "me", "arch_dev"},
        "RESEARCH": {"research_scientist", "gtm_operator", "fe_taste_director"},
        "POSITIONING": {
            "brand_lead",
            "story_teller",
            "geo_semantic_eng",
            "fe_taste_director",
        },
        "CONCEPTS": {"fe_taste_director", "fe_ui_engineer", "fe_motion_engineer"},
        "BLIND_COMPARISON": {"fe_taste_critic", "rev_reader"},
        "IMPLEMENT": {
            "eng_dev",
            "pa_dogfooder",
            "fe_ui_engineer",
            "fe_motion_engineer",
        },
        "REVIEW": {"fe_taste_critic", "dx_critic", "skeptic_dev", "rev_code"},
    }
    assert [s["name"] for s in studio["stages"]] == list(expected)
    for index, (name, owners) in enumerate(expected.items(), 1):
        stage = stages[name]
        assert {TEAM[r] for r in stage["roles"]} == owners
        assert stage["task"] and stage["task"] in text
        assert stage["files"] and all(path in text for path in stage["files"])
        line = next(line for line in text.splitlines() if f"{index}. {name} " in line)
        assert set(line.split(" — ")[1].split(", ")) == owners

    assert "differentiator" in stages["DISCOVERY"]["task"]
    assert "product and visual benchmarks" in stages["RESEARCH"]["task"]
    assert "visual research" in stages["RESEARCH"]["task"]
    assert "creative direction" in stages["POSITIONING"]["task"]
    assert "who hands what to whom" in stages["POSITIONING"]["task"]
    assert "before" in stages["IMPLEMENT"]["task"]
    assert "below" in stages["REVIEW"]["task"]
    assert "art direction" in stages["POSITIONING"]["task"]
    assert "reject all" in stages["BLIND_COMPARISON"]["task"]
    assert "anonymously" in stages["BLIND_COMPARISON"]["task"]
    assert {
        f"{c}/{f}"
        for c in "ABC"
        for f in ("story.md", "demo.md", "desktop.png", "mobile.png")
    } <= set(stages["CONCEPTS"]["files"])
    assert {
        f"final/{theme}-{w}.png" for w in (390, 1440) for theme in ("light", "dark")
    } <= set(stages["IMPLEMENT"]["files"])
    assert {
        f"final/{report}.md" for report in ("visual", "recall", "skeptic", "evidence")
    } <= set(stages["REVIEW"]["files"])
    assert studio["weights"] == dict(
        value=20,
        visual=20,
        demo=20,
        differentiation=15,
        comprehension=10,
        evidence=10,
        mobile=5,
    )
    assert studio["minimum_score"] == 90
    for key, points in studio["weights"].items():
        assert f"{key} {points}" in text
    for term in ("90/100", "recall", "blockers", "total 25.0", "per run 2.0"):
        assert term in text

    sched = TaskScheduler(dest)
    assert sched.personas["fe_taste_critic"].context_contract["anonymize_sources"]
    assert sched.personas["blind_reviewer"].context_contract["anonymize_sources"]
    assert not sched.bb.read_decisions()
    assert not list(sched.bb.bundles_dir.glob("*/prompt.md"))


def test_first_response_marks_unfilled_roles_without_inventing_people():
    # Pure rendering unit test. Use an unfamiliar ID and a non-default budget.
    team = {
        "readme_studio": readme_studio.plan(),
        "members": [
            dict(
                role="fe_art_director",
                person_id="custom_artist",
                skills=["typography"],
                responsibility="Design the first screen",
                reason="Art direction",
                review_route="fe_art_director_review",
            )
        ],
        "gaps": [
            dict(
                role="fe_taste_critic",
                reason="No active assignment",
                responsibility="Audit screenshots",
            )
        ],
        "budget": dict(max_total_usd=7, max_per_run_usd=1),
    }
    text = readme_studio.first_response("优化readme", team)
    assert "Gap: fe_taste_critic (No active assignment) — Audit screenshots" in text
    comparison = next(line for line in text.splitlines() if "BLIND_COMPARISON" in line)
    assert "unfilled (fe_taste_critic)" in comparison
    assert "custom_artist" not in comparison
    assert "CONCEPTS — custom_artist" in text
    assert "total 7, per run 1" in text
