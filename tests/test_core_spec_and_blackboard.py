"""Tests for declarative spec loading, built-in templates, generic blackboard slots, verifiers, and anonymization."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from persona_org import (
    ContextBudgetExceeded,
    PersonaOrg,
    SlotVerifierRegistry,
    list_templates,
    scaffold_workspace,
    validate_organization,
)


def test_all_builtin_templates_scaffold_and_validate(tmp_path: Path) -> None:
    templates = list_templates()
    assert set(templates) >= {"paper-iteration", "code-review", "research-team"}
    for tmpl in templates:
        dest = tmp_path / tmpl
        res = scaffold_workspace(tmpl, dest)
        assert res["status"] == "initialized"
        assert res["created_files"]
        val = validate_organization(dest)
        assert val["status"] == "valid"
        assert val["team"] == tmpl
        assert val["personas"]


def test_blind_review_isolation_and_anonymization(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    scaffold_workspace("paper-iteration", ws)
    work = ws / "secret_study_xyz"
    (work / "paper").mkdir(parents=True)
    (work / "paper" / "main.tex").write_text(
        f"Authors: Alice Smith\nPath: {work}\nProject: secret_study_xyz\nResult: 0.91\n",
        encoding="utf-8",
    )
    (work / "HANDOFF_V1.md").write_text("SECRET HANDOFF DO NOT LEAK", encoding="utf-8")

    org = PersonaOrg(ws, work_dir=work, team="paper-iteration")
    bundle = org.scheduler.prepare_step(
        "blind_review",
        task_prompt="Review cold.",
    )
    assert bundle["anonymized"] is True
    assert bundle["included_slots"] == ["manuscript"]
    prompt_text = Path(bundle["prompt_path"]).read_text(encoding="utf-8")
    assert "SECRET HANDOFF" not in prompt_text
    assert "Alice Smith" not in prompt_text
    assert "secret_study_xyz" not in prompt_text
    assert "[WORK_DIR]" in prompt_text or "[WORK_ID]" in prompt_text
    assert "Authors: [REDACTED]" in prompt_text


def test_custom_slot_verifier_plugin_and_symlink_rejection(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    scaffold_workspace("code-review", ws)
    work = ws / "pr-42"
    work.mkdir(parents=True)
    (work / "SPEC.md").write_text("# Spec\nMust validate inputs.\n", encoding="utf-8")
    (work / "changes.diff").write_text("+def ok(): return 1\n", encoding="utf-8")

    called: list[str] = []

    def custom_diff_verifier(path: Path, work_dir: Path, ws_root: Path) -> dict:
        called.append(path.name)
        return {
            "sha256": "deadbeef" * 8,
            "data": {"lines": 1},
            "text": "VERIFIED_DIFF_SUMMARY: +def ok()",
        }

    reg = SlotVerifierRegistry(load_entry_points=False)
    reg.register("diff", custom_diff_verifier)
    org = PersonaOrg(ws, work_dir=work, team="code-review", verifiers=reg)
    bundle = org.scheduler.prepare_step("blind_review", task_prompt="Audit diff.")
    assert called == ["changes.diff"]
    assert bundle["input_digests"]["diff"] == "deadbeef" * 8
    prompt_text = Path(bundle["prompt_path"]).read_text(encoding="utf-8")
    assert "VERIFIED_DIFF_SUMMARY" in prompt_text

    # Symlink rejection
    outside = tmp_path / "outside.txt"
    outside.write_text("escape", encoding="utf-8")
    (work / "changes.diff").unlink()
    (work / "changes.diff").symlink_to(outside)
    with pytest.raises(ValueError, match="Symlink"):
        org.scheduler.bb.resolve_public_slot("diff")


def test_context_budget_enforced(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    scaffold_workspace("paper-iteration", ws)
    # Lower reviewer max_input_tokens to 1000
    pfile = ws / "personas" / "reviewer" / "PERSONA.md"
    pfile.write_text(
        pfile.read_text(encoding="utf-8").replace("max_input_tokens: 64000", "max_input_tokens: 1000"),
        encoding="utf-8",
    )
    work = ws / "huge"
    (work / "paper").mkdir(parents=True)
    (work / "paper" / "main.tex").write_text("x " * 5000, encoding="utf-8")
    org = PersonaOrg(ws, work_dir=work, team="paper-iteration")
    with pytest.raises(ContextBudgetExceeded):
        org.scheduler.prepare_step("blind_review", task_prompt="Audit.")


def test_veriloop_real_workspace_compatibility() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    if not (repo_root / "teams" / "paper-iteration" / "TEAM.yaml").is_file():
        pytest.skip("Not running inside VeriLoop monorepo")
    val_pi = validate_organization(repo_root, team_name="paper-iteration")
    assert val_pi["status"] == "valid"
    assert set(val_pi["personas"].keys()) == {"phd_student", "professor", "reviewer"}

    val_rt = validate_organization(repo_root, team_name="research-team")
    assert val_rt["status"] == "valid"
    assert set(val_rt["personas"].keys()) == {"advisor", "builder", "referee", "scout"}
