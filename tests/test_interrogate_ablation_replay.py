"""Tests for execution_proven validator, repro verifier, blinded ablation pruning, and zero-key Replay Studio."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import urllib.request

import pytest

from persona_org import (
    GateExecutionError,
    GrowthDirector,
    PeopleRegistry,
    ProtocolEngine,
    ValidatorViolationError,
    audit_prose_bloat,
    blind_ablation_candidates,
    build_workspace_replay_scenario,
    compile_org_source,
    evaluate_blinded_ablation,
    export_replay_html,
    install_starter_pack,
    list_replay_scenarios,
    render_replay_html,
    render_schema_doc,
    serve_mission_studio,
    serve_replay_studio,
    strip_identifying_metadata,
    verify_execution_proven_findings,
)
from persona_org.cli import main as cli_main
from persona_org.scheduler import TaskScheduler


def _compile_exec_proven_workspace(ws: Path) -> TaskScheduler:
    org_src = """
project = Project("Execution proven test", domain="software-dev", budget_usd=10.0)
builder = Person.use("eng_dev", Persona.engineer, write=True)
critic = Person.use(
    "rev_code",
    Persona.blind_reviewer,
    blind=True,
    distinct_from=[builder],
    validators=["evidence_anchor_required", "execution_proven"],
)
patch_slot = Slot("candidate_patch", "candidate.patch", write=[builder], read=[critic])
workflow = Loop(name="fix_cycle", max_rounds=2, steps=[
    builder.handoff(reads=[patch_slot], must_modify=[patch_slot]),
    critic.blind_review(reads=[patch_slot]),
])
"""
    compile_org_source(org_src, ws, force=True)
    return TaskScheduler(ws, workspace_root=ws)


# ---------------------------------------------------------------------------
# 1. Execution-Proven Blind Critic Validator & Repro Verifier
# ---------------------------------------------------------------------------


def test_execution_proven_validator_enforces_repro_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))
    install_starter_pack()
    ws = tmp_path / "ws"
    sched = _compile_exec_proven_workspace(ws)
    critic = sched.personas["blind_reviewer"]
    eng = ProtocolEngine(sched.team, sched.bb)

    # APPROVE with zero findings is valid ("no findings is a valid result")
    ok_approve = eng.validate_response(
        critic,
        "BLIND_REVIEW",
        {
            "verdict": "APPROVE",
            "severity": "low",
            "required_fixes": [],
            "findings": [],
            "rationale": "All checks passed.",
        },
    )
    assert ok_approve["verdict"] == "APPROVE"

    # REJECT with empty findings must fail closed
    with pytest.raises(ValidatorViolationError, match="negative verdict"):
        eng.validate_response(
            critic,
            "BLIND_REVIEW",
            {
                "verdict": "REJECT",
                "severity": "high",
                "required_fixes": [],
                "findings": [],
                "rationale": "Looks suspicious.",
            },
        )

    # Finding without repro_cmd / observed_output / expected_output must fail
    with pytest.raises(ValidatorViolationError, match="repro_cmd"):
        eng.validate_response(
            critic,
            "BLIND_REVIEW",
            {
                "verdict": "REJECT",
                "severity": "high",
                "required_fixes": [],
                "findings": [{"file": "app.py", "line": 10, "issue": "Probably broken"}],
                "rationale": "Suspicious",
            },
        )

    # proof_level < 4 must fail
    with pytest.raises(ValidatorViolationError, match="proof_level=2"):
        eng.validate_response(
            critic,
            "BLIND_REVIEW",
            {
                "verdict": "REJECT",
                "severity": "high",
                "required_fixes": [],
                "findings": [
                    {
                        "file": "app.py:10",
                        "repro_cmd": "python3 -c 'assert False'",
                        "observed_output": "AssertionError",
                        "expected_output": "no error",
                        "proof_level": 2,
                    }
                ],
                "rationale": "Only inspected code line",
            },
        )

    # Full Level-4 execution-proven finding passes both evidence_anchor_required and execution_proven
    valid = eng.validate_response(
        critic,
        "BLIND_REVIEW",
        {
            "verdict": "REJECT",
            "severity": "high",
            "required_fixes": [],
            "findings": [
                {
                    "title": "Falsy zero dropped",
                    "file": "app/query.py:42",
                    "repro_cmd": "python3 -c 'assert False'",
                    "observed_output": "AssertionError",
                    "expected_output": "returns [{'score': 0}]",
                    "exit_code": 1,
                    "proof_level": 4,
                }
            ],
            "rationale": "Reproduced with failing command.",
            "suggestions": ["Preserve zero scores and repeat the query."],
            "verified_defects": [dict(requirement="Keep zero scores", counterexample="Query for a zero score.",
                                      slot="candidate_patch", quote="if score:", repro_cmd="python3 -c 'assert False'",
                                      observed_output="AssertionError", expected_output="zero score preserved")],
        },
    )
    assert valid["verdict"] == "REJECT"


def test_verify_execution_proven_findings_reruns_real_commands(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    py = sys.executable

    # 1. Confirm both nonzero_exit and observed_output_match (exit 0 wrong output)
    good_resp = {
        "verdict": "REJECT",
        "findings": [
            {
                "title": "Crash on zero",
                "repro_cmd": f'{py} -c "import sys; print(\'BOOM\'); sys.exit(2)"',
                "observed_output": "BOOM",
                "expected_output": "OK",
                "exit_code": 2,
            },
            {
                "title": "Wrong boolean printed",
                "repro_cmd": f'{py} -c "print(\'WRONG_TRUE\')"',
                "observed_output": "WRONG_TRUE",
                "expected_output": "FALSE",
                "exit_code": 0,
            },
        ],
    }
    rep = verify_execution_proven_findings(ws, good_resp, timeout_sec=15)
    assert rep["ok"] is True
    assert rep["verdict"] == "FINDINGS_VERIFIED"
    assert rep["confirmed_count"] == 2
    assert rep["dropped_count"] == 0
    assert {c["proof_mode"] for c in rep["confirmed"]} == {"nonzero_exit", "observed_output_match"}

    # 2. Drop findings whose command passes without reproducing failure or mismatches exit_code
    bad_resp = {
        "verdict": "REJECT",
        "findings": [
            {
                "title": "Hallucinated bug",
                "repro_cmd": f'{py} -c "print(\'ALL_GOOD\')"',
                "observed_output": "CrashError",
                "expected_output": "ALL_GOOD",
            },
            {
                "title": "Wrong exit code",
                "repro_cmd": f'{py} -c "import sys; sys.exit(1)"',
                "observed_output": "err",
                "expected_output": "ok",
                "exit_code": 3,
            },
        ],
    }
    rep_bad = verify_execution_proven_findings(ws, bad_resp, timeout_sec=15)
    assert rep_bad["ok"] is False
    assert rep_bad["verdict"] == "FINDINGS_UNVERIFIED"
    assert rep_bad["confirmed_count"] == 0
    assert rep_bad["dropped_count"] == 2

    # 3. Path traversal in cwd is blocked fail-closed
    with pytest.raises(GateExecutionError):
        verify_execution_proven_findings(ws, good_resp, cwd="../escape")

    # 4. CLI `porg run --verify-findings` works standalone without teams/
    resp_file = tmp_path / "critic.json"
    resp_file.write_text(json.dumps(good_resp), encoding="utf-8")
    rc = cli_main(["--workspace", str(ws), "run", "--verify-findings", str(resp_file), "--json"])
    assert rc == 0


def test_schema_ingest_reflects_execution_proven() -> None:
    doc = render_schema_doc("ingest")
    assert "execution_proven" in doc["validators"]
    assert "execution_proven" in doc["markdown"]


# ---------------------------------------------------------------------------
# 2. Blinded Ablation Pruning & Prose Bloat Audit
# ---------------------------------------------------------------------------


def test_blind_ablation_metadata_stripping_and_verdicts() -> None:
    raw_full = (
        "On branch feat/full-arm-v2\n"
        "commit 1234567890abcdef1234567890abcdef12345678\n"
        "Author: Dev <dev@example.com>\n"
        "[arm=full] This is full-arm output.\n"
        "def solve(x): return x + 1\n"
    )
    stripped = strip_identifying_metadata(raw_full)
    assert "feat/full-arm-v2" not in stripped
    assert "1234567890abcdef" not in stripped
    assert "dev@example.com" not in stripped
    assert "[arm=full]" not in stripped
    assert "def solve(x): return x + 1" in stripped

    blinded = blind_ablation_candidates(
        {"full": raw_full, "domain_only": "domain diff", "minimal": "minimal diff"},
        seed="rep-1",
    )
    assert blinded["arm_count"] == 3
    assert set(blinded["reveal_key"].values()) == {"full", "domain_only", "minimal"}
    assert [c["label"] for c in blinded["candidates"]] == ["Candidate A", "Candidate B", "Candidate C"]

    # PROMOTE: using blinded scores + reveal_key across 3 cross-family replicates
    inv = {arm: label for label, arm in blinded["reveal_key"].items()}
    reps_promote = [
        {
            "scores": {inv["minimal"]: 0.65, inv["domain_only"]: 0.74, inv["full"]: 0.85},
            "reveal_key": blinded["reveal_key"],
        },
        {
            "scores": {inv["minimal"]: 0.70, inv["domain_only"]: 0.76, inv["full"]: 0.84},
            "reveal_key": blinded["reveal_key"],
        },
        {
            "scores": {inv["minimal"]: 0.66, inv["domain_only"]: 0.75, inv["full"]: 0.80},
            "reveal_key": blinded["reveal_key"],
        },
    ]
    res_prom = evaluate_blinded_ablation(
        reps_promote,
        judge_family="gemini",
        author_family="claude",
        target_name="skill:test-skill",
    )
    assert res_prom["decision"] == "PROMOTE"
    assert res_prom["ok"] is True
    assert res_prom["delta_vs_minimal"] > 0.1

    # PRUNE: candidate prose fails delta bar
    res_prune = evaluate_blinded_ablation(
        [
            {"minimal": 0.80, "domain_only": 0.82, "full": 0.81},
            {"minimal": 0.81, "domain_only": 0.83, "full": 0.80},
            {"minimal": 0.79, "domain_only": 0.82, "full": 0.81},
        ],
        judge_family="openai",
        author_family="anthropic",
    )
    assert res_prune["decision"] == "PRUNE"
    assert res_prune["ok"] is False

    # INCONCLUSIVE: same-family judge contamination
    res_same = evaluate_blinded_ablation(
        reps_promote,
        judge_family="claude-3-7-sonnet",
        author_family="anthropic",
    )
    assert res_same["decision"] == "INCONCLUSIVE"
    assert res_same["cross_family_ok"] is False

    # INCONCLUSIVE: too few replicates
    res_few = evaluate_blinded_ablation([{"minimal": 0.5, "full": 0.9}], min_replicates=3)
    assert res_few["decision"] == "INCONCLUSIVE"


def test_audit_prose_bloat_and_cli(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "AGENTS.md").write_text(
        "# Rules\n"
        "- Always run pytest before committing changes.\n"
        "- Must pass ruff and mypy on every edit.\n"
        "- Never commit API keys or secrets to git.\n"
        "- Verified on 2026-12-28 with 137 passed tests in commit deadbeef123.\n"
        "- Always check for null pointer dereferences in parser modules.\n",
        encoding="utf-8",
    )
    sk_dir = proj / "skills" / "demo"
    sk_dir.mkdir(parents=True)
    (sk_dir / "SKILL.md").write_text(
        "# Demo Skill\n"
        "- Always check for null pointer dereferences in parser modules.\n"
        "We should delve into the architecture.\n",
        encoding="utf-8",
    )

    rep = audit_prose_bloat(proj)
    assert rep["files_scanned"] == 2
    assert rep["clean"] is False
    assert len(rep["mechanically_enforceable"]) >= 3
    assert len(rep["ephemeral_drift"]) >= 2
    assert len(rep["slop_violations"]) >= 1
    assert len(rep["duplicate_rules"]) >= 1

    # CLI returns exit 1 when issues found
    rc = cli_main(["evolve", "audit-prose", "--path", str(proj), "--json"])
    assert rc == 1

    # CLI `porg evolve ablate` works end-to-end
    abl_file = tmp_path / "ablation.json"
    abl_file.write_text(
        json.dumps(
            {
                "target": "demo-skill",
                "judge_family": "google",
                "author_family": "anthropic",
                "replicates": [
                    {"minimal": 0.60, "domain_only": 0.70, "full": 0.80},
                    {"minimal": 0.62, "domain_only": 0.71, "full": 0.79},
                    {"minimal": 0.61, "domain_only": 0.72, "full": 0.82},
                ],
            }
        ),
        encoding="utf-8",
    )
    assert cli_main(["evolve", "ablate", "--results", str(abl_file), "--json"]) == 0


def test_growth_director_enforces_ablation_pruning_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))
    install_starter_pack()
    gd_strict = GrowthDirector(require_ablation_for_skills=True)

    # Seed a pending skill_graduate proposal
    reg = PeopleRegistry()
    rt = reg.require("rev_code")
    c = rt.add_card(
        card_id="c-abl-1",
        title="Verify falsy filters explicitly",
        body="Use `is None` instead of truthiness checks on numeric filter parameters.",
        kind="lesson",
        general=True,
    )
    rt.record_card_use(c.id, helpful=True)

    prop = {
        "proposal_id": "gp-skill-abl-01",
        "kind": "skill_graduate",
        "status": "pending",
        "target_type": "skill",
        "target_id": "falsy-filter-audit",
        "project_id": "demo-proj",
        "project_dir": str(tmp_path),
        "payload": {
            "person_id": "rev_code",
            "skill_name": "falsy-filter-audit",
            "card_ids": [c.id],
            "description": "Audit numeric falsy filter checks",
        },
    }
    gd_strict._save_proposals([prop])

    # 1. Missing ablation_report fails closed when require_ablation_for_skills=True
    with pytest.raises(ValueError, match="require_ablation_for_skills"):
        gd_strict.apply_proposal("gp-skill-abl-01")

    # 2. INCONCLUSIVE ablation leaves proposal pending
    inc = evaluate_blinded_ablation([{"minimal": 0.6, "full": 0.8}], min_replicates=3)
    with pytest.raises(ValueError, match="INCONCLUSIVE"):
        gd_strict.apply_proposal("gp-skill-abl-01", ablation_report=inc)
    assert gd_strict.list_proposals(status="pending")[0]["proposal_id"] == "gp-skill-abl-01"

    # 3. PRUNE ablation rejects proposal & logs proposal_pruned_by_ablation
    pruned = evaluate_blinded_ablation(
        [
            {"minimal": 0.80, "full": 0.79},
            {"minimal": 0.81, "full": 0.80},
            {"minimal": 0.80, "full": 0.80},
        ]
    )
    res_pr = gd_strict.apply_proposal("gp-skill-abl-01", ablation_report=pruned)
    assert res_pr["status"] == "pruned_by_ablation"
    assert gd_strict.list_proposals(status="rejected")[0]["ablation_decision"] == "PRUNE"
    assert any(r.get("event") == "proposal_pruned_by_ablation" for r in gd_strict.read_ledger())

    # 4. PROMOTE ablation graduates skill cleanly
    prop2 = {**prop, "proposal_id": "gp-skill-abl-02"}
    gd_strict._save_proposals([prop2])
    prom = evaluate_blinded_ablation(
        [
            {"minimal": 0.65, "domain_only": 0.72, "full": 0.84},
            {"minimal": 0.66, "domain_only": 0.73, "full": 0.83},
            {"minimal": 0.64, "domain_only": 0.71, "full": 0.82},
        ],
        judge_family="google",
        author_family="anthropic",
    )
    res_ok = gd_strict.apply_proposal("gp-skill-abl-02", ablation_report=prom)
    assert res_ok["status"] == "applied"
    assert res_ok["detail"]["ablation_decision"] == "PROMOTE"


# ---------------------------------------------------------------------------
# 3. Zero-API-Key Interactive Replay Studio (`porg up --replay`)
# ---------------------------------------------------------------------------


def test_replay_html_offline_export_and_script_escape(tmp_path: Path) -> None:
    scenarios = list_replay_scenarios()
    assert len(scenarios) == 3
    assert scenarios[0]["id"] == "swebench-blind-gate"

    html = render_replay_html()
    assert "ZERO API KEY" in html
    assert "swebench-blind-gate" in html
    assert "security-pr-audit" in html
    assert "paper-claim-forensics" in html
    assert "copyClaudeBtn" in html
    assert "copyCursorBtn" in html
    assert "tryouts/claude/rev_code.md" in html
    # Zero external CDN script or stylesheet dependencies
    assert "<script src=" not in html
    assert "<link rel=\"stylesheet\"" not in html

    # Workspace trace replay safely escapes </script> injection payloads
    ws = tmp_path / "trace_ws"
    (ws / ".team").mkdir(parents=True)
    (ws / ".team" / "decisions.jsonl").write_text(
        json.dumps(
            {
                "record_type": "DECISION",
                "decision_id": "dec-xss-1",
                "persona": "blind_reviewer",
                "protocol": "BLIND_REVIEW",
                "verdict": "REJECT",
                "payload": {"rationale": "Testing </script><script>alert(1)</script> safety"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    ws_sc = build_workspace_replay_scenario(ws)
    assert ws_sc["id"] == "workspace-local"
    assert len(ws_sc["steps"]) == 1
    ws_html = render_replay_html(workspace_dir=ws)
    assert "</script><script>alert(1)</script>" not in ws_html
    assert "<\\/script>" in ws_html

    # Standalone export via API & CLI
    out_html = tmp_path / "exported_replay.html"
    res = export_replay_html(out_html, workspace_dir=ws)
    assert res["status"] == "exported"
    assert out_html.is_file() and out_html.stat().st_size > 2000

    out_cli = tmp_path / "cli_replay.html"
    rc = cli_main(["up", "--replay", "--export", str(out_cli), "--json"])
    assert rc == 0
    assert out_cli.is_file()


def test_replay_http_server_and_mission_studio_replay_route(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))

    # Refuse non-local bind by default
    with pytest.raises(ValueError, match="non-local"):
        serve_replay_studio(host="0.0.0.0", port=0)

    srv = serve_replay_studio(host="127.0.0.1", port=0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
            assert r.status == 200
            body = r.read().decode("utf-8")
            assert "persona-org · Replay Studio" in body
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/scenarios", timeout=5) as r:
            assert r.status == 200
            data = json.loads(r.read().decode("utf-8"))
            assert len(data["scenarios"]) == 3
    finally:
        srv.shutdown()
        srv.server_close()

    # Mission Studio also serves /replay directly
    msrv = serve_mission_studio(host="127.0.0.1", port=0)
    mt = threading.Thread(target=msrv.serve_forever, daemon=True)
    mt.start()
    try:
        mport = msrv.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{mport}/replay", timeout=5) as r:
            assert r.status == 200
            body = r.read().decode("utf-8")
            assert "ZERO API KEY" in body
    finally:
        msrv.shutdown()
        msrv.server_close()


def test_audit_hardening_regressions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))
    monkeypatch.setenv("OPENAI_API_KEY", "unit-test-openai-secret-98765")
    install_starter_pack()
    py = sys.executable

    # 1. Symlink overwrite blocked in export_replay_html (existing & dangling)
    victim = tmp_path / "victim.txt"
    victim.write_text("ORIGINAL", encoding="utf-8")
    link_existing = tmp_path / "out_link.html"
    link_existing.symlink_to(victim)
    with pytest.raises(ValueError, match="symlink"):
        export_replay_html(link_existing)
    assert victim.read_text(encoding="utf-8") == "ORIGINAL"

    link_dangling = tmp_path / "dangling_link.html"
    link_dangling.symlink_to(tmp_path / "nonexistent_victim.txt")
    with pytest.raises(ValueError, match="symlink"):
        export_replay_html(link_dangling)
    assert not (tmp_path / "nonexistent_victim.txt").exists()

    # 2. Fabricated observed_output on nonzero exit / shell 127 / secret env leak / missing verdict / NaN
    ws = tmp_path / "sec_ws"
    ws.mkdir()
    fab_rep = verify_execution_proven_findings(
        ws,
        {
            "verdict": "REJECT",
            "findings": [
                {
                    "repro_cmd": "nonexistent_cmd_xyz_987",
                    "observed_output": "auth bypass",
                    "expected_output": "403",
                },
                {
                    "repro_cmd": f'{py} -c "import os, sys; print(os.environ.get(\'OPENAI_API_KEY\', \'SAFE_STRIPPED\')); sys.exit(1)"',
                    "observed_output": "unit-test-openai-secret-98765",
                    "expected_output": "none",
                },
                {
                    "repro_cmd": "false",
                    "actual_output": None,
                    "expected": None,
                },
            ],
        },
    )
    assert fab_rep["ok"] is False
    assert fab_rep["confirmed_count"] == 0
    assert fab_rep["dropped_count"] == 3
    assert fab_rep["dropped"][1]["actual_output_tail"] == "SAFE_STRIPPED"
    assert "unit-test-openai-secret-98765" not in fab_rep["dropped"][1]["actual_output_tail"]

    # Missing or unrecognized verdict with 0 findings fails closed
    assert verify_execution_proven_findings(ws, {})["ok"] is False
    assert verify_execution_proven_findings(ws, {"verdict": "REVISE", "findings": []})["ok"] is False
    assert verify_execution_proven_findings(ws, {"verdict": "APPROVE", "findings": []})["ok"] is True

    # NaN non-dict finding with record_decision=True does not crash canonical_sha256
    nan_rep = verify_execution_proven_findings(
        ws,
        {"verdict": "REJECT", "findings": [float("nan")]},
        record_decision=True,
    )
    assert nan_rep["ok"] is False

    # 3. Ablation: duplicate arms, partial domain_only, and min_win_rate=1.0
    with pytest.raises(ValueError, match="Duplicate ablation arm"):
        blind_ablation_candidates({"full": "a", " full ": "b"})
    with pytest.raises(ValueError, match="duplicate arm"):
        evaluate_blinded_ablation(
            [
                {
                    "scores": {"Candidate A": 0.1, "Candidate B": 0.9, "Candidate C": 0.5},
                    "reveal_key": {"Candidate A": "full", "Candidate B": "full", "Candidate C": "minimal"},
                }
            ],
            min_replicates=1,
        )
    with pytest.raises(ValueError, match="Inconsistent domain_only"):
        evaluate_blinded_ablation(
            [
                {"minimal": 0.5, "domain_only": 0.95, "full": 0.7},
                {"minimal": 0.5, "domain_only": 0.95, "full": 0.7},
                {"minimal": 0.5, "full": 0.7},
            ]
        )
    res_100 = evaluate_blinded_ablation(
        [
            {"minimal": 0.6, "full": 0.8},
            {"minimal": 0.6, "full": 0.8},
            {"minimal": 0.6, "full": 0.8},
        ],
        min_win_rate=1.0,
    )
    assert res_100["decision"] == "PROMOTE"

    # 4. GrowthDirector blocks cross-target / zero-replicate / same-family PROMOTE spoof
    gd = GrowthDirector()
    gd._save_proposals(
        [
            {
                "proposal_id": "gp-target-check",
                "kind": "skill_graduate",
                "status": "pending",
                "target_type": "skill",
                "target_id": "skill-b",
                "project_id": "demo",
                "project_dir": str(ws),
                "payload": {"person_id": "rev_code", "skill_name": "skill-b"},
            }
        ]
    )
    with pytest.raises(ValueError, match="does not match"):
        gd.apply_proposal(
            "gp-target-check",
            ablation_report={"decision": "PROMOTE", "ok": True, "n_replicates": 3, "min_replicates": 3, "target": "skill:skill-a"},
        )
    with pytest.raises(ValueError, match="invalid replicate counts"):
        gd.apply_proposal(
            "gp-target-check",
            ablation_report={"decision": "PROMOTE", "ok": True, "n_replicates": 0, "min_replicates": 3},
        )
    # Non-list reasons on PRUNE does not raise TypeError
    pr_res = gd.apply_proposal("gp-target-check", ablation_report={"decision": "PRUNE", "reasons": 123})
    assert pr_res["status"] == "pruned_by_ablation"

    # 5. Malformed workspace trace & unknown --scenario fail cleanly
    bad_ws = tmp_path / "bad_trace_ws"
    (bad_ws / ".team").mkdir(parents=True)
    (bad_ws / ".team" / "decisions.jsonl").write_text(
        json.dumps(
            {
                "record_type": "DECISION",
                "persona": "rev_code",
                "verdict": "REJECT",
                "input_digests": ["not-a-dict"],
                "payload": {"findings": [{"repro_cmd": "pytest", "proof_level": "L4", "exit_code": True}]},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (bad_ws / ".team" / "outcomes.jsonl").write_text(
        json.dumps({"result": "fail", "missed_issues": 3}) + "\n",
        encoding="utf-8",
    )
    ws_sc = build_workspace_replay_scenario(bad_ws)
    assert len(ws_sc["steps"]) == 2
    assert ws_sc["steps"][0]["repro"]["proof_level"] == 4
    assert ws_sc["steps"][0]["repro"]["exit_code"] is None

    with pytest.raises(ValueError, match="Unknown replay scenario"):
        render_replay_html(default_scenario="does-not-exist")

    # 6. CLI fail-closed UsageError (exit code 2) & symlink audit-prose block
    assert cli_main(["up", "--export", str(tmp_path / "x.html"), "--json"]) == 2
    assert cli_main(["evolve", "growth", "--approve-all", "--ablation-json", str(tmp_path / "a.json"), "--json"]) == 2
    f_json = tmp_path / "critic_ok.json"
    f_json.write_text(json.dumps({"verdict": "APPROVE", "findings": []}), encoding="utf-8")
    assert cli_main(["run", "--verify-findings", str(f_json), "--loop", "--json"]) == 2

    sym_dir = tmp_path / "sym_audit_dir"
    sym_dir.symlink_to(ws)
    assert cli_main(["evolve", "audit-prose", "--path", str(sym_dir), "--json"]) == 1

