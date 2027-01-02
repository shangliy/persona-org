"""Red/green replay of gaps observed while planning the v1 implementation."""
import json
from pathlib import Path

import pytest
import yaml

from persona_org import PeopleRegistry, TaskScheduler, start_project
from persona_org.cli import main

GOAL = "两个同等重要的交付物：1. 一个真正符合 Architecture v1.0 的 porg。2. 一份完整记录 porg 如何组织团队、长期运行、自我纠正和进化的真实开发轨迹。"
ROLES = ["principal_architect", "research_scientist", "architect", "engineer",
         "qa_scout", "blind_reviewer", "dx_product_critic", "scout"]


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "pool"))
    monkeypatch.delenv("PORG_POOL_REPO", raising=False)
    for role in ROLES:
        PeopleRegistry().create("p_" + role, persona=role)
    return tmp_path / "work"


def plan(path, goal=GOAL):
    return start_project(goal, dest=path, auto_staff=True, budget_usd=0, rounds=5)["team_plan"]


def scheduler(path):
    return TaskScheduler(path, workspace_root=path)


def test_dual_goal_fills_actual_execution_and_missing_role_is_not_silent(project):
    team = plan(project)
    assert [s["roles"][0] for s in team["workflow"]["stages"]] == ROLES
    assert not team["gaps"]
    assert team["workflow"] == plan(project)["workflow"]
    spec = project / "teams/software-dev/TEAM.yaml"
    yaml_data = yaml.safe_load(spec.read_text())
    yaml_data["task_routes"]["dev_cycle"]["steps"].pop()
    spec.write_text(yaml.safe_dump(yaml_data))
    changed = plan(project)
    assert any(g["role"] == "scout" and not g["advisory"] for g in changed["gaps"])
    from persona_org.coverage import reconcile
    report = reconcile(scheduler(project))
    assert any(g["role"] == "scout" and g["status"] == "missing_step" for g in report["duties"])


def test_different_wording_and_controls(project):
    task = "Implement the new porg architecture and deliver a verifiable development trace"
    assert set(plan(project, task)["workflow"]["stages"][0]["roles"]) == {"principal_architect"}
    for n, goal in enumerate(["Fix only a typo in porg architecture", "修复 porg 已知 bug", "优化 porg README"]):
        result = plan(project.parent / str(n), goal)
        assert not any("scout" in s["roles"] for s in result["workflow"]["stages"])


def test_coverage_requires_real_evidence(project, capsys):
    plan(project)
    assert main(["--workspace", str(project), "status", "--coverage", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["acceptance"] == "unverified"
    assert len(report["duties"]) == len(ROLES)
    assert {d["status"] for d in report["duties"]} == {"planned"}
    assert len({d["id"] for d in report["duties"]}) == len(ROLES)
    assert not (project / ".team/decisions.jsonl").exists()


def deliver(sched, role):
    from persona_org.coverage import reconcile
    step = next(s for s in sched.team.task_routes["dev_cycle"]["steps"] if s["persona"] == role)
    packet = sched.prepare_step("dev_cycle", task_prompt="Verify the attached output.",
                                persona_name=role, protocol=step["protocol"])
    assert next(d for d in reconcile(sched)["duties"] if d["role"] == role)["status"] == "dispatched"
    if role == "engineer":
        (sched.workspace_root / "development-trace.md").write_text("Reproduced, fixed, reran tests.")
        (sched.workspace_root / "changes.diff").write_text("implemented with regression test\n")
        (sched.workspace_root / "test_report.txt").write_text("test passed\n")
    responses = {
        "architect": dict(verdict="FIX_PLAN", verified_defects=[], dismissed_nitpicks=[],
                          action_plan=["check"], rationale="Missing checks"),
        "engineer": dict(verdict="PATCH_READY", changes_summary="fix", tests_run=["pytest"], remaining_risks=[]),
        "qa_scout": dict(verdict="TRIAGED_OK", compressed_brief="test", failing_tests=[]),
        "blind_reviewer": dict(verdict="APPROVE", severity="none", findings=[], required_fixes=[]),
    }
    sched.ingest_response(packet["run_id"], responses.get(role, dict(verdict="PASS", findings=["boundary"])),
                          model_family="qwen" if role == "blind_reviewer" else "openai", provider_name="fixture")
    return packet


def test_dispatch_receipts_and_freshness(project):
    from persona_org.coverage import reconcile
    plan(project)
    sched = scheduler(project)
    (project / "SPEC.md").write_text(GOAL)
    (project / "changes.diff").write_text("proposed plan")
    for role in ROLES:
        deliver(sched, role)
    result = reconcile(sched)
    assert [d["status"] for d in result["duties"]] == ["executed"] * len(ROLES)
    assert result["acceptance"] == "unverified"  # fixture is not independent acceptance
    ledger = project / ".team/decisions.jsonl"
    rows = ledger.read_text().splitlines(True)
    ledger.write_text("".join(rows[1:]))
    assert reconcile(sched)["duties"][1]["status"] == "out_of_order"
    ledger.write_text("".join([rows[1], rows[0], *rows[2:]]))
    assert reconcile(sched)["duties"][1]["status"] == "out_of_order"
    ledger.write_text("".join(rows + [rows[-1]]))
    assert reconcile(sched)["issues"]
    ledger.write_text("".join(rows))
    (project / "changes.diff").write_text("swapped after acceptance")
    assert reconcile(sched)["duties"][5]["status"] == "stale"


def test_corruption_and_unversioned_projects(project):
    from persona_org.coverage import reconcile
    plan(project)
    sched = scheduler(project)
    packet = deliver(sched, ROLES[0])
    Path(packet["prompt_path"]).write_text("a replacement")
    assert reconcile(sched)["issues"]
    (project / ".team/workflow-proposal.json").write_text("{}")
    assert reconcile(sched)["issues"] == ["unknown_plan"]


def test_missing_trace_skill_and_unstaffed_mandatory_duty_are_distinct(project):
    person = PeopleRegistry().require("p_scout")
    data = yaml.safe_load(person.spec.source_path.read_text())
    data["status"] = "retired"
    person.spec.source_path.write_text(yaml.safe_dump(data))
    team = plan(project)
    assert any(r["role"] == "scout" and not r["advisory"] for r in team["gaps"])
    from persona_org.coverage import reconcile
    report = reconcile(scheduler(project))
    assert report["duties"][-1]["status"] == "missing_person"


def test_controlled_trace_request_can_be_declared_as_an_acceptance_criterion(project):
    goal = "Implement a storage architecture change"
    before = plan(project, goal)
    assert "scout" not in [r for s in before["workflow"]["stages"] for r in s["roles"]]
    path = project / "PROJECT.yaml"
    raw = yaml.safe_load(path.read_text())
    raw["goal"]["acceptance_criteria"].append("Preserve the verifiable development trace.")
    path.write_text(yaml.safe_dump(raw))
    after = plan(project, goal)
    assert [s["roles"][0] for s in after["workflow"]["stages"]] == ROLES


def test_status_never_suggests_dispatch_after_hard_iteration_limit(project):
    from persona_org.dx import compute_next_action
    plan(project)
    sched = scheduler(project)
    sched.project.set_goal_status("active")
    for i in range(sched.project.spec.budget["max_iterations"]):
        sched.project.record_spend(run_id=f"sim-{i}", persona="engineer", provider="fixture")
    action = compute_next_action(scheduler(project))
    assert action["action"] == "BUDGET_LIMIT"
    assert "command" not in action
    assert "max_iterations" in action["reason"]
