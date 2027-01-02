"""Offline synthetic exercise. Creates a temporary pool, no API calls or real approvals."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from persona_org import PeopleRegistry, TaskScheduler, record_outcome, start_project
from persona_org.consolidation import consolidate, decide, trajectory


def demo(root: Path):
    for role in ("architect", "engineer", "research_scientist", "qa_scout", "blind_reviewer"):
        PeopleRegistry().create(role, persona=role)

    def plan(name, goal):
        return start_project(goal, dest=root / name, auto_staff=True, budget_usd=0)

    goal = "porg 组织自优化：实现可独立评审的经验回流"
    tags = ["topic:组织自优化", "staffing:missing-research"]
    print("Simulated outcomes and reviewer, real planner and local archive.")
    for n in range(5):
        task = f"porg 组织自优化：方案 {n}" if n < 2 else f"Fix known CLI bug {n}"
        path = root / str(n)
        result = plan(str(n), task)
        assert "research_scientist" not in result["assignments"]
        record_outcome(path, result="fail" if n < 2 else "pass",
                       summary="Missing research" if n < 2 else "Known fix",
                       tags=tags if n < 2 else [], source="offline-fixture")
        report = consolidate([path], every=5)
        print(f"Observation {n + 1}: {report['status']}")
    item, = report["topics"]
    assert item["recommendation"] == "review"
    print("Two omissions, one trial proposal. No automatic adoption.")

    work = root / "assessment"
    plan("assessment", "Review a software staffing proposal")
    reviewer = TaskScheduler(work, workspace_root=work)
    reviewer.project.set_goal_status("active")
    request = decide(work, "review", item["id"])
    reviewer.ingest_response(request["run_id"], dict(verdict="APPROVE", severity="none",
                             findings=[], required_fixes=[]), model_family="fixture")
    assert "research_scientist" not in plan("pending", goal)["assignments"]
    decide(work, "adopt", item["id"])
    after = plan("new", goal)
    assert after["assignments"]["research_scientist"] == "research_scientist"
    assert after["team_plan"]["workflow"]["stages"][0]["roles"] == ["research_scientist"]
    print("After trial adoption: first stage is research.")
    control = plan("control", "修复 porg 组织自优化页面已知的 404 错误")
    assert "research_scientist" not in control["assignments"]
    print("Fixed repair control: no extra research.")

    record_outcome(root / "new", result="partial", summary="Recheck the research overhead",
                   tags=[tags[0], "staffing:excess-research"], source="offline-fixture")
    updated = consolidate([root])
    assert updated["topics"][0]["recommendation"] == "review_withdrawal"
    decide(work, "withdraw", item["id"])
    assert "research_scientist" not in plan("later", goal)["assignments"]
    assert consolidate()["outcomes"] == {"pass": 3, "fail": 2, "partial": 1}
    archived = trajectory(after["project_id"])["events"]
    assert any(e["source"] == "outcomes.jsonl" for e in archived)
    print("After withdrawal: original staffing restored. All six outcomes remain.")


if __name__ == "__main__":
    with TemporaryDirectory() as directory, patch.dict(os.environ):
        os.environ["PERSONA_ORG_HOME"] = str(Path(directory) / "pool")
        os.environ.pop("PORG_POOL_REPO", None)
        demo(Path(directory))
