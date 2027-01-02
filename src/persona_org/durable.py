"""Bounded Sequence execution. The host owns model dispatch and wakeups."""
from __future__ import annotations

from contextlib import contextmanager

from .project import BudgetExceededError
from .scheduler import DEFAULT_NEGATIVE_VERDICTS, TaskScheduler, _group_route_steps
from .spec import canonical_sha256
from .sync_graph import Node, SyncGraph, Transition


@contextmanager
def writer(sched):
    import fcntl

    sched.bb.team_dir.mkdir(parents=True, exist_ok=True)
    with (sched.bb.team_dir / "sequence.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Sequence writer busy, retry after current event") from exc
        yield


def _plan(sched, route):
    spec = sched.project.spec
    return canonical_sha256({
        "version": 1, "route": route, "team": sched.team.sha256,
        "project": spec.project_id, "goal": spec.goal["statement"],
        "criteria": spec.goal.get("acceptance_criteria"),
        "assignments": spec.assignments, "budget": spec.budget,
        "roles": {r: sched.personas[r].sha256 for r in sched.team.roster},
    })


def _next(route, history, negative):
    """Replay accepted batches only. A partial round never advances its phase."""
    start = i = 0
    for phase, part in enumerate(route["sequence"]):
        end = part["end"]
        batches = _group_route_steps(route["steps"][start:end])
        start = end
        for rnd in range(1, part["max_rounds"] + 1):
            rejected = False
            for index, steps in enumerate(batches):
                if i == len(history):
                    key = f"{phase}.{rnd}.{index}"
                    return Node("batch", key, {"steps": steps, "phase": phase, "round": rnd})
                record = history[i]
                votes = set(record["verdicts"])
                i += 1
                if "KILL" in votes:
                    return Transition("waiting", "KILL")
                if "GATE_FAIL" in votes:
                    return Transition("waiting", "GATE_FAIL")
                rejected |= bool(votes & negative)
                if rejected and not part["stop_on"]:
                    return Transition("waiting", "REVIEW_REQUIRED")
            if not part["stop_on"] or (
                rnd >= part.get("min_rounds", 1) and not rejected and votes <= set(part["stop_on"])
            ):
                break
        else:
            return Transition("waiting", "ROUND_LIMIT")
    return Transition("done", "SEQUENCE_COMPLETE")


def _receipts(sched, refs, *, decisions=None):
    if decisions is None:
        decisions = sched.bb.read_decisions()
    batch = []
    for ref in refs:
        matches = [r for r in decisions if r.get("record_type") == "DECISION"
                   and all(r.get(k) == v for k, v in ref.items())]
        if len(matches) != 1:
            return Transition("waiting", "RECONCILE_REQUIRED")
        row = matches[0]
        core = {k: v for k, v in row.items() if k not in ("recorded_at", "decision_sha256")}
        if canonical_sha256(core) != row.get("decision_sha256"):
            return Transition("waiting", "RECONCILE_REQUIRED")
        batch.append(row)

    # Ledger order is authoritative. A sibling may precede approval, a successor cannot.
    ids = {row["decision_id"] for row in batch}
    for row in batch:
        if row.get("requires_human_confirm"):
            approvals = [r for r in decisions if r.get("record_type") == "HUMAN_RESOLUTION"
                         and r.get("target_decision_id") == row["decision_id"]]
            if len(approvals) != 1:
                return Transition("waiting", "RECONCILE_REQUIRED")
            resolution = approvals[0]
            start, end = decisions.index(row), decisions.index(resolution)
            if end <= start or any(r.get("record_type") == "DECISION" and r["decision_id"] not in ids
                                   for r in decisions[start + 1:end]):
                return Transition("waiting", "RECONCILE_REQUIRED")
            if resolution.get("target_decision_sha256") != row["decision_sha256"]:
                return Transition("waiting", "RECONCILE_REQUIRED")
            payload = {k: v for k, v in resolution.items() if k not in ("recorded_at", "resolution_sha256")}
            if canonical_sha256(payload) != resolution.get("resolution_sha256"):
                return Transition("waiting", "RECONCILE_REQUIRED")
            if resolution["action"] != "approve":
                return Transition("waiting", "HUMAN_OVERRIDE")
    return {"decision_ids": [r["decision_id"] for r in batch],
            "verdicts": [r["verdict"] for r in batch]}


def sequence_path(sched):
    return sched.bb.team_dir / "sequence.json"


def sequence_siblings(sched, bundle, run_id):
    """Validate membership before recording a response or charging the ledger."""
    checkpoint = SyncGraph(sequence_path(sched)).state
    pending = set(sched.load_state().get("pending_run_ids") or [])
    refs = {r["run_id"]: r for r in checkpoint.get("pending", []) if "run_id" in r}
    prior = [r for r in sched.bb.read_decisions()
             if r.get("record_type") == "DECISION" and r.get("run_id") in refs]
    if run_id not in pending or run_id not in refs or any(r["run_id"] == run_id for r in prior):
        raise ValueError("Sequence run already resolved or not pending")
    if checkpoint["intent"] or any(bundle.get(k) != v for k, v in refs[run_id].items()):
        raise ValueError("Sequence bundle mismatch, reconcile before ingest")
    if pending | {r["run_id"] for r in prior} != set(refs):
        raise ValueError("Sequence batch incomplete, reconcile before ingest")
    return prior, len(pending) > 1


def _retrospect(sched, route, graph):
    from .growth import _workspace_trace_digest
    from .workflow_contract import check_history, check_reflection, director

    check_history(sched, route, graph.state)
    if "retrospect" not in graph.state:
        trace = _workspace_trace_digest(sched.workspace_root)
        if graph.state.get("skipped_trace") == trace:
            return Transition("waiting", "RETROSPECT_NEEDS_EVIDENCE")
        graph.commit(intent="retrospect")
        report = director(sched).reflect(sched.workspace_root, auto_score_cards=False, force=True)
        if report["status"] == "SKIPPED_NO_OBJECTIVE_SIGNAL":
            graph.commit(intent=None, skipped_trace=trace)
            return Transition("waiting", "RETROSPECT_NEEDS_EVIDENCE")
        if report.get("status") != "REFLECTED" or report.get("trace_digest") != trace:
            return Transition("waiting", "RECONCILE_REQUIRED")
        graph.commit(intent=None, retrospect={
            "status": report["status"], "trace_digest": trace,
            "history_sha256": canonical_sha256(graph.state["history"]),
            "objective_signals": report["objective_signals"],
            "proposal_ids": [p["proposal_id"] for p in report["new_proposals"]],
        })
    check_reflection(sched, graph.state)
    return Transition("done", "SEQUENCE_COMPLETE")


def run_sequence(sched: TaskScheduler, route: str) -> dict:
    from .dx import collect_inbox

    definition = sched.team.task_routes.get(route, {})
    if not definition.get("sequence") or not sched.project:
        raise ValueError("run --resume requires a compiled Sequence project")
    negative = set(sched.team.circuit_breakers.get("negative_verdicts") or DEFAULT_NEGATIVE_VERDICTS)

    def resolve():
        sched.project.reload()
        state = sched.load_state()
        if graph.state["plan"] != _plan(sched, route):
            return Transition("waiting", "PLAN_CHANGED")
        if graph.state["intent"]:
            return Transition("waiting", "RECONCILE_REQUIRED")
        if sched.project.spec.goal["status"] != "active":
            return Transition("waiting", "PROJECT_INACTIVE")
        if state["status"] == "AWAITING_HUMAN_DECISION" or collect_inbox(sched)["total_actionable"]:
            return Transition("waiting", "ASK_HUMAN_HITL")
        if state["status"] == "CIRCUIT_BROKEN_PIVOT_REQUIRED":
            return Transition("waiting", "PIVOT_REQUIRED")
        refs = graph.state["pending"]
        pending = set(state.get("pending_run_ids") or [])
        if state.get("pending_run_id"):
            pending.add(state["pending_run_id"])
        if pending:
            if not pending <= {r.get("run_id") for r in refs}:
                return Transition("waiting", "RECONCILE_REQUIRED")
            if pending.intersection(state.get("decision_evidence", {})):
                try:
                    sched.project.check_budget()
                except BudgetExceededError:
                    return Transition("waiting", "BUDGET_LIMIT")
                return Transition("waiting", "REQUEST_DECISION_EVIDENCE")
            return Transition("waiting", "INGEST_PENDING_RUN")
        if refs:
            result = _receipts(sched, refs)
            if isinstance(result, Transition):
                return result
            graph.commit(history=[*graph.state["history"], result], pending=[])
        node = _next(definition, graph.state["history"], negative)
        if definition.get("retrospect") and isinstance(node, Transition) and node.status == "done":
            return _retrospect(sched, route, graph)
        if isinstance(node, Node) and not node.data["steps"][0].get("gate"):
            try:
                budget = sched.project.check_budget()
            except BudgetExceededError:
                return Transition("waiting", "BUDGET_LIMIT")
            if budget["iterations"] + len(node.data["steps"]) > budget["max_iterations"]:
                return Transition("waiting", "BUDGET_LIMIT")
        return node

    def execute(node):
        graph.commit(intent=node.key)
        refs = []
        for step in node.data["steps"]:
            if step.get("gate"):
                report = sched.run_gate(step["gate"])
                refs.append({"decision_id": report["decision_id"]})
            else:
                bundle = sched.prepare_step(
                    route, task_prompt=sched.project.spec.goal["statement"],
                    persona_name=step["persona"], protocol=step["protocol"],
                    require_confirmed_goal=True, sequence_dispatch=True,
                )
                refs.append({"run_id": bundle["run_id"], "bundle_sha256": bundle["bundle_sha256"],
                             "persona": step["persona"], "protocol": step["protocol"]})
        graph.commit(pending=refs, intent=None)
        return Transition("ready")

    with writer(sched):
        sched.project.reload()
        if definition.get("retrospect"):
            from .workflow_contract import check_plan
            check_plan(sched, route)
        graph = SyncGraph(sequence_path(sched))
        if not graph.path.exists():
            # Never initialize a second workflow on top of an old decision ledger.
            if sched.bb.read_decisions() or sched.load_state().get("pending_run_id"):
                return {"status": "waiting", "reason": "RECONCILE_REQUIRED", "route": route,
                        "checkpoint": str(graph.path)}
            graph.commit(plan=_plan(sched, route), history=[], pending=[], intent=None)
        if graph.state.get("plan") != _plan(sched, route):
            result = Transition("waiting", "PLAN_CHANGED")
        elif graph.state.get("status") == "done":
            if definition.get("retrospect"):
                from .workflow_contract import validate_workflow
                validate_workflow(sched, route, "run")
            result = Transition("done", graph.state["reason"])
        else:
            result = graph.run(resolve, execute)
        state = sched.load_state()
        return {"status": result.status, "reason": result.reason, "route": route,
                **({"retrospect": graph.state["retrospect"]} if "retrospect" in graph.state else {}),
                "node": graph.state.get("key"), "accepted_batches": len(graph.state["history"]),
                "pending_run_ids": state.get("pending_run_ids") or [],
                "checkpoint": str(graph.path)}
