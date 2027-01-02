"""Local host reports for duties outside the scheduler. No implicit spend or approvals."""

from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from .people import _file_lock
from .spec import canonical_sha256, file_sha256, safe_resolve_under


# Each final reviewer must cite their own report, never the aggregate score.
REVIEW_FILES = dict(fe_taste_critic="final/visual.md", dx_product_critic="final/recall.md",
                    skeptical_buyer="final/skeptic.md", blind_reviewer="final/evidence.md")


def _journal(project):
    path = safe_resolve_under(project.project_dir, ".team/host-receipts.json")
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Invalid host receipt history")
    previous = None
    for row in rows:
        body = {k: v for k, v in row.items() if k != "hash"}
        if row["previous"] != previous or row["hash"] != canonical_sha256(body):
            raise ValueError("Damaged host receipt history")
        previous = row["hash"]
    return path, rows


def _binding(report, duty, inputs):
    return dict(revision=report["revision"], duty_id=duty["id"], person_id=duty["person_id"],
                inputs=inputs, outputs=canonical_sha256(duty["files"]))


def _citations(duty):
    if duty["protocol"] == "REVIEW":
        return [REVIEW_FILES[duty["role"]]]
    return [f for f in duty["files"] if f.endswith(".md")]


def inventory(sched, plan, report):
    """Reconcile a whole stage before making the next stage eligible."""
    from .readme_studio import next_stage, _valid_file

    if any(d["stage"] is None for d in report["duties"]):
        raise ValueError("The frozen plan omits a required host stage")
    progress = next_stage(sched.project)
    action = progress["action"]
    root = Path(progress["evidence_dir"])
    _, rows = _journal(sched.project)
    latest = {row["request"]["duty_id"]: row for row in rows
              if row["request"]["revision"] == report["revision"]}
    report.update(artifact_action=action, evidence_dir=str(root))
    stages = plan["stages"]
    # The existing artifact checker stops at the first missing or invalid stage.
    boundary = next((i for i, s in enumerate(stages) if "README_" + s["name"] == action),
                    len(stages) if action == "README_READY_FOR_REVIEW" else len(stages) - 1)
    inputs = canonical_sha256([])
    pending = None
    prior_files = {}
    for i, stage in enumerate(stages):
        duties = [d for d in report["duties"] if d["stage"] == i]
        if not duties:
            raise ValueError("Missing planned duties for " + stage["name"])
        base = root.relative_to(sched.project.project_dir)
        paths = {f: safe_resolve_under(sched.project.project_dir, str(base / f)) for f in stage["files"]}
        files = {name: file_sha256(path) if _valid_file(path) else None for name, path in paths.items()}
        valid = []
        for duty in duties:
            duty["files"] = files
            if duty["status"] == "missing_person":
                continue
            row = latest.get(duty["id"])
            binding = _binding(report, duty, inputs)
            if row:
                req = row["request"]
                duty.update(run_id=req["run_id"], contribution=req["contribution"],
                            evidence=req["file"], receipt=row["hash"])
                if pending or i >= boundary or any(req[k] != v for k, v in binding.items()):
                    duty["status"] = "stale"
                else:
                    duty["status"] = "host_recorded"
                    valid.append(row["hash"])
        if pending is None and len(valid) < len(duties):
            waiting = [d for d in duties if d["status"] != "host_recorded"]
            pending = {"stage": stage["name"], "task": stage["task"],
                       "assignees": {d["role"]: d["person_id"] for d in waiting}}
            gaps = [d["role"] for d in waiting if d["status"] == "missing_person"]
            if i < boundary:
                pending.update(
                    action="README_STAFFING_REQUIRED" if gaps else "README_RECEIPTS_REQUIRED",
                    reason=("Resolve missing assignments: " + ", ".join(gaps)) if gaps else
                           "Record the outstanding contributions for " + stage["name"],
                    workflow="readme_studio", evidence_dir=str(root),
                    files=files,
                    requests=[dict(_binding(report, d, inputs), run_id="", file=_citations(d)[0],
                                   quote="", contribution="") for d in waiting if d["status"] != "missing_person"],
                )
            else:
                pending.update(progress)
            if gaps:
                pending["unfilled"] = gaps
            elif sched.project.spec.goal["status"] == "active":
                pending["work"] = [_brief(sched, duty, stage, prior_files) for duty in waiting]
        prior_files.update(files)
        inputs = canonical_sha256(valid)

    duties = report["duties"]
    for duty in duties:
        if duty["protocol"] == "RESEARCH":
            digest = duty["files"].get("comparisons.md")
            duty["referenced_by"] = [
                d["id"] for d in duties if digest and d["stage"] > duty["stage"]
                and d["status"] == "host_recorded"
                and digest in latest[d["id"]]["request"]["quote"]
            ]
            duty["impact"] = "referenced" if duty["referenced_by"] else "unverified"
    report["next"] = pending or progress
    report["host_action"] = report["next"]["action"]
    if not pending:
        from .project_runtime import outcome_action
        report["next"] = outcome_action(sched, report, report["next"])
    report["next"]["recorded"] = sum(d["status"] == "host_recorded" for d in duties)
    report["next"]["total"] = len(duties)


def _brief(sched, duty, stage, prior_files):
    """Produce one handoff per outstanding duty. Never include other people's replies."""
    role = duty["role"]
    person = sched.people.require(duty["person_id"]).spec
    blind = stage["name"] in ("BLIND_COMPARISON", "REVIEW")
    if stage["name"] == "BLIND_COMPARISON":
        prior_files = {k: v for k, v in prior_files.items() if k.startswith(("A/", "B/", "C/"))}
    elif stage["name"] == "REVIEW":
        prior_files = {k: v for k, v in prior_files.items() if k.startswith("final/")}
    return {
        "duty_id": duty["id"], "person_id": duty["person_id"], "role": role,
        "skills": list(person.skills), "blind": blind,
        "brief": {
            "task": stage["task"], "responsibility": sched.personas[role].description,
            "input_files": dict(prior_files),
            "outputs": _citations(duty) if stage["name"] == "REVIEW" else stage["files"],
        },
    }


def next_action(sched):
    from .coverage import reconcile
    report = reconcile(sched)
    return report.get("next") or {"action": "RECONCILE_REQUIRED",
                                  "reason": "Check the frozen README plan: " + ", ".join(report["issues"])}


def record(sched, requests):
    """Append a stage's reports atomically. Exact retries have no effect."""
    from .coverage import reconcile
    if not sched.project or not (sched.project.team_dir / "readme-studio.enabled").is_file():
        raise ValueError("No active README Studio workflow")
    if not isinstance(requests, list):
        requests = [requests]
    if not requests or not all(isinstance(r, dict) for r in requests):
        raise ValueError("Expected a host receipt or a nonempty list of receipts")
    lock = safe_resolve_under(sched.workspace_root, ".team/host-receipts.lock")
    with _file_lock(lock):
        sched.project.reload()
        if sched.project.spec.goal["status"] != "active":
            raise ValueError("Host receipts require an active project")
        report = reconcile(sched)
        if "next" not in report:
            raise ValueError("Host receipts require a current frozen host plan")
        path, rows = _journal(sched.project)
        by_run = {row["request"]["run_id"]: row["request"] for row in rows}
        offered = {q["duty_id"]: q for q in report["next"].get("requests", [])}
        duties = {d["id"]: d for d in report["duties"]}
        added = []
        for req in requests:
            if not all(isinstance(v, str) and v.strip() for v in req.values()) or not req.get("run_id"):
                raise ValueError("Supply a run ID, a contribution and a verbatim quote")
            rid = req["run_id"]
            if rid != rid.strip():
                raise ValueError("Unexpected whitespace around run ID")
            if rid in by_run:
                if req != by_run[rid]:
                    raise ValueError("Host run ID already used")
                continue
            template = offered.pop(req.get("duty_id"), None)
            if not template or set(req) != set(template) or any(
                req[k] != template[k] for k in ("revision", "person_id", "inputs", "outputs")
            ):
                raise ValueError("Wrong duty, person, stage or version. Refresh status --next.")
            d = duties[req["duty_id"]]
            if req["file"] not in _citations(d):
                raise ValueError("Cite this duty's own text artifact")
            artifact = Path(report["evidence_dir"]) / req["file"]
            if file_sha256(artifact) != d["files"][req["file"]] or req["quote"] not in artifact.read_text(encoding="utf-8"):
                raise ValueError("Quote does not match the submitted artifact")
            row = dict(request=req, files=d["files"], at=datetime.now(timezone.utc).isoformat(),
                       previous=rows[-1]["hash"] if rows else None)
            rows.append({**row, "hash": canonical_sha256(row)})
            by_run[rid] = req
            added.append(rid)
        if added:
            with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
                json.dump(rows, tmp, ensure_ascii=False)
            Path(tmp.name).replace(path)
        return {"recorded": added, "next": next_action(sched)}
