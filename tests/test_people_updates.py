"""Regression tests for independent verification and concurrent profile updates."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from persona_org.people import PeopleRegistry, StaleVersionError
from persona_org.skills_engine import graduate_cards_to_skill


def test_anti_self_certification_on_skill_graduation(tmp_path: Path) -> None:
    reg = PeopleRegistry(tmp_path, global_dir=tmp_path / "global_people")
    rt = reg.create("eng_a", persona="engineer", scope="local")
    card = rt.add_card(
        card_id="clean-rule",
        title="Verify assumptions before editing",
        body="Always verify calling conventions in base source before drafting a patch.",
        general=True,
    )

    # Self-certification MUST be rejected
    with pytest.raises(ValueError, match="Anti-self-certification"):
        graduate_cards_to_skill(
            person_id="eng_a",
            persona_name="engineer",
            cards=[card],
            skill_name="verify-before-edit",
            dest_root=tmp_path / "skills",
            verified_by="eng_a",
        )

    # Missing verifier when require_independent_verifier=True MUST be rejected
    with pytest.raises(ValueError, match="requires an independent"):
        graduate_cards_to_skill(
            person_id="eng_a",
            persona_name="engineer",
            cards=[card],
            skill_name="verify-before-edit",
            dest_root=tmp_path / "skills",
            require_independent_verifier=True,
        )

    # Independent verifier succeeds and embeds verified_by in frontmatter
    res = graduate_cards_to_skill(
        person_id="eng_a",
        persona_name="engineer",
        cards=[card],
        skill_name="verify-before-edit",
        dest_root=tmp_path / "skills",
        verified_by="rev_code",
        require_independent_verifier=True,
    )
    skill_md = (tmp_path / "skills" / "verify-before-edit" / "SKILL.md").read_text(encoding="utf-8")
    assert "verified_by: rev_code" in skill_md


def test_recoverable_archive_and_concurrent_calibration(tmp_path: Path) -> None:
    reg = PeopleRegistry(tmp_path, global_dir=tmp_path / "global_people")
    rt1 = reg.create("rev_cas", persona="blind_reviewer", scope="local")
    rt2 = reg.require("rev_cas")
    old_sha = rt1.spec.sha256

    # 1. Optimistic concurrency control: first writer succeeds, second writer with stale base_version fails!
    rt1.update_spec_atomic({"display_name": "Updated Reviewer"}, expected_sha256=old_sha)
    with pytest.raises(StaleVersionError, match="Optimistic CAS conflict"):
        rt2.update_spec_atomic({"display_name": "Stale Overwrite"}, expected_sha256=old_sha)

    # 2. Concurrent multi-Team record_step_outcome calls under flock lose ZERO increments!
    def _record(i: int) -> None:
        r = reg.require("rev_cas")
        r.record_step_outcome(project_id=f"proj-{i % 3}", verdict="APPROVE", cost_usd=0.1, tokens=100)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(_record, range(12)))
    cal = reg.require("rev_cas").load_calibration()
    assert cal["total_steps"] == 12
    assert cal["total_tokens"] == 1200

    # 3. Non-destructive recoverable .archive/ snapshot on card eviction
    rt = reg.require("rev_cas")
    rt.add_card(
        card_id="stale-card",
        title="Old rule",
        body="Some old rule.",
        general=True,
        today="2025-01-01",
    )
    evicted = rt.evict_cards(stale_days=30, apply=True, today="2026-12-26")
    assert any(e["id"] == "stale-card" for e in evicted)
    archived = rt.spec.root_dir / ".archive" / "cards" / "stale-card.md"
    assert archived.is_file() and "Old rule" in archived.read_text(encoding="utf-8")
