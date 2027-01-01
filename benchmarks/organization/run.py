"""One offline run against a local porg checkout. No model or external pool needed."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def digest(root, files):
    h = sha256()
    for path in sorted(files):
        h.update(path.relative_to(root).as_posix().encode() + b"\0")
        h.update(sha256(path.read_bytes()).digest())
    return h.hexdigest()


def seed(pool, exclude=None):
    for role, entries in json.loads((HERE / "people.json").read_text()).items():
        if role == exclude:
            continue
        if isinstance(entries, list):
            entries = {"fixture_" + role: entries}
        for key, skills in entries.items():
            pool.create(key, persona=role, skills=skills)


def preview(path, goal, case):
    from persona_org import start_project, TaskScheduler
    from persona_org.dx import pick_primary_route

    options = dict(dest=path, budget_usd=0, rounds=2, auto_staff=True)
    first = start_project(goal, **options)
    again = start_project(goal, **options)
    sched = TaskScheduler(path, workspace_root=path)
    team = first["team_plan"]
    studio = team.get("readme_studio")
    route = studio["workflow"] if studio else pick_primary_route(sched)
    plan = team.get("workflow", {})
    assignments = first["assignments"]
    author, reviewer = case["creator"], case["reviewer"]
    worker = assignments.get(author)
    critic = assignments.get(reviewer)
    persona = sched.personas.get(reviewer)
    if studio:
        steps = studio["stages"]
        delegated = any(s["name"] == "REVIEW" and reviewer in s["roles"] for s in steps)
    else:
        steps = sched.team.task_routes[route]["steps"]
        delegated = any(s.get("persona") == reviewer and s["protocol"] == "BLIND_REVIEW" for s in steps)
    saved = sched.project.team_dir / "workflow-proposal.json"
    response = first.get("first_response", "")
    checks = {
        "route": route == case["route"],
        "worker": bool(worker and worker == case.get("specialist", worker)),
        "review": bool(critic and worker and critic != worker and delegated and persona
                       and persona.tools["mode"] == "read_only"
                       and persona.context_contract.get("anonymize_sources")),
        "proposal": bool(plan and plan.get("route") == route and plan.get("stages")
                         and all(plan.get(k) and plan[k] in response for k in
                                 ("recommended", "alternative", "evidence", "on_stall", "resume"))
                         and saved.is_file() and json.loads(saved.read_text()) == plan),
        "repeat": (assignments == again["assignments"] and not again.get("plan_changed")
                   and plan == again["team_plan"].get("workflow", {})),
        "preview_only": (all(p["status"] == "AWAITING_CRITERIA_CONFIRMATION"
                             and p["run_result"] is None for p in (first, again))
                         and sched.project.spec.goal["status"] == "proposed"
                         and not sched.bb.read_decisions() and not sched.load_state().get("pending_run_ids")
                         and sched.project.budget_summary()["iterations"] == 0),
    }
    return {"route": route, "worker": worker, "reviewer": critic, "checks": checks}


def missing_reviewer(path):
    from persona_org import start_project, PeopleRegistry
    os.environ["PERSONA_ORG_HOME"] = str(path / "home")
    seed(PeopleRegistry(), exclude="blind_reviewer")
    output = start_project("Fix a scheduling bug in porg", auto_staff=True, budget_usd=0, dest=path / "work")
    return ("blind_reviewer" not in output["assignments"]
            and any(g["role"] == "blind_reviewer" for g in output["team_plan"]["gaps"])
            and output["run_result"] is None)


def replay(path):
    from persona_org import compile_org_source, TaskScheduler
    from persona_org.durable import run_sequence
    os.environ["PERSONA_ORG_HOME"] = str(path / "home")
    root = path / "work"
    compile_org_source((HERE / "sequence.org.py").read_text(), root, people_scope="local")
    (root / "README.md").write_text("Synthetic fixture")

    def scheduler():
        return TaskScheduler(root, workspace_root=root)

    def resume():
        return run_sequence(scheduler(), "delivery")

    scheduler().project.set_goal_status("active")
    handoff = {"verdict": "TASK_DONE", "summary": "fixture"}
    patch = {"verdict": "PATCH_READY", "changes_made": ["intro"], "verification_summary": "fixture"}
    accept = {"verdict": "APPROVE", "severity": "none", "findings": [], "required_fixes": []}
    reject = {**accept, "verdict": "REQUEST_CHANGES", "required_fixes": ["add example"]}
    runs, stable = set(), True
    for payload in (handoff, patch, reject, patch, accept, handoff):
        current = resume()
        second = resume()
        stable &= current == second and current["reason"] == "INGEST_PENDING_RUN"
        rid, = current["pending_run_ids"]
        runs.add(rid)
        if payload is patch:
            (root / "README.md").write_text(f"Fixture revision {len(runs)}")
        family = "openai" if "findings" in payload else "anthropic"
        scheduler().ingest_response(rid, payload, model_family=family, cost_usd=0)
    final = resume()
    people = [r["persona"] for r in scheduler().bb.read_decisions()]
    budget = scheduler().project.budget_summary()
    checks = {
        "wait_stable": stable,
        "bounded_revision": people == ["planner", "author", "critic", "author", "critic", "editor"],
        "unique_runs": len(runs) == budget["iterations"] == 6 and budget["spent_usd"] == 0,
        "terminal": final["status"] == "done" and final == resume(),
    }
    return {"checks": checks, "actors": people, "unique_runs": len(runs)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=HERE.parents[1])
    args = parser.parse_args()
    src = args.repo.resolve() / "src"
    package = src / "persona_org"
    if not (package / "__init__.py").is_file():
        parser.error("Expected a checkout with src/persona_org")
    sys.path.insert(0, str(src))
    sys.dont_write_bytecode = True
    os.environ.pop("PORG_POOL_REPO", None)
    cases = json.loads((HERE / "cases.json").read_text())
    rows = {}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        os.environ["PERSONA_ORG_HOME"] = str(root / "home")
        from persona_org import PeopleRegistry
        seed(PeopleRegistry())
        for family, case in cases.items():
            for variant, goal in case["goals"].items():
                key = family + "/" + variant
                rows[key] = preview(root / key, goal, case)
        missing = missing_reviewer(root / "missing")
        runtime = replay(root / "runtime") if (package / "durable.py").exists() else None
    files = [p for p in package.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    result = {
        "suite": digest(HERE, [HERE / n for n in ("run.py", "cases.json", "people.json", "sequence.org.py")]),
        "source": digest(package, files),
        "budget_usd": 0,
        "previews": rows,
        "missing_reviewer_reported": missing,
        "runtime": runtime,
        "independently_accepted_task_rate": None,
    }
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
