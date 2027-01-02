"""Local coordination of observations. Only the host talks to external systems."""
import re

from .organization import future, require
from .project import _parse_usd_bound
from .spec import canonical_sha256


def digest(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "Evidence digest required")
    return value


def _money(value):
    return _parse_usd_bound(value, field_name="job cost", allow_none=False)


def _settle(project, key, job, req, *, reconcile=False):
    amount = _money(req["spent"])
    require(reconcile or amount <= job["amount"], "Cost exceeds reservation, reconcile with operator")
    settlement = canonical_sha256(req)
    digest(req["artifact"])
    run = "job-" + canonical_sha256([key, job["intent"]])
    existing = [row for row in project._read_jsonl(project.budget_ledger_path) if row["run_id"] == run]
    if existing:
        require(len(existing) == 1 and existing[0]["cost_usd"] == round(amount, 6)
                and existing[0].get("settlement_sha256") == settlement, "Ambiguous settlement")
    else:
        project.record_spend(run_id=run, persona=req["actor"], provider="host", cost_usd=amount,
                             category="delegated_work", settlement_sha256=settlement)
    job.update(spent=amount, artifact=req["artifact"], settlement=settlement)
    if amount > job["amount"]:
        job["overrun_usd"] = round(amount - job["amount"], 6)


def reserved(state):
    return sum(job["amount"] for job in state.get("jobs", {}).values() if job.get("reserved"))


def update(sched, state, req):
    op, actor = req["action"], req["actor"]
    leader = actor == state["leader"]
    jobs = state.setdefault("jobs", {})
    if op == "challenge":
        reviewers = {p for r, p in sched.project.spec.assignments.items()
                     if sched.personas[r].tools["mode"] == "read_only" and
                     sched.personas[r].context_contract["anonymize_sources"]}
        require(state.get("hold") == "CHALLENGE" and actor in reviewers and
                actor not in (state["leader"], state["organizer"]) and req.get("reason")
                and digest(req["evidence"]) != state["observation"]["evidence"],
                "Independent challenge with new evidence required")
        state.update(hold=None, challenged=True, repeats=0)
        return
    if op == "checkpoint":
        require(leader and not state.get("hold") and req.get("reason") and req.get("next_check"),
                "An authorized checkpoint needs a next observation")
        digest(req["evidence"])
        previous = state.get("observation", {})
        same = all(req.get(k) == previous.get(k) for k in ("blocker", "evidence"))
        state["repeats"] = state.get("repeats", 0) + 1 if same else 0
        state["observation"] = req
        state["expenses"] = sched.project.budget_summary()
        if state["repeats"] >= 2 and req.get("blocker"):
            state["hold"] = "ESCALATE" if state.get("challenged") else "CHALLENGE"
        return

    key = req.get("key")
    require(isinstance(key, str) and key.strip(), "Stable request ID required")
    job = jobs.get(key)
    if op in ("reserve", "delegate"):
        require(leader and req.get("reason"), "Only the Leader may schedule jobs")
        if job:
            require(job["intent"] == canonical_sha256(req), "Request ID conflict")
            return
        require(not {"superseded_by", "settlement", "spent", "artifact", "overrun_usd"}.intersection(req),
                "Settlement and replacement fields are managed by the scheduler")
        require(not state.get("hold"), "Resolve outstanding work before adding work")
        require(req.get("deliverable") and future(req["deadline"]) <= future(state["expires"]),
                "Missing output or deadline exceeds delegation")
        amount = _money(req["amount"])
        sched.project.check_budget(estimated_run_usd=amount)
        deps = req.get("depends", [])
        require(all(jobs.get(k, {}).get("status") == "verified" for k in deps), "Invalid dependency")
        if "replaces" in req:
            require(isinstance(req["replaces"], str), "Expected a previous job ID")
        if op == "delegate":
            mandate = state.get("autonomy", {})
            require(state["mode"] == "C" and req["target"] in mandate.get("targets", []) and
                    req["target"] != state["leader"], "Team outside explicit mandate")
            require(req["scope"] and set(req["scope"]) <= set(sched.bb.slot_defs) and
                    "decisions" not in req["scope"], "Undeclared or private input")
            require(req["reviewer"] in {p for r, p in sched.project.spec.assignments.items()
                    if sched.personas[r].context_contract["anonymize_sources"]
                    and sched.personas[r].tools["mode"] == "read_only"} and
                    req["reviewer"] not in {actor, req["target"]}, "Independent reviewer required")
            digest(req["version"])
            if "replaces" in req:
                old = jobs.get(req["replaces"])
                require(old and old["action"] == "delegate" and old["status"] in ("invalid", "returned", "disputed")
                        and not old.get("reserved") and not old.get("superseded_by")
                        and all(req[k] == old[k] for k in ("deliverable", "reviewer", "scope"))
                        and req["version"] != old["version"], "Invalid ticket replacement")
        else:
            require(not req.get("target"), "Use an explicit team mandate")
            if "replaces" in req:
                old = jobs.get(req["replaces"])
                require(old and old["action"] == "reserve" and old["status"] == "cancelled"
                        and not old.get("superseded_by") and old["deliverable"] == req["deliverable"]
                        and old.get("depends", []) == deps, "Invalid reservation replacement")
                # The new pending job still blocks acceptance until it completes.
                old["superseded_by"] = key
            state["hold"] = "RECONCILE_REQUIRED"
        jobs[key] = {**req, "intent": canonical_sha256(req), "amount": amount,
                     "reserved": True, "status": "pending"}
        return

    require(job, "Unknown job")
    if op == "invalidate":
        require(leader and req.get("reason"), "Invalidation requires a reason")
        affected = {key}
        # Dependencies can only refer to earlier verified requests.
        for name, item in jobs.items():
            if name in affected or affected.intersection(item.get("depends", [])):
                item["status"] = "invalid"
                affected.add(name)
        return
    if op in ("complete", "submit") and "settlement" in job:
        require(job["settlement"] == canonical_sha256(req), "Conflicting completion")
        return
    future(job["deadline"])
    if job["action"] == "reserve":
        require(leader and job["status"] in ("pending", "running") and req.get("remote_id") and
                req["remote_id"] == job.get("remote_id", req["remote_id"]), "Check the existing job ID")
        if op == "observe":
            job.update(status="running", remote_id=req["remote_id"], progress=req["progress"])
            state["hold"] = "WAIT_EXTERNAL"
        elif op == "complete":
            _settle(sched.project, key, job, req)
            job.update(status="complete", remote_id=req["remote_id"], reserved=False)
            state["hold"] = None
        else:
            raise ValueError("Unknown job transition")
        return

    transitions = {"delivered": ("pending", "delivered"), "take": ("delivered", "accepted"),
                   "return_ticket": ("delivered", "returned"), "submit": ("accepted", "submitted"),
                   "verify": ("submitted", "verified"), "dispute": ("submitted", "disputed")}
    require(op in transitions and job["status"] == transitions[op][0], "Invalid ticket transition")
    review = op in ("verify", "dispute")
    require(actor == job["reviewer" if review else "target"], "Wrong ticket actor")
    if op == "delivered":
        job["receipt"] = digest(req["receipt"])
    if op == "return_ticket":
        require(req.get("reason"), "Return needs an explanation")
        job["reserved"] = False
    if op == "submit":
        _settle(sched.project, key, job, req)
        job["reserved"] = False
    if review:
        require(req.get("reason") and req.get("counterexample") and req["artifact"] == job["artifact"],
                "Review needs the exact output and a counterexample")
    if op == "verify" and "replaces" in job:
        prior = jobs[job["replaces"]]
        require(not prior.get("superseded_by"), "An existing replacement was already verified")
        prior["superseded_by"] = key
    job["status"] = transitions[op][1]
