"""Unit tests for Bayesian-smoothed calibration + task-relevance People recruitment."""

from __future__ import annotations

from pathlib import Path
import pytest

from persona_org import (
    PeopleRegistry,
    score_person_candidate,
    start_project,
    synthesize_org,
)


def test_bayesian_smoothing_prevents_zero_step_newcomer_beating_seasoned_veteran(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))
    reg = PeopleRegistry()

    # Veteran with 11 steps (9 valid, 2 validator_failed -> 81.8%)
    vet = reg.create("stu_veteran", persona="phd_student", display_name="Veteran Author", scope="global")
    for idx in range(11):
        vet.record_step_outcome(
            project_id=f"paper-{idx % 3}",
            verdict="REVISION_READY" if idx < 9 else "VALIDATOR_FAILED",
            validator_ok=(idx < 9),
            cost_usd=0.05,
            tokens=1000,
        )

    # Fresh 0-step newcomer (previously got raw validator_pass_rate=1.0 and beat veteran!)
    reg.create("stu_newcomer", persona="phd_student", display_name="Fresh Newcomer", scope="global")

    ranked = reg.rank_candidates("phd_student", task_text="")
    assert [r["person_id"] for r in ranked] == ["stu_veteran", "stu_newcomer"]
    assert ranked[0]["recruitment_score"]["calibration_score"] > ranked[1]["recruitment_score"]["calibration_score"]


def test_bayesian_smoothing_still_demotes_persistently_failing_veteran(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))
    reg = PeopleRegistry()

    broken = reg.create("rev_broken", persona="blind_reviewer", scope="global")
    for idx in range(10):
        broken.record_step_outcome(
            project_id="proj-x",
            verdict="APPROVE" if idx < 2 else "VALIDATOR_FAILED",
            validator_ok=(idx < 2),
        )
    reg.create("rev_fresh", persona="blind_reviewer", scope="global")

    best = reg.select_best("blind_reviewer")
    assert best is not None
    assert best["person_id"] == "rev_fresh"


def test_human_approvals_and_overrides_adjust_calibration_score() -> None:
    approved = {
        "person_id": "p_good",
        "persona": "architect",
        "calibration": {
            "total_steps": 5,
            "validator_pass_rate": 1.0,
            "human_approvals": 4,
            "human_overrides": 0,
            "active_cards": 4,
        },
    }
    overridden = {
        "person_id": "p_bad",
        "persona": "architect",
        "calibration": {
            "total_steps": 5,
            "validator_pass_rate": 1.0,
            "human_approvals": 0,
            "human_overrides": 4,
            "active_cards": 4,
        },
    }
    s_good = score_person_candidate(approved)
    s_bad = score_person_candidate(overridden)
    assert s_good["smooth_human_approval_rate"] > 0.85
    assert s_bad["smooth_human_approval_rate"] < 0.55
    assert s_good["calibration_score"] > s_bad["calibration_score"]


def test_task_relevance_routes_domain_specialists_in_synth_and_auto_staff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    porg_home = tmp_path / "porg_home"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(porg_home))
    reg = PeopleRegistry()

    # Seasoned general systems engineer
    eng_gen = reg.create(
        "eng_systems",
        persona="engineer",
        display_name="General Systems Engineer",
        traits=["Fixes Python backend APIs and ORM queries with TDD"],
        skills=["test-driven-development", "swe-verified-patching"],
        scope="global",
    )
    for i in range(6):
        eng_gen.record_step_outcome(project_id="django-api", verdict="PATCH_READY", validator_ok=True)

    # Specialized PALE UI/MCP engineer with 0 steps yet, but strong domain traits/skills/cards
    eng_pale = reg.create(
        "pale_builder",
        persona="engineer",
        display_name="PALE App & MCP Executor",
        traits=["Walks every PALE modal, scroll state, and MCP parity rule"],
        skills=["pale-app-pre-submit-gate", "test-driven-development"],
        scope="global",
    )
    eng_pale.add_card(
        card_id="pale-modal-scroll",
        title="Guard PALE modal click-through and MCP parity",
        body="Verify modal focus, Back scroll restoration, and exact GUI-MCP parity across all PALE apps.",
        kind="lesson",
        general=True,
        tags=["pale", "modal", "mcp", "scroll"],
    )

    # Delete sqlite caches to assert ranking stays 100% read-only (no sqlite writes)
    for sq in porg_home.rglob("*.sqlite3*"):
        sq.unlink()

    # 1. PALE task recruits pale_builder via synthesize_org
    syn_pale = synthesize_org("Fix PALE modal scroll restoration and MCP parity bug", domain="coding-software")
    assert "pale_builder" in syn_pale["recruited_existing_people"]
    assert syn_pale["recruitment_scores"]["pale_builder"]["matched_cards"] >= 1
    assert not list(porg_home.rglob("*.sqlite3*"))

    # 2. Generic backend task recruits seasoned eng_systems
    syn_gen = synthesize_org("Fix Django ORM annotation bug in backend API", domain="coding-software")
    assert "eng_systems" in syn_gen["recruited_existing_people"]

    # 3. start_project(..., auto_staff=True) also uses task relevance!
    dest = tmp_path / "pale-proj"
    started = start_project(
        "Fix PALE app modal scroll and MCP parity bug",
        dest=dest,
        template="software-dev",
        auto_staff=True,
        auto_approve_criteria=False,
    )
    assert started["assignments"]["engineer"] == "pale_builder"


def test_inactive_people_are_excluded_from_ranking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))
    reg = PeopleRegistry()
    benched = reg.create("arch_benched", persona="architect", scope="global")
    raw = benched.spec.source_path.read_text(encoding="utf-8").replace("status: active", "status: benched", 1)
    benched.spec.source_path.write_text(raw, encoding="utf-8")
    reg.create("arch_active", persona="architect", scope="global")

    ranked = reg.rank_candidates("architect", task_text="architecture spec")
    assert [r["person_id"] for r in ranked] == ["arch_active"]
