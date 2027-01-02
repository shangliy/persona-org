"""Versioned advisory methods. No lesson grants a permission or changes a rubric."""
import json

from .consolidation import _encode, _transaction
from .coverage import eligible_provider, reconcile
from .organization import require
from .spec import canonical_sha256, check_answer_guard


def _targets(sched, state, role):
    person = sched.project.spec.assignments[role]
    skills = set(sched.personas[role].skills) | set(sched.people.require(person).spec.skills)
    return {("Person", person), ("Team", sched.team.name), ("Workflow", state["route"]),
            *(("Skill", key) for key in skills)}


def relevant(sched, state, role):
    if sched.personas[role].context_contract["anonymize_sources"]:
        return {}
    targets = _targets(sched, state, role)
    return {key: item["rule"] for key, item in state.get("lessons", {}).items()
            if item["status"] in ("trial", "pinned") and (item["component"], item["target"]) in targets
            and item["uses"] < item["review_after"]}


def _registry(db):
    db.execute("""CREATE TABLE IF NOT EXISTS methods
                  (version TEXT PRIMARY KEY, body TEXT, retired TEXT)""")


def _import(state, req, db):
    row = db.execute("SELECT body FROM methods WHERE version=? AND retired IS NULL",
                     (req["proposal"],)).fetchone()
    require(row, "Unknown or retired version")
    item = json.loads(row[0])
    active = state["lessons"]
    conflicts = [key for key, v in active.items() if v["status"] in ("trial", "pinned") and
                 (v["component"], v["target"]) == (item["component"], item["target"])]
    require(set(req.get("replace", [])) == set(conflicts), "Resolve local changes explicitly")
    for key in conflicts:
        active[key]["status"] = "superseded"
    active[req["proposal"]] = dict(item, status="pinned", uses=0, replaces=conflicts)


def change(sched, state, req, operator):
    op, actor = req["action"], req["actor"]
    lessons = state.setdefault("lessons", {})
    assignments = sched.project.spec.assignments
    if op == "propose":
        allowed = {"action", "actor", "component", "target", "rule", "expected", "counterexample",
                   "source_run", "review_after"}
        require(set(req) == allowed, "Unexpected or missing proposal field")
        require(actor in assignments.values(), "Only assigned people may propose")
        require(any((req["component"], req["target"]) in _targets(sched, state, r) for r in assignments),
                "Unknown component")
        require(req.get("expected") and req.get("counterexample") and req.get("rule")
                and not check_answer_guard(req["rule"]) and 0 < req["review_after"] <= 100,
                "Bound the method and supply an expected effect and counterexample")
        report = reconcile(sched)
        require(not report["issues"] and any(d.get("run_id") == req["source_run"] and
                d["status"] in ("executed", "rejected") for d in report["duties"]),
                "Verified source decision required")
        item = {**req, "revision": state["revision"], "origin": sched.project.spec.project_id}
        key = canonical_sha256(item)
        lessons.setdefault(key, dict(item, status="proposed", uses=0))
        return
    key = req["proposal"]
    require(req.get("reason"), "Decision reason required")
    if op in ("pin", "promote", "retire"):
        require(operator and actor in ("operator", "user"), "Upstream operator approval required")
        with _transaction() as db:
            _registry(db)
            if op == "pin":
                _import(state, req, db)
                return
            item = lessons[key]
            if op == "retire":
                require(item.get("published"), "Unknown publication")
                db.execute("UPDATE methods SET retired=? WHERE version=?", (req["reason"], key))
                item["status"] = "withdrawn"
                return
            require(item["status"] == "trial" and item["uses"] and item.get("evaluation"),
                    "Trial and independent evaluation required")
            # The upstream registry contains no source payloads, private memories or project IDs.
            public = {k: item[k] for k in ("component", "target", "rule", "review_after")}
            db.execute("INSERT INTO methods VALUES (?,?,NULL)", (key, _encode(public)))
            item["published"] = True
        return
    item = lessons[key]
    if op == "evaluate":
        require(item["status"] == "trial" and actor not in (item["actor"], state["leader"]) and
                actor in {p for r, p in assignments.items() if sched.personas[r].tools["mode"] == "read_only"
                          and sched.personas[r].context_contract["anonymize_sources"]}, "Independent reviewer required")
        verdict = next((row for row in sched.bb.read_decisions() if row.get("run_id") == req["review_run"]
                        and row.get("person_id") == actor and row.get("verdict") in ("APPROVE", "PASS")), None)
        report = reconcile(sched)
        require(verdict and key == verdict["payload"].get("proposal_sha256") and not report["issues"] and
                eligible_provider(verdict.get("provider")) and not verdict.get("heterogeneity_waived")
                and any(d.get("run_id") == req["review_run"] and d["status"] == "executed"
                        for d in report["duties"]), "No independent review of this version")
        pairs = verdict["payload"]["pairs"]
        require(isinstance(pairs, list) and len({p["case"] for p in pairs}) == len(pairs) and
                any(p["after"] > p["before"] for p in pairs) and
                all(p["held_out"] is True and p["same_budget"] is True and p["same_model"] is True
                    and p["after"] >= p["before"] for p in pairs), "Unverified gain or regression")
        item["evaluation"] = verdict["decision_id"]
        return
    require(actor == state["leader"], "Leader decision required")
    if op == "trial":
        require(item["status"] == "proposed" and actor != item["actor"], "Separate proposal and trial")
        item["status"] = "trial"
    elif op == "withdraw":
        item["status"] = "withdrawn"
    else:
        raise ValueError("Unknown lesson transition")
