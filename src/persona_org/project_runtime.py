"""Resume a frozen project plan using the existing scheduler and delegation journal."""

from datetime import datetime, timezone
import json

from .coverage import reconcile
from .durable import writer
from .organization import read
from .spec import canonical_sha256
from .sync_graph import SyncGraph


def handover_action(sched, state):
    status = state.get("status")
    if status == "active":
        return None
    if status == "closed":
        return {"action": "PROJECT_CLOSED", "acceptance": state["outcome"],
                "feedback": state.get("organizer_feedback")}
    if status in ("returned", "revoked"):
        return {"action": "REPLAN_REQUIRED" if status == "returned" else "CHECK_DELEGATION",
                "status": status, "feedback": state.get("feedback"), "organizer": state["organizer"]}
    if status in ("offered", "accepted"):
        accepted = status == "accepted"
        return {"action": "AUTHORIZE_PLAN" if accepted else "LEADER_REVIEW",
                "revision": state["revision"], "leader": state["leader"], "unknowns": state["unknowns"],
                "choices": ["grant", "revoke"] if accepted else ["accept", "return"],
                "command": f"porg --workspace {sched.workspace_root} project govern --request <request.json>"
                           + (" --operator" if accepted else "")}
    return {"action": "CHECK_DELEGATION", "status": status}


def _offer(sched, report):
    people = sched.project.spec.assignments
    name = sched.team.circuit_breakers.get("on_trip_persona")
    leader = people.get(name)
    return {"action": "OFFER_HANDOVER", "revision": report["revision"],
            "leader": leader, "organizer": people.get("principal_architect"),
            "candidates": sorted(set(people.values())),
            "reason": "Select an assigned Organizer and Leader. Record the plan rationale and open questions.",
            "command": f"porg --workspace {sched.workspace_root} project govern --request <offer.json>"}


def _context(sched, state):
    result = {"attempt": state.get("attempt", 1), "method": state.get("method")}
    if state.get("observation"):
        result["next_check"] = state["observation"]["next_check"]
    outstanding = {key: {k: job.get(k) for k in ("status", "remote_id", "deadline", "depends")}
                   for key, job in state.get("jobs", {}).items() if job.get("reserved")}
    if outstanding:
        result["outstanding"] = outstanding
    if state.get("hold") == "CHALLENGE":
        result["challengers"] = [pid for role, pid in sched.project.spec.assignments.items()
                                 if pid not in (state["leader"], state["organizer"])
                                 and sched.personas[role].tools["mode"] == "read_only"
                                 and sched.personas[role].context_contract["anonymize_sources"]]
    return result


def _resume(sched, route):
    from .dx import compute_next_action
    from .staffing import needs_trace

    state = read(sched)
    guide = compute_next_action(sched)
    context = _context(sched, state)
    checkpoint = SyncGraph(sched.project.team_dir / "project-run.json")
    if checkpoint.state.get("intent"):
        return {"action": "RECONCILE_REQUIRED", "reason": "Interrupted project handoff",
                "intent": checkpoint.state["intent"]}
    if not (guide["action"].startswith("DISPATCH_") or guide["action"] in
            ("REVIEW_OUTCOME", "REPAIR_REQUIRED", "BUDGET_LIMIT")):
        return {**context, **guide}
    if guide["action"] == "BUDGET_LIMIT":
        return {**context, **guide}
    report = reconcile(sched)
    if not report.get("revision") or report["issues"]:
        return {"action": "RECONCILE_REQUIRED", "issues": report["issues"]}
    plan = json.loads((sched.project.team_dir / "workflow-proposal.json").read_text(encoding="utf-8"))
    if plan["route"] != route or plan["execution"] != "scheduler":
        raise ValueError("Resume only the frozen primary route")
    gaps = [d["id"] for d in report["duties"] if d["status"] in ("missing_person", "missing_step")]
    if gaps:
        return {"action": "STAFFING_REQUIRED", "duties": gaps}
    duty = next((d for d in report["duties"] if d["status"] != "executed"), None)
    if not state:
        if duty and duty["status"] != "planned":
            return {"action": "REPLAN_REQUIRED", "duty": duty}
        if not needs_trace(sched) or not duty or duty["role"] not in (
            "principal_architect", "research_scientist", "architect"
        ):
            return _offer(sched, report)
    if guide["action"] == "REPAIR_REQUIRED":
        if context["attempt"] >= plan["round_limit"]:
            return {**context, **guide, "action": "ROUND_LIMIT"}
        return {**context, **guide, "leader": state["leader"], "choices": ["repair", "switch", "replan"]}
    if not duty:
        if context.get("outstanding"):
            return {**context, "action": "WAIT_FOR_DEPENDENCIES"}
        return outcome_action(sched, report, {**context, **guide, "revision": report["revision"],
                                              "organizer": state["organizer"]})
    if duty["status"] != "planned":
        return {"action": "RECONCILE_REQUIRED", "duty": duty}
    if plan["stages"][duty["stage"]].get("parallel_group"):
        raise ValueError("Use an explicit Sequence for parallel execution")
    if state and (guide.get("persona"), guide.get("protocol")) != (duty["role"], duty["protocol"]):
        return {"action": "RECONCILE_REQUIRED", "reason": "Runtime and frozen plan disagree"}
    task = duty["task"]
    if not sched.personas[duty["role"]].context_contract["anonymize_sources"]:
        task += "\nGoal: " + sched.project.spec.goal["statement"]
        task += "\nAcceptance: " + json.dumps(plan["acceptance_criteria"], ensure_ascii=False)
    # Persist intent before creating a packet. Never recreate an uncertain dispatch on restart.
    intent = {"revision": report["revision"], "duty": duty["id"], "attempt": context["attempt"]}
    checkpoint.commit(intent=intent)
    packet = sched.prepare_step(route, task_prompt=task, persona_name=duty["role"], protocol=duty["protocol"],
                                require_confirmed_goal=True, sequence_dispatch=True)
    checkpoint.commit(intent=None, last={**intent, "run_id": packet["run_id"]})
    return {**context, **compute_next_action(sched)}


def outcome_action(sched, report, action):
    delivery = delivery_digest(report)
    known = SyncGraph(sched.project.team_dir / "organizer-feedback.json").state.get(delivery)
    if known:
        return {**action, "action": "OUTCOME_RECORDED", "feedback": known, "delivery": delivery}
    return {**action, "delivery": delivery}


def resume_project(sched, route):
    if not sched.project or sched.project.team_dir != sched.bb.team_dir:
        raise ValueError("Resume requires the project workspace")
    with writer(sched):
        sched.project.reload()
        return _resume(sched, route)


def delivery_digest(report):
    return canonical_sha256([report["revision"], [
        [d["id"], d["status"], d.get("receipt"), d.get("decision_id"), d.get("artifacts"), d.get("files")]
        for d in report["duties"]
    ]])


def finish(sched, delivery, result, summary, *, operator=False):
    """Bind an operator's actual outcome to this delivery, then reflect locally once."""
    from .growth import read_outcomes, record_outcome
    from .organization import require, validate
    from .workflow_contract import director

    require(operator and summary.strip(), "Explicit operator outcome and explanation required")
    with writer(sched):
        sched.project.reload()
        state = read(sched)
        if state:
            validate(sched, state)
        report = reconcile(sched)
        require(not report["issues"] and report.get("revision") and delivery == delivery_digest(report),
                "Changed or unverified delivery version")
        ready = report.get("host_action") == "README_READY_FOR_REVIEW" if "host_action" in report else (
            state and all(d["status"] == "executed" for d in report["duties"]))
        require(sched.project.spec.goal["status"] == "active" and ready and not state.get("hold")
                and not _context(sched, state).get("outstanding"), "Resolve unfinished work before recording delivery")
        receipt = SyncGraph(sched.project.team_dir / "organizer-feedback.json")
        prior = receipt.state.get(delivery, {})
        request = {"result": result, "summary": summary.strip()}
        if prior:
            require(prior["request"] == request, "Outcome already recorded for this version")
            return prior
        source = "project-finish/" + delivery
        matches = [o for o in read_outcomes(sched.workspace_root) if o.get("source") == source]
        require(len(matches) <= 1 and all(o["result"] == result and o["summary"] == summary.strip()
                                          for o in matches), "Conflicting outcome history")
        outcome = matches[0] if matches else record_outcome(
            sched.workspace_root, source=source, result=result, summary=summary,
            tags=["topic:" + state.get("route", "readme_studio")])
        reflection = director(sched).reflect(sched.workspace_root, auto_score_cards=False)
        require(reflection["status"] in ("REFLECTED", "UNCHANGED"), "Retrospective incomplete")
        feedback = dict(request=request, revision=report["revision"], delivery=delivery,
                        organizer=state.get("organizer") or sched.project.spec.assignments.get("principal_architect"),
                        attempts=state.get("attempt", 1), superseded=report.get("superseded", []),
                        outcome_id=outcome["outcome_id"], acceptance=report["acceptance"],
                        trace_digest=reflection["trace_digest"],
                        recorded_at=datetime.now(timezone.utc).isoformat())
        receipt.commit(**{delivery: feedback})
        return feedback
