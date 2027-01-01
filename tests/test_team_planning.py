"""Offline proposal and real route checks. No provider or live People registry."""
import json
from pathlib import Path

import pytest

from persona_org import PeopleRegistry, TaskScheduler, start_project, validate_organization
from persona_org.cli import main
from persona_org.dx import format_pretty
from persona_org.project import infer_template_for_goal
from persona_org.team_builder import plan_team_blueprint


@pytest.fixture(autouse=True)
def local_people(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("PORG_POOL_REPO", raising=False)


@pytest.mark.parametrize("goal,template,route", [
    ("优化 porg 组织与分工，避免重复交接", "software-dev", "dev_cycle"),
    ("Improve porg team handoffs", "software-dev", "dev_cycle"),
    ("修订论文并复算对照实验", "paper-iteration", "paper_iteration"),
    ("Revise my manuscript on benchmark failures", "paper-iteration", "paper_iteration"),
    ("用自动科研做等预算复验", "auto-research", "experiment_cycle"),
    ("Test AutoResearch hypotheses with a fixed benchmark", "auto-research", "experiment_cycle"),
    ("开发者市场验证和获客实验", "gtm-brand", "gtm_cycle"),
    ("Plan a go-to-market experiment", "gtm-brand", "gtm_cycle"),
    ("优化这个 repo 的 README", "software-dev", "readme_studio"),
    ("Redesign the AutoResearch README", "software-dev", "readme_studio"),
])
def test_start_first_proposal(goal, template, route, tmp_path, capsys):
    root = tmp_path / "preview"
    assert main(["start", goal, "--auto-staff", "--dest", str(root), "--budget", "0", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["template"] == template
    plan = out["team_plan"]["workflow"]
    assert plan["route"] == route
    assert plan["stages"] and not plan["independent_reviewers"]
    assert plan["acceptance_criteria"] == out["acceptance_criteria"]
    assert out["team_plan"]["gaps"] and out["run_result"] is None
    assert not (root / ".team/decisions.jsonl").exists() or not (root / ".team/decisions.jsonl").read_text()
    assert out["first_response"] in format_pretty("start", out)
    for key in ("recommended", "alternative", "evidence", "on_stall", "resume"):
        assert plan[key] in out["first_response"]


def test_same_role_different_people_and_saved_choices(tmp_path):
    pool = PeopleRegistry()
    pool.create("author", persona="phd_student", skills=["latex-paper-en", "citation-management"])
    pool.create("operator", persona="phd_student", skills=["scientific-eval-forensics"])
    pool.create("judge", persona="pareto_judge", skills=["scientific-eval-forensics"])
    pool.create("reviewer", persona="reviewer", skills=["pre-submit-review"])
    paper = start_project("修订论文", dest=tmp_path / "ms", auto_staff=True)
    run = start_project("自动化研究", dest=tmp_path / "exp", auto_staff=True)
    assert paper["assignments"]["phd_student"] == "author"
    assert run["assignments"]["phd_student"] == "operator"
    assert "论文主笔 (phd_student)" in paper["first_response"]
    assert "实验执行者 (phd_student)" in run["first_response"]
    saved = json.loads((tmp_path / "exp/.team/workflow-proposal.json").read_text())
    assert saved == run["team_plan"]["workflow"]
    smaller = start_project("自动化研究", dest=tmp_path / "exp", rounds=1)
    assert not smaller.get("plan_changed")
    assert smaller["team_plan"]["workflow"]["round_limit"] == 1
    for result, judge in [(paper, "reviewer"), (run, "judge")]:
        workflow = result["team_plan"]["workflow"]
        assert [r["person_id"] for r in workflow["independent_reviewers"]] == [judge]
        assert set(k for step in workflow["stages"] for k in step["owners"].values()) >= {judge, None}
    manual = start_project("AutoResearch", dest=tmp_path / "manual", auto_staff=True,
                           assignments={"phd_student": "author"})
    assert manual["assignments"]["phd_student"] == "author"
    caps = manual["team_plan"]["workflow"]["capabilities"]
    assert next(c for c in caps if c["role"] == "phd_student")["matched"] == []
    again = start_project("AutoResearch", dest=tmp_path / "manual", auto_staff=True)
    assert again["assignments"] == manual["assignments"] and not again.get("plan_changed")
    changed = start_project("AutoResearch", dest=tmp_path / "manual", auto_staff=True,
                            rounds=4, auto_approve_criteria=True)
    assert changed["plan_changed"] and changed["run_result"] is None


def test_auto_research_actual_handoff_and_isolated_audit(tmp_path):
    root = tmp_path / "offline"
    out = start_project("AutoResearch", dest=root, auto_staff=True, budget_usd=0)
    assert validate_organization(root)["status"] == "valid"
    sched = TaskScheduler(root, workspace_root=root)
    sched.project.set_goal_status("active")
    route = out["team_plan"]["workflow"]["route"]
    def dispatch(role):
        return sched.prepare_step(route, persona_name=role, task_prompt="offline comparison")
    lead = dispatch("research_scientist")
    (root / "PROTOCOL.md").write_text("Control and test both use 5 trials.")
    sched.ingest_response(lead["run_id"], {"verdict": "PROTOCOL_READY", "summary": "secret-rationale",
                                        "falsifier": "no improvement"}, model_family="openai")
    trial = dispatch("phd_student")
    (root / "results.json").write_text('{"control": 1, "test": 1, "trials": 5}')
    sched.ingest_response(trial["run_id"], {"verdict": "READY_FOR_REVIEW", "summary": "private-notes",
                                          "artifacts_updated": ["results.json"]}, model_family="anthropic")
    audit = dispatch("pareto_judge")
    prompt = Path(audit["prompt_path"]).read_text()
    assert "secret-rationale" not in prompt and "private-notes" not in prompt
    assert "5 trials" in prompt and "control" in prompt
    with pytest.raises(ValueError, match="distinct_family_from"):
        sched.ingest_response(audit["run_id"], {}, model_family="anthropic")
    sched.ingest_response(audit["run_id"], {"verdict": "APPROVE", "findings": [],
                                            "required_fixes": []}, model_family="openai")
    assert sched.project.budget_summary()["spent_usd"] == 0
    assert len(sched.bb.read_decisions()) == 3


def test_explicit_domain_and_builder(tmp_path):
    assert infer_template_for_goal("AutoResearch", domain_hint="paper")[0] == "paper-iteration"
    assert infer_template_for_goal("写 AutoResearch 论文")[0] == "paper-iteration"
    assert infer_template_for_goal("AutoResearch市场验证")[0] == "gtm-brand"
    bp = plan_team_blueprint("AutoResearch benchmark", workspace_root=tmp_path, mine_memory=False,
                             include_storyteller=False)
    assert [r.role_id for r in bp.roles] == ["research_scientist", "phd_student", "pareto_judge"]
