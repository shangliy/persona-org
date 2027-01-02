from datetime import datetime, timedelta, timezone
import json

import pytest
import yaml

from persona_org import PeopleRegistry
from test_delivery_coverage import plan, project, scheduler, ROLES, deliver


def deadline():
    return (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()


def call(sched, action, actor="p_architect", **kwargs):
    from persona_org.organization import govern
    return govern(sched, {"action": action, "actor": actor, **kwargs}, operator=actor == "user")


def handover(sched, **fields):
    from persona_org.coverage import reconcile
    if not sched.bb.read_decisions():
        for role in ROLES[:3]:
            deliver(sched, role)
    revision = reconcile(sched)["revision"]
    call(sched, "offer", "p_principal_architect", revision=revision, leader="p_architect",
         unknowns=["transfer"], reason="Eight separate responsibilities")
    call(sched, "accept", revision=revision, reason="Sufficient scope")
    return call(sched, "grant", "user", revision=revision, expires=deadline(),
                methods=["primary", "alternative"], **fields)


def test_specialist_selection(project):
    PeopleRegistry().create("verified", persona="scout", skills=["veriloop-evidence"])
    team = plan(project)
    assert team["workflow"]["stages"][-1]["owners"]["scout"] == "verified"
    assert any(c["matched"] == ["veriloop-evidence"] for c in team["workflow"]["capabilities"])


def test_decline_revoke_and_drift(project):
    from persona_org.coverage import reconcile
    from persona_org.organization import govern
    plan(project)
    sched = scheduler(project)
    for role in ROLES[:3]:
        deliver(sched, role)
    rev = reconcile(sched)["revision"]
    call(sched, "offer", "p_principal_architect", revision=rev, leader="p_architect",
         unknowns=[], reason="check")
    with pytest.raises(ValueError):
        call(sched, "accept", "p_engineer", revision=rev, reason="mine")
    with pytest.raises(ValueError, match="suggestions"):
        call(sched, "return", revision=rev, reason="No assurance")
    assert call(sched, "status")["status"] == "offered"
    steps = ["Add an independent reviewer to the delivery plan."]
    call(sched, "return", revision=rev, reason="No independent assurance", suggestions=steps)
    assert call(sched, "status")["feedback"]["suggestions"] == steps
    with pytest.raises(ValueError):
        deliver(sched, ROLES[0])
    sched.project.set_goal_status("active")
    handover(sched)
    with pytest.raises(ValueError):
        govern(sched, {"action": "grant", "actor": "user", "revision": rev})
    with pytest.raises(ValueError):
        call(sched, "switch", "p_principal_architect", method="alternative", reason="take over")
    with pytest.raises(ValueError):
        call(sched, "switch", method="publish", reason="not allowed")
    call(sched, "switch", method="alternative", reason="test independent path")
    deliver(sched, "engineer")
    path = project / "PROJECT.yaml"
    raw = yaml.safe_load(path.read_text())
    raw["budget"]["max_total_usd"] = 12
    path.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="changed"):
        deliver(sched, ROLES[1])
    call(sched, "revoke", "user", reason="cancel")
    assert call(sched, "status")["status"] == "revoked"
    with pytest.raises(ValueError):
        deliver(sched, ROLES[1])


def test_preferences_do_not_grant_authority(project):
    from persona_org.organization import human_profile
    entries = [dict(key="art", scope="*", value="pixel", source="explicit", evidence="user turn 3"),
               dict(key="art", scope="sample", value="flat", source="observed", evidence="demo")]
    assert human_profile(entries, "sample")["resolved"]["art"] == "pixel"
    assert human_profile(entries, "sample", {"art": "new"})["resolved"]["art"] == "new"
    entries.append(dict(entries[0], value="flat"))
    assert "art" in human_profile(entries, "sample")["conflicts"]
    entries[-1]["withdrawn"] = True
    assert human_profile(entries, "sample")["resolved"]["art"] == "pixel"
    with pytest.raises(ValueError):
        human_profile([dict(entries[0], key="grant")], "sample")


def test_repair_preserves_veto_and_rechecks_dependents(project):
    from persona_org.coverage import reconcile
    from persona_org.dx import compute_next_action
    plan(project)
    sched = scheduler(project)
    sched.project.set_goal_status("active")
    handover(sched)
    (project / "changes.diff").write_text("plan")
    for role in ROLES[3:5]:
        deliver(sched, role)
    packet = sched.prepare_step("dev_cycle", persona_name="blind_reviewer",
                                protocol="BLIND_REVIEW", task_prompt="Test changes")
    sched.ingest_response(packet["run_id"], dict(verdict="REQUEST_CHANGES", severity="high",
                          findings=["negative control missing"], required_fixes=["Add a duplicate submission check."],
                          rationale="The patch does not test duplicate work.",
                          verified_defects=[dict(requirement="Settle only once", slot="diff",
                                                 quote="implemented with regression test", counterexample="Submit the same job twice.")]),
                          model_family="qwen", provider_name="fixture")
    assert reconcile(sched)["acceptance"] == "rejected"
    assert compute_next_action(sched)["action"] == "REPAIR_REQUIRED"
    with pytest.raises(ValueError):
        deliver(sched, "dx_product_critic")
    call(sched, "repair", reason="add control")
    assert compute_next_action(sched)["persona"] == "engineer"
    assert len(sched.bb.read_decisions()) == 6
    assert reconcile(sched)["superseded"][-1] == packet["run_id"]
    assert reconcile(sched)["acceptance"] == "unverified"


def test_organizer_packet_includes_original_delivery_goal(project):
    from test_delivery_coverage import GOAL
    plan(project)
    sched = scheduler(project)
    packet = sched.prepare_step("dev_cycle", task_prompt="Review readiness",
                                persona_name=ROLES[0], protocol="HANDOFF")
    assert packet["anonymized"]
    assert GOAL in (project / ".team/bundles" / packet["run_id"] / "prompt.md").read_text()


def test_revocation_does_not_lose_outstanding_work(project):
    from datetime import timedelta
    plan(project)
    sched = scheduler(project)
    sched.project.set_goal_status("active")
    handover(sched)
    call(sched, "reserve", key="remote", reason="collect data", amount=0, deliverable="result",
         deadline=(datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat())
    call(sched, "revoke", "user", reason="stop")
    with pytest.raises(ValueError):
        call(sched, "complete", key="remote", spent=0, remote_id="id", artifact="e"*64)
    closed = call(sched, "reconcile", "user", key="remote", reason="receipt found", spent=0,
                  artifact="e"*64, external_receipt="record-1")
    assert closed["status"] == "revoked"
    assert not closed["jobs"]["remote"]["reserved"]


def test_no_second_organizer_dispatch_after_grant_and_retire_late_result(project):
    from persona_org.dx import compute_next_action
    from persona_org.coverage import reconcile
    plan(project)
    sched = scheduler(project)
    sched.project.set_goal_status("active")
    handover(sched)
    assert compute_next_action(sched)["persona"] == "engineer"
    packet = sched.prepare_step("dev_cycle", persona_name="engineer", protocol="EVIDENCE_REBUTTAL",
                                task_prompt="test interrupted dispatch")
    run = packet["run_id"]
    call(sched, "revoke", "user", reason="pause")
    sched = scheduler(project)
    with pytest.raises(ValueError):
        sched.ingest_response(run, {"verdict":"PATCH_READY"}, model_family="openai")
    assert call(sched, "status")["late"][run]["accepted"] is False
    call(sched, "retire_run", "user", run_id=run, reason="checked no write", spent=0)
    assert not sched.load_state()["pending_run_ids"]
    assert not any(row.get("run_id") == run for row in sched.bb.read_decisions())
    handover(sched)
    assert compute_next_action(sched)["persona"] == "engineer"
    assert reconcile(sched)["duties"][3]["status"] == "planned"
    with pytest.raises(ValueError):
        sched.ingest_response(run, {"verdict":"PATCH_READY"}, model_family="openai")


def test_operator_settlement_with_no_response_retries_once(project):
    plan(project)
    raw = yaml.safe_load((project/"PROJECT.yaml").read_text())
    raw["budget"]["max_total_usd"] = 1
    (project/"PROJECT.yaml").write_text(yaml.safe_dump(raw, sort_keys=False))
    plan(project)
    sched = scheduler(project)
    sched.project.set_goal_status("active")
    handover(sched)
    run = sched.prepare_step("dev_cycle", persona_name="engineer", protocol="EVIDENCE_REBUTTAL",
                             task_prompt="interrupted")["run_id"]
    call(sched, "revoke", "user", reason="cancel")
    args = dict(run_id=run, reason="recorded incurred spend", spent=0.125)
    with pytest.raises(ValueError):
        call(scheduler(project), "retire_run", "user", **args)
    args.update(external_receipt="provider-42")
    call(scheduler(project), "retire_run", "user", **args)
    call(scheduler(project), "retire_run", "user", **args)
    ledger = [json.loads(l) for l in sched.project.budget_ledger_path.read_text().splitlines()]
    assert [r["cost_usd"] for r in ledger if r["run_id"] == run] == [0.125]
    with pytest.raises(ValueError):
        call(scheduler(project), "retire_run", "user", **dict(args, spent=0.25))


def test_quarantine_requires_private_project_directory(project):
    plan(project)
    sched = scheduler(project)
    sched.project.set_goal_status("active")
    handover(sched)
    run = sched.prepare_step("dev_cycle", persona_name="engineer", protocol="EVIDENCE_REBUTTAL",
                             task_prompt="interrupted")["run_id"]
    call(sched, "revoke", "user", reason="cancel")
    elsewhere = project.parent/"other-folder"
    elsewhere.mkdir()
    (project/".team/late").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(ValueError):
        sched.ingest_response(run, {"verdict":"PATCH_READY"}, model_family="openai")
    assert not list(elsewhere.iterdir())


def test_engineer_sees_disputed_preference_key_without_values(project):
    from pathlib import Path

    plan(project)
    sched = scheduler(project)
    sched.project.set_goal_status("active")
    handover(sched)
    for value in ("private-a", "private-b"):
        call(sched, "preference", "user", entry=dict(key="art", scope="*", value=value,
                                                    source="explicit", evidence="user input"))
    step = next(row for row in sched.team.task_routes["dev_cycle"]["steps"] if row["persona"] == "engineer")
    packet = sched.prepare_step("dev_cycle", persona_name="engineer",
                                protocol=step["protocol"], task_prompt="Implement")
    prompt = Path(packet["prompt_path"]).read_text()
    assert "Unresolved preferences: art" in prompt
    assert "private-a" not in prompt and "private-b" not in prompt
