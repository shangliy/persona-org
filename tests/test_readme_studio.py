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
        assert "## README Studio" in (skills / "persona-org/SKILL.md").read_text()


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


def test_stages_and_score_require_independent_evidence(tmp_path):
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

            width = 390 if "390" in name else 1440
            p.write_bytes(
                b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", struct.pack(">IIBBBBB", width, 1, 8, 0, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(b"\0" + data.encode()[:1] * width))
                + chunk(b"IEND", b"")
            )
        else:
            p.write_text(data)

    put("discovery.md", "test discovery")
    put("comparisons.md", "no sources")
    assert advance()["action"] == "README_RESEARCH"
    put("comparisons.md", "https://example.org/a https://example.org/b")
    put("positioning.md", "test positioning")
    for name in advance()["missing"]:
        put(name, "duplicate")
    assert advance()["action"] == "README_CONCEPTS"
    for c in "ABC":
        put(c + "/story.md", c)
        put(c + "/desktop.png", c)
    assert advance()["action"] == "README_BLIND_COMPARISON"
    put("comparison.md", "results")
    for name in advance()["missing"]:
        put(name, name)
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
    put("final/README.md", "new claims")
    assert verdict() == "README_REVISE"
