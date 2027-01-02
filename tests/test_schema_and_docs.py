"""Tests for `porg schema`, bundled SKILL.md drift guard, INSTALL.md, and tryouts URL integrity."""

from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

from persona_org import (
    SAFE_AUTO_APPLY_KINDS,
    SCHEMA_TARGETS,
    list_schema_targets,
    render_schema_doc,
)
from persona_org.cli import main as cli_main
from persona_org.spec import VALID_PROTOCOLS, VALID_ROLE_TYPES, VALID_VALIDATORS

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_schema_cli_and_live_contract_reflection(capsys: pytest.CaptureFixture[str]) -> None:
    targets = list_schema_targets()
    assert tuple(targets) == SCHEMA_TARGETS
    assert set(targets) >= {"org-dsl", "ingest", "persona", "project", "board", "growth"}

    # Default `porg schema` prints Markdown list
    assert cli_main(["schema"]) == 0
    md_list = capsys.readouterr().out
    assert "porg schema <target>" in md_list
    for t in targets:
        assert t in md_list

    # JSON mode for every target reflects live runtime constants
    for t in (*targets, "all"):
        assert cli_main(["schema", t, "--json"]) == 0
        doc = json.loads(capsys.readouterr().out)
        assert doc["target"] == t
        assert doc["markdown"].strip()

    ingest_doc = render_schema_doc("ingest")
    assert set(ingest_doc["protocols"]) == set(VALID_PROTOCOLS)
    assert set(ingest_doc["validators"]) == set(VALID_VALIDATORS)

    persona_doc = render_schema_doc("persona")
    assert set(persona_doc["role_types"]) == set(VALID_ROLE_TYPES)

    growth_doc = render_schema_doc("growth")
    assert set(growth_doc["safe_auto_apply_kinds"]) == set(SAFE_AUTO_APPLY_KINDS)

    from persona_org.project import _PROJECT_OPTIONAL_KEYS, _PROJECT_REQUIRED_KEYS

    proj_doc = render_schema_doc("project")
    assert set(proj_doc["required_keys"]) == set(_PROJECT_REQUIRED_KEYS)
    assert set(proj_doc["optional_keys"]) == set(_PROJECT_OPTIONAL_KEYS)
    assert "context" in proj_doc["required_keys"]

    with pytest.raises(ValueError, match="Unknown schema target"):
        render_schema_doc("nonexistent")


def test_bundled_skill_and_readme_do_not_drift_from_cli() -> None:
    from persona_org.cli import build_parser

    primary_verbs = ("install", "up", "new", "run", "chat", "handoff", "status", "people", "evolve", "schema", "mcp")
    help_text = build_parser().format_help()
    assert "{install,up,new,run,chat,handoff,status,people,evolve,schema,mcp}" in help_text

    skill_path = REPO_ROOT / "src" / "persona_org" / "skills" / "SKILL.md"
    readme_path = REPO_ROOT / "README.md"

    skill_txt = skill_path.read_text(encoding="utf-8")
    readme_txt = readme_path.read_text(encoding="utf-8")

    for verb in primary_verbs:
        assert f"porg {verb}" in skill_txt, f"Bundled SKILL.md is missing primary verb `porg {verb}`"
        assert f"porg {verb}" in readme_txt, f"README.md is missing primary verb `porg {verb}`"


def test_install_runbook_integrations_and_tryout_curl_urls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install_md = (REPO_ROOT / "INSTALL.md").read_text(encoding="utf-8")
    assert "**Skip if:**" in install_md
    assert "porg schema" in install_md
    assert "porg people init-starters" in install_md
    assert "project activate --yes" in install_md

    integ_md = (REPO_ROOT / "docs" / "INTEGRATIONS.md").read_text(encoding="utf-8")
    assert "Noodle" in integ_md
    assert "porg evolve install-hooks" in integ_md
    assert "persona_next" in integ_md

    tryouts_md = (REPO_ROOT / "tryouts" / "README.md").read_text(encoding="utf-8")
    urls = re.findall(
        r"https://raw\.githubusercontent\.com/shangliy/persona-org/main/(tryouts/[A-Za-z0-9_./-]+)",
        tryouts_md,
    )
    assert len(urls) >= 4, "tryouts/README.md must provide raw GitHub 1-line curl URLs for all hosts"
    for rel in urls:
        assert (REPO_ROOT / rel).is_file(), f"Tryout curl URL points to missing file: {rel}"

    # Verify the documented INSTALL.md Step 4 -> Step 5 sequence works cleanly end-to-end
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "home"))
    repo_dir = tmp_path / "sample_repo"
    repo_dir.mkdir()
    assert (
        cli_main(
            [
                "new",
                "Review and harden changes in this repository",
                "--synth",
                "--domain",
                "coding-software",
                "--dest",
                str(repo_dir),
                "--json",
            ]
        )
        == 0
    )
    capsys.readouterr()

    # Before activation, `status --next --json` recommends `project activate --yes` (never broken `porg start`)
    assert cli_main(["--workspace", str(repo_dir), "status", "--next", "--json"]) == 0
    nxt_before = json.loads(capsys.readouterr().out)
    assert nxt_before["action"] == "CONFIRM_CRITERIA"
    assert "project activate --yes" in nxt_before["command"]

    # Activating with `--yes` transitions goal to active so `status --next --json` advances into the workflow
    assert cli_main(["--workspace", str(repo_dir), "project", "activate", "--yes"]) == 0
    act_out = json.loads(capsys.readouterr().out)
    assert act_out["goal_status"] == "active"

    assert cli_main(["--workspace", str(repo_dir), "status", "--next", "--json"]) == 0
    nxt_after = json.loads(capsys.readouterr().out)
    assert nxt_after["action"] != "CONFIRM_CRITERIA"

