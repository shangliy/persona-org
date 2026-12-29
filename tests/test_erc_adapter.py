"""Tests for zero-dependency ERC Phase 1 adapters (ERC-8434 AID, ERC-8338 Assets, ERC-8419 KYA, ERC-8414/8471 Task Receipts)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from persona_org import (
    BundleVerificationError,
    ERC_AID_SCHEMA_VERSION,
    ERC_RECEIPT_SCHEMA_VERSION,
    PeopleRegistry,
    build_erc8414_task_receipt,
    export_erc8434_aid,
    export_person,
    install_starter_pack,
    prepare_mission,
    record_outcome,
    verify_erc8414_task_receipt,
    verify_erc8434_aid,
)
from persona_org.cli import main as cli_main
from persona_org.gate import record_gate_decision


def test_erc8434_aid_export_verify_and_tamper_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home = tmp_path / "org_home"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home))
    reg = PeopleRegistry(global_dir=home / "people")
    install_starter_pack(registry=reg, skills_dest_dir=home / "skills")

    rt = reg.require("rev_code")
    rt.record_step_outcome(
        project_id="secret-client-repo",
        decision_id="dec-01",
        verdict="REQUEST_CHANGES",
        cost_usd=0.08,
        tokens=3100,
        validator_ok=True,
    )

    # Export via export_person(..., target="erc8434")
    res = export_person(
        rt,
        target="erc8434",
        public=True,
        extra_skill_dirs=[home / "skills"],
        endpoint_url="https://agents.example.org/rev_code",
    )
    assert res["status"] == "exported"
    assert res["target"] == "erc8434"
    payload = json.loads(res["content"])
    assert payload["schema_version"] == ERC_AID_SCHEMA_VERSION
    assert set(payload["erc_standards"]) == {"ERC-8434", "ERC-8338", "ERC-8419", "ERC-8548"}
    assert payload["aid"]["person_id"] == "rev_code"
    assert payload["aid"]["is_blind_critic"] is True
    assert payload["erc8419_kya"]["private_pool_exposed"] is False
    assert payload["erc8419_kya"]["private_history_redacted"] is True
    assert "secret-client-repo" not in res["content"]
    assert payload["erc8548_trial_balance"]["total_steps"] == 1
    assert payload["erc8548_trial_balance"]["projects_count"] == 1
    assert len(payload["erc8338_assets"]["skills"]) == 1
    assert len(payload["erc8338_assets"]["skills"][0]["md_sha256"]) == 64
    assert len(payload["erc8338_assets"]["skills"][0]["package_sha256"]) == 64

    # Verification passes on untampered payload & file
    aid_file = tmp_path / "rev_code.erc8434.json"
    aid_file.write_text(res["content"], encoding="utf-8")
    v_ok = verify_erc8434_aid(aid_file)
    assert v_ok["ok"] is True
    assert v_ok["person_id"] == "rev_code"

    # Tampered trial balance fails both KYA commitment and integrity digest
    tampered = json.loads(res["content"])
    tampered["erc8548_trial_balance"]["total_steps"] = 999
    v_bad = verify_erc8434_aid(tampered)
    assert v_bad["ok"] is False
    assert any("ERC-8419" in e for e in v_bad["errors"])
    assert any("aid_sha256 mismatch" in e for e in v_bad["errors"])

    # CLI roundtrip: export --to erc8434 & people verify <aid.json>
    cli_aid = tmp_path / "cli_rev.erc8434.json"
    assert cli_main(["people", "export", "rev_code", "--to", "erc8434", "--out", str(cli_aid), "--json"]) == 0
    capsys.readouterr()
    assert cli_main(["people", "verify", str(cli_aid), "--json"]) == 0
    v_cli = json.loads(capsys.readouterr().out)
    assert v_cli["ok"] is True


def test_erc8434_enforces_fail_closed_privacy_firewall(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "org_home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home))
    (home / "privacy_denylist.txt").write_text("TopSecretCodename\n", encoding="utf-8")
    reg = PeopleRegistry(global_dir=home / "people")
    rt = reg.create(
        "leaky_agent",
        persona="blind_reviewer",
        display_name="Leaky Agent",
        traits=["Built for TopSecretCodename internal audit."],
        scope="global",
    )
    with pytest.raises(BundleVerificationError, match="denylisted term"):
        export_erc8434_aid(rt, public=True)


def test_erc8414_task_receipt_build_verify_tamper_and_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from persona_org import GateSpec

    home = tmp_path / "org_home"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home))
    proj_dir = tmp_path / "bounty_proj"
    prepare_mission(
        "Audit and fix JWT refresh race condition",
        dest=proj_dir,
        domain="coding-software",
        has_dry_run=True,
    )

    # Append a deterministic Gate pass, a blind review APPROVE, and a real-world pass outcome
    dec_path = proj_dir / ".team" / "decisions.jsonl"
    dec_path.parent.mkdir(parents=True, exist_ok=True)
    record_gate_decision(
        proj_dir,
        GateSpec(name="verify_gate", cmd="pytest -q"),
        {
            "gate_name": "verify_gate",
            "verdict": "GATE_PASS",
            "exit_code": 0,
            "cmd": "pytest -q",
            "duration_sec": 1.2,
            "diff_sha256": "a" * 64,
        },
    )
    with dec_path.open("a", encoding="utf-8") as fh:
        fh.write(
            json.dumps(
                {
                    "decision_id": "dec-blind-1",
                    "persona": "blind_reviewer",
                    "person_id": "rev_code",
                    "protocol": "BLIND_REVIEW",
                    "verdict": "APPROVE",
                    "validator_ok": True,
                    "cost_usd": 0.04,
                    "total_tokens": 1800,
                }
            )
            + "\n"
        )
    record_outcome(
        proj_dir,
        result="pass",
        summary="Merged PR #42 cleanly; zero regressions in production.",
        source="ci",
    )

    rec = build_erc8414_task_receipt(proj_dir, task_id="bounty-42", reward_hint="50 USDC")
    assert rec["status"] == "receipt_generated"
    assert rec["task_status"] == "VERIFIED_COMPLETE"
    payload = rec["payload"]
    assert payload["schema_version"] == ERC_RECEIPT_SCHEMA_VERSION
    assert payload["task"]["task_id"] == "bounty-42"
    assert payload["task"]["reward_hint"] == "50 USDC"
    assert payload["erc8471_dispute_evidence"]["gates_passed"] == 1
    assert len(payload["erc8471_dispute_evidence"]["blind_reviews"]) == 1
    assert len(payload["erc8471_dispute_evidence"]["real_world_outcomes"]) == 1
    assert payload["erc8548_trial_balance"]["total_tokens"] == 1800

    # Verify offline passes
    v_ok = verify_erc8414_task_receipt(payload)
    assert v_ok["ok"] is True
    assert v_ok["task_status"] == "VERIFIED_COMPLETE"

    # Tampered evidence root fails verification
    bad_payload = json.loads(rec["content"])
    bad_payload["erc8471_dispute_evidence"]["evidence_digests"].append("f" * 64)
    v_bad = verify_erc8414_task_receipt(bad_payload)
    assert v_bad["ok"] is False
    assert any("evidence_merkle_root mismatch" in e for e in v_bad["errors"])
    assert any("receipt_sha256 mismatch" in e for e in v_bad["errors"])

    # CLI roundtrip: porg --workspace <dir> evolve receipt --out <file> && porg evolve receipt --verify <file>
    rec_file = tmp_path / "bounty_42.receipt.json"
    assert (
        cli_main(
            [
                "--workspace",
                str(proj_dir),
                "evolve",
                "receipt",
                "--task-id",
                "bounty-42",
                "--reward",
                "50 USDC",
                "--out",
                str(rec_file),
                "--json",
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert rec_file.is_file()

    assert cli_main(["evolve", "receipt", "--verify", str(rec_file), "--json"]) == 0
    v_cli = json.loads(capsys.readouterr().out)
    assert v_cli["ok"] is True
    assert v_cli["task_id"] == "bounty-42"

    # Privacy firewall blocks denylisted term in receipt goal/outcome
    deny = tmp_path / "deny.txt"
    deny.write_text("production\n", encoding="utf-8")
    with pytest.raises(BundleVerificationError, match="denylisted term"):
        build_erc8414_task_receipt(proj_dir, denylist_path=deny)
