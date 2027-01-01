from pathlib import Path

import zlib
import struct

import pytest
import yaml

from persona_org import start_project
from persona_org.dx import compute_next_action, install_agent_skill
from persona_org.readme_studio import is_redesign, WEIGHTS
from persona_org.scheduler import TaskScheduler


GOAL = "优化这个repo的readme"


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("PORG_POOL_REPO", raising=False)


@pytest.mark.parametrize(
    "goal",
    [GOAL, "@porg 优化这个repo的readme", "Redesign the README.md", "改进项目主页"],
)
def test_trigger(goal):
    assert is_redesign(goal)


@pytest.mark.parametrize(
    "goal",
    [
        "Fix README typo",
        "优化代码",
        "Translate README.md only",
        "只改README中的拼写",
        "Review the API",
    ],
)
def test_scope(goal):
    assert not is_redesign(goal)


def test_host_installer(tmp_path):
    install_agent_skill(all_hosts=True, home_dir=tmp_path)
    for host in (".agents", ".codex", ".claude"):
        skills = tmp_path / host / "skills"
        assert "@porg" in (skills / "porg/SKILL.md").read_text()
        guide = (skills / "persona-org/SKILL.md").read_text()
        for term in (
            "## README Studio",
            "visual-reference.png",
            "comparison_digest",
            "reject_all",
            "opening_links",
            "mobile.png",
            "below",
            "iteration",
        ):
            assert term in guide


def test_proposal_and_resume(tmp_path):
    workspace = tmp_path / "docs"
    result = start_project(GOAL, dest=workspace, auto_staff=True)
    assert result["studio_next"]["action"] == "CONFIRM_CRITERIA"
    assert result["run_result"] is None
    assert result["team_plan"]["readme_studio"]["weights"] == WEIGHTS
    assert {
        "research_scientist",
        "founder_twin",
        "skeptical_buyer",
        "fe_taste_critic",
    } <= {gap["role"] for gap in result["team_plan"]["gaps"]}
    scheduler = TaskScheduler(workspace)
    scheduler.project.set_goal_status("active")
    first = compute_next_action(scheduler)
    assert first["action"] == "README_DISCOVERY"
    assert start_project(GOAL, dest=workspace, auto_staff=True)["studio_next"] == first


def test_no_implicit_redesign_for_narrow_edits(tmp_path):
    result = start_project("Fix README typo", dest=tmp_path / "docs", auto_staff=True)
    assert "readme_studio" not in result["team_plan"]


def report(**fields):
    return "---\n" + yaml.safe_dump(fields) + "---\nField notes"


@pytest.fixture
def studio(tmp_path):
    workspace = tmp_path / "docs"
    result = start_project(
        GOAL, dest=workspace, auto_staff=True, auto_approve_criteria=True
    )
    assert result["status"] == "README_DISCOVERY"
    scheduler = TaskScheduler(workspace)
    root = Path(result["studio_next"]["evidence_dir"])

    def advance():
        return compute_next_action(scheduler)

    def put(name, data):
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(".png"):

            def chunk(tag, payload):
                return (
                    struct.pack(">I", len(payload))
                    + tag
                    + payload
                    + struct.pack(">I", zlib.crc32(tag + payload))
                )

            width = 390 if "390" in name or name.endswith("mobile.png") else 1440
            p.write_bytes(
                b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", struct.pack(">IIBBBBB", width, 1, 8, 0, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(b"\0" + (data.encode() * width)[:width]))
                + chunk(b"IEND", b"")
            )
        else:
            p.write_text(data)

    put("discovery.md", "test discovery")
    return put, advance


@pytest.fixture
def benchmarks():
    return dict(
        search="Look for tools that demonstrate a handoff between reviewers",
        product=dict(
            url="https://example.org/a",
            observation="A real rejection log",
            decision="Show the team's handoff with its test log",
            criterion="Can readers identify who rejected the change?",
        ),
        visual=dict(
            url="https://example.org/b",
            observation="Status icons recur in the demo",
            decision="Carry the status icon from artwork to the log",
            criterion="Can readers trace a decision from hero to demo?",
        ),
    )


def test_research_needs_distinct_sources_and_actionable_criteria(studio, benchmarks):
    put, advance = studio
    put("comparisons.md", report(**benchmarks))
    assert advance()["missing"] == ["visual-reference.png"]
    put("visual-reference.png", "reference")
    for invalid in (
        "https://example.org/a https://example.org/b",
        "---\nvisual: [\n---",
        report(**dict(benchmarks, search=" ")),
        report(**dict(benchmarks, visual=None)),
        report(**dict(benchmarks, product=dict(benchmarks["product"], decision=" "))),
        report(
            **dict(benchmarks, product=dict(benchmarks["product"], observation=None))
        ),
        report(**dict(benchmarks, visual=dict(benchmarks["visual"], criterion=" "))),
        report(
            **dict(
                benchmarks,
                visual=dict(benchmarks["visual"], url="https://EXAMPLE.org/a/#hero"),
            )
        ),
        report(**dict(benchmarks, product=dict(benchmarks["product"], url="https://"))),
    ):
        put("comparisons.md", invalid)
        assert advance()["action"] == "README_RESEARCH"
    put("comparisons.md", report(**benchmarks))
    assert advance()["action"] == "README_POSITIONING"


@pytest.fixture
def concepts(studio, benchmarks):
    put, advance = studio
    put("comparisons.md", "no sources")
    assert advance()["action"] == "README_RESEARCH"
    put("comparisons.md", report(**benchmarks))
    put("visual-reference.png", "reference")
    put("positioning.md", "test positioning")
    assert advance()["action"] == "README_POSITIONING"
    put(
        "positioning.md",
        report(opening_links=["#quickstart", "docs/TECHNICAL_REPORT.md"]),
    )
    for name in advance()["missing"]:
        put(name, "duplicate")
    assert advance()["action"] == "README_CONCEPTS"
    for c in "ABC":
        put(c + "/story.md", c)
        put(c + "/desktop.png", c)
    assert advance()["action"] == "README_CONCEPTS"
    for c in "ABC":
        put(c + "/mobile.png", c)
    state = advance()
    assert state["action"] == "README_BLIND_COMPARISON"
    decision = dict(
        comparison_digest=state["comparison_digest"],
        winner="A",
        product=dict(passed=True, evidence="The log names the reviewer"),
        visual=dict(passed=True, evidence="The same status mark connects both views"),
    )
    return put, advance, decision


def test_external_challenge_and_rework(concepts):
    put, advance, decision = concepts
    for invalid in (
        "results",
        report(**dict(decision, product={})),
        report(**dict(decision, visual=dict(passed="true", evidence=""))),
    ):
        put("comparison.md", invalid)
        assert advance()["action"] == "README_BLIND_COMPARISON"
    for dimension in ("product", "visual"):
        fail = dict(passed=False, evidence="Cannot follow the decision")
        put("comparison.md", report(**dict(decision, **{dimension: fail})))
        assert advance()["action"] == "README_CONCEPTS"
    put("comparison.md", report(**dict(decision, winner="reject_all")))
    assert advance()["action"] == "README_CONCEPTS"
    put("A/desktop.png", "reference")
    assert advance()["action"] == "README_CONCEPTS"
    put("A/desktop.png", "reworked")
    new = advance()
    assert new["action"] == "README_BLIND_COMPARISON"
    assert new["comparison_digest"] != decision["comparison_digest"]
    put(
        "comparison.md",
        report(**dict(decision, comparison_digest=new["comparison_digest"])),
    )
    assert advance()["action"] == "README_IMPLEMENT"
    put("visual-reference.png", "updated")
    assert advance()["action"] == "README_BLIND_COMPARISON"


@pytest.fixture
def implemented(concepts):
    put, advance, decision = concepts
    put("comparison.md", report(**decision))
    for name in advance()["missing"]:
        put(name, name)
    put("final/README.md", TOUR)
    assert advance()["action"] == "README_IMPLEMENT"
    put(
        "final/verification.md",
        report(iteration="Two rows on mobile kept the primary action visible."),
    )
    return put, advance, decision


# Opening excerpts from shangliy/persona-org before and after the navigation review.
TEAM = '<a href="#quickstart">Quickstart</a> · <a href="#how-teams-evolve">How it learns</a>'
TOUR = '<a href="#quickstart"><img src="docs/figures/nav/quick-start.svg" alt="Quick Start" width="128"></a>\n<a href="docs/TECHNICAL_REPORT.md">Technical Report</a>'


@pytest.mark.parametrize(
    "hidden",
    [
        "## Quickstart\n[Report](docs/TECHNICAL_REPORT.md)",
        "<!-- [Report](docs/TECHNICAL_REPORT.md) -->",
        "```md\n[Report](docs/TECHNICAL_REPORT.md)\n```",
        "![Report](docs/TECHNICAL_REPORT.md)",
    ],
)
def test_opening_requires_the_planned_navigation(implemented, hidden):
    put, advance, _ = implemented
    put("final/README.md", TEAM + "\n" + hidden)
    state = advance()
    assert state["action"] == "README_IMPLEMENT"
    assert "docs/TECHNICAL_REPORT.md" in state["reason"]
    put(
        "final/README.md",
        "[Quickstart](#quickstart) · [![Report](badge.svg)](docs/TECHNICAL_REPORT.md)",
    )
    assert advance()["action"] == "README_REVIEW"


def test_iteration_rejects_reusing_both_concept_renders(implemented):
    put, advance, _ = implemented
    for width in (390, 1440):
        put(f"final/light-{width}.png", "A")
    assert advance()["action"] == "README_IMPLEMENT"
    assert "iteration" in advance()["reason"]


def test_stages_and_score_require_independent_evidence(implemented):
    put, advance, decision = implemented
    review = advance()
    assert review["action"] == "README_REVIEW"
    for name in review["missing"]:
        put(name, name)
    card = dict(
        scores=dict(WEIGHTS),
        winner="A",
        blocking_findings=[],
        recall_pass=True,
        recall_source="simulated",
        review_digest=review["review_digest"],
    )

    def verdict():
        put("final/scorecard.yaml", yaml.safe_dump(card))
        return advance()["action"]

    # The single-reviewer page and team page previously scored 90 and 95.
    # Replay those false approvals even when the scorecard claims zero blockers.
    assert verdict() == "README_REVISE"
    feedback = dict(
        review_digest=review["review_digest"],
        product=dict(
            rating="meets",
            evidence="Reviewer, architect and engineer hand off the patch.",
        ),
        visual=dict(rating="exceeds", evidence="The handoff stays legible on mobile."),
    )
    for key, points, objection in [
        ("product", 10, "The receipt shows one reviewer and no team handoff."),
        ("visual", 15, "The opening buries the demo and research destinations."),
    ]:
        card["scores"]["value"] = points
        put(
            "final/visual.md",
            report(**dict(feedback, **{key: dict(rating="below", evidence=objection)})),
        )
        assert verdict() == "README_REVISE"
        assert key in advance()["reason"]
    card["scores"]["value"] = 20
    assert verdict() == "README_REVISE"
    put("final/visual.md", report(**dict(feedback, review_digest="stale")))
    assert verdict() == "README_REVISE"
    put("final/visual.md", report(**feedback))
    card["scores"]["value"] = 9
    assert verdict() == "README_REVISE"
    card["scores"]["value"] = 10
    card["recall_pass"] = False
    assert verdict() == "README_REVISE"
    card["recall_pass"] = True
    card["blocking_findings"] = ["unsupported claim"]
    assert verdict() == "README_REVISE"
    card["blocking_findings"] = []
    assert verdict() == "README_READY_FOR_REVIEW"
    card.update(winner="B", scores=dict(WEIGHTS))
    assert verdict() == "README_REVISE"
    card["winner"] = "A"
    put("comparison.md", report(**dict(decision, winner="reject_all")))
    assert verdict() == "README_CONCEPTS"
    put("comparison.md", report(**decision))
    put("final/README.md", TOUR + "new claims")
    assert verdict() == "README_REVISE"
