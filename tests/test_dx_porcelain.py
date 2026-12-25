"""Tests for zero-friction porcelain commands: new, doctor, go, inbox, approve, goal-prompt, setup-agent, upward discovery."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from persona_org.cli import main as cli_main


def test_porcelain_new_doctor_goal_prompt_and_upward_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)

    # 1. `porg new "<goal>"` in pretty human-readable mode
    rc = cli_main(["new", "Polish LinkedIn founder launch post without AI slop"])
    assert rc == 0
    out_text = capsys.readouterr().out
    assert "Created project" in out_text
    assert "gtm-brand" in out_text
    assert "porg go" in out_text

    # Locate created project dir and cd into a nested subdir to verify git-like upward discovery
    proj_dirs = [p for p in tmp_path.iterdir() if p.is_dir()]
    assert len(proj_dirs) == 1
    proj_dir = proj_dirs[0]
    nested = proj_dir / "assets" / "drafts"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)

    # 2. `porg doctor` auto-discovers workspace from nested dir
    rc = cli_main(["doctor"])
    assert rc == 0
    doc_out = capsys.readouterr().out
    assert "persona-org Doctor" in doc_out
    assert "gtm-brand" in doc_out

    # 3. `porg --json doctor` returns valid JSON
    rc = cli_main(["--json", "doctor"])
    assert rc == 0
    doc_json = json.loads(capsys.readouterr().out)
    assert doc_json["workspace"]["valid"] is True
    assert doc_json["project"]["goal_status"] == "proposed"

    # 4. `porg goal-prompt` prints ready-to-paste `/goal ...`
    rc = cli_main(["goal-prompt"])
    assert rc == 0
    gp_out = capsys.readouterr().out
    assert gp_out.startswith("/goal ")
    assert "gtm_cycle" in gp_out


def test_porcelain_go_inbox_approve_and_setup_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    proj_dir = tmp_path / "rsi_demo"
    rc = cli_main(
        [
            "--json",
            "new",
            "Build an RSI harness targeting Terminal-Bench top 3",
            "--dir",
            str(proj_dir),
        ]
    )
    assert rc == 0
    new_data = json.loads(capsys.readouterr().out)
    assert new_data["template"] == "rsi-library-dev"

    monkeypatch.chdir(proj_dir)

    # `porg go` sees goal.status == proposed -> runs confirm_goal automatically!
    fixtures = tmp_path / "fixtures.json"
    fixtures.write_text(
        json.dumps(
            {
                "benchmark_critic": {
                    "verdict": "GOAL_CONFIRMED",
                    "severity": "none",
                    "leakage_or_hack_flags": [],
                    "cost_efficiency_verdict": "OK",
                    "required_fixes": [],
                },
                "principal_architect": {
                    "verdict": "GOAL_CONFIRMED",
                    "verified_gains_or_defects": ["Good split"],
                    "rejected_noise_or_hacks": [],
                    "next_actions": ["Run baseline"],
                    "rationale": "Confirmed",
                },
            }
        ),
        encoding="utf-8",
    )
    rc = cli_main(["--json", "go", "--provider", "dry-run", "--dry-run-json", str(fixtures)])
    assert rc == 0
    go_out = json.loads(capsys.readouterr().out)
    assert go_out["phase"] == "confirm_goal"

    # Queue a T2 memory proposal, inspect `porg inbox`, then `porg approve --all`
    rc = cli_main(
        [
            "memory",
            "propose",
            "--tier",
            "T2",
            "--persona",
            "principal_architect",
            "--entry-json",
            json.dumps(
                {
                    "rule": "Keep CLI ergonomic across all domains.",
                    "valid_when": {"domains": ["any"]},
                    "invalidated_if": "CLI deprecated.",
                    "evidence_refs": ["teams/rsi-library-dev/TEAM.yaml"],
                }
            ),
            "--reason",
            "DX rule",
        ]
    )
    assert rc == 0
    _ = capsys.readouterr()

    rc = cli_main(["inbox"])
    assert rc == 0
    inb_out = capsys.readouterr().out
    assert "MEMORY_T2" in inb_out

    rc = cli_main(["--json", "approve", "--all"])
    assert rc == 0
    app_out = json.loads(capsys.readouterr().out)
    assert app_out["count"] == 2  # memory proposal + confirmed project auto-activated!

    # `porg setup-agent` installs bundled SKILL.md cleanly
    skill_target = tmp_path / "skills" / "persona-org" / "SKILL.md"
    rc = cli_main(["setup-agent", "--dest", str(skill_target)])
    assert rc == 0
    sa_out = capsys.readouterr().out
    assert "Installed Agent Skill" in sa_out
    assert skill_target.is_file()
    assert "porg new" in skill_target.read_text(encoding="utf-8")
