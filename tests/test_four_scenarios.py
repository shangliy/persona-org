"""End-to-end multi-domain tests covering all 4 flagship scenarios: Research, Software Dev, GTM Brand, Content Creator."""

from __future__ import annotations

import json
from pathlib import Path

from persona_org import (
    DryRunProvider,
    PersonaOrg,
    describe_templates,
    scaffold_workspace,
)
from persona_org.cli import main as cli_main


def test_templates_cli_lists_all_four_flagship_categories(capsys) -> None:
    rc = cli_main(["templates"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    cats = {row["category"] for row in payload["templates"]}
    assert {"research-paper", "coding-software", "gtm-brand", "content-creator", "rsi-benchmark"} <= cats
    names = {row["template"] for row in describe_templates()}
    assert {"paper-iteration", "research-team", "software-dev", "gtm-brand", "content-creator"} <= names


def test_gtm_brand_context_tags_isolation_loop_and_general_t3_memory(tmp_path: Path) -> None:
    ws = tmp_path / "gtm_ws"
    scaffold_workspace("gtm-brand", ws)
    (ws / "brand_kit.md").write_text("SECRET_BRAND_PLAYBOOK: Never sound corporate.\n", encoding="utf-8")
    (ws / "proof_bank.md").write_text("Case #1: Reduced review rework by 42% across 12 launches.\n", encoding="utf-8")
    (ws / "audience_profile.md").write_text("Skeptical technical founders on LinkedIn.\n", encoding="utf-8")

    work = ws / "launch_post"
    work.mkdir()
    (work / "campaign_brief.md").write_text("INTERNAL_BRIEF: Drive demo signups.\n", encoding="utf-8")
    (work / "draft.md").write_text("Authors: Founder X\nExcited to announce our game-changing AI!\n", encoding="utf-8")

    org = PersonaOrg(ws, work_dir=work, team="gtm-brand")

    # 1. Verify context_tags T2 memory filtering: linkedin gets gtm-001 + gtm-002; blog gets only gtm-001
    b_li = org.scheduler.prepare_step(
        "strategist_triage", task_prompt="Check LinkedIn draft", context_tags={"channel": "linkedin"}
    )
    assert set(b_li["included_memory_ids"]) == {"gtm-001", "gtm-002"}

    b_blog = org.scheduler.prepare_step(
        "strategist_triage", task_prompt="Check blog draft", context_tags={"channel": "blog"}
    )
    assert b_blog["included_memory_ids"] == ["gtm-001"]

    # 2. Verify skeptical_buyer blind isolation (no brand_kit, no campaign_brief, anonymized)
    b_buyer = org.scheduler.prepare_step("cold_buyer_audit", task_prompt="React cold.")
    buyer_prompt = Path(b_buyer["prompt_path"]).read_text(encoding="utf-8")
    assert "SECRET_BRAND_PLAYBOOK" not in buyer_prompt
    assert "INTERNAL_BRIEF" not in buyer_prompt
    assert "Founder X" not in buyer_prompt
    assert "Skeptical technical founders" in buyer_prompt

    # 3. Full alternating GTM loop until HITL READY_TO_PUBLISH gate
    def _operator_fn(bundle, prompt_path, idx):
        (work / "draft.md").write_text(
            "We cut launch rework by 42% across 12 real releases by replacing free-form chat with cold ICP audits.\n",
            encoding="utf-8",
        )
        return {
            "verdict": "DRAFT_UPDATED",
            "edits_applied": ["Removed hype intro; cited Case #1 (42% across 12 releases)"],
            "proof_citations_used": ["Case #1"],
            "remaining_risks": [],
        }

    dry = DryRunProvider(
        {
            "skeptical_buyer": [
                {
                    "verdict": "PASS_NO_TRUST",
                    "rationale": "An unmeasured improvement cannot support a purchasing decision.",
                    "verified_defects": [dict(requirement="Support claims with measurements", slot="draft",
                                              quote="game-changing AI", counterexample="A buyer asks how much time is saved.")],
                    "trust_score": 2.5,
                    "ai_slop_flags": ["'Excited to announce'", "'game-changing AI'"],
                    "unverified_claims": ["No proof"],
                    "scroll_stop_verdict": "scroll_past",
                    "concrete_fixes": ["Lead with a concrete number from real work"],
                },
                {
                    "verdict": "HIGH_TRUST_SHARE",
                    "trust_score": 8.5,
                    "ai_slop_flags": [],
                    "unverified_claims": [],
                    "scroll_stop_verdict": "stop_and_bookmark",
                    "concrete_fixes": [],
                },
            ],
            "brand_strategist": [
                {
                    "verdict": "REVISION_PLAN",
                    "verified_reputation_or_trust_risks": ["AI slop intro"],
                    "dismissed_feedback": [],
                    "revision_plan": ["Lead with Case #1 42% metric"],
                    "rationale": "Grounded proof fixes trust immediately",
                },
                {
                    "verdict": "READY_TO_PUBLISH",
                    "verified_reputation_or_trust_risks": [],
                    "dismissed_feedback": [],
                    "revision_plan": [],
                    "rationale": "Clean high-trust post backed by proof_bank",
                },
            ],
            "gtm_operator": _operator_fn,
        }
    )

    loop_out = org.scheduler.run_loop(
        "gtm_cycle",
        provider_resolver=dry,
        task_prompt="Polish launch post",
        max_rounds=3,
        context_tags={"channel": "linkedin"},
    )
    assert loop_out["status"] == "AWAITING_HUMAN_DECISION"
    assert loop_out["rounds_executed"] == 2

    # 4. General domain-agnostic T3 public memory (no academic fields needed!)
    prop = org.scheduler.memory.propose(
        "T3",
        entry={
            "title": "Never open founder posts with 'Excited to announce'",
            "domain": "gtm",
            "scope": "Voice",
            "evidence": "Cold skeptical_buyer immediately flagged as AI slop (trust_score 2.5).",
            "guardrail": "Always open line 1 with a specific artifact, failure, or verified number.",
        },
        reason="Codify brand voice lesson",
    )
    app = org.scheduler.memory.approve(prop["proposal_id"])
    assert app["resolution"] == "approved"


def test_content_creator_tags_blind_audience_and_loop(tmp_path: Path) -> None:
    ws = tmp_path / "creator_ws"
    scaffold_workspace("content-creator", ws)
    (ws / "brand_kit.md").write_text("SECRET_CREATOR_VOICE: Dry humor, zero clickbait.\n", encoding="utf-8")
    work = ws / "ep_07"
    work.mkdir()
    (work / "creative_brief.md").write_text("INTERNAL_CONCEPT: Explain multi-agent isolation.\n", encoding="utf-8")
    (work / "script.md").write_text("Hey guys welcome back to my channel, today we will talk about agents.\n", encoding="utf-8")

    org = PersonaOrg(ws, work_dir=work, team="content-creator")

    # Format tag filtering: short_video gets dir-001 + dir-002; newsletter gets only dir-001
    b_short = org.scheduler.prepare_step(
        "director_triage", task_prompt="Check short", context_tags={"format": "short_video"}
    )
    assert set(b_short["included_memory_ids"]) == {"dir-001", "dir-002"}

    b_news = org.scheduler.prepare_step(
        "director_triage", task_prompt="Check newsletter", context_tags={"format": "newsletter"}
    )
    assert b_news["included_memory_ids"] == ["dir-001"]

    # Cold audience sees ONLY script.md
    b_aud = org.scheduler.prepare_step("cold_audience_test", task_prompt="Test hook cold")
    aud_prompt = Path(b_aud["prompt_path"]).read_text(encoding="utf-8")
    assert "SECRET_CREATOR_VOICE" not in aud_prompt
    assert "INTERNAL_CONCEPT" not in aud_prompt
    assert "Hey guys welcome back" in aud_prompt

    def _writer_fn(bundle, prompt_path, idx):
        (work / "script.md").write_text(
            "[0:00] Most multi-agent demos fail for one reason: the agents are reading each other's diary.\n",
            encoding="utf-8",
        )
        return {
            "verdict": "SCRIPT_UPDATED",
            "edits_applied": ["Replaced greeting with cold-open hook"],
            "pacing_or_hook_changes": ["0:00-0:04 tension hook"],
            "remaining_risks": [],
        }

    dry = DryRunProvider(
        {
            "cold_audience": [
                {
                    "verdict": "DROP_OFF_HIGH",
                    "rationale": "The opening greeting delays the subject.",
                    "suggestions": ["Lead with the isolation problem and time the opening."],
                    "verified_defects": [dict(requirement="Explain the topic immediately", slot="script",
                                              quote="welcome back to my channel", counterexample="A viewer leaves after two seconds.")],
                    "hook_score": 2.0,
                    "originality_score": 3.0,
                    "drop_off_points": ["Line 1: 'Hey guys welcome back'"],
                    "confusing_or_boring_lines": ["Line 1"],
                    "what_worked": [],
                },
                {
                    "verdict": "HIGH_RETENTION_SHIP",
                    "hook_score": 8.5,
                    "originality_score": 8.0,
                    "drop_off_points": [],
                    "confusing_or_boring_lines": [],
                    "what_worked": ["Instant curiosity gap in first 4 seconds"],
                },
            ],
            "creative_director": [
                {
                    "verdict": "REVISION_PLAN",
                    "verified_retention_or_craft_issues": ["Throat-clearing intro"],
                    "dismissed_generic_advice": [],
                    "revision_plan": ["Start directly with the failure mode"],
                    "rationale": "Cuts 6 seconds of dead air",
                },
                {
                    "verdict": "READY_TO_PRODUCE",
                    "verified_retention_or_craft_issues": [],
                    "dismissed_generic_advice": [],
                    "revision_plan": [],
                    "rationale": "Strong cold-open hook ready to shoot",
                },
            ],
            "creator_writer": _writer_fn,
        }
    )

    loop_out = org.scheduler.run_loop(
        "creator_cycle",
        provider_resolver=dry,
        task_prompt="Polish 60s short script",
        max_rounds=3,
        context_tags={"format": "short_video"},
    )
    assert loop_out["status"] == "AWAITING_HUMAN_DECISION"
    assert loop_out["rounds_executed"] == 2


def test_software_dev_stack_tags_and_qa_scout(tmp_path: Path) -> None:
    ws = tmp_path / "dev_ws"
    scaffold_workspace("software-dev", ws)
    work = ws / "pr_99"
    work.mkdir()
    (work / "SPEC.md").write_text("# Spec\nAdd timeout to HTTP client.\n", encoding="utf-8")
    (work / "changes.diff").write_text("+timeout = 30\n", encoding="utf-8")
    (work / "test_report.txt").write_text("1 passed in 0.12s\n", encoding="utf-8")

    org = PersonaOrg(ws, work_dir=work, team="software-dev")
    b_py = org.scheduler.prepare_step(
        "architect_triage", task_prompt="Check Python PR", context_tags={"stack": "python"}
    )
    assert set(b_py["included_memory_ids"]) == {"arc-001", "arc-002"}

    b_rs = org.scheduler.prepare_step(
        "architect_triage", task_prompt="Check Rust PR", context_tags={"stack": "rust"}
    )
    assert b_rs["included_memory_ids"] == ["arc-001"]

    dry = DryRunProvider(
        {
            "qa_scout": {
                "verdict": "TRIAGED_OK",
                "compressed_brief": "All 1 test passed.",
                "failing_tests": [],
            }
        }
    )
    res = org.run_step("qa_triage", prompt="Summarize CI logs", provider=dry)
    assert res["status"] == "COMPLETED"
    assert res["decision"]["verdict"] == "TRIAGED_OK"
