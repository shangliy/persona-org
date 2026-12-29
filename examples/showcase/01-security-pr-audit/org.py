"""Showcase 01: Software Security & Bug-Fix Audit (Blind Isolation + Deterministic pytest Gate).

Demonstrates:
  - Physical blind isolation (`blind_hidden=True` hides `solver_notes.md` from `rev_code`).
  - Native deterministic `Gate(...)` executing real `pytest` against `app/auth.py`.
  - Evidence-anchored blind review (`validators=["evidence_anchor_required"]`).
"""

project = Project(
    "Fix silent-allow fallback and missing expiry check in token auth service",
    project_id="showcase-01-security-pr-audit",
    domain="software-dev",
    budget_usd=10.0,
    acceptance_criteria=[
        "Malformed tokens are rejected fail-closed (never return True on exception).",
        "Expired tokens (exp <= now) are rejected with deterministic unit tests.",
        "Signature comparison uses constant-time hmac.compare_digest.",
        "Deterministic security_pytest_gate passes 100% and blind critic signs off with 0 P0 defects.",
    ],
)

builder = Person.use("eng_dev", Persona.engineer, write=True)
critic = Person.use(
    "rev_code",
    Persona.blind_reviewer,
    blind=True,
    distinct_from=[builder],
    validators=["evidence_anchor_required"],
)
advisor = Person.use("arch_dev", Persona.architect, distinct_from=[builder])

code_slot = Slot("auth_module", "app/auth.py", write=[builder], read=[advisor, critic])
gate_slot = Slot("gate_report", "out/gate_report.json", read=[builder, advisor, critic], format="json")
notes_slot = Slot("solver_notes", "solver_notes.md", write=[builder], read=[advisor], blind_hidden=True)

security_pytest_gate = Gate(
    "security_pytest_gate",
    cmd="python3 -m pytest -q tests/test_auth.py",
    require_diff_changed_slot=code_slot,
    output_slot=gate_slot,
    timeout_sec=60,
)

workflow = Loop(
    name="security_pr_audit_cycle",
    max_rounds=3,
    human_gate=["APPROVE_MERGE"],
    stop_on=["APPROVE_MERGE"],
    steps=[
        builder.handoff(reads=[code_slot, notes_slot], must_modify=[code_slot, notes_slot]),
        security_pytest_gate.check(),
        critic.blind_review(reads=[code_slot, gate_slot]),
        advisor.verdict(reads=[code_slot, gate_slot, notes_slot, "decisions"]),
        builder.evidence_rebuttal(reads=[code_slot, gate_slot, notes_slot, "decisions"], must_modify=[code_slot]),
    ],
)
