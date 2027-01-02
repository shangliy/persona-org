"""Offline regression tests for software organization research."""
import pytest
import yaml

from persona_org import PeopleRegistry, TaskScheduler, parse_org_dsl, start_project
from persona_org.project import infer_template_for_goal
from persona_org.team_builder import _infer_domain_roles, plan_team_blueprint

ZH = "让 porg 自己优化自己，比较三种组织方案，调研历史失败与其他实现"
EN = "Self-improve porg, compare three team designs and investigate past failures"


@pytest.mark.parametrize("goal", [ZH, EN, "Self-improvement of persona-org's workflow"])
def test_organization_work_is_software(goal):
    assert infer_template_for_goal(goal)[0] == "software-dev"
    assert _infer_domain_roles(goal)[0] == "coding-software"


def test_explicit_product_and_domain_take_priority():
    assert infer_template_for_goal(EN, "rsi")[0] == "rsi-library-dev"
    assert infer_template_for_goal("Self-improve an ML benchmark")[0] == "rsi-library-dev"
    assert infer_template_for_goal(EN + " for a manuscript")[0] == "paper-iteration"


@pytest.mark.parametrize("goal", [
    "Use porg to self-improve an ML benchmark",
    "用 porg 做模型自优化 benchmark",
    "Self-improve a benchmark with porg",
])
def test_porg_as_tool_preserves_benchmark(goal):
    assert infer_template_for_goal(goal)[0] == "rsi-library-dev"
    assert _infer_domain_roles(goal)[0] == "rsi-benchmark"


@pytest.mark.parametrize("goal", [EN, ZH, "让 porg 持续自我优化"])
def test_blueprint_emits_research_and_qa(goal, tmp_path):
    blueprint = plan_team_blueprint(goal, workspace_root=tmp_path, mine_memory=False, search_web=False)
    ir = parse_org_dsl(blueprint.org_py)
    steps = [(s.role, s.protocol) for s in ir.loop.steps]
    assert steps[:5] == [
        ("research_scientist", "HANDOFF"), ("architect", "VERDICT"),
        ("engineer", "EVIDENCE_REBUTTAL"), ("qa_scout", "HANDOFF"),
        ("blind_reviewer", "BLIND_REVIEW"),
    ]
    assert "decisions" in ir.loop.steps[1].reads
    assert "artifact_draft" in ir.loop.steps[3].reads
    assert not any(p.write for p in ir.people if p.role in {"research_scientist", "qa_scout"})


def test_known_fix_needs_no_research():
    _, roles = _infer_domain_roles("修复 porg 已知 bug")
    assert "research_scientist" not in [role.role_id for role in roles]


@pytest.fixture
def pool(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "pool"))
    monkeypatch.delenv("PORG_POOL_REPO", raising=False)
    reg = PeopleRegistry()
    for role in ("engineer", "architect", "qa_scout", "blind_reviewer"):
        reg.create(role, persona=role)
    return reg


@pytest.mark.parametrize("goal", [ZH, EN, "让 porg 持续自我优化"])
def test_start_schedules_research_and_qa(goal, tmp_path, pool):
    pool.create("scout", persona="research_scientist")
    path = tmp_path / "work"
    first = start_project(goal, dest=path, auto_staff=True, budget_usd=0)
    again = start_project(goal, dest=path, auto_staff=True, budget_usd=0)
    assert first["team_plan"]["workflow"] == again["team_plan"]["workflow"]
    sched = TaskScheduler(path, workspace_root=path)
    route = sched.team.task_routes["dev_cycle"]
    actual = [s["persona"] for s in route["steps"]]
    assert actual == ["research_scientist", "blind_reviewer", "architect", "engineer", "qa_scout"]
    assert first["assignments"]["research_scientist"] == "scout"
    assert not first["team_plan"]["gaps"]
    assert not sched.bb.read_decisions()
    assert not sched.load_state().get("pending_run_ids")


def test_unfilled_role_blocks_approved_start(tmp_path, pool):
    path = tmp_path / "work"
    opts = dict(dest=path, auto_staff=True, budget_usd=0)
    preview = start_project(ZH, **opts)
    assert any(g["role"] == "research_scientist" and not g["advisory"]
               for g in preview["team_plan"]["gaps"])
    result = start_project(ZH, **opts, auto_approve_criteria=True, dry_run_fixtures={})
    assert result["run_result"] is None
    assert TaskScheduler(path, workspace_root=path).project.spec.goal["status"] == "proposed"


@pytest.mark.parametrize("role", ["qa_scout", "research_scientist", "blind_reviewer"])
def test_assigned_but_unscheduled_role_is_a_gap(tmp_path, pool, role):
    pool.create("scout", persona="research_scientist")
    path = tmp_path / "work"
    opts = dict(dest=path, auto_staff=True, budget_usd=0)
    start_project(ZH, **opts)
    team = path / "teams/software-dev/TEAM.yaml"
    data = yaml.safe_load(team.read_text())
    route = data["task_routes"]["dev_cycle"]
    route["steps"] = [s for s in route["steps"] if s["persona"] != role]
    custom = yaml.safe_dump(data, sort_keys=False)
    team.write_text(custom)
    updated = start_project(ZH, **opts)
    assert role in updated["assignments"]
    assert any(g["role"] == role and not g["advisory"] for g in updated["team_plan"]["gaps"])
    result = start_project(ZH, **opts, auto_approve_criteria=True, dry_run_fixtures={})
    assert result["run_result"] is None
    assert team.read_text() == custom


def test_full_offline_cycle_delivers_research_to_architect(tmp_path, pool):
    pool.create("scout", persona="research_scientist")
    path = tmp_path / "work"

    def engineer(bundle, prompt, index):
        (path / "changes.diff").write_text("+candidate")
        (path / "test_report.txt").write_text("fixture-passed")
        return dict(verdict="PATCH_READY", changes_summary="sample", tests_run=["fixture"], remaining_risks=[])

    fixtures = {
        "research_scientist": dict(verdict="PASS", findings=["heldout-receipt-42"]),
        "blind_reviewer": dict(verdict="APPROVE", severity="none", findings=[], required_fixes=[]),
        "architect": dict(verdict="FIX_PLAN", verified_defects=[], dismissed_nitpicks=[],
                          action_plan=["check fixture"], rationale="fixture"),
        "engineer": engineer,
        "qa_scout": dict(verdict="TRIAGED_OK", compressed_brief="checked", failing_tests=[]),
    }
    start_project(ZH, dest=path, auto_staff=True, budget_usd=0, rounds=1,
                  auto_approve_criteria=True, dry_run_fixtures=fixtures)
    sched = TaskScheduler(path, workspace_root=path)
    rows = sched.bb.read_decisions()
    assert [r["person_id"] for r in rows] == ["scout", "blind_reviewer", "architect", "engineer", "qa_scout"]
    prompts = [(sched.bb.bundles_dir / r["run_id"] / "prompt.md").read_text() for r in rows]
    assert "heldout-receipt-42" not in prompts[1]
    assert "heldout-receipt-42" in prompts[2]
    assert "fixture-passed" in prompts[4]


@pytest.mark.parametrize("before,after", [
    ("research_scientist", "architect"), ("architect", "engineer"), ("engineer", "qa_scout"),
])
def test_inverted_dependency_never_starts(tmp_path, pool, before, after):
    pool.create("scout", persona="research_scientist")
    path = tmp_path / "work"
    opts = dict(dest=path, auto_staff=True, budget_usd=0)
    start_project(EN, **opts)
    team = path / "teams/software-dev/TEAM.yaml"
    data = yaml.safe_load(team.read_text())
    steps = data["task_routes"]["dev_cycle"]["steps"]
    dep = next(s for s in steps if s["persona"] == before)
    steps.remove(dep)
    index = next(i for i, step in enumerate(steps) if step["persona"] == after)
    steps.insert(index + 1, dep)
    custom = yaml.safe_dump(data, sort_keys=False)
    team.write_text(custom)
    preview = start_project(EN, **opts)
    assert any(g["role"] == after and not g["advisory"] for g in preview["team_plan"]["gaps"])
    result = start_project(EN, **opts, auto_approve_criteria=True, dry_run_fixtures={})
    assert result["run_result"] is None
    assert team.read_text() == custom


@pytest.mark.parametrize("case", ["optional_first", "optional_only", "same_batch", "early_and_late"])
def test_repeated_or_parallel_steps(tmp_path, pool, case):
    pool.create("scout", persona="research_scientist")
    path = tmp_path / "work"
    opts = dict(dest=path, auto_staff=True, budget_usd=0)
    start_project(EN, **opts)
    team = path / "teams/software-dev/TEAM.yaml"
    data = yaml.safe_load(team.read_text())
    steps = data["task_routes"]["dev_cycle"]["steps"]
    qa = steps[-1]
    if case == "optional_first":
        steps.insert(-1, dict(qa, optional_if_present="diff"))
    elif case == "optional_only":
        qa["optional_if_present"] = "diff"
    elif case == "early_and_late":
        steps.insert(0, dict(qa))
    else:
        steps[-2]["parallel_group"] = qa["parallel_group"] = "peers"
    team.write_text(yaml.safe_dump(data, sort_keys=False))
    result = start_project(EN, **opts)
    blocked = any(g["role"] == "qa_scout" and not g["advisory"] for g in result["team_plan"]["gaps"])
    assert blocked == (case in {"optional_only", "same_batch"})


def test_protocol_omission_fails_before_staffing(tmp_path, pool):
    pool.create("scout", persona="research_scientist")
    path = tmp_path / "work"
    opts = dict(dest=path, auto_staff=True, budget_usd=0)
    start_project(EN, **opts)
    team = path / "teams/software-dev/TEAM.yaml"
    data = yaml.safe_load(team.read_text())
    del data["task_routes"]["dev_cycle"]["steps"][-1]["protocol"]
    team.write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(ValueError, match="disallowed protocol"):
        start_project(EN, **opts)


@pytest.mark.parametrize("role,slot", [("architect", "decisions"), ("qa_scout", "test_report")])
def test_missing_delivery_channel_blocks_start(tmp_path, pool, role, slot):
    pool.create("scout", persona="research_scientist")
    path = tmp_path / "work"
    opts = dict(dest=path, auto_staff=True, budget_usd=0)
    start_project(EN, **opts)
    card = path / "personas" / role / "PERSONA.md"
    prefix, front, body = card.read_text().split("---", 2)
    data = yaml.safe_load(front)
    data["context_contract"]["reads_public"].remove(slot)
    card.write_text(prefix + "---\n" + yaml.safe_dump(data, sort_keys=False) + "---" + body)
    preview = start_project(EN, **opts)
    assert any(g["role"] == role and slot in g["reason"] and not g["advisory"]
               for g in preview["team_plan"]["gaps"])
    assert start_project(EN, **opts, auto_approve_criteria=True, dry_run_fixtures={})["run_result"] is None


@pytest.mark.parametrize("goal", [
    "改进 porg 组织与分工，消除重复交接，并验证旧流程不会回退。",
    "我想优化我们的 porg 的组织形式",
    "Improve porg team handoffs and replay old failures to check for regressions.",
    "Redesign persona-org's staffing strategy.",
])
def test_organization_changes_have_executable_research_and_qa(goal, pool, tmp_path):
    from persona_org.coverage import reconcile
    pool.create("scout", persona="research_scientist")
    root = tmp_path / "work"
    plan = start_project(goal, dest=root, auto_staff=True, budget_usd=0)["team_plan"]
    report = reconcile(TaskScheduler(root, workspace_root=root))
    assert not [gap for gap in plan["gaps"] if not gap["advisory"]]
    assert [d["role"] for d in report["duties"]] == [
        "research_scientist", "blind_reviewer", "architect", "engineer", "qa_scout", "blind_reviewer",
    ]
    assert plan["workflow"]["stages"][-1]["final_review"]
    assert all(d["status"] == "planned" for d in report["duties"])
    assert report["acceptance"] == "unverified"
    roles = [role.role_id for role in _infer_domain_roles(goal)[1]]
    assert "research_scientist" in roles and "qa_scout" in roles


@pytest.mark.parametrize("goal", [
    "只修复 porg 组织分工页面的链接",
    "优化 porg 的 README，介绍组织形式",
    "Improve porg team handoffs documentation only",
    "Use porg to improve team handoffs at another company",
])
def test_unrelated_changes_keep_the_short_route(goal, pool):
    from persona_org.project import organization_research
    assert not organization_research(goal)
