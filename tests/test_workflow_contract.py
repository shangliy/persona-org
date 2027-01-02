"""Executable contract. Only agent responses are fixtures, not scheduling or retrospective."""

import json
from pathlib import Path

import pytest

from persona_org import (
    GrowthDirector,
    OrgDSLCompileError,
    TaskScheduler,
    compile_org_source,
    parse_org_dsl,
    record_outcome,
)
from persona_org.cli import main
from persona_org.durable import run_sequence, sequence_path
from persona_org.dx import compute_next_action
from persona_org.workflow_contract import director, validate_workflow

SOURCE = (Path(__file__).parents[1] / "examples/loop_retrospect.org.py").read_text()
PATCH = {"verdict": "PATCH_READY", "changes_made": ["intro"], "verification_summary": "checked"}
PASS = {"verdict": "APPROVE", "severity": "none", "findings": [], "required_fixes": []}
REVISE = {**PASS, "verdict": "REQUEST_CHANGES", "required_fixes": ["add example"],
          "rationale": "An example is missing from the revision.",
          "verified_defects": [dict(requirement="Show installation", slot="page", quote="Revision",
                                    counterexample="A new reader cannot find a command to run.")]}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("PORG_POOL_REPO", raising=False)


def setup_project(root, source=SOURCE):
    compile_org_source(source, root, people_scope="local")
    (root / "README.md").write_text("Draft")
    scheduler = TaskScheduler(root, workspace_root=root)
    scheduler.project.set_goal_status("active")
    return scheduler


def resume(root):
    return run_sequence(TaskScheduler(root, workspace_root=root), "delivery")


def submit(root, response):
    step = resume(root)
    assert step["reason"] == "INGEST_PENDING_RUN"
    (run,) = step["pending_run_ids"]
    if response == PATCH:
        (root / "README.md").write_text("Revision " + step["node"])
    scheduler = TaskScheduler(root, workspace_root=root)
    scheduler.ingest_response(run, response, model_family="anthropic" if response == PATCH else "openai")
    return step["node"]


def approve(scheduler):
    scheduler.resolve_human_decision(scheduler.load_state()["pending_decision_id"], action="approve")


def test_plan_is_not_execution(tmp_path, capsys):
    setup_project(tmp_path)
    cmd = ["--workspace", str(tmp_path), "validate", "--workflow"]
    assert main([*cmd, "plan", "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["loops"] == [{"end": 2, "max_rounds": 2, "stop_on": ["APPROVE"]}]
    assert plan["retrospect"] is True
    assert main([*cmd, "run", "--json"]) != 0
    assert "incomplete" in capsys.readouterr().out
    assert not (tmp_path / ".team/sequence.json").exists()


@pytest.mark.parametrize(
    "source",
    [
        SOURCE.replace("    Retrospect(),", "").replace("author.handoff", "Retrospect(), author.handoff"),
        SOURCE.replace("    Retrospect(),", "    Retrospect(), Retrospect(),"),
        SOURCE.replace("    Retrospect(),", "") + "\nRetrospect()",
        SOURCE.replace("Loop(max_rounds", "Loop(retrospect=True, max_rounds"),
        SOURCE.replace('Loop(max_rounds=2, stop_on=["APPROVE"], steps=[', "").replace("    ]),", ""),
        SOURCE.replace("    Retrospect(),", "").replace("    Loop(", "    Retrospect(), Loop("),
    ],
)
def test_misplaced_or_incomplete_declaration(source):
    with pytest.raises(OrgDSLCompileError):
        parse_org_dsl(source)


def test_removed_retrospect_fails_contract_but_plain_sequence_remains_legal(tmp_path):
    sched = setup_project(tmp_path, SOURCE.replace("    Retrospect(),", ""))
    with pytest.raises(ValueError, match="Missing terminal"):
        validate_workflow(sched, "delivery", "plan")


def test_real_execution_with_revision_and_one_reflection(tmp_path, monkeypatch, capsys):
    sched = setup_project(tmp_path)
    calls = []
    real = GrowthDirector.reflect

    def observe(self, workspace, **kwargs):
        calls.append([r["verdict"] for r in sched.bb.read_decisions() if r["record_type"] == "DECISION"])
        return real(self, workspace, **kwargs)

    monkeypatch.setattr(GrowthDirector, "reflect", observe)
    assert [submit(tmp_path, x) for x in (PATCH, REVISE, PATCH, PASS)] == [
        "0.1.0",
        "0.1.1",
        "0.2.0",
        "0.2.1",
    ]
    assert resume(tmp_path)["reason"] == "ASK_HUMAN_HITL"
    assert not calls
    approve(sched)
    cmd = ["--workspace", str(tmp_path)]
    assert main([*cmd, "run", "--resume", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "done"
    assert result["retrospect"]["objective_signals"]["human_resolutions"] == 1
    assert director(sched).state_path.is_file()
    assert main([*cmd, "validate", "--workflow", "run", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["batches"] == 4
    assert resume(tmp_path) == result
    assert calls == [["PATCH_READY", "REQUEST_CHANGES", "PATCH_READY", "APPROVE"]]
    assert sched.project.budget_summary()["spent_usd"] == 0


def test_no_signal_is_not_a_retrospective(tmp_path):
    sched = setup_project(tmp_path, SOURCE.replace('human_gate=["APPROVE"], ', ""))
    submit(tmp_path, PATCH)
    submit(tmp_path, PASS)
    for _ in range(2):
        assert resume(tmp_path)["reason"] == "RETROSPECT_NEEDS_EVIDENCE"
    with pytest.raises(ValueError, match="incomplete"):
        validate_workflow(sched, "delivery", "run")
    assert compute_next_action(sched)["action"] == "RETROSPECT_NEEDS_EVIDENCE"
    record_outcome(tmp_path, result="pass", summary="Offline test fixture", source="fixture")
    assert compute_next_action(sched)["action"] == "RESUME_SEQUENCE"
    assert resume(tmp_path)["retrospect"]["status"] == "REFLECTED"
    assert len(sched.bb.read_decisions()) == 2


def test_round_limit_never_counts_as_acceptance(tmp_path):
    sched = setup_project(tmp_path, SOURCE.replace("max_rounds=2", "max_rounds=1"))
    submit(tmp_path, PATCH)
    submit(tmp_path, REVISE)
    assert resume(tmp_path)["reason"] == "ROUND_LIMIT"
    assert not director(sched).state_path.exists()
    with pytest.raises(ValueError, match="ROUND_LIMIT"):
        validate_workflow(sched, "delivery", "run")


def test_interrupted_retrospect_does_not_report_done(tmp_path, monkeypatch):
    sched = setup_project(tmp_path)
    submit(tmp_path, PATCH)
    submit(tmp_path, PASS)
    approve(sched)

    def fail(*args, **kwargs):
        raise OSError("interrupted")

    monkeypatch.setattr(GrowthDirector, "reflect", fail)
    with pytest.raises(OSError):
        resume(tmp_path)
    assert resume(tmp_path)["reason"] == "RECONCILE_REQUIRED"
    with pytest.raises(ValueError):
        validate_workflow(sched, "delivery", "run")


@pytest.mark.parametrize(
    "damage",
    ["bundle", "remove", "swap", "duplicate", "verdict", "approval", "history", "receipt", "state", "plan"],
)
def test_invalid_traces_cannot_pass(tmp_path, damage):
    sched = setup_project(tmp_path)
    submit(tmp_path, PATCH)
    submit(tmp_path, PASS)
    approve(sched)
    assert resume(tmp_path)["status"] == "done"
    assert validate_workflow(sched, "delivery", "run")["batches"] == 2
    rows = sched.bb.read_decisions()
    checkpoint = sequence_path(sched)
    data = json.loads(checkpoint.read_text())
    if damage == "bundle":
        bundle = sched.bb.bundles_dir / rows[0]["run_id"] / "context_bundle.json"
        bundle.write_text("{}")
    elif damage == "receipt":
        del data["retrospect"]
    elif damage == "history":
        data["history"].pop()
    elif damage == "state":
        director(sched).state_path.unlink()
    elif damage == "plan":
        (tmp_path / "org.py").write_text(SOURCE.replace("max_rounds=2", "max_rounds=3"))
    elif damage == "remove":
        rows.pop(0)
    elif damage == "swap":
        rows[0], rows[1] = rows[1], rows[0]
    elif damage == "duplicate":
        rows.append(rows[0])
    elif damage == "verdict":
        rows[1]["verdict"] = "REQUEST_CHANGES"
    elif damage == "approval":
        rows[-1]["action"] = "override"
    checkpoint.write_text(json.dumps(data))
    if damage in {"remove", "swap", "duplicate", "verdict", "approval"}:
        sched.bb.decisions_path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    with pytest.raises(ValueError):
        validate_workflow(sched, "delivery", "run")
    assert compute_next_action(sched)["action"] == "RECONCILE_REQUIRED"
    with pytest.raises(ValueError):
        resume(tmp_path)


def test_local_gate_supplies_evidence_without_human_approval(tmp_path):
    source = SOURCE.replace('human_gate=["APPROVE"], ', "")
    source = source.replace("delivery = ", 'check = Gate("nonempty", "test -s README.md")\ndelivery = ')
    sched = setup_project(tmp_path, source.replace("    Retrospect(),", "    check.check(), Retrospect(),"))
    submit(tmp_path, PATCH)
    submit(tmp_path, PASS)
    result = resume(tmp_path)
    assert result["status"] == "done"
    assert result["retrospect"]["objective_signals"]["gates"] == 1
    assert validate_workflow(sched, "delivery", "run")["batches"] == 3


def test_source_and_compiled_plan_cannot_disagree(tmp_path):
    sched = setup_project(tmp_path)
    team = sched.team.source_path
    team.write_text(team.read_text().replace("max_rounds: 2", "max_rounds: 3"))
    with pytest.raises(ValueError, match="differs"):
        resume(tmp_path)
    assert not sched.load_state().get("pending_run_ids")


@pytest.mark.parametrize("change", ["replace", "delete", "blank"])
def test_done_requires_the_reviewed_version(tmp_path, change):
    sched = setup_project(tmp_path)
    submit(tmp_path, PATCH)
    submit(tmp_path, PASS)
    approve(sched)
    done = resume(tmp_path)
    assert done["status"] == "done"
    page = tmp_path / "README.md"
    reviewed = page.read_bytes()
    if change == "delete":
        page.unlink()
    else:
        page.write_text("Never reviewed" if change == "replace" else " ")
    assert compute_next_action(sched)["action"] == "RECONCILE_REQUIRED"
    for verify in (lambda: validate_workflow(sched, "delivery", "run"), lambda: resume(tmp_path)):
        with pytest.raises(ValueError, match="page"):
            verify()
    page.write_bytes(reviewed)
    assert resume(tmp_path) == done


@pytest.mark.parametrize("change", ["during_review", "missing_at_dispatch", "empty_at_dispatch"])
def test_stale_or_missing_review_cannot_trigger_retrospect(tmp_path, change):
    sched = setup_project(tmp_path)
    submit(tmp_path, PATCH)
    page = tmp_path / "README.md"
    if change == "missing_at_dispatch":
        page.unlink()
    elif change == "empty_at_dispatch":
        page.write_text("  \n")
    assert resume(tmp_path)["reason"] == "INGEST_PENDING_RUN"
    if change != "empty_at_dispatch":
        page.write_text("Swapped after the reviewer received the packet")
    submit(tmp_path, PASS)
    approve(sched)
    with pytest.raises(ValueError, match="page"):
        resume(tmp_path)
    assert not director(sched).state_path.exists()


def test_two_reviews_of_different_drafts_cannot_pass_as_one_round(tmp_path):
    source = SOURCE.replace("page = Slot", 'peer = Person("peer", "peer", blind=True)\npage = Slot')
    source = source.replace("reviewer.blind_review(reads=[page]),",
                            "reviewer.blind_review(reads=[page]), peer.blind_review(reads=[page]),")
    sched = setup_project(tmp_path, source)
    submit(tmp_path, PATCH)
    submit(tmp_path, PASS)
    approve(sched)
    (tmp_path / "README.md").write_text("Revision seen only by the second reviewer")
    submit(tmp_path, PASS)
    approve(sched)
    with pytest.raises(ValueError, match="page"):
        resume(tmp_path)
    assert not director(sched).state_path.exists()
