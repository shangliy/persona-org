"""Opt-in, operator-controlled project governance. The local host is the trust boundary."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .coverage import reconcile, revision
from .durable import writer
from .skills_engine import discover_skills
from .spec import canonical_sha256, file_sha256


def require(condition, message):
    if not condition:
        raise ValueError(message)


def now():
    return datetime.now(timezone.utc)


def future(value):
    date = datetime.fromisoformat(value)
    require(date.tzinfo is not None and date > now(), "Expired or missing timezone")
    return date


def human_profile(entries, project, current=None):
    """Resolve preferences only. Callers cannot derive capabilities from these values."""
    ranks = {"observed": 0, "validated": 1, "explicit": 2}
    ranked, hints = {}, []
    for entry in entries:
        key = entry["key"]
        require(key in {"art", "style", "language", "reporting", "audience", "format"}
                and entry.get("evidence"), "Profile needs a preference and evidence")
        if entry.get("withdrawn") or entry["scope"] not in ("*", project):
            continue
        priority = ranks[entry["source"]]
        if not priority:
            hints.append(entry)
            continue
        rank = (priority, entry["scope"] == project)
        ranked.setdefault(key, {}).setdefault(rank, set()).add(entry["value"])
    resolved, conflicts = {}, {}
    for key, values in ranked.items():
        top = values[max(values)]
        if len(top) == 1:
            resolved[key] = next(iter(top))
        else:
            conflicts[key] = sorted(top)
    for key, value in (current or {}).items():
        require(key in {"art", "style", "language", "reporting", "audience", "format"}, "Unknown preference")
        resolved[key] = value
        conflicts.pop(key, None)
    return {"resolved": resolved, "conflicts": conflicts, "hints": hints}


def journal(sched):
    return sched.project.team_dir / "organization.json"


def read(sched):
    return read_project(sched.project) if sched.project else {}


def read_project(project):
    path = project.team_dir / "organization.json"
    if not path.exists() and not path.is_symlink():
        return {}
    require(not path.is_symlink() and path.parent.resolve() == path.parent
            and path.parent.is_relative_to(project.project_dir.resolve()),
            "Organization history must stay in the project")
    rows = json.loads(path.read_text(encoding="utf-8"))
    previous = None
    for row in rows:
        require(row["previous"] == previous and row["hash"] == canonical_sha256(
            {k: v for k, v in row.items() if k != "hash"}), "Invalid organization history")
        previous = row["hash"]
    require(bool(rows), "Empty organization history")
    return rows[-1]["state"]


def save(sched, state, request):
    path = journal(sched)
    rows = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    event = {"previous": rows[-1]["hash"] if rows else None, "at": now().isoformat(),
             "request": request, "state": state}
    rows.append({**event, "hash": canonical_sha256(event)})
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as tmp:
        json.dump(rows, tmp, ensure_ascii=False, allow_nan=False)
    Path(tmp.name).replace(path)


def pin_people(sched):
    """Inherit identity and methods. Never copy calibration, mounts or memory."""
    for pid in sched.project.spec.assignments.values():
        base = sched.people.require(pid).spec
        if base.scope == "global":
            sched.people.create(pid, persona=base.persona, display_name=base.display_name,
                                skills=list(base.skills), traits=list(base.traits),
                                scope="local", **base.model_binding)


def manifest(sched):
    people = {}
    skills = set()
    for role, pid in sched.project.spec.assignments.items():
        person = sched.people.require(pid).spec
        require(person.status == "active" and person.persona == role, "Person unavailable")
        people[pid] = person.sha256
        skills.update(person.skills)
        skills.update(sched.personas[role].skills)
    for route in sched.team.task_routes.values():
        for step in route["steps"]:
            skills.update(step.get("skills", []))
    sources = discover_skills(sched.workspace_root)
    public = discover_skills(sched.workspace_root, exclude_hosts={"project", "parent-repo"})
    return {"team": file_sha256(sched.team.source_path), "people": people,
            "roles": {r: file_sha256(sched.personas[r].source_path) for r in sched.team.roster},
            "skills": {k: [file_sha256(pool[k].path) if k in pool else None
                           for pool in (sources, public)] for k in skills}}


def validate(sched, state):
    sched.project.reload()
    require(state["status"] == "active", "Team has no active delegation")
    require(sched.project.spec.goal["status"] == "active", "Goal is not active")
    require(state["revision"] == revision(sched, state["route"]) and
            state["versions"] == manifest(sched) and
            state["project"] == sched.project.spec.sha256, "Plan or authority changed")
    future(state["expires"])


def authorize(sched, route, role, protocol, *, receipt=None):
    state = read(sched)
    if not state:
        require(not receipt or not receipt.get("delegation"), "Missing delegation history")
        return None
    validate(sched, state)
    require(route == state["route"], "Route outside delegation")
    if receipt is not None:
        require(receipt.get("delegation") == state["grant"] and
                receipt["protocol"] == protocol, "Stale or mismatched delegation")
        return state
    require(not state.get("hold"), "Reconcile or resolve the outstanding challenge first")
    report = reconcile(sched)
    require(not report["issues"], "Resolve outstanding receipt issues")
    if "sequence" not in sched.team.task_routes[route]:
        nxt = next((d for d in report["duties"] if d["status"] != "executed"), None)
        require(nxt and nxt["status"] == "planned" and role == nxt["role"]
                and protocol == nxt["protocol"], "Out of order or unresolved duty")
    return state


def govern(sched, req, *, operator=False):
    """One request per lock. Actor IDs are local host attestations, not remote identities."""
    require(sched.project and sched.bb.team_dir == sched.project.team_dir, "Project workspace required")
    with writer(sched):
        sched.project.reload()
        state = read(sched)
        op = req["action"]
        actor = req.get("actor")
        if op == "status":
            return state or {"status": "legacy"}
        require(actor, "Missing actor")
        if op in ("grant", "revoke", "preference", "close", "reconcile", "retire_run"):
            require(operator and actor in ("user", "operator"), "Operator approval required")
        if op == "offer":
            require(not sched.load_state().get("pending_run_ids"), "Reconcile in-flight work")
            require(state.get("status") not in ("active", "closed"), "Revoke before replacing the plan")
            report = reconcile(sched)
            require(req.get("revision") and req["revision"] == report.get("revision"), "Unknown plan")
            people = sched.project.spec.assignments
            organizer = people.get("principal_architect", actor)
            require(actor == organizer and organizer in people.values() and req["leader"] in people.values(),
                    "Unassigned organizer or leader")
            require(req.get("reason") and isinstance(req.get("unknowns"), list), "Explain scope and unknowns")
            plan = json.loads((sched.project.team_dir / "workflow-proposal.json").read_text(encoding="utf-8"))
            require(plan["execution"] == "scheduler", "Host workflow requires external evidence")
            require(not report["issues"] and all(d["status"] in ("planned", "executed")
                                                for d in report["duties"]), "Unresolved staffing or receipt gaps")
            pin_people(sched)
            from .staffing import needs_trace
            intake = []
            if needs_trace(sched):
                require(req["leader"] == people.get("architect"), "Wrong delivery leader")
                intake = [d for d in report["duties"]
                          if d["role"] in ("principal_architect", "research_scientist", "architect")]
                require(len(intake) == 3 and all(d["status"] == "executed" for d in intake)
                        and intake[-1]["verdict"] == "FIX_PLAN",
                        "Complete Organizer, research and Leader plan review before formal handover")
            if not state:
                require(all(d["status"] == "planned" for d in report["duties"] if d not in intake),
                        "Cannot authorize delivery retroactively")
            require(not any(j.get("reserved") for j in state.get("jobs", {}).values()),
                    "Outstanding reservations require reconciliation")
            state = dict(jobs=state.get("jobs", {}), lessons=state.get("lessons", {}),
                         late=state.get("late", {}), retired=state.get("retired", []),
                         settlements=state.get("settlements", {}),
                         attempt=state.get("attempt", 1), superseded=state.get("superseded", []),
                         intake=[d["decision_id"] for d in intake], status="offered",
                         revision=req["revision"], route=plan["route"],
                         organizer=actor, leader=req["leader"], versions=manifest(sched),
                         preferences=state.get("preferences", []), unknowns=req["unknowns"])
        elif op in ("accept", "return"):
            require(state.get("status") == "offered" and actor == state["leader"] and req.get("reason")
                    and req["revision"] == state["revision"] == revision(sched, state["route"]),
                    "Leader must answer this offer with a reason")
            if op == "return":
                from .leader_review import feedback_errors
                errors = feedback_errors(req, "reason", "suggestions")
                require(not errors, ". ".join(errors))
                state["feedback"] = {"reason": req["reason"], "suggestions": req["suggestions"]}
            state["status"] = "accepted" if op == "accept" else "returned"
        elif op == "grant":
            require(state.get("status") == "accepted" and req["revision"] == state["revision"],
                    "Accepted offer required")
            require(req["methods"] and set(req["methods"]) <= {"primary", "alternative"},
                    "Methods must be declared in the plan")
            state.update(status="active", mode="A", methods=req["methods"], method=req["methods"][0],
                         expires=req["expires"], project=sched.project.spec.sha256,
                         grant=canonical_sha256([req, now().isoformat()]))
            if req.get("autonomy"):
                require(actor == "user", "Explicit user mandate required for autonomy")
                mandate = req["autonomy"]
                require(mandate.get("targets") and mandate.get("report_to") and
                        mandate["actions"] == ["delegate"], "Explicit local delegation mandate required")
                state.update(mode="C", autonomy=mandate)
            validate(sched, state)
        elif op == "retire_run":
            current = sched.load_state()
            run = req["run_id"]
            pending = current.get("pending_run_ids", [])
            prior = state.get("settlements", {}).get(run)
            if prior:
                require(prior == canonical_sha256(req), "Conflicting retirement")
                if run not in pending:
                    return state
            require(state.get("status") == "revoked" and run in pending and req.get("reason")
                    and (run in state.get("late", {}) or req.get("external_receipt")),
                    "Resolve the revoked run using observed evidence first")
            require(not any(row.get("run_id") == run for row in sched.bb.read_decisions()),
                    "Run already has a decision")
            from .checkpoints import _money
            charge = _money(req["spent"])
            charges = [r for r in sched.project._read_jsonl(sched.project.budget_ledger_path)
                       if r["run_id"] == run]
            if not charges:
                sched.project.record_spend(run_id=run, persona="retired", provider="host",
                                           cost_usd=charge, category="retired_run")
            else:
                require(len(charges) == 1 and charges[0]["cost_usd"] == charge, "Conflicting retirement")
            if not prior:
                state.setdefault("retired", []).append(run)
                state.setdefault("settlements", {})[run] = canonical_sha256(req)
                save(sched, state, req)
            pending.remove(run)
            current.get("decision_evidence", {}).pop(run, None)
            current.update(pending_run_ids=pending, pending_run_id=pending[0] if pending else None,
                           status="RUNNING" if pending else "IDLE")
            sched._save_state(current)
            return state
        elif op == "reconcile":
            from .checkpoints import _money, _settle
            job = state["jobs"][req["key"]]
            if job.get("settlement"):
                require(job["settlement"] == canonical_sha256(req), "Conflicting settlement")
                return state
            receipt = req.get("external_receipt")
            require(job.get("reserved") and req.get("reason") and isinstance(receipt, str) and receipt.strip(),
                    "Operator must reconcile the original external request")
            outcome = req.get("outcome", "reconciled")
            require(outcome in ("cancelled", "reconciled"), "Unknown settlement outcome")
            if outcome == "cancelled":
                require(job["action"] == "reserve" and _money(req.get("spent")) == 0,
                        "Cancellation requires a zero-charge external reservation")
            _settle(sched.project, req["key"], job, req, reconcile=True)
            job.update(reserved=False, status=outcome)
            if "overrun_usd" in job:
                state["hold"] = "BUDGET_BREACH"
            elif job["action"] == "reserve" and state.get("hold") != "BUDGET_BREACH":
                state["hold"] = None
        elif op in ("revoke", "close"):
            require(state and req.get("reason"), "Record a reason")
            state.update(status="revoked" if op == "revoke" else "closed",
                         outcome=reconcile(sched)["acceptance"], expenses=sched.project.budget_summary())
        elif op == "preference":
            require(state, "Offer a plan first")
            state["preferences"].append(req["entry"])
            state["profile"] = human_profile(state["preferences"], sched.project.spec.project_id)
        elif op == "suggest":
            require(actor in sched.project.spec.assignments.values() and req.get("reason"), "Unknown contributor")
            state.setdefault("suggestions", []).append(req["reason"])
        else:
            validate(sched, state)
            require(state.get("hold") != "BUDGET_BREACH", "Budget breach requires new authorization")
            if op in ("propose", "trial", "evaluate", "withdraw", "promote", "pin", "retire"):
                from .lessons import change
                change(sched, state, req, operator)
            elif op == "repair":
                require(actor == state["leader"] and req.get("reason"), "Leader and reason required")
                report = reconcile(sched)
                require(not report["issues"] and not sched.load_state().get("pending_run_ids")
                        and any(d["status"] in ("rejected", "stale", "missing_evidence") for d in report["duties"]),
                        "Repair needs a specific failure and no outstanding requests")
                plan = json.loads((sched.project.team_dir / "workflow-proposal.json").read_text())
                require(state.get("attempt", 1) < plan["round_limit"], "Repair limit reached")
                start = next((i for i, d in enumerate(report["duties"])
                              if sched.personas[d["role"]].tools["mode"] == "workspace_write"), None)
                require(start is not None and all(d["status"] == "executed" for d in report["duties"][:start]),
                        "Intake changed, return to Organizer")
                state.setdefault("superseded", []).extend(
                    d["run_id"] for d in report["duties"][start:] if "run_id" in d)
                state["attempt"] = state.get("attempt", 1) + 1
            elif op == "switch":
                require(actor == state["leader"] and req.get("reason"), "Leader and reason required")
                require(req["method"] in state["methods"], "Method outside mandate")
                state["method"] = req["method"]
            else:
                from .checkpoints import update
                update(sched, state, req)
        save(sched, state, req)
        return state


def record_use(sched, bundle):
    state = read(sched)
    for key in bundle["lesson_versions"]:
        state["lessons"][key]["uses"] += 1
    save(sched, state, {"action": "apply", "run_id": bundle["run_id"],
                        "actor": bundle["person_id"], "versions": bundle["lesson_versions"]})


def quarantine_late(sched, packet, response):
    """Retain evidence of a response after revocation without entering the decision ledger."""
    state = read(sched)
    run = packet["run_id"]
    if (state.get("status") == "revoked" and packet.get("delegation") == state.get("grant")
            and run in sched.load_state().get("pending_run_ids", [])):
        sha = canonical_sha256(response)
        folder = sched.project.team_dir / "late"
        folder.mkdir(mode=0o700, exist_ok=True)
        require(not folder.is_symlink() and folder.resolve() == folder, "Invalid quarantine directory")
        directory = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            name = sha + ".json"
            try:
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             mode=0o600, dir_fd=directory)
            except FileExistsError:
                with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)) as file:
                    require(canonical_sha256(json.load(file)) == sha, "Quarantine record changed")
            else:
                with os.fdopen(fd, "w", encoding="utf-8") as file:
                    json.dump(response, file, ensure_ascii=False, allow_nan=False)
        finally:
            os.close(directory)
        state.setdefault("late", {})[run] = {"accepted": False, "digest": sha}
        save(sched, state, {"action": "quarantine", "run_id": run, "digest": sha})
        raise ValueError("Revoked dispatch, result quarantined for reconciliation")
