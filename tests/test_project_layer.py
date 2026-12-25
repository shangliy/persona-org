"""Tests for the Project layer (PROJECT.yaml): secret-leak guard, credential/DB scoping, budget ledger, persona-confirmed goals, and auto-generator."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from persona_org import (
    BudgetExceededError,
    DryRunProvider,
    GoalNotConfirmedError,
    PersonaOrg,
    ProjectRuntime,
    infer_template_for_goal,
    load_project,
    scaffold_project,
)
from persona_org.cli import main as cli_main


def test_infer_template_for_goal_covers_all_domains() -> None:
    assert infer_template_for_goal("Build an RSI harness targeting Terminal-Bench top 3")[0] == "rsi-library-dev"
    assert infer_template_for_goal("Write a LinkedIn launch thread to build founder brand reputation")[0] == "gtm-brand"
    assert infer_template_for_goal("Polish my 60s YouTube short script hook and retention")[0] == "content-creator"
    assert infer_template_for_goal("Iterate my SIGIR research paper manuscript to Accept")[0] == "paper-iteration"
    assert infer_template_for_goal("Refactor payment service with unit tests")[0] == "software-dev"


def test_project_rejects_hardcoded_secrets_fail_closed(tmp_path: Path) -> None:
    p = tmp_path / "PROJECT.yaml"
    p.write_text(
        """schema_version: 1
project_id: bad_proj
name: Bad Secret Project
domain: coding-software
team: software-dev
goal:
  statement: Test secret scanner
  status: proposed
  required_confirmers: [architect]
  acceptance_criteria: [Pass]
context:
  sources: []
  databases: []
credentials:
  - name: openai
    env_var: OPENAI_API_KEY
    api_key: sk-1234567890abcdefghijklmnop
    allowed_personas: [architect]
budget:
  max_total_usd: 10.0
  max_iterations: 5
""",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Hardcoded secret key|literal credential"):
        load_project(p)


def test_project_auto_generate_goal_confirmation_budget_and_scoped_creds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy-ant-val")
    monkeypatch.setenv("GITHUB_WRITE_TOKEN", "dummy-gh-val")

    dest = tmp_path / "my_rsi_proj"
    rc = cli_main(
        [
            "project",
            "generate",
            "--dest",
            str(dest),
            "--project-id",
            "persona-org-rsi-test",
            "--name",
            "Persona-Org RSI Harness",
            "--goal",
            "Build a general multi-agent RSI library reaching Top-3 on Terminal-Bench open harness track",
            "--benchmark",
            "Terminal-Bench 2.0",
            "--budget-usd",
            "5.0",
            "--max-iterations",
            "5",
            "--tags",
            "focus=harness_rsi,stack=python",
        ]
    )
    assert rc == 0
    gen_out = json.loads(capsys.readouterr().out)
    assert gen_out["status"] == "project_generated"
    assert gen_out["template"] == "rsi-library-dev"
    assert gen_out["goal_status"] == "proposed"
    assert set(gen_out["required_confirmers"]) == {"principal_architect", "benchmark_critic"}

    # Add a restricted write credential to PROJECT.yaml (only rsi_engineer may see it)
    proj_path = dest / "PROJECT.yaml"
    raw_yaml = proj_path.read_text(encoding="utf-8") + """
"""
    import yaml

    data = yaml.safe_load(raw_yaml)
    data["credentials"].append(
        {
            "name": "github_write",
            "env_var": "GITHUB_WRITE_TOKEN",
            "scope": "git_write",
            "required": False,
            "allowed_personas": ["rsi_engineer"],
        }
    )
    proj_path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    rt = ProjectRuntime(proj_path)
    # Blind benchmark_critic must NOT receive GITHUB_WRITE_TOKEN
    assert "GITHUB_WRITE_TOKEN" not in rt.scoped_env_for_persona("benchmark_critic")
    assert "ANTHROPIC_API_KEY" in rt.scoped_env_for_persona("benchmark_critic")
    assert "GITHUB_WRITE_TOKEN" in rt.scoped_env_for_persona("rsi_engineer")

    # Execution with require_confirmed_goal=True must block while goal is still 'proposed'
    org = PersonaOrg(dest, work_dir=dest, team="rsi-library-dev")
    with pytest.raises(GoalNotConfirmedError):
        org.scheduler.prepare_step(
            "architect_triage",
            task_prompt="Start mutating",
            require_confirmed_goal=True,
        )

    # Run confirm_goal personas -> both benchmark_critic & principal_architect confirm the goal!
    dry = DryRunProvider(
        {
            "benchmark_critic": {
                "verdict": "GOAL_CONFIRMED",
                "severity": "none",
                "leakage_or_hack_flags": [],
                "cost_efficiency_verdict": "Bounded at <= 1.5x token budget",
                "required_fixes": [],
            },
            "principal_architect": {
                "verdict": "GOAL_CONFIRMED",
                "verified_gains_or_defects": ["Clear held-out Terminal-Bench split"],
                "rejected_noise_or_hacks": [],
                "next_actions": ["Run baseline eval"],
                "rationale": "Measurable, differentiated, and budget-bounded goal.",
            },
        }
    )
    r1 = org.run_step("confirm_goal", persona="benchmark_critic", prompt="Audit goal", provider=dry)
    assert r1["status"] == "COMPLETED"
    rt.reload()
    assert rt.spec.goal["status"] == "proposed"  # still waiting on principal_architect

    r2 = org.run_step("confirm_goal", persona="principal_architect", prompt="Confirm goal", provider=dry)
    assert r2["status"] == "COMPLETED"
    rt.reload()
    assert rt.spec.goal["status"] == "confirmed"

    # Human activates confirmed project via CLI
    rc_act = cli_main(["--workspace", str(dest), "project", "activate"])
    assert rc_act == 0
    act_out = json.loads(capsys.readouterr().out)
    assert act_out["goal_status"] == "active"

    # Now require_confirmed_goal=True succeeds, and budget ledger tracked the 2 confirmation runs
    b_ok = org.scheduler.prepare_step(
        "architect_triage", task_prompt="Proceed", require_confirmed_goal=True
    )
    assert b_ok["context_tags"]["focus"] == "harness_rsi"
    assert rt.budget_summary()["iterations"] == 2

    # Record spend exceeding $5.00 cap -> next step MUST fail with BudgetExceededError!
    rt.record_spend(run_id="r-cost", persona="rsi_engineer", provider="anthropic", cost_usd=5.5)
    with pytest.raises(BudgetExceededError):
        org.scheduler.prepare_step("architect_triage", task_prompt="Should stop")
