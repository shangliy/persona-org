"""Regression tests for gate execution and auditing."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import threading

import pytest

from persona_org.gate import GateExecutionError, GateSpec, run_gate
from persona_org.org_dsl import (
    OrgDSLCompileError,
    compile_org_source,
    decompile_project_to_org_py,
    parse_org_dsl,
)
from persona_org.protocols import ProtocolEngine, ValidatorViolationError
from persona_org.scheduler import TaskScheduler
from persona_org.team_builder import ExternalSkillCandidate, plan_team_blueprint


# ---------------------------------------------------------------------------
# Fix 1: Structured metric & slot anchors in protocols._ANCHOR_RE
# ---------------------------------------------------------------------------

def test_evidence_anchor_accepts_structured_metrics_and_rejects_vague_prose(tmp_path: Path) -> None:
    org_src = """
project = Project("Anchor validation test", project_id="anchor-test", domain="software-dev")
eng = Person("eng_t", Persona.engineer, write=True)
rev = Person("rev_t", Persona.blind_reviewer, blind=True, distinct_from=[eng], validators=["evidence_anchor_required"])
doc = Slot("draft", "DRAFT.md", write=[eng], read=[eng, rev])
workflow = Loop(name="main", steps=[
    eng.evidence_rebuttal(reads=[doc], must_modify=[doc]),
    rev.blind_review(reads=[doc]),
])
"""
    compile_org_source(org_src, tmp_path, people_scope="local", force=True)
    sched = TaskScheduler(tmp_path, workspace_root=tmp_path)
    engine = ProtocolEngine(sched.team, sched.bb)
    rev_spec = sched.personas["blind_reviewer"]

    valid_fixes = [
        "dev_probe_report delta_pass_rate=-0.111: revert prompt bloat",
        "slot dev_probe_report shows token_tax_ratio=1.24x above target",
        "gate_report.verdict=GATE_FAIL blocks promotion",
        "Apply surgical fix to genome_diff.patch",
        "slot:draft missing boundary check",
    ]
    resp_ok = {
        "verdict": "REQUEST_CHANGES",
        "severity": "P1",
        "findings": valid_fixes,
        "rationale": "The new draft drops the success rate.",
        "verified_defects": [dict(requirement="Keep the prior success rate", slot="draft",
                                  quote="delta_pass_rate=-0.111", counterexample="Rerun the development probe.")],
        "required_fixes": valid_fixes,
    }
    engine.validate_response(rev_spec, "BLIND_REVIEW", resp_ok)

    # Vague prose-only items AND near-miss English prose using the word 'slot' must STILL fail closed
    for vague in (
        "Make the code cleaner and more maintainable",
        "Improve quality before merging",
        "Needs stronger rigor overall",
        "Reserve a time slot for more review",
        "Pick another slot in the meeting schedule",
    ):
        resp_bad = {
            "verdict": "REQUEST_CHANGES",
            "severity": "P1",
            "findings": ["DRAFT.md:1 ok"],
            "required_fixes": [vague],
        }
        with pytest.raises(ValidatorViolationError, match="evidence_anchor_required"):
            engine.validate_response(rev_spec, "BLIND_REVIEW", resp_bad)


# ---------------------------------------------------------------------------
# Fix 2: GateSpec.audit_file SHA-256 binding, symlink/traversal/FIFO defense, DSL round-trip
# ---------------------------------------------------------------------------

def test_gate_audit_file_computes_sha256_and_enforces_non_empty_and_changed_slot(tmp_path: Path) -> None:
    art = tmp_path / "changes.diff"
    prior_slot = tmp_path / "prior_changes.diff"
    payload = b"diff --git a/foo.py b/foo.py\n+x = 1\n"
    art.write_bytes(payload)
    prior_slot.write_bytes(payload)
    expected_sha = hashlib.sha256(payload).hexdigest()

    gate = GateSpec(
        name="artifact_gate",
        cmd="python3 -c 'print(\"ok\")'",
        audit_file="changes.diff",
        require_non_empty_diff=True,
        require_diff_changed_slot="prior_diff",
    )
    slot_paths = {"prior_diff": prior_slot}

    # Identical content to require_diff_changed_slot must fail closed
    rep_same = run_gate(tmp_path, gate, slot_paths=slot_paths, record_decision=False)
    assert rep_same["ok"] is False
    assert rep_same["audit_file"] == "changes.diff"
    assert rep_same["diff_bytes"] == len(payload)
    assert rep_same["diff_sha256"] == expected_sha
    assert any("MUST_MODIFY_FAILED" in f for f in rep_same["failures"])

    # Updating audit_file content must now pass with updated SHA-256
    payload2 = b"diff --git a/foo.py b/foo.py\n+x = 2\n"
    art.write_bytes(payload2)
    rep_ok = run_gate(tmp_path, gate, slot_paths=slot_paths, record_decision=False)
    assert rep_ok["ok"] is True
    assert rep_ok["diff_bytes"] == len(payload2)
    assert rep_ok["diff_sha256"] == hashlib.sha256(payload2).hexdigest()

    # Empty whitespace-only file must fail closed
    art.write_text("   \n\t\n", encoding="utf-8")
    rep_empty = run_gate(tmp_path, gate, slot_paths=slot_paths, record_decision=False)
    assert rep_empty["ok"] is False
    assert any("NON_EMPTY_DIFF_FAILED" in f for f in rep_empty["failures"])

    # Missing audit_file must fail closed
    art.unlink()
    rep_missing = run_gate(tmp_path, gate, slot_paths=slot_paths, record_decision=False)
    assert rep_missing["ok"] is False
    assert any("AUDIT_FILE_MISSING" in f for f in rep_missing["failures"])


def test_gate_audit_file_blocks_traversal_symlinks_and_non_regular_targets(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        GateSpec(name="bad_trav", audit_file="../secret.txt")
    with pytest.raises(ValueError):
        GateSpec(name="bad_abs", audit_file="/etc/passwd")

    # 1. Final-component symlink pointing outside workspace
    outside = tmp_path.parent / f"outside_audit_{tmp_path.name}.txt"
    outside.write_text("secret", encoding="utf-8")
    try:
        link_out = tmp_path / "leak.diff"
        os.symlink(outside, link_out)
        with pytest.raises(GateExecutionError, match="symlink"):
            run_gate(tmp_path, GateSpec(name="sym_out", audit_file="leak.diff"), record_decision=False)
    finally:
        outside.unlink(missing_ok=True)

    # 2. In-workspace symlink (must still be rejected)
    real_in = tmp_path / "real.diff"
    real_in.write_text("+ok\n", encoding="utf-8")
    link_in = tmp_path / "in_ws_link.diff"
    os.symlink(real_in, link_in)
    with pytest.raises(GateExecutionError, match="symlink"):
        run_gate(tmp_path, GateSpec(name="sym_in", audit_file="in_ws_link.diff"), record_decision=False)

    # 3. Symlinked parent directory
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    (real_dir / "f.diff").write_text("+ok\n", encoding="utf-8")
    os.symlink(real_dir, tmp_path / "link_dir")
    with pytest.raises(GateExecutionError, match="symlink"):
        run_gate(tmp_path, GateSpec(name="sym_dir", audit_file="link_dir/f.diff"), record_decision=False)

    # 4. Directory target
    with pytest.raises(GateExecutionError, match="regular file"):
        run_gate(tmp_path, GateSpec(name="dir_tgt", audit_file="real_dir"), record_decision=False)

    # 5. FIFO (non-regular special file) on audit_file AND on require_diff_changed_slot
    fifo_path = tmp_path / "pipe.diff"
    os.mkfifo(fifo_path)
    with pytest.raises(GateExecutionError, match="regular file"):
        run_gate(tmp_path, GateSpec(name="fifo_tgt", audit_file="pipe.diff"), record_decision=False)
    with pytest.raises(GateExecutionError, match="regular file"):
        run_gate(
            tmp_path,
            GateSpec(name="fifo_cmp", audit_file="real.diff", require_diff_changed_slot="prior"),
            slot_paths={"prior": fifo_path},
            record_decision=False,
        )

    # 6. Gate(cwd="sub", audit_file="changes.diff") MUST always audit workspace-root changes.diff,
    # NEVER a stale same-named file inside sub/!
    sub_dir = tmp_path / "sub"
    sub_dir.mkdir()
    (sub_dir / "changes.diff").write_text("STALE_NON_EMPTY_IN_SUB\n", encoding="utf-8")
    (tmp_path / "changes.diff").write_text("   \n", encoding="utf-8")
    rep_sub = run_gate(
        tmp_path,
        GateSpec(
            name="sub_cwd_gate",
            cmd="python3 -c 'print(1)'",
            cwd="sub",
            audit_file="changes.diff",
            require_non_empty_diff=True,
        ),
        record_decision=False,
    )
    assert rep_sub["ok"] is False
    assert any("NON_EMPTY_DIFF_FAILED" in f for f in rep_sub["failures"])


def test_org_dsl_gate_audit_file_compile_decompile_and_parallel_race(tmp_path: Path) -> None:
    org_src = """
project = Project("Audit file round-trip", project_id="audit-rt", domain="software-dev")
eng = Person("eng_a", Persona.engineer, write=True)
rev = Person("rev_a", Persona.blind_reviewer, blind=True, distinct_from=[eng])
diff_slot = Slot("changes_diff", "changes.diff", write=[eng], read=[eng, rev])
gate_slot = Slot("gate_report", "gate_report.json", read=[eng, rev], format="json")
g = Gate("verify_gate", cmd="python3 -c 'print(1)'", audit_file=diff_slot, require_non_empty_diff=True, output_slot=gate_slot)
workflow = Loop(name="main", steps=[
    eng.evidence_rebuttal(reads=[diff_slot], must_modify=[diff_slot]),
    g.check(),
    rev.blind_review(reads=[diff_slot, gate_slot]),
])
"""
    compile_org_source(org_src, tmp_path, people_scope="local", force=True)
    decompiled = decompile_project_to_org_py(tmp_path)
    assert "audit_file='changes.diff'" in decompiled
    ir2 = parse_org_dsl(decompiled)
    assert ir2.gates[0].audit_file == "changes.diff"

    # Parallel read-write race: engineer writes diff_slot while gate audits diff_slot concurrently -> MUST fail compile
    racy_src = """
project = Project("Racy gate", project_id="racy-gate", domain="software-dev")
eng = Person("eng_r", Persona.engineer, write=True)
diff_slot = Slot("changes_diff", "changes.diff", write=[eng], read=[eng])
g = Gate(name="verify_gate", audit_file=diff_slot)
workflow = Loop(name="main", steps=[
    Parallel(
        eng.evidence_rebuttal(reads=[diff_slot], must_modify=[diff_slot]),
        g.check(),
    ),
])
"""
    with pytest.raises(OrgDSLCompileError, match="Parallel read-write race"):
        parse_org_dsl(racy_src)


# ---------------------------------------------------------------------------
# Fix 3: Deduplicated concurrent web search in team_builder.plan_team_blueprint
# ---------------------------------------------------------------------------

def test_plan_team_blueprint_deduplicates_concurrent_ordered_and_resilient(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[str] = []
    lock = threading.Lock()
    barrier = threading.Barrier(2, timeout=5.0)
    concurrent_observed = False

    def _fake_search(query: str, *, live_web: bool = True, timeout_sec: int = 20, max_results: int = 8):
        nonlocal concurrent_observed
        with lock:
            calls.append(query)
        try:
            barrier.wait()
            concurrent_observed = True
        except threading.BrokenBarrierError:
            pass
        if query == "security":
            raise RuntimeError("simulated transient web search failure")
        slug = query.replace(" ", "-")
        return [
            ExternalSkillCandidate(
                skill_name=f"sk-{slug}",
                repo="demo/skills",
                install_spec=f"demo/skills@sk-{slug}",
                installs_label="10K",
                url="https://skills.sh/demo/skills",
                source="skills.sh",
            )
        ]

    monkeypatch.setattr("persona_org.team_builder.search_external_skills", _fake_search)

    bp = plan_team_blueprint(
        "Build a Python service with parallel cross-family builders",
        domain="software-dev",
        parallel_builders=True,
        include_storyteller=True,
        workspace_root=tmp_path,
        search_web=True,
        mine_memory=False,
    )
    assert len(calls) > 0, "Expected non-empty web search calls"
    assert len(calls) == len(set(calls)), f"Duplicate web searches executed: {calls}"
    assert concurrent_observed is True, "Expected concurrent execution across worker threads"
    # Identical peer roles get identical deterministic query-ordered candidates
    assert bp.external_candidates["engineer"] == bp.external_candidates["engineer_alt"]
    # Candidate order matches the role's declared query order (first query -> first candidate)
    eng_role = next(r for r in bp.roles if r.role_id == "engineer")
    expected_first_q = (list(bp.missing_skills["engineer"]) + list(eng_role.skill_search_queries))[0]
    assert bp.external_candidates["engineer"][0].skill_name == f"sk-{expected_first_q.replace(' ', '-')}"
    # Failing worker ('security') did not crash the blueprint; other reviewer query still succeeded
    assert any(c.skill_name == "sk-code-review" for c in bp.external_candidates["blind_reviewer"])
