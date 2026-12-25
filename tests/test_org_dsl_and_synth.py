"""Tests for Safe AST OrgDSL (`org.py`) compiler, reverse decompiler, Org Synthesizer, Pareto Org Archive, and trace-driven diagnosis."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from persona_org import (
    OrgArchive,
    OrgDSLCompileError,
    PeopleRegistry,
    TaskScheduler,
    compile_org_source,
    decompile_project_to_org_py,
    diagnose_project_org,
    parse_org_dsl,
    synthesize_org,
)
from persona_org.cli import main as cli_main


VALID_ORG_PY = """
project = Project("Write a SIGIR paper on verifiable retrieval", domain="research-paper", budget_usd=20.0)

alex = Person.use("student_alex", Persona.phd_student, write=True, provider="claude-cli", skills=["paper-craft"])
prof = Person.use("prof_zhang", Persona.professor, provider="openai", model="o3", distinct_from=[alex])
rev  = Person.use("rev_strict", Persona.reviewer, blind=True, provider="openai", distinct_from=[alex], validators=["evidence_anchor_required"])

paper = Slot("paper", "paper/main.tex", write=[alex], read=[prof, rev])
logs  = Slot("logs", "out/eval_report.txt", write=[alex], read=[prof], blind_hidden=True)

workflow = Loop(name="paper_cycle", max_rounds=3, human_gate=["READY_TO_SUBMIT"], steps=[
    rev.blind_review(reads=[paper]),
    prof.verdict(reads=[paper, logs, "decisions"]),
    alex.evidence_rebuttal(reads=[paper, logs, "decisions"], must_modify=[paper]),
])
"""


def test_org_dsl_safe_ast_blocks_arbitrary_code_and_static_violations() -> None:
    # 1. Blocks imports / arbitrary code execution (zero exec/eval!)
    with pytest.raises(OrgDSLCompileError, match="disallowed statement"):
        parse_org_dsl("import os\nos.system('echo pwned')\n")

    with pytest.raises(OrgDSLCompileError, match="unknown/disallowed function"):
        parse_org_dsl("x = __import__('os')\n")

    with pytest.raises(OrgDSLCompileError, match="(?i)dunder"):
        parse_org_dsl("x = Persona.__class__\n")

    # 2. Blocks blind critic reading blind_hidden slot at compile time!
    bad_blind_read = VALID_ORG_PY.replace("rev.blind_review(reads=[paper])", "rev.blind_review(reads=[paper, logs])")
    with pytest.raises(OrgDSLCompileError, match="Blind isolation violation"):
        parse_org_dsl(bad_blind_read)

    # 3. Blocks blind critic with write=True
    bad_blind_write = VALID_ORG_PY.replace("blind=True", "blind=True, write=True")
    with pytest.raises(OrgDSLCompileError, match="Blind isolation violation"):
        parse_org_dsl(bad_blind_write)

    # 4. Blocks same-family heterogeneity collision at compile time!
    bad_het = VALID_ORG_PY.replace('provider="openai", distinct_from=[alex]', 'provider="anthropic", distinct_from=[alex]')
    with pytest.raises(OrgDSLCompileError, match="Heterogeneity violation"):
        parse_org_dsl(bad_het)

    # 5. Blocks EVIDENCE_REBUTTAL without must_modify!
    bad_rebut = VALID_ORG_PY.replace(", must_modify=[paper]", "")
    with pytest.raises(OrgDSLCompileError, match="Anti-sycophancy violation"):
        parse_org_dsl(bad_rebut)


def test_org_dsl_compile_zero_copy_reuse_parallel_and_decompile_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))
    monkeypatch.setenv("PERSONA_ORG_SKILL_DIRS", str(tmp_path / "skills_dir"))

    # Pre-create global `prof_zhang` with learned card -> compiler MUST reuse with zero copy-paste!
    reg = PeopleRegistry()
    prof = reg.create("prof_zhang", persona="professor", display_name="Prof. Zhang", provider="openai", model="o3", scope="global")
    prof.add_card(card_id="raw-log-rule", title="Check logs", body="Always inspect raw logs.", general=True)

    # Parallel dual-blind reviewers org.py
    parallel_org = """
project = Project("Audit FastAPI auth service", domain="coding-software", budget_usd=15.0)
eng   = Person.use("eng_lin", Persona.engineer, write=True, provider="claude-cli")
rev_a = Person.use("rev_sec", Persona.rev_sec, blind=True, provider="openai", distinct_from=[eng], validators=["evidence_anchor_required"])
rev_b = Person.use("rev_perf", Persona.rev_perf, blind=True, provider="gemini", distinct_from=[eng], validators=["evidence_anchor_required"])
prof  = Person.use("prof_zhang", Persona.professor, provider="openai", distinct_from=[eng])

diff = Slot("diff", "changes.diff", write=[eng], read=[prof, rev_a, rev_b])
notes = Slot("notes", "author_notes.md", write=[eng], read=[prof], blind_hidden=True)

workflow = Loop(name="audit_cycle", max_rounds=2, human_gate=["APPROVE_MERGE"], steps=[
    Parallel(
        rev_a.blind_review(reads=[diff]),
        rev_b.blind_review(reads=[diff]),
    ),
    prof.verdict(reads=[diff, notes, "decisions"]),
    eng.evidence_rebuttal(reads=[diff, notes, "decisions"], must_modify=[diff]),
])
"""
    dest = tmp_path / "compiled_proj"
    res = compile_org_source(parallel_org, dest, people_scope="global")
    assert res["status"] == "compiled"
    assert res["validation"] == "valid"
    assert "prof_zhang" in res["reused_people"]  # Zero-copy global reuse!
    assert "eng_lin" in res["created_people"]
    assert (dest / "BOARD.md").is_file()
    assert (dest / "changes.diff").is_file()

    # Compiled project runs end-to-end with TaskScheduler!
    sched = TaskScheduler(dest, workspace_root=dest)
    assert sched.project is not None
    sched.project.set_goal_status("active")
    b = sched.prepare_step("audit_cycle", persona_name="rev_sec", task_prompt="Audit changes.diff")
    assert b["anonymized"] is True
    assert "notes" not in b["included_slots"]  # blind_hidden slot strictly excluded!

    # Reverse decompiler produces valid, re-compilable org.py!
    decomp = decompile_project_to_org_py(dest)
    ir2 = parse_org_dsl(decomp)
    assert ir2.project.domain == "coding-software"
    assert len(ir2.people) == 4


def test_org_synthesizer_pareto_archive_prune_rule_and_diagnosis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))
    sk_dir = tmp_path / "skills_host"
    (sk_dir / "paper-craft").mkdir(parents=True)
    (sk_dir / "paper-craft" / "SKILL.md").write_text("---\nname: paper-craft\ndescription: Paper SOP\n---\nBody\n")
    monkeypatch.setenv("PERSONA_ORG_SKILL_DIRS", str(sk_dir))

    # Create a calibrated global professor so synthesizer auto-recruits them!
    reg = PeopleRegistry()
    prof = reg.create("prof_star", persona="professor", display_name="Prof. Star", scope="global")
    prof.record_step_outcome(project_id="past-paper", verdict="READY_TO_SUBMIT", cost_usd=0.05, tokens=500)
    prof.record_human_outcome(action="approve")

    # 1. `porg synth` generates statically verified org.py recruiting `prof_star` + `paper-craft`, and compiles!
    comp_dir = tmp_path / "synth_paper"
    rc = cli_main([
        "--json", "synth", "Write a SIGIR paper on verifiable retrieval",
        "--compile-dir", str(comp_dir),
    ])
    assert rc == 0
    syn = json.loads(capsys.readouterr().out)
    assert syn["domain"] == "research-paper"
    assert "prof_star" in syn["recruited_existing_people"]
    assert "paper-craft" in syn["matched_skills"]["builder"]
    assert syn["compiled"]["status"] == "compiled"
    assert (comp_dir / "org.py").is_file()
    assert (comp_dir / "BOARD.md").is_file()

    # 2. Global Org Pareto Archive + Complexity Prune Rule
    arc = OrgArchive()
    base = arc.record(org_id="sigir-v1", org_py_source=syn["org_py"], score=0.82, cost_usd=1.20, tokens=10000)
    better = arc.record(org_id="sigir-v2", org_py_source=syn["org_py"], score=0.91, cost_usd=1.10, tokens=9000)
    front = arc.pareto_frontier(domain="research-paper")
    assert [r["org_id"] for r in front] == ["sigir-v2"]  # sigir-v2 dominates sigir-v1!

    # Adding roles without >= +0.05 gain is rejected by Complexity Prune Rule!
    bloated_cand = {**base, "score": 0.84, "role_count": base["role_count"] + 2, "cost_usd": 1.30}
    gate = OrgArchive.evaluate_admission(base, bloated_cand)
    assert gate["admitted"] is False
    assert any("Complexity prune rule" in r for r in gate["reasons"])

    # 3. Trace-driven diagnosis runs cleanly on compiled project
    sched = TaskScheduler(comp_dir, workspace_root=comp_dir)
    diag = diagnose_project_org(sched)
    assert diag["suggestions"]
