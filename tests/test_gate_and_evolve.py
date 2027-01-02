"""Tests for persona-org v0.2 Slim Core: native Gate(...) primitive, trace-driven `porg evolve`, and 6-verb CLI."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from persona_org.cli import build_parser, main as cli_main
from persona_org.gate import GateExecutionError, GateSpec, run_gate
from persona_org.org_dsl import OrgDSLCompileError, compile_org_source, decompile_project_to_org_py, parse_org_dsl
from persona_org.org_synth import diagnose_project_org, evolve_org_py, synthesize_org
from persona_org.providers import DryRunProvider
from persona_org.scheduler import TaskScheduler


def _git_init_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)
    (repo_dir / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo_dir, check=True)


def test_org_dsl_gate_compile_decompile_roundtrip_and_static_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))

    good_org = """
project = Project("Fix tricky ORM bug", domain="software-dev", budget_usd=10.0)
builder = Person("eng_lin", Persona.engineer, write=True)
critic = Person("rev_vera", Persona.blind_reviewer, blind=True, distinct_from=[builder], validators=["evidence_anchor_required"])
advisor = Person("arch_kai", Persona.architect)

slot_diff = Slot("candidate_patch", "candidate.patch", write=[builder], read=[advisor, critic])
slot_gate = Slot("gate_report", "gate_report.json", read=[builder, advisor, critic], format="json")
slot_notes = Slot("solver_notes", "solver_notes.md", write=[builder], read=[advisor], blind_hidden=True)

gate_verify = Gate(
    "verify_gate",
    cmd="python3 -c 'print(123)'",
    cwd=".",
    require_non_empty_diff=True,
    require_diff_changed_slot=slot_diff,
    output_slot=slot_gate,
)

workflow = Loop(
    name="fix_cycle",
    max_rounds=2,
    human_gate=["APPROVE_MERGE"],
    steps=[
        builder.handoff(reads=[slot_diff], must_modify=[slot_diff, slot_notes]),
        critic.blind_review(reads=[slot_diff]),
        advisor.evidence_rebuttal(reads=[slot_diff, slot_gate, "decisions"], must_modify=[slot_diff]),
        gate_verify.check(),
    ],
)
"""
    ws = tmp_path / "proj"
    res = compile_org_source(good_org, ws, force=True)
    assert res["status"] == "compiled"

    # Decompile round-trip preserves Gate(...) and gate.check() and re-parses cleanly
    dec = decompile_project_to_org_py(ws)
    assert "Gate('verify_gate'" in dec
    assert "verify_gate.check()" in dec
    ir2 = parse_org_dsl(dec)
    assert len(ir2.gates) == 1
    assert ir2.gates[0].name == "verify_gate"

    # Static fail-closed checks on unsafe Gate definitions
    bad_noop = (
        good_org.replace('"verify_gate",', 'name="verify_gate",')
        .replace("cmd=\"python3 -c 'print(123)'\",", "")
        .replace("require_non_empty_diff=True,", "")
        .replace("require_diff_changed_slot=slot_diff,", "")
    )
    with pytest.raises(OrgDSLCompileError, match="at least one check"):
        parse_org_dsl(bad_noop)

    bad_cwd = good_org.replace('cwd="."', 'cwd="../escape"')
    with pytest.raises(OrgDSLCompileError, match="cwd"):
        parse_org_dsl(bad_cwd)

    bad_slot = good_org.replace("output_slot=slot_gate", "output_slot='ghost_slot'")
    with pytest.raises(OrgDSLCompileError, match="undeclared slot"):
        parse_org_dsl(bad_slot)


def test_native_gate_runtime_diff_sha_cmd_and_symlink_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "ws"
    _git_init_repo(ws)

    org_src = f"""
project = Project("Verify native gate", domain="software-dev", budget_usd=5.0)
builder = Person("eng_a", Persona.engineer, write=True)
critic = Person("rev_a", Persona.blind_reviewer, blind=True, validators=["evidence_anchor_required"])
slot_gate = Slot("gate_report", "gate_report.json", read=[builder, critic], format="json")
gate_ok = Gate("verify_gate", cmd="{sys.executable} -c 'import app; assert app.x == 2'", require_non_empty_diff=True, output_slot=slot_gate)
Loop(name="main_cycle", steps=[builder.handoff(), critic.blind_review(), gate_ok.check()])
"""
    compile_org_source(org_src, ws, force=True)
    sched = TaskScheduler(ws, workspace_root=ws)

    # 1. Empty diff -> GATE_FAIL (NON_EMPTY_DIFF_FAILED)
    rep1 = sched.run_gate("verify_gate")
    assert rep1["ok"] is False
    assert rep1["verdict"] == "GATE_FAIL"
    assert any("NON_EMPTY_DIFF_FAILED" in f for f in rep1["failures"])
    assert (ws / "gate_report.json").exists()

    # 2. Wrong edit -> GATE_FAIL (GATE_CMD_FAILED)
    (ws / "app.py").write_text("x = 99\n", encoding="utf-8")
    rep2 = sched.run_gate("verify_gate")
    assert rep2["ok"] is False
    assert any("GATE_CMD_FAILED" in f for f in rep2["failures"])
    bad_sha = rep2["diff_sha256"]

    # 3. Same diff passed as prior_diff_sha256 -> MUST_MODIFY_FAILED
    rep3 = sched.run_gate("verify_gate", prior_diff_sha256=bad_sha)
    assert rep3["ok"] is False
    assert any("MUST_MODIFY_FAILED" in f for f in rep3["failures"])

    # 4. Correct edit -> GATE_PASS via CLI `porg run --gate verify_gate`
    (ws / "app.py").write_text("x = 2\n", encoding="utf-8")
    rc = cli_main(["--workspace", str(ws), "run", "--gate", "verify_gate", "--prior-sha", bad_sha])
    assert rc == 0
    saved = json.loads((ws / "gate_report.json").read_text(encoding="utf-8"))
    assert saved["ok"] is True
    assert saved["verdict"] == "GATE_PASS"

    # 5. Symlink cwd escape blocked fail-closed
    outside = tmp_path / "outside"
    outside.mkdir()
    (ws / "link_out").symlink_to(outside)
    with pytest.raises(GateExecutionError, match="symlink"):
        run_gate(ws, GateSpec(name="evil", cmd="true", cwd="link_out"), record_decision=False)


def test_trace_driven_evolve_diagnose_and_mutate_org_py(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "evolve_proj"
    org_v0 = """
project = Project("Fix multi-file bug", domain="software-dev", budget_usd=10.0)
builder = Person("eng_e", Persona.engineer, write=True)
critic = Person("rev_e", Persona.blind_reviewer, blind=True)
advisor = Person("arch_e", Persona.architect)
slot_p = Slot("candidate_patch", "candidate.patch", write=[builder], read=[advisor, critic])
Loop(name="main_cycle", max_rounds=2, steps=[
    critic.blind_review(reads=[slot_p]),
    advisor.verdict(reads=[slot_p, "decisions"]),
    builder.evidence_rebuttal(reads=[slot_p, "decisions"], must_modify=[slot_p]),
])
"""
    compile_org_source(org_v0, ws, force=True)
    sched = TaskScheduler(ws, workspace_root=ws)
    # Seed 2 real REQUEST_CHANGES decisions + heterogeneity waiver into .team/decisions.jsonl
    sched.bb.ensure_dirs(sched.team.roster)
    with sched.bb.decisions_path.open("a", encoding="utf-8") as fh:
        for i in range(2):
            fh.write(
                json.dumps(
                    {
                        "schema_version": 1,
                        "record_type": "DECISION",
                        "decision_id": f"dec-seed-{i}",
                        "persona": "blind_reviewer",
                        "protocol": "BLIND_REVIEW",
                        "verdict": "REQUEST_CHANGES",
                        "heterogeneity_waived": True,
                        "requires_human_confirm": False,
                        "human_status": "auto",
                        "payload": {"verdict": "REQUEST_CHANGES"},
                    }
                )
                + "\n"
            )

    diag = diagnose_project_org(sched)
    kinds = {s["kind"] for s in diag["suggestions"]}
    assert "missing_deterministic_gate" in kinds
    assert "single_draft_anchoring" in kinds
    assert "same_family_blind_spot" in kinds
    assert "weak_audit_gate" in kinds

    evo = evolve_org_py(sched, gate_cmd="python3 -c 'print(1)'", apply=True)
    assert evo["status"] == "evolved"
    assert "added_blind_evidence_anchor_validator" in evo["applied_mutations"]
    assert "injected_native_verify_gate" in evo["applied_mutations"]
    assert evo["gates"] == ["verify_gate"]
    assert evo["compiled"]["status"] == "compiled"

    # Verify synthesized coding org includes native Gate by default
    syn = synthesize_org("Build a fast REST API with pytest suite", domain="coding-software")
    assert "Gate('verify_gate'" in syn["org_py"]
    assert "verify_gate.check()" in syn["org_py"]


def test_six_verb_cli_surface_and_backcompat_aliases(capsys: pytest.CaptureFixture[str]) -> None:
    help_text = build_parser().format_help()
    assert "{install,up,new,run,chat,handoff,status,people,evolve,schema,mcp}" in help_text
    # Legacy aliases should NOT clutter `--help`
    for hidden in ("goal-prompt", "decompile", "setup-agent"):
        assert f"\n    {hidden} " not in help_text
    # Yet legacy aliases still parse cleanly
    parsed = build_parser().parse_args(["doctor"])
    assert parsed.action == "doctor"
    parsed_ev = build_parser().parse_args(["evolve", "frontier"])
    assert parsed_ev.action == "evolve" and parsed_ev.evo_action == "frontier"
