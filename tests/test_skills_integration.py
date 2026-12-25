"""Tests for Skill x Persona x Person integration: cross-host discovery, denied_skills, Progressive Disclosure, equip/unequip, and graduation."""

from __future__ import annotations

import json
from pathlib import Path
import yaml
import pytest

from persona_org import (
    PeopleRegistry,
    TaskScheduler,
    discover_skills,
    resolve_effective_skills,
    select_skills_progressive,
    start_project,
)
from persona_org.cli import main as cli_main


def _write_skill(root: Path, name: str, description: str, body: str) -> Path:
    p = root / name / "SKILL.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\n{body}\n",
        encoding="utf-8",
    )
    return p


def test_cross_host_skill_discovery_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_org = tmp_path / "porg_home"
    fake_home = tmp_path / "user_home"
    proj = tmp_path / "my_proj"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(fake_org))
    monkeypatch.delenv("PERSONA_ORG_SKILL_DIRS", raising=False)

    _write_skill(fake_home / ".codex" / "skills", "codex-only", "Codex helper", "Codex body")
    _write_skill(fake_home / ".claude" / "skills", "shared-skill", "From Claude", "Claude body")
    _write_skill(fake_home / ".agents" / "skills", "shared-skill", "From Antigravity", "Antigravity body")
    _write_skill(fake_org / "skills", "org-graduated", "Graduated skill", "Org body")
    _write_skill(proj / "skills", "proj-local", "Project skill", "Local body")

    found = discover_skills(proj, home_dir=fake_home)
    assert found["proj-local"].source_host == "project"
    assert found["org-graduated"].source_host == "org"
    # Antigravity overrides Claude Code
    assert found["shared-skill"].source_host == "antigravity"
    assert found["shared-skill"].description == "From Antigravity"
    assert found["codex-only"].source_host == "codex"


def test_progressive_disclosure_and_denied_skills_algebra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_org = tmp_path / "porg_home"
    skill_host = tmp_path / "skills_host"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(fake_org))
    monkeypatch.setenv("PERSONA_ORG_SKILL_DIRS", str(skill_host))

    _write_skill(skill_host, "pub-figures", "Publication charts and Matplotlib SVG plots", "USE_MATPLOTLIB_DPI_300_SECRET_MARKER")
    _write_skill(skill_host, "de-ai-polish", "Strip AI slop clichés from Chinese and English prose", "STRIP_AI_SLOP_SECRET_MARKER")
    _write_skill(skill_host, "sql-tuning", "Optimize Postgres indexes and query plans", "SQL_INDEX_SECRET_MARKER")
    _write_skill(skill_host, "internal-git-writer", "Auto-commit git branches and read commit history", "FORBIDDEN_GIT_WRITER_MARKER")

    proj = tmp_path / "paper_proj"
    start_project(
        "Write a SIGIR paper on verifiable retrieval",
        dest=proj,
        template="paper-iteration",
        auto_approve_criteria=False,
    )

    # Add denied_skills: [internal-git-writer] to reviewer PERSONA.md
    rev_md = proj / "personas" / "reviewer" / "PERSONA.md"
    txt = rev_md.read_text(encoding="utf-8")
    rev_md.write_text(txt.replace("skills: []", "skills: [de-ai-polish]\ndenied_skills: [internal-git-writer]"), encoding="utf-8")

    reg = PeopleRegistry(proj)
    # Equip 4 skills on student_alex (including pub-figures, de-ai-polish, sql-tuning)
    stu = reg.create(
        "student_alex",
        persona="phd_student",
        display_name="Alex",
        skills=["pub-figures", "de-ai-polish", "sql-tuning"],
        scope="global",
    )
    # Try equipping denied skill onto reviewer person
    rev = reg.create(
        "rev_strict",
        persona="reviewer",
        display_name="Dr. Strict",
        skills=["internal-git-writer", "pub-figures"],
        scope="global",
    )

    sched = TaskScheduler(proj, workspace_root=proj)
    assert sched.project is not None
    sched.project.assign_person("phd_student", "student_alex")
    sched.project.assign_person("reviewer", "rev_strict")
    sched.project.set_goal_status("active")

    # 1. Student drawing figures -> catalog lists ALL 3 skills, ONLY pub-figures expanded (NOT sql-tuning!)
    b_stu = sched.prepare_step(
        "paper_iteration",
        persona_name="phd_student",
        protocol="HANDOFF",
        task_prompt="Generate publication-grade Matplotlib SVG figure charts for Table 2",
    )
    assert set(b_stu["available_skills"]) == {"pub-figures", "de-ai-polish", "sql-tuning"}
    assert "pub-figures" in b_stu["expanded_skills"]
    assert "sql-tuning" not in b_stu["expanded_skills"]
    stu_prompt = Path(b_stu["prompt_path"]).read_text(encoding="utf-8")
    assert "USE_MATPLOTLIB_DPI_300_SECRET_MARKER" in stu_prompt
    assert "SQL_INDEX_SECRET_MARKER" not in stu_prompt

    # 2. Blind reviewer -> denied_skills MUST block `internal-git-writer` even though rev_strict equipped it!
    b_rev = sched.prepare_step(
        "paper_iteration",
        persona_name="reviewer",
        task_prompt="Audit prose for AI slop and check figure charts",
    )
    assert "internal-git-writer" not in b_rev["available_skills"]
    assert "internal-git-writer" not in b_rev["expanded_skills"]
    rev_prompt = Path(b_rev["prompt_path"]).read_text(encoding="utf-8")
    assert "FORBIDDEN_GIT_WRITER_MARKER" not in rev_prompt
    assert "STRIP_AI_SLOP_SECRET_MARKER" in rev_prompt


def test_person_equip_unequip_and_graduate_to_shared_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    fake_org = tmp_path / "porg_home"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(fake_org))
    monkeypatch.setenv("PERSONA_ORG_SKILL_DIRS", str(tmp_path / "empty_skills"))

    proj = tmp_path / "grad_proj"
    start_project(
        "Build a FastAPI auth microservice",
        dest=proj,
        template="software-dev",
        auto_approve_criteria=False,
    )

    # Create senior architect via CLI, teach cards, mark helpful, and graduate into a shared org skill!
    assert cli_main(["--workspace", str(proj), "people", "create", "arc_lin", "--persona", "architect", "--name", "Lin"]) == 0
    assert cli_main(["--workspace", str(proj), "people", "equip", "arc_lin", "temp-skill"]) == 0
    assert cli_main(["--workspace", str(proj), "people", "unequip", "arc_lin", "temp-skill"]) == 0
    assert cli_main([
        "--workspace", str(proj), "people", "learn", "arc_lin",
        "--id", "fail-closed-redis",
        "--title", "Fail closed on Redis timeout",
        "--body", "Never catch broad Exception to return True in auth rate limiters; fail closed with HTTP 503.",
        "--general",
        "--tags", "security,redis",
    ]) == 0
    assert cli_main(["--workspace", str(proj), "people", "feedback", "arc_lin", "fail-closed-redis", "--helpful"]) == 0
    _ = capsys.readouterr()

    # Graduate verified personal card -> reusable org SKILL.md!
    assert cli_main([
        "--workspace", str(proj), "--json",
        "people", "graduate", "arc_lin",
        "--to-skill", "fail-closed-auth-audit",
        "--min-helpful", "1",
    ]) == 0
    grad_out = json.loads(capsys.readouterr().out)
    assert grad_out["status"] == "graduated"
    assert Path(grad_out["skill_path"]).is_file()

    # `porg skills` immediately discovers the newly graduated skill!
    assert cli_main(["--workspace", str(proj), "--json", "skills"]) == 0
    sk_out = json.loads(capsys.readouterr().out)
    assert any(s["name"] == "fail-closed-auth-audit" and s["source_host"] == "org" for s in sk_out["skills"])

    # A brand-new Person (`eng_new`) can immediately equip & receive the graduated skill in their prompt!
    assert cli_main([
        "--workspace", str(proj), "people", "create", "eng_new",
        "--persona", "engineer", "--skill", "fail-closed-auth-audit",
    ]) == 0
    assert cli_main(["--workspace", str(proj), "people", "assign", "engineer", "eng_new"]) == 0
    _ = capsys.readouterr()

    sched = TaskScheduler(proj, workspace_root=proj)
    assert sched.project is not None
    sched.project.set_goal_status("active")
    b = sched.prepare_step("dev_cycle", persona_name="engineer", protocol="HANDOFF", task_prompt="Audit Redis auth timeout")
    assert "fail-closed-auth-audit" in b["expanded_skills"]
    assert "fail closed with HTTP 503" in Path(b["prompt_path"]).read_text(encoding="utf-8")

    # Non-general project cards MUST be blocked from graduating into shared skills
    reg = PeopleRegistry(proj)
    arc = reg.require("arc_lin")
    arc.add_card(
        card_id="dirty-note",
        title="One-off fix",
        body="Remember 2026-12-25 PR #4219 hotfix.",
        general=False,
    )
    arc.record_card_use("dirty-note", helpful=True)
    with pytest.raises(ValueError, match="general=False"):
        arc.graduate_to_skill("dirty-skill", card_ids=["dirty-note"])
    # And even if general=true is manually edited on disk, Answer-Guard STILL blocks graduation!
    dirty_path = arc.cards_dir / "dirty-note.md"
    dirty_path.write_text(dirty_path.read_text(encoding="utf-8").replace("general: false", "general: true"), encoding="utf-8")
    with pytest.raises(ValueError, match="Answer-Guard"):
        arc.graduate_to_skill("dirty-skill", card_ids=["dirty-note"])
