"""Showcase 04: Longitudinal GrowthDirector Evolution + Privacy Firewall + Verifiable ERC Phase 1 Receipts.

Demonstrates:
  - Recording a real-world failure Outcome receipt (`porg evolve outcome`).
  - Background `GrowthDirector.reflect()` attributing Prediction vs Reality and upgrading Person FTS5 memory.
  - Fail-Closed Privacy Firewall + offline verifiable ERC-8434 AID & ERC-8414/8471 Task Receipts.
"""

project = Project(
    "Demonstrate cross-run GrowthDirector memory evolution and verifiable ERC-8414 task receipts",
    project_id="showcase-04-growth-and-erc",
    domain="software-dev",
    budget_usd=5.0,
    acceptance_criteria=[
        "Real-world failure Outcome generates an attributed anti_pattern card proposal on rev_code.",
        "Approving the proposal makes the new lesson immediately searchable via FTS5.",
        "ERC-8434 AID and ERC-8414 Task Receipt pass offline integrity verification and Privacy Firewall.",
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

patch_slot = Slot("candidate_patch", "changes.diff", write=[builder], read=[advisor, critic])
gate_slot = Slot("gate_report", "out/gate_report.json", read=[builder, advisor, critic], format="json")

verify_gate = Gate("verify_gate", cmd="python3 -c 'print(\"ok\")'", output_slot=gate_slot, timeout_sec=30)

workflow = Loop(
    name="growth_erc_cycle",
    max_rounds=2,
    human_gate=["APPROVE_MERGE"],
    stop_on=["APPROVE_MERGE"],
    steps=[
        builder.handoff(reads=[patch_slot], must_modify=[patch_slot]),
        verify_gate.check(),
        critic.blind_review(reads=[patch_slot, gate_slot]),
        advisor.verdict(reads=[patch_slot, gate_slot, "decisions"]),
    ],
)
