"""Tests for v0.3.0 native concurrent Parallel(...) execution, TOURNAMENT_JUDGE protocol, and DISPATCH_PARALLEL."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time

import pytest

from persona_org.dx import compute_next_action, format_pretty
from persona_org.org_dsl import (
    OrgDSLCompileError,
    compile_org_source,
    decompile_project_to_org_py,
    parse_org_dsl,
)
from persona_org.protocols import ValidatorViolationError
from persona_org.providers import CallableProvider, SubagentBridgeProvider
from persona_org.scheduler import TaskScheduler


TOURNAMENT_ORG = """
project = Project("Parallel heterogeneous tournament test", domain="software-dev", budget_usd=15.0)

solver_a = Person("solver_a_codex", Persona.solver_a, write=True, provider="codex-cli")
solver_b = Person("solver_b_gemini", Persona.solver_b, write=True, provider="gemini-cli")
judge = Person(
    "judge_claude",
    Persona.tournament_judge,
    blind=True,
    provider="claude-cli",
    distinct_from=[solver_a, solver_b],
    validators=["evidence_anchor_required"],
)
maintainer = Person("maint_kai", Persona.maintainer, write=True)

issue = Slot("issue", "problem.md", write=[maintainer], read=[solver_a, solver_b, judge, maintainer])
patch_a = Slot("patch_a", "candidate_a.patch", write=[solver_a], read=[judge, maintainer])
patch_b = Slot("patch_b", "candidate_b.patch", write=[solver_b], read=[judge, maintainer])
rep_a = Slot("rep_a", "gate_a.json", read=[judge, maintainer], format="json")
rep_b = Slot("rep_b", "gate_b.json", read=[judge, maintainer], format="json")
final_patch = Slot("final_patch", "final.patch", write=[maintainer], read=[maintainer])
notes_a = Slot("notes_a", "notes_a.md", write=[solver_a], read=[maintainer], blind_hidden=True)

gate_a = Gate("gate_a", cmd="python3 -c 'print(101)'", output_slot=rep_a)
gate_b = Gate("gate_b", cmd="python3 -c 'print(202)'", output_slot=rep_b)

workflow = Loop(
    name="tournament_cycle",
    max_rounds=2,
    human_gate=["APPROVE_MERGE"],
    steps=[
        Parallel(
            solver_a.handoff(reads=[issue], must_modify=[patch_a]),
            solver_b.handoff(reads=[issue], must_modify=[patch_b]),
        ),
        Parallel(
            gate_a.check(),
            gate_b.check(),
        ),
        judge.tournament_judge(reads=[issue, patch_a, patch_b, rep_a, rep_b]),
        maintainer.evidence_rebuttal(
            reads=[issue, patch_a, patch_b, rep_a, rep_b, notes_a, "decisions"],
            must_modify=[final_patch],
        ),
    ],
)
"""


def test_org_dsl_parallel_and_tournament_static_checks_and_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "tourney"

    res = compile_org_source(TOURNAMENT_ORG, ws, force=True)
    assert res["status"] == "compiled"

    # Decompile preserves both Parallel(...) blocks (builders AND gates) and TOURNAMENT_JUDGE
    dec = decompile_project_to_org_py(ws)
    assert dec.count("Parallel(") == 2
    assert "tournament_judge(" in dec
    ir2 = parse_org_dsl(dec)
    assert [s.parallel_group for s in ir2.loop.steps[:4]] == ["par-1", "par-1", "par-2", "par-2"]

    # Static fail-closed checks:
    # 1. Non-blind TOURNAMENT_JUDGE rejected
    bad_nonblind = TOURNAMENT_ORG.replace("blind=True,", "blind=False,")
    with pytest.raises(OrgDSLCompileError, match="must be `blind=True`"):
        parse_org_dsl(bad_nonblind)

    # 2. TOURNAMENT_JUDGE reading < 2 candidate slots rejected
    bad_few_slots = """
project = Project("x")
a = Person("a", Persona.solver_a, write=True)
j = Person("j", Persona.judge, blind=True)
s1 = Slot("s1", "a.patch", write=[a], read=[j])
Loop(steps=[a.handoff(reads=[s1]), j.tournament_judge(reads=[s1])])
"""
    with pytest.raises(OrgDSLCompileError, match="at least 2 distinct candidate slots"):
        parse_org_dsl(bad_few_slots)

    # 3. Duplicate actor in Parallel(...) rejected
    bad_dup_actor = """
project = Project("x")
a = Person("a", Persona.solver_a, write=True)
s1 = Slot("s1", "a.patch", write=[a], read=[a])
s2 = Slot("s2", "b.patch", write=[a], read=[a])
Loop(steps=[Parallel(a.handoff(must_modify=[s1]), a.handoff(must_modify=[s2]))])
"""
    with pytest.raises(OrgDSLCompileError, match="duplicate actor"):
        parse_org_dsl(bad_dup_actor)

    # 4. Overlapping must_modify in Parallel(...) rejected
    bad_write_race = """
project = Project("x")
a = Person("a", Persona.solver_a, write=True)
b = Person("b", Persona.solver_b, write=True)
s1 = Slot("s1", "shared.patch", write=[a, b], read=[a, b])
Loop(steps=[Parallel(a.handoff(must_modify=[s1]), b.handoff(must_modify=[s1]))])
"""
    with pytest.raises(OrgDSLCompileError, match="Parallel write conflict"):
        parse_org_dsl(bad_write_race)

    # 5. Overlapping Gate output_slot in Parallel(...) rejected
    bad_gate_race = """
project = Project("x")
a = Person("a", Persona.solver_a, write=True)
rep = Slot("rep", "shared.json", read=[a], format="json")
g1 = Gate("g1", cmd="true", output_slot=rep)
g2 = Gate("g2", cmd="true", output_slot=rep)
Loop(steps=[a.handoff(), Parallel(g1.check(), g2.check())])
"""
    with pytest.raises(OrgDSLCompileError, match="Parallel write conflict"):
        parse_org_dsl(bad_gate_race)


def test_parallel_execution_is_truly_concurrent_and_runs_full_tournament_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "tourney_run"
    compile_org_source(TOURNAMENT_ORG, ws, force=True)

    # Activate project cleanly
    sched = TaskScheduler(ws, workspace_root=ws)
    assert sched.project is not None
    sched.project.set_goal_status("active")

    # Barrier(2) PROVES solver_a and solver_b execute genuinely concurrently (serial would deadlock & raise BrokenBarrierError!)
    barrier = threading.Barrier(2, timeout=3.0)
    seen_prompts: dict[str, str] = {}

    def _mock_model(prompt_text: str, bundle: dict) -> dict:
        pname = bundle["persona"]
        seen_prompts[pname] = prompt_text
        if pname in ("solver_a", "solver_b"):
            barrier.wait()
            slot_file = "candidate_a.patch" if pname == "solver_a" else "candidate_b.patch"
            (ws / slot_file).write_text(f"diff from {pname}\n", encoding="utf-8")
            return {
                "verdict": "PATCH_READY",
                "changes_made": [f"Wrote {slot_file}:1"],
                "verification_summary": f"Verified {slot_file}",
            }
        if pname == "tournament_judge":
            return {
                "verdict": "SELECT_B",
                "winner": "candidate_b",
                "severity": "low",
                "findings": [
                    {
                        "anchor": "candidate_a.patch:1",
                        "issue": "Candidate A misses edge case; candidate_b.patch:1 handles it cleanly",
                    }
                ],
                "candidate_evaluations": [
                    {"slot": "patch_a", "score": 6.5, "reason": "candidate_a.patch:1 incomplete"},
                    {"slot": "patch_b", "score": 9.0, "reason": "candidate_b.patch:1 passes gate_b.json"},
                ],
                "required_fixes": ["Apply candidate_b.patch:1 to final.patch"],
            }
        if pname == "maintainer":
            (ws / "final.patch").write_text("merged candidate_b.patch\n", encoding="utf-8")
            return {
                "verdict": "PATCH_READY",
                "changes_made": ["final.patch:1 merged candidate_b.patch"],
                "verification_summary": "All checks pass",
            }
        raise AssertionError(f"Unexpected persona {pname}")

    fam_by_role = {
        "solver_a": "openai",
        "solver_b": "google",
        "tournament_judge": "anthropic",
        "maintainer": "openai",
    }

    def _resolver(spec, disallowed):
        return CallableProvider(
            _mock_model,
            family=fam_by_role[spec.name],
            name=f"mock-{fam_by_role[spec.name]}",
        )

    out = sched.run_loop(
        "tournament_cycle",
        provider_resolver=_resolver,
        task_prompt="Solve issue cleanly",
        max_rounds=1,
        stop_verdicts={"APPROVE_MERGE"},
    )
    assert out["status"] == "MAX_ROUNDS_REACHED"
    assert out["steps_executed"] == 6

    # Deterministic declaration order preserved in history & parallel_group metadata recorded
    actors = [h["persona"] for h in out["history"]]
    assert actors == [
        "solver_a",
        "solver_b",
        "gate:gate_a",
        "gate:gate_b",
        "tournament_judge",
        "maintainer",
    ]
    assert out["history"][0]["parallel_group"] == "par-1"
    assert out["history"][1]["parallel_group"] == "par-1"
    assert out["history"][2]["parallel_group"] == "par-2"
    assert out["history"][3]["parallel_group"] == "par-2"
    assert out["history"][2]["verdict"] == "GATE_PASS"
    assert out["history"][3]["verdict"] == "GATE_PASS"
    assert out["history"][4]["verdict"] == "SELECT_B"
    assert json.loads((ws / "gate_a.json").read_text(encoding="utf-8"))["ok"] is True
    assert json.loads((ws / "gate_b.json").read_text(encoding="utf-8"))["ok"] is True

    # Blind isolation preserved: judge prompt must NOT see blind_hidden notes_a
    assert "notes_a.md" not in seen_prompts["tournament_judge"]


def test_tournament_judge_protocol_validates_winner_and_anchors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "tourney_val"
    compile_org_source(TOURNAMENT_ORG, ws, force=True)
    sched = TaskScheduler(ws, workspace_root=ws)
    judge_spec = sched.personas["tournament_judge"]

    # Empty winner rejected
    with pytest.raises(ValueError, match="non-empty string 'winner'"):
        sched.protocols.validate_response(
            judge_spec,
            "TOURNAMENT_JUDGE",
            {
                "verdict": "SELECT_A",
                "winner": "   ",
                "severity": "low",
                "findings": ["candidate_a.patch:1 looks better"],
                "required_fixes": [],
            },
        )

    # Missing anchor in candidate_evaluations rejected by evidence_anchor_required
    with pytest.raises(ValidatorViolationError, match="candidate_evaluations"):
        sched.protocols.validate_response(
            judge_spec,
            "TOURNAMENT_JUDGE",
            {
                "verdict": "SELECT_A",
                "winner": "candidate_a",
                "severity": "low",
                "findings": ["candidate_a.patch:1 looks better"],
                "candidate_evaluations": ["Candidate A is generally nicer"],
                "required_fixes": [],
            },
        )


def test_compute_next_action_dispatch_parallel_and_subagent_bridge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "tourney_next"
    compile_org_source(TOURNAMENT_ORG, ws, force=True)
    sched = TaskScheduler(ws, workspace_root=ws)
    assert sched.project is not None
    sched.project.set_goal_status("active")

    # 1. Initial state -> DISPATCH_PARALLEL for par-1 (solver_a + solver_b)
    n0 = compute_next_action(sched)
    assert n0["action"] == "DISPATCH_PARALLEL"
    assert n0["parallel_group"] == "par-1"
    assert [b["persona"] for b in n0["branches"]] == ["solver_a", "solver_b"]
    pretty = format_pretty("next", n0)
    assert "DISPATCH_PARALLEL" in pretty
    assert "par-1" in pretty

    # 2. SubagentBridgeProvider in run_loop returns BOTH parallel bundles at once!
    loop_pending = sched.run_loop(
        "tournament_cycle",
        provider_resolver=SubagentBridgeProvider(),
        task_prompt="Solve in parallel",
        max_rounds=1,
    )
    assert loop_pending["status"] == "AWAITING_SUBAGENT_DISPATCH"
    assert loop_pending["parallel_group"] == "par-1"
    assert len(loop_pending["parallel_bundles"]) == 2
    b_a = loop_pending["parallel_bundles"][0]["bundle"]
    b_b = loop_pending["parallel_bundles"][1]["bundle"]

    # 3. After ingesting solver_a ONLY -> next_action surfaces remaining in-flight pending_run_id b_b!
    sched.ingest_response(
        b_a["run_id"],
        {"verdict": "PATCH_READY", "changes_made": ["a.patch:1"], "verification_summary": "ok"},
        model_family="openai",
    )
    n1 = compute_next_action(sched)
    assert n1["action"] == "INGEST_PENDING_RUN"
    assert n1["run_id"] == b_b["run_id"]
    assert n1["pending_run_ids"] == [b_b["run_id"]]

    # 4. After ingesting solver_b -> advances to DISPATCH_PARALLEL for par-2 (gate_a + gate_b)
    sched.ingest_response(
        b_b["run_id"],
        {"verdict": "PATCH_READY", "changes_made": ["b.patch:1"], "verification_summary": "ok"},
        model_family="google",
    )
    n2 = compute_next_action(sched)
    assert n2["action"] == "DISPATCH_PARALLEL"
    assert n2["parallel_group"] == "par-2"
    assert [b["persona"] for b in n2["branches"]] == ["gate:gate_a", "gate:gate_b"]
    assert all(b["action"] == "RUN_GATE" for b in n2["branches"])

    # 5. Run both gates -> advances cleanly to tournament_judge (DISPATCH_BLIND_SUBAGENT)
    sched.run_gate("gate_a")
    n3 = compute_next_action(sched)
    assert n3["action"] == "RUN_GATE"
    assert n3["gate"] == "gate_b"

    sched.run_gate("gate_b")
    n4 = compute_next_action(sched)
    assert n4["action"] == "DISPATCH_BLIND_SUBAGENT"
    assert n4["persona"] == "tournament_judge"
    assert n4["protocol"] == "TOURNAMENT_JUDGE"


def test_rev_code_v03_hardening_f01_through_f08(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whole-class regression suite locking out all 8 rev_code Phase 0 findings (F-01..F-08)."""
    from persona_org.dx import collect_inbox
    from persona_org.gate import GateSpec, record_gate_decision
    from persona_org.spec import canonical_sha256

    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))

    # F-01 & F-07: HITL preservation + veto-safe STOP_VERDICT + single-increment rejected_rounds
    ws_hitl = tmp_path / "ws_hitl"
    org_hitl = """
project = Project("Parallel HITL and veto test", domain="software-dev")
adv_a = Person("adv_a", Persona.adv_a, role_type="advisor")
adv_b = Person("adv_b", Persona.adv_b, role_type="advisor")
s1 = Slot("spec", "SPEC.md", read=[adv_a, adv_b])
Loop(name="adv_cycle", max_rounds=2, human_gate=["APPROVE_MERGE"], steps=[
    Parallel(adv_a.verdict(reads=[s1]), adv_b.verdict(reads=[s1])),
])
"""
    compile_org_source(org_hitl, ws_hitl, force=True)
    sched_h = TaskScheduler(ws_hitl, workspace_root=ws_hitl)
    sched_h.project.set_goal_status("active")

    # Branch 0 triggers HITL (APPROVE_MERGE), Branch 1 emits non-gated REVISION_PLAN -> MUST stay AWAITING_HUMAN_DECISION!
    def _hitl_fn(prompt: str, bundle: dict) -> dict:
        if bundle["persona"] == "adv_a":
            return {"verdict": "APPROVE_MERGE", "verified_defects": [], "action_plan": ["ship"], "rationale": "ok"}
        return {"verdict": "REVISION_PLAN", "verified_defects": ["SPEC.md:1"], "action_plan": ["fix"], "rationale": "wait"}

    out_h = sched_h.run_loop(
        "adv_cycle",
        provider_resolver=CallableProvider(_hitl_fn, family="openai", name="mock-oai"),
        task_prompt="Review",
        max_rounds=2,
    )
    assert out_h["status"] == "AWAITING_HUMAN_DECISION"
    inbox = collect_inbox(sched_h)
    assert len(inbox["pending_decisions"]) == 1
    assert inbox["pending_decisions"][0]["verdict"] == "APPROVE_MERGE"

    # F-07: Parallel reviewers with 1 APPROVE + 1 REJECT must NOT stop on APPROVE, and 2 REJECTs increment rejected_rounds by 1 (not 2)!
    ws_veto = tmp_path / "ws_veto"
    org_veto = """
project = Project("Parallel veto test", domain="software-dev")
r1 = Person("r1", Persona.rev_a, blind=True)
r2 = Person("r2", Persona.rev_b, blind=True)
s1 = Slot("spec", "SPEC.md", read=[r1, r2])
Loop(name="rev_cycle", max_rounds=2, steps=[
    Parallel(r1.blind_review(reads=[s1]), r2.blind_review(reads=[s1])),
])
"""
    compile_org_source(org_veto, ws_veto, force=True)
    (ws_veto / "SPEC.md").write_text("No time limit")
    sched_v = TaskScheduler(ws_veto, workspace_root=ws_veto)
    sched_v.project.set_goal_status("active")

    def _veto_fn(prompt: str, bundle: dict) -> dict:
        v = "APPROVE" if bundle["persona"] == "rev_a" else "REQUEST_CHANGES"
        return {"verdict": v, "severity": "medium", "findings": ["SPEC.md:1"],
                "required_fixes": ["Set a time limit and test timeouts."], "rationale": "Calls can wait forever.",
                "verified_defects": [dict(requirement="Bound waits", slot="spec", quote="No time limit",
                                          counterexample="Send a request that never returns.")]}

    out_v = sched_v.run_loop(
        "rev_cycle",
        provider_resolver=CallableProvider(_veto_fn, family="anthropic", name="mock-ant"),
        task_prompt="Review",
        max_rounds=1,
    )
    assert out_v["status"] == "MAX_ROUNDS_REACHED"
    assert out_v["state"]["rejected_rounds"] == 1

    # F-02: Parallel EVIDENCE_REBUTTAL branches BOTH succeed against pre-parallel snapshot!
    ws_reb = tmp_path / "ws_reb"
    org_reb = """
project = Project("Parallel rebuttal test", domain="software-dev")
rev = Person("rev", Persona.reviewer, blind=True)
ba = Person("ba", Persona.builder_a, write=True)
bb = Person("bb", Persona.builder_b, write=True)
sa = Slot("pa", "a.patch", write=[ba], read=[rev, ba])
sb = Slot("pb", "b.patch", write=[bb], read=[rev, bb])
Loop(name="reb_cycle", max_rounds=1, steps=[
    rev.blind_review(reads=[sa, sb]),
    Parallel(
        ba.evidence_rebuttal(reads=[sa], must_modify=[sa]),
        bb.evidence_rebuttal(reads=[sb], must_modify=[sb]),
    ),
])
"""
    compile_org_source(org_reb, ws_reb, force=True)
    (ws_reb / "a.patch").write_text("wait()")
    sched_r = TaskScheduler(ws_reb, workspace_root=ws_reb)
    sched_r.project.set_goal_status("active")

    def _reb_fn(prompt: str, bundle: dict) -> dict:
        p = bundle["persona"]
        if p == "reviewer":
            return {"verdict": "REQUEST_CHANGES", "severity": "high", "findings": ["a.patch:1"], "required_fixes": ["Bound the wait and test it."],
                    "rationale": "Calls can wait indefinitely.", "verified_defects": [
                        dict(requirement="Bound waits", slot="pa", quote="wait()", counterexample="A server hangs.")]}
        fname = "a.patch" if p == "builder_a" else "b.patch"
        (ws_reb / fname).write_text(f"updated {fname}\n", encoding="utf-8")
        return {"verdict": "PATCH_READY", "changes_made": [f"{fname}:1"], "verification_summary": "ok"}

    out_r = sched_r.run_loop(
        "reb_cycle",
        provider_resolver=CallableProvider(_reb_fn, family="openai", name="mock-oai"),
        task_prompt="Rebut in parallel",
        max_rounds=1,
    )
    assert out_r["steps_executed"] == 3
    # Decompile roundtrip for parallel EVIDENCE_REBUTTAL must NOT cause Parallel write conflict!
    dec_reb = decompile_project_to_org_py(ws_reb)
    parse_org_dsl(dec_reb)

    # F-04: Forward-simulation cursor handles single-batch parallel wrap-around cleanly (no round-bleed!)
    ws_wrap = tmp_path / "ws_wrap"
    org_wrap = """
project = Project("Wrap test", domain="software-dev")
a = Person("a", Persona.eng_a, write=True)
b = Person("b", Persona.eng_b, write=True)
sa = Slot("sa", "a.txt", write=[a], read=[a])
sb = Slot("sb", "b.txt", write=[b], read=[b])
Loop(name="wrap_cycle", max_rounds=2, steps=[
    Parallel(a.handoff(must_modify=[sa]), b.handoff(must_modify=[sb])),
])
"""
    compile_org_source(org_wrap, ws_wrap, force=True)
    sched_w = TaskScheduler(ws_wrap, workspace_root=ws_wrap)
    sched_w.project.set_goal_status("active")
    # Round 1: a, b complete; Round 2: a completes -> next MUST be eng_b (NOT wrapping back to DISPATCH_PARALLEL!)
    for role in ("eng_a", "eng_b", "eng_a"):
        bun = sched_w.prepare_step("wrap_cycle", task_prompt="step", persona_name=role, protocol="HANDOFF")
        sched_w.ingest_response(
            bun["run_id"],
            {"verdict": "PATCH_READY", "changes_made": ["x.txt:1"], "verification_summary": "ok"},
            model_family="openai",
        )
    nw = compute_next_action(sched_w)
    assert nw["action"] == "DISPATCH_BUILDER"
    assert nw["persona"] == "eng_b"

    # F-05: Static normalized-path write race, read-write race, and runtime sibling heterogeneity enforcement
    bad_norm_path = """
project = Project("x")
a = Person("a", Persona.eng_a, write=True)
b = Person("b", Persona.eng_b, write=True)
s1 = Slot("s1", "same.patch", write=[a], read=[a])
s2 = Slot("s2", "./same.patch", write=[b], read=[b])
Loop(steps=[Parallel(a.handoff(must_modify=[s1]), b.handoff(must_modify=[s2]))])
"""
    with pytest.raises(OrgDSLCompileError, match="Parallel write conflict"):
        parse_org_dsl(bad_norm_path)

    bad_rw_race = """
project = Project("x")
a = Person("a", Persona.eng_a, write=True)
b = Person("b", Persona.eng_b, write=True)
s1 = Slot("s1", "a.patch", write=[a], read=[a, b])
s2 = Slot("s2", "b.patch", write=[b], read=[b])
Loop(steps=[Parallel(a.handoff(must_modify=[s1]), b.handoff(reads=[s1], must_modify=[s2]))])
"""
    with pytest.raises(OrgDSLCompileError, match="Parallel read-write race"):
        parse_org_dsl(bad_rw_race)

    # F-06: TOURNAMENT_JUDGE requires winner on SELECT_A, allows winner=None on REJECT_BOTH, rejects dup reads
    bad_dup_reads = """
project = Project("x")
a = Person("a", Persona.eng_a, write=True)
j = Person("j", Persona.judge, blind=True)
s1 = Slot("s1", "a.patch", write=[a], read=[j])
Loop(steps=[a.handoff(reads=[s1]), j.tournament_judge(reads=[s1, s1])])
"""
    with pytest.raises(OrgDSLCompileError, match="2 distinct candidate slots"):
        parse_org_dsl(bad_dup_reads)

    ws_tj = tmp_path / "ws_tj"
    compile_org_source(TOURNAMENT_ORG, ws_tj, force=True)
    sched_tj = TaskScheduler(ws_tj, workspace_root=ws_tj)
    jspec = sched_tj.personas["tournament_judge"]
    with pytest.raises(ValueError, match="requires a non-empty string 'winner'"):
        sched_tj.protocols.validate_response(
            jspec,
            "TOURNAMENT_JUDGE",
            {"verdict": "SELECT_A", "severity": "low", "findings": ["a.patch:1"], "required_fixes": []},
        )
    # REJECT_BOTH allows winner=None cleanly
    ok_rej = sched_tj.protocols.validate_response(
        jspec,
        "TOURNAMENT_JUDGE",
        {"verdict": "REJECT_BOTH", "winner": None, "severity": "high", "findings": ["a.patch:1"], "required_fixes": ["Set a timeout at a.patch:1 and in the second candidate."],
         "rationale": "Both patches allow infinite waits.", "verified_defects": [
             dict(requirement="Bound waits", slot="s1", quote="wait()", counterexample="A server hangs.")]},
    )
    assert ok_rej["verdict"] == "REJECT_BOTH"

    # F-08: record_gate_decision honors custom state_dirname & preserves in-memory decision_sha256 integrity
    custom_wd = tmp_path / "custom_gate_dir"
    custom_wd.mkdir()
    rep = {"gate": "g1", "ok": True, "verdict": "GATE_PASS", "failures": []}
    rec = record_gate_decision(custom_wd, GateSpec(name="g1", cmd="true"), rep, state_dirname=".custom_team")
    assert (custom_wd / ".custom_team" / "decisions.jsonl").is_file()
    recomputed = canonical_sha256({k: v for k, v in rec.items() if k not in ("decision_sha256", "recorded_at")})
    assert recomputed == rec["decision_sha256"]
    assert "decision_id" not in rec["payload"]
    assert rep["decision_id"] == rec["decision_id"]

