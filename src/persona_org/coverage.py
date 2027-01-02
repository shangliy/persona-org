"""Read-only reconciliation. A sealed plan and a receipt are separate evidence."""
import json

from .durable import _plan, _receipts
from .scheduler import DEFAULT_NEGATIVE_VERDICTS
from .spec import canonical_sha256, safe_resolve_under
from .sync_graph import Transition
from .workflow_contract import check_bundle


def requirements(sched, route, stages):
    from .staffing import needs_trace, TRACE_DELIVERY

    if route == "dev_cycle" and needs_trace(sched):
        return [{"role": role, "protocol": protocol, "task": task}
                for role, (protocol, task) in TRACE_DELIVERY.items()]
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


def reconcile(sched):
    report = {"acceptance": "unverified", "duties": [], "issues": []}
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
        return report
    ledger = sched.bb.read_decisions()
    rows = [r for r in ledger if r.get("record_type") == "DECISION"]
    pending = sched.load_state().get("pending_run_ids", [])
    writers = [i for i, d in enumerate(duties) if d["role"] in sched.personas
               and sched.personas[d["role"]].tools["mode"] == "workspace_write"]
    last_write = max(writers, default=-1)
    seen = set()
    live = sched.bb.snapshot_empirical_digests()
    negative = set(sched.team.circuit_breakers.get("negative_verdicts") or DEFAULT_NEGATIVE_VERDICTS)
    for row in [*rows, *({"run_id": run} for run in pending)]:
        run = row.get("run_id")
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
                duty["status"] = "dispatched"
                continue
            check_bundle(sched, route, row)
            duty.update(decision_id=row["decision_id"], verdict=row["verdict"],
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
            if isinstance(result, Transition):
                duty["status"] = "unresolved"
            elif any(live.get(k) != v for k, v in relevant.items()):
                duty["status"] = "stale"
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
    return report
