"""Read-only reconciliation. A sealed plan and a receipt are separate evidence."""
import json

from .durable import _plan, _receipts
from .scheduler import DEFAULT_NEGATIVE_VERDICTS
from .spec import canonical_sha256, safe_resolve_under
from .sync_graph import Transition
from .workflow_contract import check_bundle


def eligible_provider(name):
    return isinstance(name, str) and name.strip().casefold() not in {
        "", "mock", "fixture", "synthetic", "dry-run"
    }


def trace_index(sched, delegation):
    """Project only runtime metadata. Preserve superseded work without leaking review text."""
    superseded = set((delegation or {}).get("superseded", []))
    records = []
    for row in sched.bb.read_decisions():
        if row.get("record_type") != "DECISION":
            continue
        run = row.get("run_id")
        records.append({"run": canonical_sha256(run), "packet": row.get("bundle_sha256"),
                        "artifacts": {k: v for k, v in row.get("empirical_digests", {}).items()
                                      if k in ("diff", "development_trace", "test_report")},
                        "superseded": run in superseded})
    charges = [{"run": canonical_sha256(r["run_id"]), "cost_usd": r["cost_usd"],
                "charge": r["entry_sha256"]}
               for r in sched.project._read_jsonl(sched.project.budget_ledger_path)]
    return {"receipts": records, "charges": charges}


def requirements(sched, route, stages):
    from .staffing import needs_trace, TRACE_DELIVERY, TRACE_INPUTS

    if route == "dev_cycle" and needs_trace(sched):
        duties = []
        for role, (protocol, task) in TRACE_DELIVERY.items():
            duty = {"role": role, "protocol": protocol, "task": task}
            if role in TRACE_INPUTS:
                duty["required_inputs"] = [TRACE_INPUTS[role]]
            if role == "engineer":
                duty["required_outputs"] = sorted(set(TRACE_INPUTS.values()))
            duties.append(duty)
        return duties
    if route == "readme_studio":
        from .readme_studio import plan
        stages = plan()["stages"]
    return [{"role": role, "protocol": stage["name"], "task": stage["task"]}
            for stage in stages for role in stage["roles"]]


def revision(sched, route):
    if sched.project:
        path = sched.project.team_dir / "workflow-proposal.json"
        if path.is_file():
            proposal = json.loads(path.read_text(encoding="utf-8"))
            if proposal.get("route") == route and proposal.get("binding") == _plan(sched, route):
                return canonical_sha256(proposal)
    return None


def _duties(sched, plan):
    duties = []
    used = set()
    stages = plan["stages"]
    for index, req in enumerate(plan["requirements"]):
        role = req["role"]
        stage = next((i for i, s in enumerate(stages) if i not in used
                      and role in s["roles"] and s["name"] == req["protocol"]), None)
        owner = sched.project.spec.assignments.get(role)
        status = "planned"
        if stage is None:
            status = "missing_step"
        else:
            if plan["execution"] == "scheduler":
                if used and stage < max(used):
                    status = "out_of_order"
                used.add(stage)
            else:
                status = "host_unverified"
            person = sched.people.get(owner) if owner else None
            if not person or person.spec.status != "active" or person.spec.persona != role:
                status = "missing_person"
        duties.append({**req, "id": f"{plan['route']}/{index + 1}/{role}",
                       "stage": stage, "person_id": owner, "status": status})
    return duties


def _missing_evidence(sched, duty, live):
    missing = []
    for field, source in (("required_inputs", "inputs"), ("required_outputs", "artifacts")):
        for slot in duty.get(field, []):
            digest = duty[source].get(slot)
            if not digest:
                missing.append(slot)
            elif live.get(slot) == digest:
                item = sched.bb.read_verified_slot(slot)
                if not item or not item["text"].strip():
                    missing.append(slot)
                elif slot == "development_trace" and digest in {
                        live.get("diff"), live.get("test_report"), live.get("spec")}:
                    missing.append(slot)
    return missing


def reconcile(sched):
    report = {"acceptance": "unverified", "human_acceptance": None, "duties": [], "issues": []}
    path = sched.bb.team_dir / "workflow-proposal.json"
    plan = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if not sched.project or not plan.get("binding") or not plan.get("requirements"):
        report["issues"].append("unknown_plan")
        return report
    route = plan["route"]
    rev = revision(sched, route)
    frozen = path.parent / "plans" / f"{rev}.json"
    if not rev or not frozen.is_file() or frozen.read_bytes() != path.read_bytes():
        report["issues"].append("plan_changed")
        return report
    duties = _duties(sched, plan)
    report.update(revision=rev, duties=duties)
    if plan["execution"] == "host":
        from .readme_studio import next_stage, _valid_file
        from .spec import file_sha256
        from pathlib import Path
        progress = next_stage(sched.project)
        report["host_action"] = progress["action"]
        root = Path(progress["evidence_dir"])
        for duty in duties:
            if duty["stage"] is None:
                continue
            stage = plan["stages"][duty["stage"]]
            duty["files"] = {f: file_sha256(root / f) if _valid_file(root / f) else None
                             for f in stage.get("files", [])}
            if duty["protocol"] == "RESEARCH":
                duty["impact"] = "unverified"
                evidence = root / "comparisons.md"
                if _valid_file(evidence):
                    content = file_sha256(evidence)
                    if any(_valid_file(root / f) and content in (root / f).read_text(encoding="utf-8")
                           for s in plan["stages"][duty["stage"]+1:]
                           for f in s.get("files", []) if f.endswith(".md")):
                        duty["impact"] = "referenced"
        return report
    from .organization import read
    state = read(sched)
    superseded = state.get("superseded", [])
    report["superseded"] = superseded
    ledger = sched.bb.read_decisions()
    rows = [r for r in ledger if r.get("record_type") == "DECISION"]
    runtime = sched.load_state()
    pending = runtime.get("pending_run_ids", [])
    writers = [i for i, d in enumerate(duties) if d["role"] in sched.personas
               and sched.personas[d["role"]].tools["mode"] == "workspace_write"]
    last_write = max(writers, default=-1)
    seen = set()
    live = sched.bb.snapshot_empirical_digests()
    negative = set(sched.team.circuit_breakers.get("negative_verdicts") or DEFAULT_NEGATIVE_VERDICTS)
    for row in [*rows, *({"run_id": run} for run in pending)]:
        run = row.get("run_id")
        if run in superseded:
            continue
        try:
            folder = safe_resolve_under(sched.bb.bundles_dir, run)
            packet = json.loads((folder / "context_bundle.json").read_text(encoding="utf-8"))
            if packet.get("task_route") != route:
                continue
            if packet.get("plan_revision") != rev:
                report["issues"].append("unbound_run:" + run)
                continue
            if run in seen or packet["run_id"] != run:
                raise ValueError("Duplicate or mismatched run")
            seen.add(run)
            core = {k: v for k, v in packet.items() if k not in ("created_at", "bundle_sha256", "protocol")}
            if canonical_sha256(core) != packet["bundle_sha256"]:
                raise ValueError("Modified dispatch")
            if canonical_sha256((folder / "prompt.md").read_text(encoding="utf-8")) != packet["prompt_sha256"]:
                raise ValueError("Prompt changed")
            duty = next((d for d in duties if d["status"] == "planned" and
                         (d["role"], d["protocol"], d["person_id"]) ==
                         (packet["persona"], packet["protocol"], packet["person_id"])), None)
            if not duty:
                raise ValueError("Unexpected receipt")
            duty["run_id"] = run
            if "decision_id" not in row:
                correction = runtime.get("decision_evidence", {}).get(run)
                if correction:
                    duty.update(status="awaiting_evidence", reason=correction["reason"])
                else:
                    duty["status"] = "dispatched"
                continue
            check_bundle(sched, route, row)
            duty.update(decision_id=row["decision_id"], verdict=row["verdict"],
                        family=row.get("model_family"), provider=row.get("provider"),
                        anonymized=packet.get("anonymized"),
                        inputs=row["input_digests"], artifacts=row["empirical_digests"])
            result = _receipts(sched, [{"decision_id": row["decision_id"]}], decisions=ledger)
            group = plan["stages"][duty["stage"]].get("parallel_group")
            # The intake plan may be replaced by the builder. Only output and
            # subsequent reads refer to the deliverable now under review.
            position = duties.index(duty)
            relevant = row["empirical_digests"] if position == last_write else {
                k: v for k, v in packet["input_digests"].items()
                if k == "spec" or (position > last_write and k not in ("decisions", "portfolio"))
            }
            if packet["input_digests"] != row["input_digests"]:
                raise ValueError("Receipt inputs differ from dispatch")
            if isinstance(result, Transition):
                duty["status"] = "unresolved"
            elif any(live.get(k) != v for k, v in relevant.items()):
                duty["status"] = "stale"
            elif missing := _missing_evidence(sched, duty, live):
                duty.update(status="missing_evidence", missing=missing)
            elif any(d["status"] != "executed" and not (group and d["stage"] is not None and
                     plan["stages"][d["stage"]].get("parallel_group") == group)
                     for d in duties[:duties.index(duty)]):
                duty["status"] = "out_of_order"
            elif row["verdict"] in negative or row["verdict"] in {"REVISE", "INSUFFICIENT_LOGS"}:
                duty["status"] = "rejected"
            else:
                duty["status"] = "executed"
        except (OSError, ValueError, KeyError, TypeError) as exc:
            report["issues"].append(f"{run}: {exc}")
    if any(d["status"] == "rejected" for d in duties):
        report["acceptance"] = "rejected"
    elif not report["issues"] and all(d["status"] == "executed" for d in duties):
        _assess(sched, report, plan, rows, writers, state)
    return report


def _assess(sched, report, plan, rows, writers, state):
    """Approval of a reviewed artifact is distinct from human or business acceptance."""
    duties = report["duties"]
    if not writers or not state or state.get("status") != "active" or report["issues"]:
        return
    from .organization import validate
    try:
        validate(sched, state)
    except ValueError as exc:
        report["issues"].append(str(exc))
        return
    latest = duties[writers[-1]]
    from .staffing import needs_trace
    if plan["route"] == "dev_cycle" and needs_trace(sched):
        if plan["requirements"] != requirements(sched, plan["route"], plan["stages"]):
            report["issues"].append("unbound_delivery_evidence")
            return
    producers = {duties[i]["person_id"] for i in writers}
    family = {duties[i]["family"] for i in writers}
    reviews = [d for d in duties[writers[-1] + 1:] if d.get("anonymized")]
    if any(d.get("required_inputs") and d["role"] != "qa_scout" and d not in reviews for d in duties):
        return
    criteria = canonical_sha256(plan["acceptance_criteria"])
    report["criteria_sha256"] = criteria
    total = sched.project.budget_summary()
    if ((total["max_total_usd"] is not None and total["spent_usd"] > total["max_total_usd"])
            or total["iterations"] > total["max_iterations"]
            or (total["max_total_tokens"] and total["spent_tokens"] > total["max_total_tokens"])):
        report["issues"].append("budget_exceeded")
        return
    if not reviews or any(not eligible_provider(d["provider"])
                          or not d["family"] for d in duties):
        return
    for duty in reviews:
        row = next(r for r in rows if r["decision_id"] == duty["decision_id"])
        payload = row["payload"]
        inputs = duty["inputs"]
        disjoint = duty["person_id"] not in producers and (
            duty["protocol"] != "BLIND_REVIEW" or duty["family"] not in family)
        if (not disjoint or row.get("heterogeneity_waived") or row.get("advisory")
                or sched.personas[duty["role"]].tools["mode"] != "read_only"
                or duty["verdict"] not in ("APPROVE", "PASS")
                or not payload.get("counterexample") or payload.get("criteria_sha256") != criteria
                or any(inputs.get(k) != latest["artifacts"].get(k) for k in duty.get("required_inputs", []))
                or "decisions" in inputs or not any(inputs.get(k) == v for k, v in latest["artifacts"].items())):
            return
    if (not state.get("hold") and all(j["status"] in ("verified", "complete")
                                      for j in state.get("jobs", {}).values() if not j.get("superseded_by"))):
        report["acceptance"] = "independent_artifact_review"
