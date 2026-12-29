"""Showcase 03: Developer GTM Launch Copy & Anti-Hype Gate (Blind Skeptical Buyer + Deterministic Copy Gate).

Demonstrates:
  - `persona-org` works beyond code: same ~25-line DSL governs marketing & launch copy.
  - Blind `skeptical_buyer` audits copy cold without internal hype notes (`blind_hidden=True`).
  - Deterministic `copy_quality_gate` blocks AI-slop clichés, long Show HN titles, emojis, and placeholder URLs.
"""

project = Project(
    "Rewrite AI-slop developer tool launch pack into an evidence-backed Show HN and README hero",
    project_id="showcase-03-gtm-launch-copy",
    domain="gtm-brand",
    budget_usd=10.0,
    acceptance_criteria=[
        "Zero AI-slop clichés (revolutionary, game-changing, seamless, next-gen, unleash).",
        "Show HN title <= 80 chars with zero emojis.",
        "Zero placeholder URLs (example.com, TODO, YOUR_LINK) and includes a runnable install block + numeric proof.",
        "Deterministic copy_quality_gate passes 100% and blind skeptical_buyer approves.",
    ],
)

operator = Person.use("gtm_ops", Persona.gtm_operator, write=True)
strategist = Person.use("brand_strat", Persona.brand_strategist, distinct_from=[operator])
buyer = Person.use(
    "skeptic_buyer",
    Persona.skeptical_buyer,
    role_type="referee",
    blind=True,
    distinct_from=[operator],
    validators=["evidence_anchor_required"],
)

copy_slot = Slot("launch_pack", "copy/launch_pack.md", write=[operator], read=[strategist, buyer])
gate_slot = Slot("copy_gate_report", "out/copy_gate.json", read=[operator, strategist, buyer], format="json")
notes_slot = Slot("gtm_notes", "gtm_notes.md", write=[operator, strategist], read=[operator, strategist], blind_hidden=True)

copy_quality_gate = Gate(
    "copy_quality_gate",
    cmd="python3 gates/copy_quality_gate.py --input copy/launch_pack.md --out out/copy_gate.json",
    output_slot=gate_slot,
    timeout_sec=60,
)

workflow = Loop(
    name="gtm_launch_copy_cycle",
    max_rounds=3,
    human_gate=["READY_TO_PUBLISH"],
    stop_on=["READY_TO_PUBLISH"],
    steps=[
        strategist.verdict(reads=[copy_slot, gate_slot, notes_slot, "decisions"]),
        operator.evidence_rebuttal(reads=[copy_slot, gate_slot, notes_slot, "decisions"], must_modify=[copy_slot]),
        copy_quality_gate.check(),
        buyer.blind_review(reads=[copy_slot, gate_slot]),
    ],
)
