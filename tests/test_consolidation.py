"""Offline integration tests. Reviewer responses below are fixtures, not model judgments."""
import json
import shutil

import pytest

from persona_org import PeopleRegistry, TaskScheduler, start_project
from persona_org.consolidation import consolidate, decide
from persona_org.growth import GrowthDaemon, GrowthDirector, record_outcome
from persona_org.project import organization_research
from persona_org.team_builder import _infer_domain_roles

GOAL = "porg 组织自优化：实现可独立评审的经验回流"
TAGS = ["staffing:missing-research", "topic:组织自优化"]


def start(root, goal=GOAL):
    return start_project(goal, dest=root, auto_staff=True, budget_usd=0)


def evidence(root, label):
    start(root, f"{label} porg 组织自优化方案")
    return record_outcome(root, result="fail", summary="Missing research", tags=TAGS)


@pytest.fixture
def pool(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "pool"))
    monkeypatch.delenv("PORG_POOL_REPO", raising=False)
    reg = PeopleRegistry()
    for role in ("architect", "blind_reviewer", "engineer", "qa_scout"):
        reg.create(role, persona=role)
    return reg


@pytest.fixture
def trial(tmp_path, pool):
    evidence(tmp_path / "first", "Alpha")
    evidence(tmp_path / "second", "Beta")
    topic, = consolidate([tmp_path])["topics"]
    assert topic["recommendation"] == "review"
    ws = tmp_path / "review"
    start(ws, "Review proposed software changes")
    TaskScheduler(ws, workspace_root=ws).project.set_goal_status("active")
    return ws, topic["id"]


def respond(ws, proposal, verdict="APPROVE"):
    bundle = decide(ws, "review", proposal)
    response = dict(verdict=verdict, severity="none", findings=[], required_fixes=[])
    if verdict == "REQUEST_CHANGES":
        response.update(rationale="Matching a literal topic can select unrelated tasks.",
                        required_fixes=["Test the rule against unrelated projects."],
                        verified_defects=[dict(requirement="Scope research to organization changes",
                                               slot="$task", quote="schedule research before implementation",
                                               counterexample="A spelling fix also mentions this topic.")])
    return TaskScheduler(ws, workspace_root=ws).ingest_response(
        bundle["run_id"], response, model_family="openai")


def test_archive_dedup_and_cadence(tmp_path, pool):
    p = tmp_path / "first"
    evidence(p, "Alpha")
    daemon = GrowthDaemon([tmp_path], consolidate_every=2)
    one = daemon.sweep_once()[-1]["consolidation"]
    assert one["status"] == "collecting" and one["new"] == 1
    assert not GrowthDirector().list_proposals()
    shutil.copytree(p, tmp_path / "copy")
    assert daemon.sweep_once()[-1]["consolidation"] == one
    evidence(tmp_path / "second", "Beta")
    summary = daemon.sweep_once()[-1]["consolidation"]
    assert summary["projects"] == 2 and summary["outcomes"] == {"fail": 2}
    shutil.rmtree(p)
    assert daemon.sweep_once()[-1]["consolidation"]["new"] == 0
    assert consolidate()["report_id"] == summary["report_id"]


@pytest.mark.parametrize("available", [True, False])
def test_trial_is_reversible_and_changes_both_entry_points(tmp_path, pool, trial, available):
    ws, proposal = trial
    if available:
        pool.create("scout", persona="research_scientist")
    assert not organization_research(GOAL)
    with pytest.raises(ValueError):
        decide(ws, "adopt", proposal)
    respond(ws, proposal)
    assert not organization_research(GOAL)
    decide(ws, "adopt", proposal)
    assert organization_research(GOAL)
    for task in ("只修复 porg 组织自优化的断链", "porg 组织自优化 README", "修复 porg 已知 bug", "别的项目组织自优化"):
        assert not organization_research(task)
    assert "research_scientist" in [r.role_id for r in _infer_domain_roles(GOAL)[1]]
    plan = start(tmp_path / "next")
    stages = plan["team_plan"]["workflow"]["stages"]
    assert stages[0]["roles"] == ["research_scientist"]
    if available:
        assert plan["assignments"]["research_scientist"] == "scout"
    else:
        assert any(g["role"] == "research_scientist" and not g["advisory"] for g in plan["team_plan"]["gaps"])
    decide(ws, "withdraw", proposal)
    assert not organization_research(GOAL)
    assert consolidate()["outcomes"] == {"fail": 2}
    with pytest.raises(ValueError):
        decide(ws, "adopt", proposal)


def test_review_rejected_or_stale(tmp_path, trial):
    ws, proposal = trial
    respond(ws, proposal, "REQUEST_CHANGES")
    with pytest.raises(ValueError):
        decide(ws, "adopt", proposal)
    record_outcome(tmp_path / "second", result="pass", summary="No research needed", tags=TAGS[1:])
    assert consolidate([tmp_path])["topics"][0]["recommendation"] == "investigate"
    with pytest.raises(ValueError):
        decide(ws, "review", proposal)


def test_archive_rejects_damaged_records(tmp_path, pool):
    evidence(tmp_path / "p", "Alpha")
    p = tmp_path / "p/.team/outcomes.jsonl"
    raw = p.read_text()
    consolidate([tmp_path])
    p.write_text(raw.replace("Missing research", "Edited evidence"))
    with pytest.raises(ValueError, match="Conflicting"):
        consolidate([tmp_path])
    p.write_text("broken")
    with pytest.raises(ValueError):
        consolidate([tmp_path])
    assert consolidate()["outcomes"] == {"fail": 1}


def test_missing_candidate_is_not_missing_duty(tmp_path, pool):
    for label in ("Alpha", "Beta"):
        root = tmp_path / label
        start(root, f"{label} porg 自优化")
        record_outcome(root, result="fail", summary="unfilled", tags=[TAGS[0], "topic:自优化"])
    group, = consolidate([tmp_path])["topics"]
    assert group["recommendation"] == "observe"
    assert {r["signal"] for r in group["evidence"]} == {"missing_candidate"}


def test_collect_attribution_after_reassignment(tmp_path, pool):
    root = tmp_path / "delayed"
    evidence(root, "Alpha")
    pool.create("scout", persona="research_scientist")
    TaskScheduler(root, workspace_root=root).project.assign_person("research_scientist", "scout")
    assert consolidate([root])["topics"][0]["evidence"][0]["signal"] == "support"


def test_fixed_repair_not_exploratory(trial):
    ws, proposal = trial
    respond(ws, proposal)
    decide(ws, "adopt", proposal)
    for task in ("修复 porg 组织自优化页面已知的 404 错误", "更新 porg 组织自优化文档",
                 "porg 组织自优化：只更新依赖版本", "发布页面提到 porg 组织自优化"):
        assert not organization_research(task)


def test_negative_transfer_and_replay_are_visible(tmp_path, trial):
    from persona_org.consolidation import trajectory

    ws, pid = trial
    answer = respond(ws, pid)
    decide(ws, "adopt", pid)
    case = tmp_path / "second"
    record_outcome(case, result="pass", summary="Succeeded without research", tags=TAGS[1:])
    summary = consolidate([tmp_path])
    item, = summary["topics"]
    assert item["recommendation"] == "review_withdrawal"
    assert item["active"] == pid and organization_research(GOAL)
    decide(ws, "withdraw", pid)
    assert consolidate()["topics"][0]["recommendation"] == "inactive"
    project = TaskScheduler(ws, workspace_root=ws).project.spec.project_id
    shutil.rmtree(ws)
    entries = trajectory(project)["events"]
    assert any(r["data"].get("decision_id") == answer["decision"]["decision_id"] for r in entries)
    assert not any(r["source"] == "private" for r in entries)


def test_rejection_and_tampered_review(trial):
    ws, pid = trial
    respond(ws, pid)
    path = ws / ".team/decisions.jsonl"
    receipt = json.loads(path.read_text())
    receipt["person_id"] = "engineer"
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="valid independent"):
        decide(ws, "adopt", pid)
    decide(ws, "reject", pid)
    assert consolidate()["topics"][0]["recommendation"] == "inactive"
    with pytest.raises(ValueError):
        decide(ws, "review", pid)
    assert not organization_research(GOAL)


def test_cli_five_outcomes_and_untagged_history(tmp_path, pool, capsys):
    from persona_org.cli import main

    root = tmp_path / "demo"
    start(root)
    for n in range(4):
        record_outcome(root, result="partial", summary=f"trial {n}")
    args = ["evolve", "consolidate", "--root", str(root), "--every", "5", "--json"]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["new"] == 4
    record_outcome(root, result="pass", summary="last")
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["outcomes"] == {"pass": 1, "partial": 4}
    assert not report["topics"]
    pid, = report["by_project"]
    assert main(["evolve", "consolidate", "--trajectory", pid]) == 0
    assert len(json.loads(capsys.readouterr().out)["events"]) == 7
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["new"] == 0


def test_legacy_outcome_cannot_be_retroactively_attributed(tmp_path, pool):
    ws = tmp_path / "legacy"
    row = evidence(ws, "Alpha")
    del row["staffing"]
    (ws / ".team/outcomes.jsonl").write_text(json.dumps(row))
    report = consolidate([ws])
    assert report["outcomes"] == {"fail": 1} and report["topics"] == []


def test_one_project_many_failures_merges_without_promotion(tmp_path, pool):
    ws = tmp_path / "one"
    evidence(ws, "Alpha")
    for _ in range(4):
        record_outcome(ws, result="fail", summary=" Missing RESEARCH  ", tags=TAGS)
    report = consolidate([ws], every=5)
    issue, = report["recurring_issues"]
    assert (issue["occurrences"], issue["projects"]) == (5, 1)
    assert report["topics"][0]["recommendation"] == "observe"


def test_no_reviewer_shopping_or_cross_workspace_import(tmp_path, trial):
    ws, pid = trial
    respond(ws, pid, "REQUEST_CHANGES")
    with pytest.raises(ValueError, match="already requested"):
        decide(ws, "review", pid)
    with pytest.raises(ValueError, match="original review"):
        decide(tmp_path, "adopt", pid)
