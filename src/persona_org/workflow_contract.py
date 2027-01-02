"""Read-only checks for the opt-in Loop + terminal Retrospect contract."""

from __future__ import annotations

from datetime import datetime
import json

from .durable import _next, _plan, _receipts, sequence_path
from .growth import GrowthDirector, _reflection_inputs, _workspace_trace_digest
from .org_dsl import compiled_steps, parse_org_dsl
from .scheduler import DEFAULT_NEGATIVE_VERDICTS
from .spec import canonical_sha256, safe_resolve_under
from .sync_graph import Node, SyncGraph, Transition


def _read_org(sched):
    source = (sched.workspace_root / "org.py").read_text(encoding="utf-8")
    return source, parse_org_dsl(source)


def check_plan(sched, route):
    definition = sched.team.task_routes[route]
    if not definition.get("retrospect"):
        raise ValueError("Missing terminal Retrospect()")
    if sched.bb.team_dir != sched.workspace_root / ".team" or not sched.project:
        raise ValueError("Retrospect requires the project workspace and its .team ledger")
    source, declared = _read_org(sched)
    loop = declared.loop
    for person in declared.people:
        if sched.project.spec.assignments.get(person.role) != person.person_id:
            raise ValueError(f"Project assignment differs from org.py for {person.role}")
    if not loop.retrospect or not any(p["stop_on"] for p in loop.sequence or []):
        raise ValueError("Expected a bounded Loop and terminal Retrospect()")
    if (
        route != loop.name
        or definition.get("sequence") != loop.sequence
        or definition["steps"] != compiled_steps(loop)
        or definition.get("source_sha256") != canonical_sha256(source.strip())
        or sched.team.human_gates.get("verdicts_requiring_confirm") != loop.human_gate
    ):
        raise ValueError("Compiled workflow differs from org.py")
    return {"route": route, "loops": [p for p in loop.sequence if p["stop_on"]], "retrospect": True}


def check_bundle(sched, route, row):
    path = safe_resolve_under(sched.bb.bundles_dir, row["run_id"] + "/context_bundle.json")
    if not path.is_file():
        raise ValueError("Missing task bundle")
    bundle = json.loads(path.read_text(encoding="utf-8"))
    core = {k: v for k, v in bundle.items() if k not in ("created_at", "bundle_sha256", "protocol")}
    role = row["persona"]
    assigned = sched.project.spec.assignments.get(role)
    if not assigned or bundle.get("person_id") != assigned:
        raise ValueError(f"Task bundle differs from project assignment for {role}")
    if (
        bundle.get("task_route") != route
        or bundle.get("team") != sched.team.name
        or bundle.get("persona_sha256") != sched.personas[role].sha256
        or canonical_sha256(core) != row.get("bundle_sha256")
        or any(
            bundle.get(k) != row.get(k)
            for k in ("run_id", "persona", "person_id", "protocol", "bundle_sha256", "input_digests")
        )
    ):
        raise ValueError("Task bundle does not match decision")


def check_history(sched, route, state):
    """Reconcile each batch against the ledger. Only siblings may arrive out of order."""
    current = sched.load_state()
    if (
        state.get("plan") != _plan(sched, route)
        or state.get("pending")
        or state.get("intent")
        or current.get("pending_run_ids")
        or current.get("pending_decision_ids")
    ):
        raise ValueError("Plan changed or execution unfinished")
    ledger = sched.bb.read_decisions()
    records = [r for r in ledger if r.get("record_type") == "DECISION"]
    definition = sched.team.task_routes[route]
    negative = set(sched.team.circuit_breakers.get("negative_verdicts") or DEFAULT_NEGATIVE_VERDICTS)
    rounds = {
        i: {"phase": i, "min": part.get("min_rounds", 1), "max": part["max_rounds"], "completed": 0}
        for i, part in enumerate(definition["sequence"]) if part["stop_on"]
    }
    # The compiled route contains role permissions, not each step's explicit reads.
    _, declared = _read_org(sched)
    definition = {**definition, "steps": [
        {**step, "reads": source.reads}
        for step, source in zip(definition["steps"], declared.loop.steps, strict=True)
    ]}
    reviews = {}
    participants = {}
    seen, history = set(), []
    for batch in state["history"]:
        expected = _next(definition, history, negative)
        if not isinstance(expected, Node):
            raise ValueError("Unexpected batch after stop")
        steps = expected.data["steps"]
        rows, records = records[: len(steps)], records[len(steps) :]
        by_id = {r["decision_id"]: r for r in rows}
        ids = batch["decision_ids"]
        if len(ids) != len(steps) or len(set(ids)) != len(steps) or set(ids) != by_id.keys():
            raise ValueError("Missing, duplicated or reordered decision")
        for step, key in zip(steps, ids, strict=True):
            row = by_id[key]
            actor = step.get("persona") or f"gate:{step['gate']}"
            run = row.get("run_id") or key
            if (
                run in seen
                or actor != row["persona"]
                or step["protocol"] != row["protocol"]
                or (step.get("persona") and not row.get("run_id"))
            ):
                raise ValueError("Wrong actor, protocol or duplicate run")
            if step.get("persona"):
                check_bundle(sched, route, row)
                if row["protocol"] == "BLIND_REVIEW":
                    inputs = row["input_digests"]
                    cycle = (expected.data["phase"], expected.data["round"])
                    for slot in (set(step["reads"]) | inputs.keys()) - {"decisions"}:
                        # Later rounds supersede older drafts. Peers in the same
                        # round must agree on which artifact they reviewed.
                        if slot not in reviews or reviews[slot][0] != cycle:
                            reviews[slot] = (cycle, set())
                        reviews[slot][1].add(inputs.get(slot))
                member = participants.setdefault(actor, {"person_id": row["person_id"], "runs": 0})
                member["runs"] += 1
            seen.add(run)
        checked = _receipts(sched, [{"decision_id": key} for key in ids], decisions=ledger)
        if checked != batch:
            raise ValueError("Decision, approval or verdict mismatch")
        history.append(checked)
        phase = expected.data["phase"]
        if phase in rounds:
            rounds[phase]["completed"] = expected.data["round"]
    if records or _next(definition, history, negative) != Transition("done", "SEQUENCE_COMPLETE"):
        raise ValueError("Loop did not finish as declared")
    for slot, (_, digests) in reviews.items():
        current = sched.bb.read_verified_slot(slot)
        if not current or not current["text"].strip() or digests != {current["sha256"]}:
            raise ValueError(f"Missing or stale blind review for {slot}. Restore the reviewed version or review again.")
    # Only a completed replay reaches this point. Batch counts alone say nothing about quality.
    return {
        "batches": len(history),
        "rounds": list(rounds.values()),
        "participants": participants,
        "effectiveness": "unassessed",
    }


def director(sched):
    # Stage proposals locally. Running a retrospective never promotes them.
    return GrowthDirector(growth_dir=sched.bb.team_dir / "retrospect")


def _proposal_ids(growth, saved):
    if "new_proposal_ids" in saved:
        return saved["new_proposal_ids"]
    if saved.get("new_proposals_count") == 0:
        return []
    # Older workspace-local directors wrote IDs only to the event after saving state.
    try:
        reflected = datetime.fromisoformat(saved["last_reflected_at"])
        matches = [
            event for event in growth.read_ledger()
            if event.get("event") == "reflection_completed"
            and event.get("project_id") == saved["project_id"]
            and datetime.fromisoformat(event["at"]) >= reflected
        ]
    except (KeyError, TypeError, ValueError):
        return None
    return matches[0].get("new_proposals") if len(matches) == 1 else None


def check_reflection(sched, state):
    receipt = state.get("retrospect") or {}
    root = sched.workspace_root
    growth = director(sched)
    saved = growth._load_state().get("workspaces", {}).get(str(root), {})
    gates, approvals, outcomes = _reflection_inputs(root, sched.bb.read_decisions())
    signals = {"gates": len(gates), "human_resolutions": len(approvals), "outcomes": len(outcomes)}
    ids = _proposal_ids(growth, saved)
    if (
        receipt.get("status") != "REFLECTED"
        or saved.get("status") != "REFLECTED"
        or canonical_sha256(receipt.get("objective_signals")) != canonical_sha256(signals)
        or not isinstance(ids, list)
        or not all(isinstance(pid, str) for pid in ids)
        or len(ids) != saved.get("new_proposals_count")
        or len(ids) != len(set(ids))
        or receipt.get("proposal_ids") != ids
        or not set(ids) <= {p.get("proposal_id") for p in growth._load_proposals()}
        or saved.get("project_id") != sched.project.spec.project_id
        or receipt.get("trace_digest") != _workspace_trace_digest(root)
        or receipt.get("trace_digest") != saved.get("trace_digest")
        or receipt.get("history_sha256") != canonical_sha256(state["history"])
    ):
        raise ValueError("Missing or stale retrospective evidence")


def validate_workflow(sched, route, phase):
    result = check_plan(sched, route)
    if phase not in ("plan", "run"):
        raise ValueError("Expected plan or run")
    if phase == "run":
        state = SyncGraph(sequence_path(sched)).state
        if state.get("status") != "done":
            raise ValueError("Run incomplete: " + (state.get("reason") or "not finished"))
        result.update(check_history(sched, route, state))
        check_reflection(sched, state)
        result["receipt"] = state["retrospect"]
    return {"status": "valid", "phase": phase, **result}
