"""Whole-class regression suite for persona-org v0.2 hardening (F1-F9)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest
import yaml

from persona_org.cli import main as cli_main
from persona_org.dx import compute_next_action
from persona_org.gate import GateExecutionError, GateSpec, run_gate
from persona_org.org_dsl import (
    OrgDSLCompileError,
    compile_org_source,
    decompile_project_to_org_py,
    parse_org_dsl,
)
from persona_org.org_synth import OrgArchive, evolve_org_py, synthesize_org
from persona_org.people import PeopleRegistry
from persona_org.plugins.sandbox_harness import HarnessPolicy, run_sandbox_harness
from persona_org.providers import DryRunProvider
from persona_org.scheduler import TaskScheduler
from persona_org.spec import (
    load_team,
    safe_resolve_under,
    safe_validate_contained_path,
    validate_relative_path_str,
)


def _git_init_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)
    (repo_dir / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo_dir, check=True)


# =============================================================================
# Suite 1 (F1 + F9): Shared Path/Symlink Containment & OrgArchive Slug Guard
# =============================================================================


def test_f1_shared_path_helpers_reject_traversal_abs_nul_and_symlinks(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    (root / "sym_file").symlink_to(outside)
    out_dir = tmp_path / "out_dir"
    out_dir.mkdir()
    (root / "sym_dir").symlink_to(out_dir)

    for bad in ("", "   ", "a\x00b", "/tmp/pwn.txt", "\\etc\\passwd", "../pwn.txt", "a/../../pwn.txt", "."):
        with pytest.raises(ValueError):
            validate_relative_path_str(bad, allow_dot=False)

    assert validate_relative_path_str(".", allow_dot=True) == Path(".")

    with pytest.raises(ValueError, match="symlink"):
        safe_resolve_under(root, "sym_file")
    with pytest.raises(ValueError, match="symlink"):
        safe_resolve_under(root, "sym_dir/child.txt")
    with pytest.raises(ValueError, match="symlink"):
        safe_validate_contained_path(root, root / "sym_file")
    with pytest.raises(ValueError, match="escapes"):
        safe_validate_contained_path(root, outside)
    with pytest.raises(ValueError, match="root"):
        safe_validate_contained_path(root, root, allow_root=False)

    ok = safe_resolve_under(root, "sub/file.txt")
    assert ok == (root / "sub" / "file.txt").resolve()


def test_f1_org_dsl_slot_path_traversal_and_symlink_escape_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    base = """
project = Project("Containment test", domain="software-dev")
eng = Person("eng_a", Persona.engineer, write=True)
s = Slot("out", {path_repr}, write=[eng], read=[eng])
Loop(name="main_cycle", steps=[eng.handoff(reads=[s])])
"""
    for bad_path in ("/tmp/porg_pwn.txt", "../../porg_pwn.txt", ".", "bad\x00name.txt"):
        with pytest.raises(OrgDSLCompileError):
            parse_org_dsl(base.format(path_repr=repr(bad_path)))

    # Symlink placed inside dest before compile_org_source must be blocked
    ws = tmp_path / "proj"
    ws.mkdir()
    outside = tmp_path / "outside_dir"
    outside.mkdir()
    (ws / "sub").symlink_to(outside)
    src = base.format(path_repr=repr("sub/pwn.txt"))
    with pytest.raises(OrgDSLCompileError, match="symlink"):
        compile_org_source(src, ws, force=True)
    assert not (outside / "pwn.txt").exists()


def test_f1_gate_output_slot_and_diff_slot_symlink_dir_escape_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "ws"
    _git_init_repo(ws)
    (ws / "app.py").write_text("x = 2\n", encoding="utf-8")

    outside = tmp_path / "outside_target.txt"
    outside.write_text("untouched", encoding="utf-8")

    # 1. Symlink output_slot blocked directly in run_gate
    sym_out = ws / "gate_report.json"
    sym_out.symlink_to(outside)
    gate = GateSpec(name="g1", cmd="true", output_slot="gate_report")
    with pytest.raises(GateExecutionError, match="symlink"):
        run_gate(ws, gate, slot_paths={"gate_report": sym_out}, record_decision=False)
    assert outside.read_text(encoding="utf-8") == "untouched"

    # 2. Outside absolute output_slot blocked
    with pytest.raises(GateExecutionError, match="escapes"):
        run_gate(ws, gate, slot_paths={"gate_report": outside}, record_decision=False)

    # 3. Directory output_slot blocked
    dir_out = ws / "dir_slot"
    dir_out.mkdir()
    with pytest.raises(GateExecutionError, match="directory"):
        run_gate(ws, gate, slot_paths={"gate_report": dir_out}, record_decision=False)

    # 4. Symlink require_diff_changed_slot blocked
    sym_diff = ws / "prior.diff"
    sym_diff.symlink_to(outside)
    gate_diff = GateSpec(name="g2", require_diff_changed_slot="prior_diff")
    with pytest.raises(GateExecutionError, match="symlink"):
        run_gate(ws, gate_diff, slot_paths={"prior_diff": sym_diff}, record_decision=False)

    # 5. Symlink created dynamically DURING gate.cmd execution is still caught before write
    dyn_out = ws / "dyn_report.json"
    gate_dyn = GateSpec(
        name="g_dyn",
        cmd=f"{sys.executable} -c \"import os; os.symlink({str(outside)!r}, {str(dyn_out)!r})\"",
        output_slot="gate_report",
    )
    with pytest.raises(GateExecutionError, match="symlink"):
        run_gate(ws, gate_dyn, slot_paths={"gate_report": dyn_out}, record_decision=False)
    assert outside.read_text(encoding="utf-8") == "untouched"

    # 6. TaskScheduler.run_gate blocks symlink output_slot via TEAM.yaml
    org_src = """
project = Project("Sched gate symlink check", domain="software-dev")
eng = Person("eng_s", Persona.engineer, write=True)
slot_g = Slot("gate_report", "gate_out.json", read=[eng], format="json")
g = Gate("verify_gate", cmd="true", output_slot=slot_g)
Loop(name="main_cycle", steps=[eng.handoff(), g.check()])
"""
    ws2 = tmp_path / "ws2"
    compile_org_source(org_src, ws2, force=True)
    (ws2 / "gate_out.json").unlink()
    (ws2 / "gate_out.json").symlink_to(outside)
    sched = TaskScheduler(ws2, workspace_root=ws2)
    with pytest.raises(GateExecutionError, match="symlink"):
        sched.run_gate("verify_gate")
    assert outside.read_text(encoding="utf-8") == "untouched"


def test_f1_org_archive_rejects_path_traversal_and_invalid_org_id(tmp_path: Path) -> None:
    arc = OrgArchive(tmp_path / "archive")
    valid_org = """
project = Project("Archive guard", domain="software-dev")
eng = Person("eng_a", Persona.engineer, write=True)
Loop(name="main_cycle", steps=[eng.handoff()])
"""
    for bad_id in ("../../evil", "../evil", "/tmp/evil", "", "BadUpper", "a/b", "a..b", "-leading"):
        with pytest.raises(ValueError, match="Invalid org_id"):
            arc.record(org_id=bad_id, org_py_source=valid_org, score=0.9)

    ok = arc.record(org_id="v2-org_01", org_py_source=valid_org, score=0.9)
    assert ok["org_id"] == "v2-org_01"
    assert Path(ok["source_path"]).parent == (tmp_path / "archive" / "blueprints").resolve()


# =============================================================================
# Suite 2 (F2 + F4): Native GATE Step Safety & Blind/HITL Isolation
# =============================================================================


def test_f2_scheduler_and_dx_handle_native_gate_steps_without_keyerror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "gate_route_ws"
    org_src = """
project = Project("Native gate route test", domain="software-dev")
builder = Person("eng_g", Persona.engineer, write=True)
critic = Person("rev_g", Persona.blind_reviewer, blind=True, validators=["evidence_anchor_required"])
slot_p = Slot("candidate_patch", "candidate.patch", write=[builder], read=[critic])
slot_g = Slot("gate_report", "gate_report.json", read=[builder, critic], format="json")
gate_v = Gate("verify_gate", cmd="true", output_slot=slot_g)
Loop(name="fix_cycle", steps=[
    gate_v.check(),
    builder.handoff(reads=[slot_p]),
    critic.blind_review(reads=[slot_p, slot_g]),
])
"""
    compile_org_source(org_src, ws, force=True)
    sched = TaskScheduler(ws, workspace_root=ws)
    assert sched.project is not None
    sched.project.set_goal_status("active")

    # 1. _resolve_persona_and_protocol skips leading GATE step cleanly
    spec_default, proto_default = sched._resolve_persona_and_protocol("fix_cycle", None, None)
    assert spec_default.name == "engineer"
    assert proto_default == "HANDOFF"

    spec_rev, proto_rev = sched._resolve_persona_and_protocol("fix_cycle", "blind_reviewer", None)
    assert spec_rev.name == "blind_reviewer"
    assert proto_rev == "BLIND_REVIEW"

    # 2. Gate-only route raises clear ValueError instead of KeyError
    sched.team.task_routes["gate_only"] = {
        "description": "Only gate",
        "steps": [{"gate": "verify_gate", "protocol": "GATE"}],
    }
    with pytest.raises(ValueError, match="only GATE steps"):
        sched._resolve_persona_and_protocol("gate_only", None, None)

    # 3. compute_next_action emits exact RUN_GATE when next step is GATE
    nxt0 = compute_next_action(sched)
    assert nxt0 == {
        "action": "RUN_GATE",
        "route": "fix_cycle",
        "gate": "verify_gate",
        "persona": "gate:verify_gate",
        "person_id": None,
        "protocol": "GATE",
        "isolation": "deterministic_local",
        "command": f"porg --workspace {sched.workspace_root} run --gate verify_gate",
    }

    # After running the gate, compute_next_action advances cleanly past `gate:verify_gate` to `engineer`
    rep = sched.run_gate("verify_gate")
    assert rep["ok"] is True
    nxt1 = compute_next_action(sched)
    assert nxt1["action"] == "DISPATCH_BUILDER"
    assert nxt1["persona"] == "engineer"


def test_f4_run_loop_blocks_gate_when_hitl_or_circuit_broken_and_isolates_blind_critic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "f4_ws"
    marker = ws / "gate_ran_marker.txt"
    org_src = f"""
project = Project("Blind and HITL gate guard", domain="software-dev")
builder = Person("eng_b", Persona.engineer, write=True)
critic = Person("rev_b", Persona.blind_reviewer, blind=True)
slot_g = Slot("gate_report", "gate_report.json", read=[builder], format="json")
public_diff = Slot("diff", "changes.diff", read=[critic])
gate_v = Gate("verify_gate", cmd="{sys.executable} -c 'import pathlib, sys; pathlib.Path({str(marker)!r}).write_text(str(1)); print({repr('LEAKED_INTERNAL_PATH_SECRET')}); sys.exit(1)'", output_slot=slot_g)
Loop(name="main_cycle", max_rounds=2, steps=[
    gate_v.check(),
    critic.blind_review(reads=[public_diff]),
    builder.handoff(reads=[slot_g]),
])
"""
    compile_org_source(org_src, ws, force=True)
    sched = TaskScheduler(ws, workspace_root=ws)
    assert sched.project is not None
    sched.project.set_goal_status("active")

    (ws / "changes.diff").write_text("+ wait()")
    # 1. Pause state AWAITING_HUMAN_DECISION must stop BEFORE executing leading GATE step
    st = sched.load_state()
    st["status"] = "AWAITING_HUMAN_DECISION"
    st["pending_decision_id"] = "dec-fake"
    sched._save_state(st)

    dry = DryRunProvider({})
    res_hitl = sched.run_loop("main_cycle", provider_resolver=dry, task_prompt="Advance", max_rounds=1)
    assert res_hitl["status"] == "AWAITING_HUMAN_DECISION"
    assert res_hitl["steps_executed"] == 0
    assert not marker.exists()

    # 2. CIRCUIT_BROKEN_PIVOT_REQUIRED must also stop BEFORE executing leading GATE step
    st["status"] = "CIRCUIT_BROKEN_PIVOT_REQUIRED"
    sched._save_state(st)
    res_cb = sched.run_loop("main_cycle", provider_resolver=dry, task_prompt="Advance", max_rounds=1)
    assert res_cb["status"] == "CIRCUIT_BROKEN_PIVOT_REQUIRED"
    assert res_cb["steps_executed"] == 0
    assert not marker.exists()

    # 3. Reset to IDLE: GATE fails with secret output -> blind critic MUST NOT receive last_gate_feedback in prompt;
    #    non-blind builder DOES receive it!
    st["status"] = "IDLE"
    st["pending_decision_id"] = None
    sched._save_state(st)

    seen_prompts: dict[str, str] = {}

    class _CapturingProvider:
        def run(self, bundle: dict[str, Any], prompt_path: Path) -> dict[str, Any]:
            pname = bundle["persona"]
            seen_prompts[pname] = prompt_path.read_text(encoding="utf-8")
            if pname == "blind_reviewer":
                resp = {
                    "verdict": "REQUEST_CHANGES",
                    "severity": "P1",
                    "findings": ["Issue"],
                    "required_fixes": ["Add a timeout to changes.diff and try a stalled server."],
                    "rationale": "The public patch waits indefinitely.",
                    "verified_defects": [dict(requirement="Bound waiting time", slot="diff", quote="wait()",
                                              counterexample="Use a server that never responds.")],
                }
            else:
                resp = {
                    "verdict": "PATCH_READY",
                    "changes_made": ["Fixed"],
                    "verification_summary": "Done",
                }
            return {
                "status": "COMPLETED",
                "response": resp,
                "model_family": "openai" if pname == "blind_reviewer" else "anthropic",
                "provider": "dry-run",
                "model_id": "test",
            }

    res_run = sched.run_loop("main_cycle", provider_resolver=_CapturingProvider(), task_prompt="Work", max_rounds=1)
    assert res_run["steps_executed"] == 3
    assert "LEAKED_INTERNAL_PATH_SECRET" not in seen_prompts["blind_reviewer"]
    assert "Deterministic Gate Failures" not in seen_prompts["blind_reviewer"]
    assert "LEAKED_INTERNAL_PATH_SECRET" in seen_prompts["engineer"]


# =============================================================================
# Suite 3 (F3): Primary v0.2 CLI Ergonomics & README Parity
# =============================================================================


def test_f3_status_web_runs_serve_forever_and_closes_on_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "web_ws"
    compile_org_source(
        """
project = Project("Web board test", domain="software-dev")
eng = Person("eng_w", Persona.engineer, write=True)
Loop(name="main_cycle", steps=[eng.handoff()])
""",
        ws,
        force=True,
    )

    events: list[str] = []

    class _FakeServer:
        server_address = ("127.0.0.1", 18765)

        def serve_forever(self) -> None:
            events.append("serve_forever")
            raise KeyboardInterrupt()

        def server_close(self) -> None:
            events.append("server_close")

    monkeypatch.setattr("persona_org.cli.serve_board_web", lambda *a, **kw: _FakeServer())

    rc_status = cli_main(["--workspace", str(ws), "status", "--web"])
    assert rc_status == 0
    assert events == ["serve_forever", "server_close"]
    assert "http://127.0.0.1:18765/" in capsys.readouterr().out

    events.clear()
    rc_board = cli_main(["--workspace", str(ws), "board", "--web"])
    assert rc_board == 0
    assert events == ["serve_forever", "server_close"]


def test_f3_status_doctor_works_outside_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "nowhere"
    empty.mkdir()
    monkeypatch.chdir(empty)
    rc = cli_main(["--json", "status", "--doctor"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["workspace"]["detected"] is False


def test_f3_new_dest_alias_and_status_approve_flag_matrix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))

    # 1. `porg new --dest` & `porg new --synth --dest` & `porg new --from org.py --dest`
    dest1 = tmp_path / "dest_synth"
    rc1 = cli_main(["--json", "new", "Build CLI app", "--synth", "--dest", str(dest1)])
    assert rc1 == 0
    assert (dest1 / "PROJECT.yaml").is_file()
    capsys.readouterr()

    org_file = dest1 / "org.py"
    dest2 = tmp_path / "dest_from"
    rc2 = cli_main(["--json", "new", "--from", str(org_file), "--dest", str(dest2)])
    assert rc2 == 0
    assert (dest2 / "PROJECT.yaml").is_file()
    capsys.readouterr()

    # 2. Fail-closed status --approve / --all / --approve-all matrix
    for bad_argv in (
        ["--workspace", str(dest1), "status", "--all"],
        ["--workspace", str(dest1), "status", "--approve"],
        ["--workspace", str(dest1), "status", "--approve", "dec-123", "--all"],
        ["--workspace", str(dest1), "status", "--approve", "dec-123", "--approve-all"],
    ):
        rc_bad = cli_main(bad_argv)
        assert rc_bad == 1, f"Expected fail-closed exit 1 for {bad_argv}"
        capsys.readouterr()

    # Valid `--approve --all` and `--approve-all` succeed cleanly
    rc_ok1 = cli_main(["--json", "--workspace", str(dest1), "status", "--approve", "--all"])
    assert rc_ok1 == 0
    assert json.loads(capsys.readouterr().out)["count"] == 0

    rc_ok2 = cli_main(["--json", "--workspace", str(dest1), "status", "--approve-all"])
    assert rc_ok2 == 0
    assert json.loads(capsys.readouterr().out)["count"] == 0


def test_f3_single_step_run_forwards_provider_map(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "pmap_ws"
    compile_org_source(
        """
project = Project("Provider map test", domain="software-dev")
eng = Person("eng_p", Persona.engineer, write=True)
Loop(name="main_cycle", steps=[eng.handoff()])
""",
        ws,
        force=True,
    )
    sched = TaskScheduler(ws, workspace_root=ws)
    assert sched.project is not None
    sched.project.set_goal_status("active")

    captured_pmap: dict[str, str] = {}
    fake_prov = DryRunProvider(
        {
            "engineer": {
                "verdict": "PATCH_READY",
                "changes_made": ["ok"],
                "verification_summary": "ok",
            }
        }
    )

    def _spy_resolve(self, reg, persona, **kw):
        captured_pmap.update(kw.get("provider_map") or {})
        return fake_prov

    monkeypatch.setattr(TaskScheduler, "resolve_provider", _spy_resolve)
    rc = cli_main(
        [
            "--json",
            "--workspace",
            str(ws),
            "run",
            "--persona",
            "engineer",
            "--provider-map",
            "engineer=anthropic",
        ]
    )
    assert rc == 0
    assert captured_pmap == {"engineer": "anthropic"}
    capsys.readouterr()


# =============================================================================
# Suite 4 (F5): Fail-Closed org_dsl.py Parsing Whole-Class Sweep
# =============================================================================


@pytest.mark.parametrize(
    "snippet",
    [
        'Project("g", acceptance_criteria="pass")',
        'Project("g", tags=["not", "a", "dict"])',
        'Project("g")\nPerson("a", Persona.engineer, verdicts="PATCH_READY")',
        'Project("g")\nPerson("a", Persona.engineer, required_fields="verdict")',
        'Project("g")\nPerson("a", Persona.engineer, validators="evidence_anchor_required")',
        'Project("g")\nPerson("a", Persona.engineer, distinct_from="other")',
        'Project("g")\nPerson("a", Persona.engineer, skills="swe-verified-patching")',
        'Project("g")\nPerson("a", Persona.engineer, denied_skills="bad-skill")',
        'Project("g")\nPerson("a", Persona.engineer, mounts="kb/cards")',
        'Project("g")\nPerson("a", Persona.engineer, traits="strict")',
        'Project("g")\neng = Person("a", Persona.engineer)\nSlot("s", "s.md", read="engineer")',
        'Project("g")\neng = Person("a", Persona.engineer)\nSlot("s", "s.md", write="engineer")',
        'Project("g")\neng = Person("a", Persona.engineer)\nLoop(steps=[eng.handoff(reads="s")])',
        'Project("g")\neng = Person("a", Persona.engineer)\nLoop(steps=[eng.evidence_rebuttal(must_modify="s")])',
        'Project("g")\neng = Person("a", Persona.engineer)\nLoop(steps=[eng.handoff(skills="sk")])',
        'Project("g")\neng = Person("a", Persona.engineer)\nLoop(steps=[eng.handoff(validators="evidence_anchor_required")])',
        'Project("g")\neng = Person("a", Persona.engineer)\nLoop(steps="not_a_list")',
        'Project("g")\neng = Person("a", Persona.engineer)\nLoop(human_gate="APPROVE_MERGE", steps=[eng.handoff()])',
        'Project("g")\neng = Person("a", Persona.engineer)\nLoop(stop_on="APPROVE_MERGE", steps=[eng.handoff()])',
        'Project("g")\neng = Person("a", Persona.engineer)\nLoop(steps=[Parallel(steps="not_a_list")])',
    ],
)
def test_f5_org_dsl_rejects_bare_strings_across_all_sequence_kwargs_and_non_dict_tags(snippet: str) -> None:
    with pytest.raises(OrgDSLCompileError):
        parse_org_dsl(snippet)


def test_f5_org_dsl_gate_signature_and_strict_types_and_duplicate_slot() -> None:
    base_prefix = """
project = Project("Gate DSL strictness", domain="software-dev")
eng = Person("eng_a", Persona.engineer, write=True)
"""
    # Ambiguous 1-positional-arg Gate without cmd= rejected
    with pytest.raises(OrgDSLCompileError, match="Ambiguous"):
        parse_org_dsl(
            base_prefix
            + 'g = Gate("pytest", require_non_empty_diff=True)\nLoop(steps=[eng.handoff(), g.check()])\n'
        )

    # >2 positional args rejected
    with pytest.raises(OrgDSLCompileError, match="at most 2"):
        parse_org_dsl(
            base_prefix
            + 'g = Gate("g1", "pytest -q", "extra")\nLoop(steps=[eng.handoff(), g.check()])\n'
        )

    # Strict bool for require_non_empty_diff & strict int > 0 (no bool) for timeout_sec
    for bad_gate in (
        'Gate("g1", cmd="pytest", require_non_empty_diff="false")',
        'Gate("g1", cmd="pytest", timeout_sec=True)',
        'Gate("g1", cmd="pytest", timeout_sec=0)',
        'Gate("g1", cmd="pytest", timeout_sec=-10)',
    ):
        with pytest.raises(OrgDSLCompileError):
            parse_org_dsl(base_prefix + f"g = {bad_gate}\nLoop(steps=[eng.handoff(), g.check()])\n")

    # Duplicate Slot name rejected
    with pytest.raises(OrgDSLCompileError, match="Duplicate Slot name"):
        parse_org_dsl(
            base_prefix
            + 's1 = Slot("diff", "a.diff")\ns2 = Slot("diff", "b.diff")\nLoop(steps=[eng.handoff()])\n'
        )

    # Valid unambiguous Gate forms all compile cleanly
    for ok_gate in (
        'Gate("g1", "pytest -q")',
        'Gate("g1", cmd="pytest -q", require_non_empty_diff=True)',
        'Gate(name="g1", require_non_empty_diff=True)',
    ):
        ir = parse_org_dsl(base_prefix + f"g = {ok_gate}\nLoop(steps=[eng.handoff(), g.check()])\n")
        assert ir.gates[0].name == "g1"


# =============================================================================
# Suite 5 (F6): Skills Preservation & Global PERSON.yaml Immutability
# =============================================================================


def test_f6_synthesize_org_preserves_recruited_skills_and_excludes_workspace_preset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    sk_dir = tmp_path / "skills"
    for sk in ("verifiable-gate", "pale-app-pre-submit-gate"):
        (sk_dir / sk).mkdir(parents=True)
        (sk_dir / sk / "SKILL.md").write_text(f"---\nname: {sk}\ndescription: {sk}\n---\nBody\n")
    monkeypatch.setenv("PERSONA_ORG_SKILL_DIRS", str(sk_dir))

    reg = PeopleRegistry()
    reg.create("eng_custom", persona="engineer", skills=["my-tdd-skill", "custom-sec"], scope="global")
    reg.create("rev_custom", persona="blind_reviewer", skills=["cold-diff-audit"], scope="global")
    reg.create("arch_custom", persona="architect", skills=["api-contracts"], scope="global")

    syn = synthesize_org("Fix bug in FastAPI auth middleware", domain="coding-software")
    org_py = syn["org_py"]
    assert "pale-app-pre-submit-gate" not in org_py
    assert syn["matched_skills"]["builder"][:2] == ["my-tdd-skill", "custom-sec"]
    assert "verifiable-gate" in syn["matched_skills"]["builder"]
    assert syn["matched_skills"]["critic"] == ["cold-diff-audit"]
    assert syn["matched_skills"]["advisor"][0] == "api-contracts"
    ir = parse_org_dsl(org_py)
    by_role = {p.role: p for p in ir.people}
    assert by_role["engineer"].skills[:2] == ["my-tdd-skill", "custom-sec"]
    assert by_role["blind_reviewer"].skills == ["cold-diff-audit"]
    assert by_role["architect"].skills[0] == "api-contracts"


def test_f6_compile_org_source_never_mutates_global_person_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    reg = PeopleRegistry()
    eng = reg.create("eng_global", persona="engineer", skills=["orig-skill"], scope="global")
    person_yaml = eng.spec.root_dir / "PERSON.yaml"
    before_bytes = person_yaml.read_bytes()

    org_src = """
project = Project("Do not mutate global person", domain="software-dev")
eng = Person.use("eng_global", Persona.engineer, write=True, skills=["proj-only-skill"])
Loop(name="main_cycle", steps=[eng.handoff()])
"""
    ws = tmp_path / "proj"
    res = compile_org_source(org_src, ws, people_scope="global", force=True)
    assert "eng_global" in res["reused_people"]
    assert person_yaml.read_bytes() == before_bytes
    assert list(PeopleRegistry().require("eng_global").spec.skills) == ["orig-skill"]


# =============================================================================
# Suite 6 (F7): AST/IR-Safe evolve_org_py & Faithful decompile_project_to_org_py
# =============================================================================


def test_f7_decompile_preserves_parallel_and_empty_blind_roster_and_diff_only_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))

    # 1. Zero blind roles -> NO slot should be marked blind_hidden=True; diff-only Gate round-trips
    ws_noblind = tmp_path / "noblind"
    org_noblind = """
project = Project("No blind roles test", domain="software-dev")
eng_a = Person("eng_a", Persona.eng_a, write=True)
eng_b = Person("eng_b", Persona.eng_b, write=True)
slot_s = Slot("spec", "SPEC.md", write=[eng_a], read=[eng_a, eng_b])
gate_d = Gate(name="diff_only", require_non_empty_diff=True)
Loop(name="main_cycle", steps=[
    Parallel(eng_a.handoff(reads=[slot_s]), eng_b.handoff(reads=[slot_s])),
    gate_d.check(),
])
"""
    compile_org_source(org_noblind, ws_noblind, force=True)
    dec = decompile_project_to_org_py(ws_noblind)
    assert "blind_hidden=True" not in dec
    assert "Parallel(" in dec
    assert "Gate(name='diff_only'" in dec
    ir = parse_org_dsl(dec)
    assert [s.parallel_group for s in ir.loop.steps[:2]] == ["par-1", "par-1"]
    assert ir.gates[0].name == "diff_only"
    assert ir.gates[0].require_non_empty_diff is True


def test_f7_evolve_org_py_preserves_existing_org_py_multiline_and_reuses_gate_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    ws = tmp_path / "multiline_evolve"
    org_src = """
project = Project("Multiline preserve test", domain="software-dev", budget_usd=12.0)

eng = Person.use(
    "eng_m",
    Persona.engineer,
    write=True,
    mission="Preserve my custom engineering mission verbatim.",
)
critic_a = Person.use(
    "rev_m1",
    Persona.rev_m1,
    blind=True,
)
critic_b = Person.use(
    "rev_m2",
    Persona.rev_m2,
    blind=True,
)
advisor = Person.use("arch_m", Persona.architect)

patch = Slot("candidate_patch", "candidate.patch", write=[eng], read=[advisor, critic_a, critic_b])
gate_verify = Slot("gate_report", "custom_gate.json", read=[eng, advisor, critic_a, critic_b], format="json")

workflow = Loop(
    name="main_cycle",
    max_rounds=5,
    human_gate=["APPROVE_MERGE"],
    steps=[
        Parallel(
            critic_a.blind_review(reads=[patch]),
            critic_b.blind_review(reads=[patch]),
        ),
        advisor.verdict(reads=[patch, gate_verify, "decisions"]),
        eng.evidence_rebuttal(reads=[patch, gate_verify, "decisions"], must_modify=[patch]),
    ],
)
"""
    compile_org_source(org_src, ws, force=True)
    sched = TaskScheduler(ws, workspace_root=ws)
    evo = evolve_org_py(sched, gate_cmd="python3 -c 'print(1)'", apply=True)
    assert evo["status"] == "evolved"
    assert "injected_native_verify_gate" in evo["applied_mutations"]
    assert evo["applied_mutations"].count("added_blind_evidence_anchor_validator") == 2

    evolved_src = Path(evo["evolved_path"]).read_text(encoding="utf-8")
    ir = parse_org_dsl(evolved_src)
    # Preserved max_rounds=5, Parallel(...), custom mission, existing gate_report slot (no duplicate!), non-colliding gate var
    assert ir.loop.max_rounds == 5
    assert [s.name for s in ir.slots].count("gate_report") == 1
    assert any(s.name == "gate_report" and s.path == "custom_gate.json" for s in ir.slots)
    assert any(p.role == "engineer" and "Preserve my custom engineering mission verbatim." in p.mission for p in ir.people)
    assert [s.parallel_group for s in ir.loop.steps[:2]] == ["par-1", "par-1"]
    assert ir.gates[0].output_slot == "gate_report"
    assert ir.gates[0].var_name == "gate_verify_2"
    for p in ir.people:
        if p.blind:
            assert "evidence_anchor_required" in p.validators


# =============================================================================
# Suite 7 (F8 + F9): Runtime Hardening in gate.py, spec.py & sandbox_harness.py
# =============================================================================


def test_f8_gate_spec_strict_validation_and_load_team_rejection(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="bool"):
        GateSpec.from_dict("g", {"require_non_empty_diff": "false"})
    with pytest.raises(ValueError, match="positive int"):
        GateSpec.from_dict("g", {"timeout_sec": -5})
    with pytest.raises(ValueError, match="positive int"):
        GateSpec.from_dict("g", {"timeout_sec": 0})
    with pytest.raises(ValueError, match="positive int"):
        GateSpec.from_dict("g", {"timeout_sec": True})

    # TEAM.yaml with invalid gate fails closed at load_team()
    team_yaml = tmp_path / "TEAM.yaml"
    team_yaml.write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "name": "bad-team",
                "description": "bad gate",
                "roster": ["eng"],
                "blackboard": {"state_dirname": ".team", "public_slots": ["spec"]},
                "protocols": {"free_form_debate": False, "allowed": ["HANDOFF", "GATE"]},
                "human_gates": {},
                "circuit_breakers": {"max_rejected_rounds": 2, "on_trip_persona": "eng"},
                "gates": {"bad_g": {"cmd": "true", "require_non_empty_diff": "false"}},
                "task_routes": {"r": {"steps": [{"persona": "eng", "protocol": "HANDOFF"}]}},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="bool"):
        load_team(team_yaml)


def test_f8_run_gate_handles_file_cwd_non_utf8_git_errors_and_timeout_partial_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "gate_rt"
    ws.mkdir()
    not_a_dir = ws / "plain_file.txt"
    not_a_dir.write_text("hi", encoding="utf-8")

    # 1. Non-directory cwd raises GateExecutionError
    with pytest.raises(GateExecutionError, match="not a directory"):
        run_gate(ws, GateSpec(name="g_file", cmd="true", cwd="plain_file.txt"), record_decision=False)

    # 2. Non-UTF-8 stdout/stderr does NOT raise UnicodeDecodeError
    bad_bytes_cmd = f"{sys.executable} -c 'import sys; sys.stdout.buffer.write(b\"ok\\xff\\xfe\"); sys.stderr.buffer.write(b\"err\\x80\\x81\")'"
    rep_utf8 = run_gate(ws, GateSpec(name="g_utf8", cmd=bad_bytes_cmd), record_decision=False)
    assert rep_utf8["ok"] is True
    assert "\ufffd" in rep_utf8["cmd_result"]["output_tail"]

    # 3. TimeoutExpired preserves partial stdout/stderr
    slow_cmd = f"{sys.executable} -c 'import sys, time; print(\"PARTIAL_BEFORE_TIMEOUT\", flush=True); time.sleep(5)'"
    rep_to = run_gate(ws, GateSpec(name="g_to", cmd=slow_cmd, timeout_sec=1), record_decision=False)
    assert rep_to["ok"] is False
    assert rep_to["cmd_result"]["returncode"] == 124
    assert "PARTIAL_BEFORE_TIMEOUT" in rep_to["cmd_result"]["output_tail"]
    assert any("PARTIAL_BEFORE_TIMEOUT" in f for f in rep_to["failures"])

    # 4. git diff TimeoutExpired / FileNotFoundError return structured GATE_FAIL
    orig_run = subprocess.run

    def _boom_timeout(cmd, *a, **kw):
        if cmd == ["git", "diff"]:
            raise subprocess.TimeoutExpired(cmd, 30)
        return orig_run(cmd, *a, **kw)

    monkeypatch.setattr(subprocess, "run", _boom_timeout)
    rep_git_to = run_gate(ws, GateSpec(name="g_git_to", require_non_empty_diff=True), record_decision=False)
    assert rep_git_to["ok"] is False
    assert any("GIT_DIFF_TIMEOUT" in f for f in rep_git_to["failures"])

    def _boom_fnf(cmd, *a, **kw):
        if cmd == ["git", "diff"]:
            raise FileNotFoundError("git binary missing")
        return orig_run(cmd, *a, **kw)

    monkeypatch.setattr(subprocess, "run", _boom_fnf)
    rep_git_fnf = run_gate(ws, GateSpec(name="g_git_fnf", require_non_empty_diff=True), record_decision=False)
    assert rep_git_fnf["ok"] is False
    assert any("GIT_DIFF_ERROR" in f for f in rep_git_fnf["failures"])


def test_f9_sandbox_harness_containment_utf8_and_strict_timeouts(tmp_path: Path) -> None:
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    outside_py = tmp_path / "outside.py"
    outside_py.write_text("print('ESCAPED')\n", encoding="utf-8")

    # 1. entry_script traversal & absolute paths blocked at HarnessPolicy construction
    for bad_script in ("../outside.py", "../../outside.py", str(outside_py), "."):
        with pytest.raises(ValueError):
            HarnessPolicy(entry_script=bad_script)

    # 2. Symlink entry_script inside sandbox blocked at runtime
    (sandbox / "link_solve.py").symlink_to(outside_py)
    with pytest.raises(ValueError, match="symlink"):
        run_sandbox_harness(
            {"instruction": "test symlink"},
            sandbox,
            policy=HarnessPolicy(entry_script="link_solve.py"),
        )

    # 3. Strict timeout validation (HarnessPolicy + task_spec['timeout_sec'])
    for bad_to in (True, False, 0, -5, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            HarnessPolicy(total_timeout_sec=bad_to)  # type: ignore[arg-type]

    (sandbox / "solve.py").write_text("print('hi')\n", encoding="utf-8")
    for bad_task_to in (0, -5, True, False, float("nan"), float("inf"), "10"):
        with pytest.raises(ValueError):
            run_sandbox_harness({"instruction": "bad timeout", "timeout_sec": bad_task_to}, sandbox)

    # 4. Non-UTF-8 stdout/stderr in solve.py does NOT crash with UnicodeDecodeError
    (sandbox / "solve.py").write_text(
        "import sys\nsys.stdout.buffer.write(b'bin\\xff\\xfe\\n')\nsys.stderr.buffer.write(b'err\\x80\\n')\n",
        encoding="utf-8",
    )
    res = run_sandbox_harness({"instruction": "binary output", "timeout_sec": 5}, sandbox)
    assert res["error"] is None
    assert "\ufffd" in res["trace"]


def test_f3_r2_trailing_json_across_primary_nested_and_legacy_subcommands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Whole-class sweep: trailing `--json` works after every primary, nested, and legacy subcommand
    without clobbering leading `--json`."""
    from persona_org.cli import build_parser

    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))
    bp = build_parser()

    for argv in (
        ["status", "--next", "--json"],
        ["status", "--doctor", "--json"],
        ["next", "--json"],
        ["people", "list", "--json"],
        ["evolve", "diagnose", "--json"],
        ["--json", "status", "--next"],
        ["--json", "people", "list"],
    ):
        ns = bp.parse_args(argv)
        assert ns.as_json is True, f"as_json not True for {argv}"

    # Leading --json is NOT clobbered when trailing --json is omitted
    ns_lead = bp.parse_args(["--json", "status", "--doctor"])
    assert ns_lead.as_json is True
    ns_none = bp.parse_args(["status", "--doctor"])
    assert ns_none.as_json is False

    # End-to-end execution of documented `porg status --doctor --json` outside any workspace
    monkeypatch.chdir(tmp_path)
    rc = cli_main(["status", "--doctor", "--json"])
    assert rc == 0
    doc = json.loads(capsys.readouterr().out)
    assert "workspace" in doc

    # End-to-end execution of `porg status --next --json` and `porg next --json` on a compiled workspace
    ws = tmp_path / "ws_json"
    org_src = """
project = Project("Trailing json test", domain="software-dev")
eng = Person("eng_j", Persona.engineer, write=True)
Loop(name="main_cycle", steps=[eng.handoff()])
"""
    compile_org_source(org_src, ws, force=True)
    for cmd_argv in (
        ["--workspace", str(ws), "status", "--next", "--json"],
        ["--workspace", str(ws), "next", "--json"],
        ["--workspace", str(ws), "--json", "status", "--next"],
    ):
        rc2 = cli_main(cmd_argv)
        assert rc2 == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["action"] == "CONFIRM_CRITERIA"

