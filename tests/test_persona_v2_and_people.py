"""Comprehensive tests for Persona v2 (code validators, Answer-Guard, knowledge mounts) and first-class People (`person = new Persona()`)."""

from __future__ import annotations

import json
from pathlib import Path
import yaml
import pytest

from persona_org import (
    BudgetExceededError,
    PeopleRegistry,
    TaskScheduler,
    ValidatorViolationError,
    collect_board_data,
    load_persona,
    render_board_html,
    render_board_markdown,
    start_project,
)
from persona_org.cli import main as cli_main


def _write_v2_persona(path: Path, *, validators: list[str], extra_body: str = "", extra_yaml: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"""---
schema_version: 2
name: critic
description: Strict v2 critic persona with code-level validators.
role_type: referee
cognitive_profile:
  objective: minimize_false_accept
  error_aversion: prefer_false_positive_over_missed_flaw
  forbidden_behaviors:
    - Do not write full patch implementations for the builder.
budget_policy:
  max_cost_per_step_usd: 0.50
  max_output_tokens: 4000
  timeout_sec: 90
model_policy:
  preferred: pro
  allowed_families: [any]
  distinct_family_from: []
skills: []
tools:
  mode: read_only
  allow: [read_file]
  deny: [write_file, edit_file, run_command]
context_contract:
  reads_public: [spec]
  forbids: [decisions]
  anonymize_sources: true
  max_input_tokens: 32000
memory_policy:
  mode: stateless
  private_file: null
  max_entries: 0
  can_write_public: []
  update_gate: none
decision_contract:
  output_format: json
  verdicts: [APPROVE, REQUEST_CHANGES]
  required_fields: [verdict, findings, rationale]
  validators: {json.dumps(validators)}
  veto_power: true
{extra_yaml}---

# Persona: Strict v2 Critic

Audit `spec` rigorously and return valid JSON only.
{extra_body}
""",
        encoding="utf-8",
    )


def test_persona_v2_answer_guard_and_body_size_cap(tmp_path: Path) -> None:
    # Answer-Guard rejects hardcoded calendar dates in v2 generic Persona
    bad_date = tmp_path / "personas" / "critic" / "PERSONA.md"
    _write_v2_persona(bad_date, validators=["evidence_anchor_required"], extra_body="Remember 2026-12-25 bug #5165.")
    with pytest.raises(ValueError, match="Answer-Guard"):
        load_persona(bad_date, workspace_root=tmp_path)

    # Body size cap rejects >8KB prose bloat
    bloated = tmp_path / "personas2" / "critic" / "PERSONA.md"
    _write_v2_persona(bloated, validators=[], extra_body="A" * 9000)
    with pytest.raises(ValueError, match="MAX_PERSONA_BODY_BYTES"):
        load_persona(bloated, workspace_root=tmp_path)

    # Clean v2 Persona loads with cognitive_profile, budget_policy, validators
    good = tmp_path / "personas3" / "critic" / "PERSONA.md"
    _write_v2_persona(good, validators=["evidence_anchor_required", "epistemic_tags", "prose_anti_slop"])
    spec = load_persona(good, workspace_root=tmp_path)
    assert spec.schema_version == 2
    assert spec.cognitive_profile["objective"] == "minimize_false_accept"
    assert spec.budget_policy["max_cost_per_step_usd"] == 0.50
    assert spec.decision_contract["validators"] == ["evidence_anchor_required", "epistemic_tags", "prose_anti_slop"]


def test_persona_v2_code_validators_and_per_step_budget(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    _write_v2_persona(
        ws / "personas" / "critic" / "PERSONA.md",
        validators=["evidence_anchor_required", "epistemic_tags", "prose_anti_slop"],
    )
    team_dir = ws / "teams" / "audit"
    team_dir.mkdir(parents=True)
    (team_dir / "TEAM.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "name": "audit",
                "description": "v2 validator test team",
                "roster": ["critic"],
                "blackboard": {"state_dirname": ".team", "public_slots": {"spec": {"path": "SPEC.md"}}},
                "protocols": {"free_form_debate": False, "allowed": ["BLIND_REVIEW"]},
                "human_gates": {"advisor_verdicts_requiring_confirm": []},
                "circuit_breakers": {"max_rejected_rounds": 3, "on_trip_persona": "critic"},
                "task_routes": {"audit": {"steps": [{"persona": "critic", "protocol": "BLIND_REVIEW"}]}},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (ws / "SPEC.md").write_text("# Spec\nMust reject expired JWT tokens.\n", encoding="utf-8")

    sched = TaskScheduler(ws, workspace_root=ws)
    b = sched.prepare_step("audit", task_prompt="Audit SPEC.md")
    prompt_txt = Path(b["prompt_path"]).read_text(encoding="utf-8")
    assert "minimize_false_accept" in prompt_txt

    # 1. Fails evidence_anchor_required + epistemic_tags + prose_anti_slop
    with pytest.raises(ValidatorViolationError) as exc_info:
        sched.ingest_response(
            b["run_id"],
            {
                "verdict": "REQUEST_CHANGES",
                "findings": ["This looks wrong somehow"],
                "rationale": "这不是bug，而是设计问题，我们需要进行重构。",
            },
            model_family="anthropic",
        )
    msg = str(exc_info.value)
    assert "evidence_anchor_required" in msg
    assert "epistemic_tags" in msg
    assert "prose_anti_slop" in msg

    # 2. Fails per-step budget_policy.max_cost_per_step_usd (0.50)
    with pytest.raises(BudgetExceededError, match="max_cost_per_step_usd"):
        sched.ingest_response(
            b["run_id"],
            {
                "verdict": "REQUEST_CHANGES",
                "findings": ["[OBSERVED] `SPEC.md` L2 missing timeout threshold."],
                "rationale": "[OBSERVED] Spec omits explicit timeout bound.",
            },
            model_family="anthropic",
            cost_usd=0.75,
        )

    # 3. Passes cleanly when anchored, epistemically tagged, anti-slop clean, and within step budget
    ok = sched.ingest_response(
        b["run_id"],
        {
            "verdict": "REQUEST_CHANGES",
            "findings": [{"slot": "spec", "line": 2, "quote": "Must reject expired JWT tokens.", "note": "[OBSERVED] Missing clock-skew bound."}],
            "rationale": "[OBSERVED] `SPEC.md` L2 omits explicit clock-skew tolerance.",
            "suggestions": ["Specify the allowed clock skew and test the boundary."],
            "verified_defects": [dict(requirement="Define expiry precisely", slot="spec",
                                      quote="Must reject expired JWT tokens.",
                                      counterexample="[OBSERVED] Client and server clocks differ by one second.")],
        },
        model_family="anthropic",
        cost_usd=0.12,
    )
    assert ok["decision"]["verdict"] == "REQUEST_CHANGES"


def test_people_dual_scope_fts5_memory_blind_firewall_and_calibration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    fake_home = tmp_path / "global_porg_home"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(fake_home))

    # External Read-Only SecondBrain-style KB cards directory
    ext_kb = tmp_path / "secondbrain_cards"
    ext_kb.mkdir()
    (ext_kb / "anti-goodhart.md").write_text(
        "---\nid: anti-goodhart\ntitle: Anti-Goodhart Verification Rule\nstatus: active\nhelpful: 3\nunhelpful: 0\ntags: paper-audit, eval\n---\n\nAlways verify claims against raw logs rather than prose summaries.\n",
        encoding="utf-8",
    )

    # Create a project via start_project
    proj_dir = tmp_path / "sigir-project"
    start_project(
        "Write a SIGIR paper on verifiable retrieval-augmented decoding",
        dest=proj_dir,
        template="paper-iteration",
        auto_approve_criteria=False,
    )

    # 1. Create global Person instances (`person = new Persona()`)
    reg = PeopleRegistry(proj_dir)
    prof = reg.create(
        "prof_zhang",
        persona="professor",
        display_name="Prof. Zhang",
        provider="openai",
        traits=["Demand zero-GPU log verification before approving new runs."],
        knowledge_mounts=[{"path": str(ext_kb), "tags": ["paper-audit"], "read_only": True, "max_cards": 3}],
        scope="global",
    )
    rev = reg.create(
        "rev_strict",
        persona="reviewer",
        display_name="Dr. Strict",
        provider="anthropic",
        traits=["Zero tolerance for unverified claims."],
        scope="global",
    )

    # 2. Teach FTS5 memory cards + utility feedback + merge + eviction
    prof.add_card(
        card_id="check-raw-logs",
        title="Cross-check raw experiment logs",
        body="Inspect raw eval_report logs before accepting any reviewer claim about retrieval metrics.",
        kind="lesson",
        general=True,
        tags=["retrieval", "audit"],
        today="2026-12-01",
    )
    prof.add_card(
        card_id="bad-tip",
        title="Skip ablation verification",
        body="Skip verification of retrieval ablations to save time.",
        kind="anti_pattern",
        general=False,
        tags=["retrieval"],
        today="2026-10-01",
    )
    prof.record_card_use("check-raw-logs", helpful=True, today="2026-12-20")
    prof.record_card_use("bad-tip", helpful=False, today="2026-12-20")
    prof.record_card_use("bad-tip", helpful=False, today="2026-12-21")

    hits = prof.search_cards("retrieval verification", top_k=5)
    assert hits[0]["id"] == "check-raw-logs"  # utility boost puts helpful card first!

    evicted = prof.evict_cards(stale_days=30, apply=True, today="2026-12-25")
    assert any(c["id"] == "bad-tip" for c in evicted)
    assert all(c.id != "bad-tip" for c in prof.list_cards(include_inactive=False))

    # 3. Blind isolation firewall for referee Person:
    # Add BOTH a project-private card (general=False) and a general cross-project card (general=True)
    rev.add_card(
        card_id="secret-proj-note",
        title="Internal author note from current project",
        body="SECRET_PROJECT_HINT_XYZ do not leak to blind reviewer",
        kind="lesson",
        general=False,
        project_origin=proj_dir.name,
    )
    rev.add_card(
        card_id="general-rigor",
        title="Check confidence intervals on retrieval gains",
        body="Flag any retrieval claim lacking statistical significance or confidence bounds.",
        kind="skill",
        general=True,
        project_origin="other-past-project",
    )

    # 4. Dual-scope override test: creating a local `prof_zhang` overrides global in this project only
    local_prof = reg.create(
        "prof_zhang",
        persona="professor",
        display_name="Prof. Zhang (Local Override)",
        traits=["Local override trait for SIGIR deadline."],
        knowledge_mounts=[{"path": str(ext_kb), "tags": ["paper-audit"], "read_only": True, "max_cards": 3}],
        scope="local",
    )
    local_prof.add_card(
        card_id="sigir-log-check",
        title="Verify SIGIR retrieval tables against raw logs",
        body="Cross-check bold/underline marks in retrieval tables.",
        kind="lesson",
        general=False,
    )
    resolved_prof = reg.require("prof_zhang")
    assert resolved_prof.spec.scope == "local"
    assert resolved_prof.spec.display_name == "Prof. Zhang (Local Override)"

    # 5. Assign people to PROJECT.yaml via CLI and run full scheduler + calibration + board check
    rc1 = cli_main(["--workspace", str(proj_dir), "people", "assign", "professor", "prof_zhang"])
    rc2 = cli_main(["--workspace", str(proj_dir), "people", "assign", "reviewer", "rev_strict"])
    assert rc1 == 0 and rc2 == 0
    _ = capsys.readouterr()

    sched = TaskScheduler(proj_dir, workspace_root=proj_dir)
    assert sched.project is not None
    sched.project.set_goal_status("active")

    # Compile blind reviewer bundle: MUST include general-rigor, MUST NOT leak secret-proj-note!
    b_rev = sched.prepare_step("paper_iteration", persona_name="reviewer", task_prompt="Review retrieval paper")
    assert b_rev["person_id"] == "rev_strict"
    assert "general-rigor" in b_rev["included_person_card_ids"]
    assert "secret-proj-note" not in b_rev["included_person_card_ids"]
    rev_prompt = Path(b_rev["prompt_path"]).read_text(encoding="utf-8")
    assert "SECRET_PROJECT_HINT_XYZ" not in rev_prompt

    sched.ingest_response(
        b_rev["run_id"],
        {
            "verdict": "Borderline Accept",
            "overall": 7.0,
            "fatal_flaw_severity": "minor",
            "fatal_flaws": [],
            "minor_issues": ["Minor table formatting"],
            "required_fixes_for_accept": [],
        },
        model_family="anthropic",
        cost_usd=0.08,
    )

    # Compile professor bundle: MUST include local personal card AND mounted SecondBrain KB card!
    b_prof = sched.prepare_step("paper_iteration", persona_name="professor", task_prompt="Triage retrieval review")
    assert b_prof["person_id"] == "prof_zhang"
    assert "sigir-log-check" in b_prof["included_person_card_ids"]
    assert "anti-goodhart" in b_prof["included_mount_card_ids"]

    ing_prof = sched.ingest_response(
        b_prof["run_id"],
        {
            "verdict": "READY_TO_SUBMIT",
            "verified_reviewer_flaws": [],
            "rejected_reviewer_false_positives": [],
            "revision_plan": ["Final camera-ready pass"],
            "rationale": "All checks verified against raw logs.",
        },
        model_family="openai",
        cost_usd=0.05,
    )
    dec_id = ing_prof["decision"]["decision_id"]
    assert ing_prof["decision"]["person_id"] == "prof_zhang"

    # Human approves decision -> updates prof_zhang calibration automatically!
    sched.resolve_human_decision(dec_id, action="approve", reason="Looks great")
    cal_prof = reg.require("prof_zhang").calibration_summary()
    cal_rev = reg.require("rev_strict").calibration_summary()
    assert cal_prof["total_steps"] == 1
    assert cal_prof["human_approvals"] == 1
    assert cal_prof["human_approval_rate"] == 1.0
    assert cal_rev["total_steps"] == 1

    # Board data, Markdown, and Web HTML all render concrete assigned People!
    bdata = collect_board_data(sched)
    prof_card = next(r for r in bdata["roster"] if r["name"] == "professor")
    assert prof_card["assigned_person"]["person_id"] == "prof_zhang"
    assert prof_card["assigned_person"]["scope"] == "local"
    assert "Prof. Zhang (Local Override)" in render_board_markdown(bdata)
    assert "Prof. Zhang (Local Override)" in render_board_html(bdata)
