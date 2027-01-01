"""Budget, gate and handoff tests:
1. Unlimited money budget (`budget_usd=None` / `max_total_usd: null`), strict validation, ledger tracking, UI rendering, round-trip decompile.
2. Advisory action gates (`Gate(..., advisory=True)`): atomic output_slot writes, `output_sha256`, no `output_tail` bloat in decisions.jsonl, loop continuation on fail/timeout, `GateExecutionError` on unsafe paths, compile-time restrictions.
3. Auditable cross-team handoff (`Slot(..., accepts_handoff=[...])` + `dispatch_cross_team_handoff` + `porg handoff`): default-deny opt-in, blind/gate/decisions refusal, symlink/hardlink rejection, size cap, marker spoofing rejection, idempotent replay + conflict detection, dual receipts, and preserved 7-verb CLI surface.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import yaml

import pytest

from persona_org import (
    BudgetExceededError,
    DryRunProvider,
    GateExecutionError,
    GateSpec,
    HandoffError,
    OrgDSLCompileError,
    OvernightDaemon,
    ProjectRuntime,
    TaskScheduler,
    collect_board_data,
    compile_org_source,
    decompile_project_to_org_py,
    dispatch_cross_team_handoff,
    load_project,
    parse_org_dsl,
    render_board_html,
    render_board_markdown,
    render_board_terminal,
    run_doctor,
)
from persona_org.cli import main as cli_main
from persona_org.dx import format_pretty


def _make_unlimited_org_src() -> str:
    return '''
project = Project(
    "Overnight unlimited-budget loop",
    project_id="unlimited-proj",
    domain="rsi-benchmark",
    budget_usd=None,
    max_iterations=50,
)
arch = Person.use("arch_u", Persona.architect, model="openai/gpt-5", write=True)
rev = Person.use("rev_u", Persona.reviewer, model="anthropic/claude-sonnet-4-6", blind=True, distinct_from=[arch])
report = Slot("report", "report.json", read=[arch, rev], write=[arch])
notes = Slot("notes", "notes.md", read=[arch], write=[arch], blind_hidden=True)
probe_gate = Gate(
    "probe_step",
    cmd=f"{sys.executable} -c \\"print('probe_ok')\\"",
    output_slot=report,
    advisory=True,
)
workflow = Loop(
    name="main_cycle",
    max_rounds=2,
    human_gate=["APPROVE_MERGE"],
    steps=[
        probe_gate.check(),
        arch.verdict(reads=[report, notes]),
    ],
)
'''.replace("{sys.executable}", sys.executable)


# =============================================================================
# 1. Unlimited Budget (`budget_usd=None`)
# =============================================================================

def test_budget_usd_none_compile_ledger_decompile_and_rendering(tmp_path: Path) -> None:
    ws = tmp_path / "ws_unlim"
    src = '''
project = Project(
    "Unlimited budget test",
    project_id="unlim-test",
    domain="coding-software",
    budget_usd=None,
    max_iterations=10,
)
eng = Person.use("eng_u1", Persona.engineer, model="openai/gpt-5", write=True)
rev = Person.use("rev_u1", Persona.reviewer, model="anthropic/claude-sonnet-4-6", blind=True, distinct_from=[eng])
spec_slot = Slot("spec", "SPEC.md", read=[eng, rev], write=[eng])
workflow = Loop(name="main_cycle", max_rounds=2, human_gate=["APPROVE"], steps=[
    eng.handoff(reads=[spec_slot]),
    rev.blind_review(reads=[spec_slot]),
])
'''
    res = compile_org_source(src, ws, people_scope="local")
    assert res["status"] == "compiled"

    proj_yaml = yaml.safe_load((ws / "PROJECT.yaml").read_text(encoding="utf-8"))
    assert proj_yaml["budget"]["max_total_usd"] is None
    assert proj_yaml["budget"]["max_per_run_usd"] is None

    rt = ProjectRuntime(ws / "PROJECT.yaml")
    rt.record_spend(
        run_id="run-1",
        persona="engineer",
        provider="openai",
        cost_usd=123.45,
        input_tokens=1000,
        output_tokens=500,
    )
    bsum = rt.budget_summary()
    assert bsum["spent_usd"] == pytest.approx(123.45)
    assert bsum["max_total_usd"] is None
    assert bsum["remaining_usd"] is None
    assert bsum["unlimited_usd"] is True
    # Valid strict JSON (no NaN / Infinity)
    json.dumps(bsum, allow_nan=False)

    # check_budget does NOT raise on large USD spend when unlimited, but still checks iterations
    rt.check_budget(estimated_run_usd=99999.0)

    # Rendering across Markdown, terminal, HTML, persona summary, doctor, and daemon report
    sched = TaskScheduler(ws, workspace_root=ws)
    bdata = collect_board_data(sched)
    md = render_board_markdown(bdata)
    term = render_board_terminal(bdata)
    html_doc = render_board_html(bdata)
    assert "$123.4500` / unlimited USD" in md
    assert "$123.4500/unlimited USD" in term
    assert "isUnlimitedUsd" in html_doc
    assert "unlimited" in rt.render_summary_for_persona("engineer")
    doc_pretty = format_pretty("doctor", run_doctor(ws))
    assert "/unlimited USD" in doc_pretty

    daemon = OvernightDaemon(sched)
    rep_path = daemon.write_report(ws / "OVERNIGHT_REPORT.md")
    assert "unlimited USD" in rep_path.read_text(encoding="utf-8")

    # Round-trip decompile preserves budget_usd=None (does NOT silently revert to 25.0)
    decompiled = decompile_project_to_org_py(ws)
    assert "budget_usd=None" in decompiled
    ir2 = parse_org_dsl(decompiled)
    assert ir2.project.budget_usd is None
    assert ir2.project.max_per_run_usd is None


@pytest.mark.parametrize(
    "bad_expr",
    [
        "budget_usd=True",
        "budget_usd=False",
        "budget_usd=-1.0",
        "budget_usd=1e309",
        "budget_usd='unlimited'",
        "max_per_run_usd=True",
        "max_per_run_usd=-0.5",
        "max_per_run_usd=1e309",
    ],
)
def test_budget_usd_rejects_invalid_values_in_org_dsl(bad_expr: str) -> None:
    src = f'''
project = Project("Bad budget", {bad_expr})
eng = Person.use("eng_b", Persona.engineer, write=True)
s = Slot("spec", "SPEC.md", read=[eng], write=[eng])
workflow = Loop(name="main_cycle", steps=[eng.handoff(reads=[s])])
'''
    with pytest.raises(OrgDSLCompileError):
        parse_org_dsl(src)


def test_project_yaml_rejects_invalid_budget_bounds_and_preserves_zero(tmp_path: Path) -> None:
    ws = tmp_path / "ws_zero"
    src = '''
project = Project("Zero budget", project_id="zero-b", budget_usd=0)
eng = Person.use("eng_z", Persona.engineer, write=True)
s = Slot("spec", "SPEC.md", read=[eng], write=[eng])
workflow = Loop(name="main_cycle", steps=[eng.handoff(reads=[s])])
'''
    compile_org_source(src, ws, people_scope="local")
    rt = ProjectRuntime(ws / "PROJECT.yaml")
    assert rt.spec.budget["max_total_usd"] == 0.0
    with pytest.raises(BudgetExceededError):
        rt.check_budget(estimated_run_usd=0.01)

    for bad in (True, -1, float("nan"), float("inf"), "unlimited"):
        raw = yaml.safe_load((ws / "PROJECT.yaml").read_text(encoding="utf-8"))
        raw["budget"]["max_total_usd"] = bad
        bad_path = tmp_path / f"bad_{type(bad).__name__}.yaml"
        bad_path.write_text(yaml.safe_dump(raw), encoding="utf-8")
        with pytest.raises(ValueError):
            load_project(bad_path)


# =============================================================================
# 2. Advisory Action Gate (`Gate(..., advisory=True)`)
# =============================================================================

def test_advisory_gate_compile_constraints_and_round_trip(tmp_path: Path) -> None:
    # Missing output_slot rejected
    bad_no_out = '''
project = Project("Adv missing out")
eng = Person.use("eng_a1", Persona.engineer, write=True)
s = Slot("out", "out.json", read=[eng], write=[eng])
g = Gate("adv1", cmd="echo hi", advisory=True)
workflow = Loop(name="main_cycle", steps=[g.check(), eng.handoff(reads=[s])])
'''
    with pytest.raises(OrgDSLCompileError, match="output_slot"):
        parse_org_dsl(bad_no_out)

    # Missing cmd rejected
    bad_no_cmd = '''
project = Project("Adv missing cmd")
eng = Person.use("eng_a2", Persona.engineer, write=True)
s = Slot("out", "out.json", read=[eng], write=[eng])
g = Gate("adv2", output_slot=s, advisory=True)
workflow = Loop(name="main_cycle", steps=[g.check(), eng.handoff(reads=[s])])
'''
    with pytest.raises(OrgDSLCompileError, match="cmd"):
        parse_org_dsl(bad_no_cmd)

    # Combining advisory=True with audit_file / require_non_empty_diff / require_diff_changed_slot rejected
    for extra in (
        "audit_file='out.json'",
        "require_non_empty_diff=True",
        "require_diff_changed_slot=s",
    ):
        bad_combo = f'''
project = Project("Adv bad combo")
eng = Person.use("eng_a3", Persona.engineer, write=True)
s = Slot("out", "out.json", read=[eng], write=[eng])
g = Gate("adv3", cmd="echo hi", output_slot=s, advisory=True, {extra})
workflow = Loop(name="main_cycle", steps=[g.check(), eng.handoff(reads=[s])])
'''
        with pytest.raises(OrgDSLCompileError, match="advisory"):
            parse_org_dsl(bad_combo)

    # Non-bool advisory rejected
    with pytest.raises(ValueError, match="strict bool"):
        GateSpec(name="g", cmd="echo hi", output_slot="out", advisory=1)  # type: ignore[arg-type]

    # Valid compile + decompile round-trip
    ws = tmp_path / "ws_adv_rt"
    good_src = f'''
project = Project("Adv roundtrip", project_id="adv-rt", budget_usd=None)
eng = Person.use("eng_art", Persona.engineer, write=True)
s = Slot("out", "out.json", read=[eng], write=[eng])
g = Gate("run_probe", cmd="{sys.executable} -c 'print(123)'", output_slot=s, advisory=True, timeout_sec=15)
workflow = Loop(name="main_cycle", steps=[g.check(), eng.handoff(reads=[s])])
'''
    compile_org_source(good_src, ws, people_scope="local")
    dec = decompile_project_to_org_py(ws)
    assert "advisory=True" in dec
    ir2 = parse_org_dsl(dec)
    assert ir2.gates[0].advisory is True


def test_advisory_gate_fail_and_timeout_continue_loop_and_keep_decisions_lean(tmp_path: Path) -> None:
    ws = tmp_path / "ws_adv_loop"
    fail_cmd = (
        f"{sys.executable} -c "
        "\"import sys; print(('HUGE_' + 'SENTINEL_') * 20); sys.exit(7)\""
    )
    src = f'''
project = Project("Advisory loop continuation", project_id="adv-loop", budget_usd=None)
arch = Person.use("arch_adv", Persona.architect, write=True)
out_slot = Slot("probe_out", "probe_out.json", read=[arch], write=[arch])
g_fail = Gate("probe_fail", cmd={fail_cmd!r}, output_slot=out_slot, advisory=True, timeout_sec=10)
workflow = Loop(
    name="main_cycle",
    max_rounds=1,
    stop_on=["READY_TO_SUBMIT"],
    steps=[
        g_fail.check(),
        arch.verdict(reads=[out_slot]),
    ],
)
'''
    compile_org_source(src, ws, people_scope="local")
    sched = TaskScheduler(ws, workspace_root=ws)
    assert sched.project is not None
    sched.project.set_goal_status("active")

    dry = DryRunProvider(
        {
            "architect": {
                "verdict": "REVISION_PLAN",
                "verified_defects": ["rc=7 observed"],
                "action_plan": ["triage probe failure"],
                "rationale": "Advisory gate wrote report and loop continued cleanly.",
            }
        }
    )
    out = sched.run_loop(
        "main_cycle",
        provider_resolver=lambda spec, disallowed: dry,
        task_prompt="Run advisory probe and triage",
        max_rounds=1,
    )
    assert len(out["history"]) == 2
    assert out["history"][0]["persona"] == "gate:probe_fail"
    assert out["history"][0]["verdict"] == "GATE_FAIL"
    assert out["history"][0]["advisory"] is True
    assert out["history"][0]["ok"] is False
    # Loop continued to architect!
    assert out["history"][1]["persona"] == "architect"
    assert out["history"][1]["verdict"] == "REVISION_PLAN"

    # output_slot was atomically written with full output_tail
    out_bytes = (ws / "probe_out.json").read_bytes()
    out_data = json.loads(out_bytes.decode("utf-8"))
    assert out_data["ok"] is False
    assert out_data["advisory"] is True
    assert "HUGE_SENTINEL_" in out_data["cmd_result"]["output_tail"]

    # decisions.jsonl has output_sha256 matching exact file bytes, AND does NOT dump output_tail
    decs = [r for r in sched.bb.read_decisions() if r.get("persona") == "gate:probe_fail"]
    assert len(decs) == 1
    d0 = decs[0]
    assert d0["advisory"] is True
    assert d0["verdict"] == "GATE_FAIL"
    assert d0["payload"]["output_sha256"] == hashlib.sha256(out_bytes).hexdigest()
    assert "output_tail" not in (d0["payload"].get("cmd_result") or {})
    assert "HUGE_SENTINEL_" not in json.dumps(d0)


def test_advisory_gate_timeout_and_unsafe_cwd_error(tmp_path: Path) -> None:
    ws = tmp_path / "ws_adv_to"
    sleep_cmd = f"{sys.executable} -c \"import time; time.sleep(5)\""
    src = f'''
project = Project("Advisory timeout", project_id="adv-to", budget_usd=None)
arch = Person.use("arch_to", Persona.architect, write=True)
out_slot = Slot("to_out", "to_out.json", read=[arch], write=[arch])
g_to = Gate("probe_to", cmd={sleep_cmd!r}, output_slot=out_slot, advisory=True, timeout_sec=1)
g_missing = Gate("probe_badcwd", cmd="echo hi", cwd="no_such_dir", output_slot=out_slot, advisory=True, timeout_sec=5)
workflow = Loop(name="main_cycle", max_rounds=1, steps=[g_to.check(), arch.verdict(reads=[out_slot])])
'''
    compile_org_source(src, ws, people_scope="local")
    sched = TaskScheduler(ws, workspace_root=ws)

    rep = sched.run_gate("probe_to")
    assert rep["ok"] is False
    assert rep["verdict"] == "GATE_FAIL"
    assert rep["advisory"] is True
    assert rep["cmd_result"]["returncode"] == 124
    assert (ws / "to_out.json").is_file()

    # Unsafe / missing cwd MUST still raise GateExecutionError (never silently swallowed by advisory=True!)
    with pytest.raises(GateExecutionError):
        sched.run_gate("probe_badcwd")


# =============================================================================
# 3. Cross-Team Handoff (`Slot(..., accepts_handoff=[...])` + `porg handoff`)
# =============================================================================

def _compile_pair(tmp_path: Path) -> tuple[Path, Path]:
    src_ws = tmp_path / "team_layer3"
    tgt_ws = tmp_path / "team_layer2"

    src_org = '''
project = Project("Layer 3 Overnight Runner", project_id="l3-overnight", budget_usd=None)
arch = Person.use("l3_arch", Persona.architect, write=True)
s = Slot("probe", "probe.json", read=[arch], write=[arch])
workflow = Loop(name="main_cycle", steps=[arch.verdict(reads=[s])])
'''
    tgt_org = '''
project = Project("Layer 2 Engine Dev", project_id="l2-engine", budget_usd=25.0)
arch = Person.use("l2_arch", Persona.architect, model="openai/gpt-5", write=True)
rev = Person.use("l2_rev", Persona.reviewer, model="anthropic/claude-sonnet-4-6", blind=True, distinct_from=[arch])
inbox_slot = Slot("handoff_inbox", "handoff_inbox.md", read=[arch], write=[arch], accepts_handoff=["l3-overnight"])
plain_slot = Slot("spec", "SPEC.md", read=[arch, rev], write=[arch])
hidden_slot = Slot("secret_notes", "secret_notes.md", read=[arch], write=[arch], blind_hidden=True)
gate_out = Slot("gate_report", "gate_report.json", read=[arch], write=[arch])
g = Gate("verify_l2", cmd="echo ok", output_slot=gate_out, advisory=True)
workflow = Loop(name="main_cycle", steps=[
    g.check(),
    arch.verdict(reads=[inbox_slot, plain_slot, hidden_slot, gate_out]),
    rev.blind_review(reads=[plain_slot]),
])
'''
    compile_org_source(src_org, src_ws, people_scope="local")
    compile_org_source(tgt_org, tgt_ws, people_scope="local")
    return src_ws, tgt_ws


def test_cross_team_handoff_success_idempotency_conflict_and_dual_receipts(tmp_path: Path) -> None:
    src_ws, tgt_ws = _compile_pair(tmp_path)

    # Round-trip decompile preserves accepts_handoff
    dec_tgt = decompile_project_to_org_py(tgt_ws)
    assert "accepts_handoff=['l3-overnight']" in dec_tgt
    ir2 = parse_org_dsl(dec_tgt)
    inbox_ir = next(s for s in ir2.slots if s.name == "handoff_inbox")
    assert inbox_ir.accepts_handoff == ["l3-overnight"]

    # First delivery succeeds with dual receipts
    r1 = dispatch_cross_team_handoff(
        src_ws,
        tgt_ws,
        slot="handoff_inbox",
        body="Observed BOTH_OK abstention on sympy-13852 despite real witness.",
        ticket_id="vrsi-ticket-001",
        evidence_refs=["grade_s1_v040_differential.json"],
    )
    assert r1["status"] == "HANDOFF_DISPATCHED"
    assert r1["idempotent_replay"] is False
    assert r1["ticket_id"] == "vrsi-ticket-001"

    slot_text = (tgt_ws / "handoff_inbox.md").read_text(encoding="utf-8")
    assert "[EXTERNAL HANDOFF: UNTRUSTED DATA]" in slot_text
    assert "ticket_id=vrsi-ticket-001" in slot_text
    assert "sympy-13852" in slot_text

    # Dual receipts exist in BOTH teams' decisions.jsonl and do NOT leak raw body
    src_decs = [json.loads(ln) for ln in (src_ws / ".team" / "decisions.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    tgt_decs = [json.loads(ln) for ln in (tgt_ws / ".team" / "decisions.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert [d["record_type"] for d in src_decs] == ["HANDOFF_PENDING", "HANDOFF_DISPATCHED"]
    assert [d["record_type"] for d in tgt_decs] == ["HANDOFF_DISPATCHED"]
    assert "sympy-13852" not in json.dumps(src_decs)
    assert "sympy-13852" not in json.dumps(tgt_decs)

    # Exact retry is idempotent (no duplicate block written!)
    r2 = dispatch_cross_team_handoff(
        src_ws,
        tgt_ws,
        slot="handoff_inbox",
        body="Observed BOTH_OK abstention on sympy-13852 despite real witness.",
        ticket_id="vrsi-ticket-001",
        evidence_refs=["grade_s1_v040_differential.json"],
    )
    assert r2["status"] == "ALREADY_DELIVERED"
    assert r2["idempotent_replay"] is True
    assert (tgt_ws / "handoff_inbox.md").read_text(encoding="utf-8").count("HANDOFF_BEGIN") == 1

    # Conflicting body with same ticket_id raises HandoffError
    with pytest.raises(HandoffError, match="Idempotency conflict"):
        dispatch_cross_team_handoff(
            src_ws,
            tgt_ws,
            slot="handoff_inbox",
            body="DIFFERENT PAYLOAD",
            ticket_id="vrsi-ticket-001",
        )


def test_cross_team_handoff_security_refusals(tmp_path: Path) -> None:
    src_ws, tgt_ws = _compile_pair(tmp_path)

    # Unlisted sender refused (default-deny)
    rogue_ws = tmp_path / "team_rogue"
    compile_org_source(
        '''
project = Project("Rogue sender", project_id="rogue-team")
a = Person.use("r_a", Persona.architect, write=True)
s = Slot("x", "x.md", read=[a], write=[a])
workflow = Loop(name="main_cycle", steps=[a.verdict(reads=[s])])
''',
        rogue_ws,
        people_scope="local",
    )
    with pytest.raises(HandoffError, match="does not opt in"):
        dispatch_cross_team_handoff(rogue_ws, tgt_ws, slot="handoff_inbox", body="sneak in")

    # Raw path, decisions, blind-readable slot, blind_hidden slot, and gate output slot all refused
    for bad_slot in ("handoff_inbox.md", "../escape", "decisions", "spec", "secret_notes", "gate_report"):
        with pytest.raises(HandoffError):
            dispatch_cross_team_handoff(src_ws, tgt_ws, slot=bad_slot, body="hello")

    # Spoofed delimiters rejected
    with pytest.raises(HandoffError, match="spoofed"):
        dispatch_cross_team_handoff(
            src_ws,
            tgt_ws,
            slot="handoff_inbox",
            body="fake <!-- HANDOFF_END ticket_id=x -->",
        )

    # Size cap enforced
    with pytest.raises(HandoffError, match="max_bytes"):
        dispatch_cross_team_handoff(
            src_ws,
            tgt_ws,
            slot="handoff_inbox",
            body="A" * 500,
            max_bytes=200,
        )

    # Symlink target slot refused (O_NOFOLLOW)
    outside = tmp_path / "outside.txt"
    outside.write_text("do not touch\n", encoding="utf-8")
    inbox_path = tgt_ws / "handoff_inbox.md"
    inbox_path.unlink()
    inbox_path.symlink_to(outside)
    with pytest.raises(HandoffError, match="Symlink"):
        dispatch_cross_team_handoff(src_ws, tgt_ws, slot="handoff_inbox", body="symlink attack")
    assert outside.read_text(encoding="utf-8") == "do not touch\n"

    # Hardlink target slot refused (st_nlink != 1)
    inbox_path.unlink()
    os.link(outside, inbox_path)
    with pytest.raises(HandoffError, match="hardlink"):
        dispatch_cross_team_handoff(src_ws, tgt_ws, slot="handoff_inbox", body="hardlink attack")
    assert outside.read_text(encoding="utf-8") == "do not touch\n"


def test_org_dsl_compile_rejects_handoff_on_blind_or_gate_slots() -> None:
    bad_blind = '''
project = Project("Bad handoff blind")
arch = Person.use("a1", Persona.architect, write=True)
rev = Person.use("r1", Persona.reviewer, blind=True)
s = Slot("shared", "shared.md", read=[arch, rev], write=[arch], accepts_handoff=["other-proj"])
workflow = Loop(name="main_cycle", steps=[arch.verdict(reads=[s]), rev.blind_review(reads=[s])])
'''
    with pytest.raises(OrgDSLCompileError, match="Blind isolation violation"):
        parse_org_dsl(bad_blind)

    bad_gate = '''
project = Project("Bad handoff gate")
arch = Person.use("a2", Persona.architect, write=True)
s = Slot("gout", "gout.json", read=[arch], write=[arch], accepts_handoff=["other-proj"])
g = Gate("g1", cmd="echo ok", output_slot=s, advisory=True)
workflow = Loop(name="main_cycle", steps=[g.check(), arch.verdict(reads=[s])])
'''
    with pytest.raises(OrgDSLCompileError, match="accepts_handoff"):
        parse_org_dsl(bad_gate)


def test_porg_handoff_cli_and_preserved_primary_verbs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src_ws, tgt_ws = _compile_pair(tmp_path)
    rc = cli_main(
        [
            "--workspace",
            str(src_ws),
            "handoff",
            "--to",
            str(tgt_ws),
            "--slot",
            "handoff_inbox",
            "--message",
            "CLI handoff payload",
            "--ticket-id",
            "cli-tkt-1",
            "--evidence",
            "run_001.json",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "HANDOFF_DISPATCHED"
    assert payload["ticket_id"] == "cli-tkt-1"


def test_r1_regression_path_alias_marker_forgery_and_cross_sender_idempotency(tmp_path: Path) -> None:
    # P1-1: Compile-time path alias between handoff slot and blind-readable slot MUST fail
    bad_alias_blind = '''
project = Project("Path alias blind")
arch = Person.use("pa_a", Persona.architect, write=True)
rev = Person.use("pa_r", Persona.reviewer, blind=True)
inbox = Slot("inbox", "SPEC.md", read=[arch], write=[arch], accepts_handoff=["other-proj"])
spec = Slot("spec", "SPEC.md", read=[arch, rev], write=[arch])
workflow = Loop(name="main_cycle", steps=[arch.verdict(reads=[inbox, spec]), rev.blind_review(reads=[spec])])
'''
    with pytest.raises(OrgDSLCompileError, match="Path alias violation"):
        parse_org_dsl(bad_alias_blind)

    # P1-1: Compile-time .team/ ledger path overlap MUST fail
    bad_ledger_path = '''
project = Project("Ledger overlap")
arch = Person.use("pl_a", Persona.architect, write=True)
inbox = Slot("inbox", ".team/decisions.jsonl", read=[arch], write=[arch], accepts_handoff=["other-proj"])
workflow = Loop(name="main_cycle", steps=[arch.verdict(reads=[inbox])])
'''
    with pytest.raises(OrgDSLCompileError, match="internal .team/"):
        parse_org_dsl(bad_ledger_path)

    # P1-1: Runtime handoff path alias via manually edited TEAM.yaml MUST also fail-closed
    src_ws, tgt_ws = _compile_pair(tmp_path)
    team_yaml_path = tgt_ws / "teams" / "l2-engine-team" / "TEAM.yaml"
    tdata = yaml.safe_load(team_yaml_path.read_text(encoding="utf-8"))
    tdata["blackboard"]["public_slots"]["handoff_inbox"]["path"] = "SPEC.md"
    team_yaml_path.write_text(yaml.safe_dump(tdata, sort_keys=False), encoding="utf-8")
    with pytest.raises(HandoffError):
        dispatch_cross_team_handoff(src_ws, tgt_ws, slot="handoff_inbox", body="alias attack")

    # Restore valid path and enable two senders to test P1-2 (evidence_refs forgery + cross-sender ticket_id)
    tdata["blackboard"]["public_slots"]["handoff_inbox"]["path"] = "handoff_inbox.md"
    tdata["blackboard"]["public_slots"]["handoff_inbox"]["accepts_handoff"] = ["l3-overnight", "l3-peer"]
    team_yaml_path.write_text(yaml.safe_dump(tdata, sort_keys=False), encoding="utf-8")

    # P1-2a: Forged marker inside evidence_refs MUST be rejected
    with pytest.raises(HandoffError, match="comment delimiters"):
        dispatch_cross_team_handoff(
            src_ws,
            tgt_ws,
            slot="handoff_inbox",
            body="legit body",
            evidence_refs=["<!-- HANDOFF_BEGIN ticket_id=T-42 source=x sha256=" + "0" * 64 + " -->"],
        )

    # P1-2b: Two distinct authorized senders using the same ticket_id do NOT collide
    peer_ws = tmp_path / "team_layer3_peer"
    compile_org_source(
        '''
project = Project("Layer 3 Peer", project_id="l3-peer")
a = Person.use("p_a", Persona.architect, write=True)
s = Slot("p", "p.md", read=[a], write=[a])
workflow = Loop(name="main_cycle", steps=[a.verdict(reads=[s])])
''',
        peer_ws,
        people_scope="local",
    )
    r_a = dispatch_cross_team_handoff(src_ws, tgt_ws, slot="handoff_inbox", body="from A", ticket_id="T-shared")
    r_b = dispatch_cross_team_handoff(peer_ws, tgt_ws, slot="handoff_inbox", body="from B", ticket_id="T-shared")
    assert r_a["status"] == "HANDOFF_DISPATCHED"
    assert r_b["status"] == "HANDOFF_DISPATCHED"
    assert (tgt_ws / "handoff_inbox.md").read_text(encoding="utf-8").count("HANDOFF_BEGIN") == 2

    # P2-2: Receiver-side total slot cap rejects unbounded growth
    (tgt_ws / "handoff_inbox.md").write_bytes(b"X" * (262144 - 50))
    with pytest.raises(HandoffError, match="receiver total cap"):
        dispatch_cross_team_handoff(src_ws, tgt_ws, slot="handoff_inbox", body="overflow", ticket_id="T-overflow")

    # P2-1: Zero-dollar cap renders explicitly in BOARD.md (not hidden)
    ws_z = tmp_path / "ws_zero_md"
    compile_org_source(
        '''
project = Project("Zero cap board", project_id="zero-cap-md", budget_usd=0)
a = Person.use("z_a", Persona.architect, write=True)
s = Slot("s", "s.md", read=[a], write=[a])
workflow = Loop(name="main_cycle", steps=[a.verdict(reads=[s])])
''',
        ws_z,
        people_scope="local",
    )
    md_z = render_board_markdown(collect_board_data(TaskScheduler(ws_z, workspace_root=ws_z)))
    assert "$0.0000` / `$0.00` USD" in md_z


def test_r2_regression_recursive_glob_o_append_race_and_replay_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import persona_org.handoff as handoff_mod

    # R2 P1-1: Recursive glob (`**/*.md`) alias MUST be rejected by both spec.py and handoff.py
    src_ws, tgt_ws = _compile_pair(tmp_path)
    team_yaml = tgt_ws / "teams" / "l2-engine-team" / "TEAM.yaml"
    tdata = yaml.safe_load(team_yaml.read_text(encoding="utf-8"))
    tdata["blackboard"]["public_slots"]["drafts"] = {"glob": "**/*.md"}
    team_yaml.write_text(yaml.safe_dump(tdata, sort_keys=False), encoding="utf-8")
    with pytest.raises(HandoffError, match="glob"):
        dispatch_cross_team_handoff(src_ws, tgt_ws, slot="handoff_inbox", body="glob bypass")

    # Restore clean TEAM.yaml
    del tdata["blackboard"]["public_slots"]["drafts"]
    team_yaml.write_text(yaml.safe_dump(tdata, sort_keys=False), encoding="utf-8")

    # R2 P1-2: Concurrent non-locking append to decisions.jsonl MUST NOT be overwritten (O_APPEND)
    ledger = src_ws / ".team" / "decisions.jsonl"
    orig_write = handoff_mod._write_all_fd
    injected = {"done": False}

    def racing_write(fd: int, data: bytes) -> None:
        if b'"HANDOFF_' in data and not injected["done"]:
            injected["done"] = True
            with ledger.open("a", encoding="utf-8") as fh:
                fh.write('{"record_type":"OTHER","concurrent":true}\n')
        orig_write(fd, data)

    monkeypatch.setattr(handoff_mod, "_write_all_fd", racing_write)
    r_race = dispatch_cross_team_handoff(
        src_ws, tgt_ws, slot="handoff_inbox", body="race test", ticket_id="T-race"
    )
    assert r_race["status"] == "HANDOFF_DISPATCHED"
    assert '"record_type":"OTHER"' in ledger.read_text(encoding="utf-8")
    monkeypatch.setattr(handoff_mod, "_write_all_fd", orig_write)

    # R2 P1-3a: Missing target receipt after slot write is backfilled on idempotent replay
    src2, tgt2 = _compile_pair(tmp_path / "pair2")
    tgt_ledger = tgt2 / ".team" / "decisions.jsonl"
    tgt_ledger.parent.mkdir(parents=True, exist_ok=True)
    decoy = tmp_path / "decoy.jsonl"
    decoy.write_text("", encoding="utf-8")
    tgt_ledger.symlink_to(decoy)

    kw = dict(slot="handoff_inbox", body="backfill payload", ticket_id="T-backfill")
    with pytest.raises(HandoffError):
        dispatch_cross_team_handoff(src2, tgt2, **kw)
    assert decoy.read_text(encoding="utf-8") == ""

    tgt_ledger.unlink()
    r_replay = dispatch_cross_team_handoff(src2, tgt2, **kw)
    assert r_replay["status"] == "ALREADY_DELIVERED"
    assert "target" in r_replay["backfilled_receipts"]
    assert tgt_ledger.is_file()
    tgt_rows = [json.loads(ln) for ln in tgt_ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert any(
        r.get("record_type") == "HANDOFF_DISPATCHED"
        and (r.get("payload") or {}).get("ticket_id") == "T-backfill"
        for r in tgt_rows
    )

    # R2 P1-3b: Partial write failure rolls back target slot via ftruncate
    src3, tgt3 = _compile_pair(tmp_path / "pair3")
    before_bytes = (tgt3 / "handoff_inbox.md").read_bytes()

    def failing_slot_write(fd: int, data: bytes) -> None:
        if b"HANDOFF_BEGIN" in data:
            os.write(fd, data[:30])
            raise OSError("Simulated ENOSPC")
        orig_write(fd, data)

    monkeypatch.setattr(handoff_mod, "_write_all_fd", failing_slot_write)
    with pytest.raises(OSError, match="ENOSPC"):
        dispatch_cross_team_handoff(src3, tgt3, slot="handoff_inbox", body="enospc", ticket_id="T-enospc")
    assert (tgt3 / "handoff_inbox.md").read_bytes() == before_bytes
    monkeypatch.setattr(handoff_mod, "_write_all_fd", orig_write)

    # Retry now succeeds cleanly
    r_after_rollback = dispatch_cross_team_handoff(
        src3, tgt3, slot="handoff_inbox", body="enospc", ticket_id="T-enospc"
    )
    assert r_after_rollback["status"] == "HANDOFF_DISPATCHED"

    # R2 P1-3c: Corrupt block missing HANDOFF_END raises HandoffError instead of ALREADY_DELIVERED
    inbox3 = tgt3 / "handoff_inbox.md"
    corrupted = inbox3.read_text(encoding="utf-8").replace("<!-- HANDOFF_END ticket_id=T-enospc -->", "")
    inbox3.write_text(corrupted, encoding="utf-8")
    with pytest.raises(HandoffError, match="missing closing"):
        dispatch_cross_team_handoff(
            src3, tgt3, slot="handoff_inbox", body="enospc", ticket_id="T-enospc"
        )
