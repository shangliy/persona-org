"""Tests for multi-round automated loop, prose-only rebuttal block, HITL gates, circuit breaker, and T2/T3 memory."""

from __future__ import annotations

from pathlib import Path
import pytest

from persona_org import (
    DryRunProvider,
    PersonaOrg,
    ProseOnlyRebuttalError,
    scaffold_workspace,
)


def test_prose_only_rebuttal_blocked_until_artifact_changes(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    scaffold_workspace("paper-iteration", ws)
    work = ws / "p1"
    (work / "paper").mkdir(parents=True)
    (work / "paper" / "main.tex").write_text("v1\n", encoding="utf-8")

    org = PersonaOrg(ws, work_dir=work, team="paper-iteration")
    dry = DryRunProvider(
        {
            "reviewer": {
                "verdict": "Borderline Reject",
                "rationale": "The draft lacks a verifiable comparison.",
                "verified_defects": [dict(requirement="Include baseline results", slot="manuscript",
                                          quote="v1", counterexample="Try to reproduce the baseline.")],
                "overall": 5.5,
                "fatal_flaw_severity": "moderate",
                "fatal_flaws": ["Missing baseline"],
                "minor_issues": [],
                "required_fixes_for_accept": ["Add baseline"],
            },
            "phd_student": {
                "verdict": "REVISION_READY",
                "edits_applied": [],
                "verification_results": {},
                "remaining_risks": [],
            },
        }
    )
    org.run_step("blind_review", prompt="r1", provider=dry)

    # Without modifying paper/main.tex, EVIDENCE_REBUTTAL must raise ProseOnlyRebuttalError
    with pytest.raises(ProseOnlyRebuttalError):
        org.run_step("student_revise", prompt="argue in prose", provider=dry)

    # Once paper/main.tex changes, EVIDENCE_REBUTTAL succeeds
    (work / "paper" / "main.tex").write_text("v2 with baseline\n", encoding="utf-8")
    res = org.run_step("student_revise", prompt="fixed", provider=dry)
    assert res["status"] == "COMPLETED"


def test_automated_loop_hitl_pause_and_resume(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    scaffold_workspace("paper-iteration", ws)
    work = ws / "p_loop"
    (work / "paper").mkdir(parents=True)
    (work / "paper" / "main.tex").write_text("Draft v1\n", encoding="utf-8")

    org = PersonaOrg(ws, work_dir=work, team="paper-iteration")

    def _student_fn(bundle, prompt_path, idx):
        # Student modifies the manuscript on disk during its own turn
        (work / "paper" / "main.tex").write_text(
            f"Draft v{idx + 2} polished\n", encoding="utf-8"
        )
        return {
            "verdict": "REVISION_READY",
            "edits_applied": [f"Applied round {idx + 1} edits"],
            "verification_results": {"untraced": 0},
            "remaining_risks": [],
        }

    def _prof_fn(bundle, prompt_path, idx):
        if idx == 0:
            return {
                "verdict": "REVISION_PLAN",
                "verified_reviewer_flaws": ["VF-01"],
                "rejected_reviewer_false_positives": [],
                "revision_plan": [{"step": 1, "action": "Fix VF-01"}],
                "rationale": "Zero-GPU fix",
            }
        return {
            "verdict": "READY_TO_SUBMIT",
            "verified_reviewer_flaws": [],
            "rejected_reviewer_false_positives": [],
            "revision_plan": [],
            "rationale": "Clean Accept reached",
        }

    dry = DryRunProvider(
        {
            "reviewer": [
                {
                    "verdict": "Borderline Reject",
                    "rationale": "The draft lacks a verifiable comparison.",
                    "verified_defects": [dict(requirement="Include baseline results", slot="manuscript",
                                              quote="Draft v1", counterexample="Try to reproduce the baseline.")],
                    "overall": 5.5,
                    "fatal_flaw_severity": "moderate",
                    "fatal_flaws": ["Table typo"],
                    "minor_issues": [],
                    "required_fixes_for_accept": ["Fix table"],
                },
                {
                    "verdict": "Borderline Accept",
                    "overall": 7.0,
                    "fatal_flaw_severity": "none",
                    "fatal_flaws": [],
                    "minor_issues": [],
                    "required_fixes_for_accept": [],
                },
            ],
            "professor": _prof_fn,
            "phd_student": _student_fn,
        }
    )

    loop_out = org.scheduler.run_loop(
        "paper_iteration",
        provider_resolver=dry,
        task_prompt="Iterate paper to Accept",
        max_rounds=3,
    )
    # Round 1: reviewer(Reject) -> professor(REVISION_PLAN) -> student(REVISION_READY)
    # Round 2: reviewer(Borderline Accept) -> professor(READY_TO_SUBMIT -> HITL PAUSE!)
    assert loop_out["status"] == "AWAITING_HUMAN_DECISION"
    assert loop_out["rounds_executed"] == 2
    assert len(loop_out["history"]) == 5
    pending_id = loop_out["state"]["pending_decision_id"]
    assert pending_id

    # Cannot continue while paused
    with pytest.raises(RuntimeError, match="AWAITING_HUMAN_DECISION"):
        org.run_step("blind_review", prompt="should block", provider=dry)

    # Human approves -> state returns to IDLE
    dec = org.decide(pending_id, action="approve", reason="Looks great, submit!")
    assert dec["state"]["status"] == "IDLE"


def test_memory_t2_and_t3_hitl_lifecycle(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    scaffold_workspace("paper-iteration", ws)
    work = ws / "p_mem"
    (work / "paper").mkdir(parents=True)
    (work / "paper" / "main.tex").write_text("Manuscript\n", encoding="utf-8")

    org = PersonaOrg(ws, work_dir=work, team="paper-iteration")

    # T2 proposal for professor
    p_t2 = org.scheduler.memory.propose(
        "T2",
        target_persona="professor",
        entry={
            "rule": "Always check bold/underline parity across every table.",
            "valid_when": {"domains": ["any"], "compute_tier": ["any"]},
            "invalidated_if": "Automated table linter is mandatory.",
            "evidence_refs": ["teams/paper-iteration/TEAM.yaml"],
        },
        reason="Prevent recurring table mark errors",
    )
    assert p_t2["status"] == "pending"
    # Stateless reviewer cannot receive T2 memory
    with pytest.raises(ValueError, match="stateless"):
        org.scheduler.memory.propose(
            "T2",
            target_persona="reviewer",
            entry={
                "rule": "Should fail",
                "valid_when": {"domains": ["any"]},
                "invalidated_if": "never",
                "evidence_refs": ["x"],
            },
        )

    app_t2 = org.scheduler.memory.approve(p_t2["proposal_id"], note="Approved")
    assert app_t2["resolution"] == "approved"
    con = org.scheduler.memory.consolidate("professor")
    assert con["total_entries"] == 2
    assert con["stale_candidates"] == []

    # T3 public memory proposal & approval
    p_t3 = org.scheduler.memory.propose(
        "T3",
        entry={
            "title": "Unverified headline win inflation fails blind review",
            "domain": "general",
            "stop_loss_scope": "Process",
            "empirical_falsification": "Round 1 reviewer penalized 10/11 overclaim.",
            "do_not_retry_unless": "Every metric has verified 95% CI.",
        },
        reason="Persist cross-project lesson",
    )
    app_t3 = org.scheduler.memory.approve(p_t3["proposal_id"])
    assert Path(app_t3["committed"]["target"]).is_file()
