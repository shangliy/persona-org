"""Tests for Global Background Growth Director (`GrowthDirector`, `GrowthDaemon`, and `porg up` integration)."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import urllib.error
import urllib.request

import pytest

from persona_org import (
    GrowthDaemon,
    GrowthDirector,
    MissionRunner,
    PeopleRegistry,
    prepare_mission,
    record_outcome,
    serve_mission_studio,
)
from persona_org.cli import main as cli_main


def _http_json(url: str, *, method: str = "GET", payload: dict | None = None, csrf: str | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if csrf is not None:
        headers["X-Porg-CSRF"] = csrf
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _run_gtm_mission(tmp_path: Path, home_dir: Path, name: str = "mission_1") -> Path:
    proj_dir = tmp_path / name
    prepare_mission(
        "Polish launch post without buzzwords",
        dest=proj_dir,
        domain="gtm-brand",
        gate_cmd="",
        has_dry_run=True,
    )
    runner = MissionRunner(
        dry_run_fixtures={
            "skeptical_buyer": {
                "verdict": "APPROVE",
                "severity": "none",
                "findings": ["Copy looks solid."],
                "required_fixes": [],
            },
            "brand_strategist": {
                "verdict": "READY_TO_PUBLISH",
                "verified_defects": [],
                "action_plan": ["Ship post."],
                "rationale": "All checks clear.",
            },
            "gtm_operator": {
                "verdict": "REVISION_READY",
                "changes_made": ["Updated draft.md"],
                "verification_summary": "Done.",
            },
        }
    )
    runner.run_sync(proj_dir, rounds=1)
    return proj_dir


def test_growth_director_skips_ungrounded_ai_self_play(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home_dir = tmp_path / "home"
    (home_dir / "people").mkdir(parents=True)
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))

    proj_dir = _run_gtm_mission(tmp_path, home_dir)
    gd = GrowthDirector()
    res = gd.reflect(proj_dir, force=True)
    assert res["status"] == "SKIPPED_NO_OBJECTIVE_SIGNAL"
    assert res["new_proposals"] == []


def test_prediction_vs_reality_prune_before_promote_and_skill_graduation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "home"
    (home_dir / "people").mkdir(parents=True)
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))

    # Pre-create a critic with 2 cards (at cap=2) so Prune-before-Promote is exercised!
    reg = PeopleRegistry(global_dir=home_dir / "people")
    critic_rt = reg.create(
        "buyer_cold",
        persona="skeptical_buyer",
        display_name="Cold ICP Buyer",
        traits=["Demand verifiable proof points."],
        scope="global",
    )
    critic_rt.add_card(
        card_id="old-low-utility",
        title="Generic tone reminder",
        body="Check tone lightly.",
        kind="lesson",
        general=True,
    )
    critic_rt.add_card(
        card_id="strong-proof-card",
        title="Verify latency benchmarks against raw logs",
        body="Always cross-check every claimed speedup against raw logs.",
        kind="lesson",
        general=True,
    )
    critic_rt.record_card_use("strong-proof-card", helpful=True)
    critic_rt.record_card_use("strong-proof-card", helpful=True)

    proj_dir = _run_gtm_mission(tmp_path, home_dir)

    # Real-world outcome disconfirms critic's APPROVE!
    record_outcome(
        proj_dir,
        result="fail",
        source="hn-launch",
        summary="Readers spotted unverified pricing comparison claim",
        missed_issues=["Unverified competitor pricing table without primary link"],
        tags=["pricing", "fact-check"],
    )

    gd = GrowthDirector(max_active_cards=2)
    ref = gd.reflect(proj_dir, force=True)
    assert ref["status"] == "REFLECTED"
    assert len(ref["disconfirmed_predictions"]) == 1
    card_props = [p for p in ref["new_proposals"] if p["kind"] == "person_card" and p["target_id"] == "buyer_cold"]
    assert len(card_props) == 1
    prop = card_props[0]
    # Must nominate the lowest-utility card (`old-low-utility`) for eviction!
    assert prop["payload"]["evict_card_id"] == "old-low-utility"

    # Apply the growth proposal -> evicts old card, inserts new anti-pattern, reindexes FTS5!
    applied = gd.apply_proposal(prop["proposal_id"])
    assert applied["status"] == "applied"
    assert applied["detail"]["evicted_card_id"] == "old-low-utility"

    # Run 2: verify the critic Person now retrieves the newly learned lesson via FTS5!
    reloaded = reg.require("buyer_cold")
    active_ids = {c.id for c in reloaded.list_cards(include_inactive=False)}
    assert "old-low-utility" not in active_ids
    assert prop["payload"]["card_id"] in active_ids
    assert len(active_ids) == 2
    hits = reloaded.search_cards("competitor pricing primary link", top_k=3)
    assert any(h["id"] == prop["payload"]["card_id"] for h in hits)

    # Now simulate a verified win on the new card -> triggers Skill Graduation proposal (>=2 verified general cards)
    reloaded.record_card_use(prop["payload"]["card_id"], helpful=True)
    record_outcome(
        proj_dir,
        result="pass",
        source="hn-launch-v2",
        summary="Updated post hit front page with zero fact-check complaints",
    )
    ref2 = gd.reflect(proj_dir, force=True)
    grad_props = [p for p in ref2["new_proposals"] if p["kind"] == "skill_graduate" and p["payload"]["person_id"] == "buyer_cold"]
    assert len(grad_props) == 1
    grad_applied = gd.apply_proposal(grad_props[0]["proposal_id"])
    assert grad_applied["status"] == "applied"
    grad_skill_name = grad_props[0]["target_id"]
    assert (home_dir / "skills" / grad_skill_name / "SKILL.md").is_file()
    assert grad_skill_name in reg.require("buyer_cold").spec.skills

    # Proof-of-Growth report summarizes all applied upgrades and disconfirmed predictions
    rep = gd.growth_report()
    assert rep["approved_count"] >= 2
    assert rep["disconfirmed_predictions_count"] >= 1
    assert "Proof-of-Growth Report" in rep["markdown"]


def test_growth_daemon_watch_and_mission_studio_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home_dir = tmp_path / "home_daemon"
    (home_dir / "people").mkdir(parents=True)
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))

    proj_dir = _run_gtm_mission(tmp_path, home_dir, name="watched_mission")
    record_outcome(
        proj_dir,
        result="fail",
        source="ci-audit",
        summary="Missed broken link in hero CTA",
        missed_issues=["Dead URL in hero CTA button"],
    )

    # 1. GrowthDaemon sweeps parent directory and discovers watched_mission automatically
    daemon = GrowthDaemon([tmp_path], interval_sec=1.0)
    first_sweep = daemon.sweep_once()
    assert len(first_sweep) == 1
    assert first_sweep[0]["status"] == "REFLECTED"
    assert len(first_sweep[0]["new_proposals"]) >= 1

    # Idempotent second sweep: trace digest unchanged -> UNCHANGED
    second_sweep = daemon.sweep_once()
    assert second_sweep[0]["status"] == "UNCHANGED"

    # 2. CLI `porg evolve growth --report` and `porg evolve watch --once`
    assert cli_main(["evolve", "growth", "--report", "--json"]) == 0
    rep_json = json.loads(capsys.readouterr().out)
    assert rep_json["pending_count"] >= 1

    assert cli_main(["evolve", "watch", "--roots", str(tmp_path), "--once", "--json"]) == 0
    watch_json = json.loads(capsys.readouterr().out)
    assert watch_json["status"] == "swept"

    # 3. Mission Studio live HTTP endpoints (/api/outcome + /api/growth/resolve)
    srv = serve_mission_studio(project_dir=proj_dir, host="127.0.0.1", port=0)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    csrf = srv.csrf_token  # type: ignore[attr-defined]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        code, st = _http_json(f"{base}/api/state")
        assert code == 200
        assert st["growth"]["pending_count"] >= 1

        code, out_res = _http_json(
            f"{base}/api/outcome",
            method="POST",
            csrf=csrf,
            payload={
                "result": "fail",
                "source": "live-user",
                "summary": "Mobile header overlapped CTA button",
                "missed_issues": ["Mobile viewport overlap on hero CTA"],
            },
        )
        assert code == 200
        assert out_res["reflection"]["status"] == "REFLECTED"

        code, resolved = _http_json(
            f"{base}/api/growth/resolve",
            method="POST",
            csrf=csrf,
            payload={"approve_all": True, "action": "approve"},
        )
        assert code == 200
        assert resolved["applied_count"] >= 1
    finally:
        srv.shutdown()
        srv.server_close()
