from datetime import datetime, timedelta, timezone

import pytest

from persona_org.project import BudgetExceededError
from test_organization import call, handover, plan, project, scheduler


@pytest.fixture
def active(project):
    plan(project)
    sched = scheduler(project)
    sched.project.set_goal_status("active")
    handover(sched)
    return sched


def step(sched, action, **fields):
    return call(sched, action, reason="new observation", **fields)


def test_wait_idempotency_revocation_and_restart(active):
    initial = active.project.budget_summary()["iterations"]
    assert initial == 3
    job = dict(key="exp-17", amount=0, deliverable="run summary", deadline=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat())
    state = step(active, "reserve", **job)
    assert state["hold"] == "RECONCILE_REQUIRED"
    after = scheduler(active.workspace_root)
    assert step(after, "reserve", **job) == state
    with pytest.raises(ValueError):
        step(after, "reserve", **dict(job, deliverable="different"))
    step(after, "observe", key="exp-17", remote_id="17", progress="epoch-1")
    assert step(after, "observe", key="exp-17", remote_id="17", progress="epoch-2")["hold"] == "WAIT_EXTERNAL"
    with pytest.raises(ValueError):
        step(after, "observe", key="exp-17", remote_id="99", progress="epoch-3")
    result = dict(key="exp-17", remote_id="17", artifact="a"*64, spent=0)
    final = step(after, "complete", **result)
    assert not final["hold"]
    assert step(after, "complete", **result) == final
    assert after.project.budget_summary()["iterations"] == initial + 1
    with pytest.raises(BudgetExceededError):
        step(after, "reserve", **dict(job, key="exp-18", amount=0.10))
    call(after, "revoke", "user", reason="stop")
    with pytest.raises(ValueError):
        step(after, "reserve", **dict(job, key="exp-19"))


def test_challenge_is_bounded(active):
    fields = dict(evidence="b"*64, next_check="Check another path", blocker="stalled")
    for _ in range(3):
        state = step(active, "checkpoint", **fields)
    assert state["hold"] == "CHALLENGE"
    with pytest.raises(ValueError):
        call(active, "challenge", "p_engineer", evidence="c"*64, reason="new sample")
    call(active, "challenge", "p_blind_reviewer", evidence="c"*64, reason="external negative control")
    for _ in range(2):
        state = step(active, "checkpoint", **fields)
    assert state["hold"] == "ESCALATE"


def test_team_ticket_and_dependency_scope(project):
    plan(project)
    sched = scheduler(project)
    sched.project.set_goal_status("active")
    handover(sched, autonomy={"targets":["lab"], "actions":["delegate"], "report_to":"user"})
    base = dict(target="lab", amount=0, deadline=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(), scope=["diff"], reviewer="p_scout",
                deliverable="observations", version="a"*64)
    def open_ticket(key, **kw):
        step(sched, "delegate", key=key, **base, **kw)
        call(sched, "delivered", "lab", key=key, receipt="d"*64)
        call(sched, "take", "lab", key=key)
        call(sched, "submit", "lab", key=key, artifact="e"*64, spent=0)
        with pytest.raises(ValueError):
            call(sched, "verify", "lab", key=key, reason="self", artifact="e"*64)
        call(sched, "verify", "p_scout", key=key, reason="cross-check seed",
             artifact="e"*64, counterexample="invalid seed")
    open_ticket("research")
    open_ticket("paper", depends=["research"])
    open_ticket("gtm", depends=["paper"])
    open_ticket("install")
    state = step(sched, "invalidate", key="research")
    assert {k for k,v in state["jobs"].items() if v["status"]=="invalid"} == {"research","paper","gtm"}
    assert state["jobs"]["install"]["status"] == "verified"


def test_replaced_ticket_preserves_history_and_needs_own_verification(project):
    plan(project)
    sched = scheduler(project)
    sched.project.set_goal_status("active")
    handover(sched, autonomy={"targets":["lab"], "actions":["delegate"], "report_to":"user"})
    base = dict(target="lab", amount=0, deadline=(datetime.now(timezone.utc) + timedelta(minutes=6)).isoformat(),
                scope=["diff"], reviewer="p_scout", deliverable="observations", version="a"*64)
    step(sched, "delegate", key="old", **base)
    call(sched, "delivered", "lab", key="old", receipt="b"*64)
    call(sched, "return_ticket", "lab", key="old", reason="missing seeds")
    step(sched, "delegate", key="new", replaces="old", **dict(base, version="c"*64))
    call(sched, "delivered", "lab", key="new", receipt="d"*64)
    call(sched, "take", "lab", key="new")
    state = call(sched, "submit", "lab", key="new", artifact="e"*64, spent=0)
    assert "superseded_by" not in state["jobs"]["old"]
    state = call(sched, "verify", "p_scout", key="new", reason="checked", artifact="e"*64,
                 counterexample="wrong seed")
    assert state["jobs"]["old"]["superseded_by"] == "new"
    assert state["jobs"]["old"]["status"] == "returned"
    with pytest.raises(ValueError, match="replacement"):
        step(sched, "delegate", key="third", replaces="old", **dict(base, version="f"*64))


def test_operator_records_actual_overrun_once_without_authorizing_more_work(active, monkeypatch):
    from persona_org.dx import compute_next_action
    from persona_org import organization
    key = "exp-17"
    step(active, "reserve", key=key, amount=0, deliverable="run summary",
         deadline=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat())
    actual = dict(key=key, artifact="a"*64, spent=0.10)
    with pytest.raises(ValueError, match="exceeds"):
        step(active, "complete", remote_id="17", **actual)
    with pytest.raises(ValueError):
        call(active, "reconcile", "user", reason="spent", **actual)
    receipt = dict(**actual, reason="vendor invoice after timeout", external_receipt="vendor-17")
    with pytest.raises(ValueError):
        call(active, "reconcile", "p_architect", **receipt)
    with monkeypatch.context() as patch:
        def interrupt(*args):
            raise OSError("interrupt after recording spend")
        patch.setattr(organization, "save", interrupt)
        with pytest.raises(OSError, match="interrupt"):
            call(active, "reconcile", "user", **receipt)
    restored = scheduler(active.workspace_root)
    with pytest.raises(ValueError):
        call(restored, "reconcile", "user", **dict(receipt, external_receipt="other"))
    state = call(restored, "reconcile", "user", **receipt)
    assert not state["jobs"][key]["reserved"]
    assert state["jobs"][key]["overrun_usd"] == 0.10
    assert compute_next_action(restored)["action"] == "BUDGET_BREACH"
    assert call(restored, "reconcile", "user", **receipt) == state
    with pytest.raises(ValueError):
        call(restored, "reconcile", "user", **dict(receipt, spent=0.20))
    assert restored.project.budget_summary()["spent_usd"] == 0.10
    assert restored.project.budget_summary()["iterations"] == 4
    with pytest.raises((ValueError, BudgetExceededError)):
        step(restored, "reserve", key="fresh", amount=0, deliverable="anything",
             deadline=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat())
