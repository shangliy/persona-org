"""Showcase 02: Academic Paper Claim-to-Table Forensics (Parallel Dual Blind Review + Deterministic Forensics Gate).

Demonstrates:
  - Parallel dual blind critics (`Parallel(rigor_referee.blind_review, reader_critic.blind_review)`).
  - Static parallel race verification by `org_dsl.py`.
  - Deterministic claim-vs-raw-log Gate catching exaggerated abstract numbers, missing CIs, and unresolved TODOs.
"""

project = Project(
    "Audit and repair claim-to-table discrepancies in ML paper draft before submission",
    project_id="showcase-02-paper-claim-forensics",
    domain="research-paper",
    budget_usd=10.0,
    acceptance_criteria=[
        "Abstract headline delta matches raw eval_logs.json exactly (zero overclaiming).",
        "Confidence intervals and seed count are explicitly reported.",
        "Zero unresolved TODO/TBD/XX% placeholders remain and Limitations section is complete.",
        "Deterministic paper_forensics_gate passes 100% and both blind critics approve.",
    ],
)

author = Person.use("phd_author", Persona.phd_student, write=True)
chair = Person.use("prof_chair", Persona.professor, distinct_from=[author])
rigor_referee = Person.use(
    "prof_paper",
    Persona.reviewer,
    blind=True,
    distinct_from=[author],
    validators=["evidence_anchor_required"],
)
reader_critic = Person.use(
    "reader_cold",
    Persona.reader_critic,
    role_type="referee",
    blind=True,
    distinct_from=[author],
    validators=["evidence_anchor_required"],
)

draft_slot = Slot("manuscript", "paper/draft.md", write=[author], read=[chair, rigor_referee, reader_critic])
logs_slot = Slot("eval_logs", "data/eval_logs.json", read=[author, chair, rigor_referee], format="json")
gate_slot = Slot("forensics_report", "out/paper_gate.json", read=[author, chair, rigor_referee, reader_critic], format="json")
notes_slot = Slot("author_scratch", "author_notes.md", write=[author, chair], read=[author, chair], blind_hidden=True)

paper_forensics_gate = Gate(
    "paper_forensics_gate",
    cmd="python3 gates/paper_forensics_gate.py --draft paper/draft.md --logs data/eval_logs.json --out out/paper_gate.json",
    output_slot=gate_slot,
    timeout_sec=60,
)

workflow = Loop(
    name="paper_forensics_cycle",
    max_rounds=3,
    human_gate=["READY_TO_SUBMIT"],
    stop_on=["READY_TO_SUBMIT"],
    steps=[
        Parallel(
            rigor_referee.blind_review(reads=[draft_slot, logs_slot, gate_slot]),
            reader_critic.blind_review(reads=[draft_slot, gate_slot]),
        ),
        chair.verdict(reads=[draft_slot, logs_slot, gate_slot, notes_slot, "decisions"]),
        author.evidence_rebuttal(reads=[draft_slot, logs_slot, gate_slot, notes_slot, "decisions"], must_modify=[draft_slot]),
        paper_forensics_gate.check(),
    ],
)
