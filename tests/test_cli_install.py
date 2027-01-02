"""Verify the user-facing installer and the team example without touching real profiles."""
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from persona_org.cli import main
from persona_org.dx import INSTALL_HOSTS

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "profiles"))
    return tmp_path


def test_install_selected_targets_and_repeat(home, capsys):
    args = ["install", "claude", "codex", "codex", "--json"]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert [h["host"] for h in result["installed_hosts"]] == ["claude", "codex"]
    assert sorted(result["starters"]["people_installed"]) == ["eng_dev", "prof_paper", "rev_code"]
    assert not (home / ".gemini").exists()
    assert not (home / ".cursor").exists()
    profile = home / "profiles/people/rev_code/PERSON.yaml"
    with profile.open("a") as out:
        out.write("\n# Personal change\n")
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "up_to_date"
    assert profile.read_text().endswith("# Personal change\n")


def test_install_all_matches_documented_commands(home, capsys):
    assert main(["install", "all"]) == 0
    assert "Starter profiles added 3" in capsys.readouterr().out
    guide = (ROOT / "INSTALL.md").read_text()
    for host in [*INSTALL_HOSTS, "all"]:
        assert f"&& porg install {host}\n" in guide
    for directory in INSTALL_HOSTS.values():
        assert f"$HOME/{directory}/" in guide
        for name in ("porg", "persona-org", "forge-person"):
            doc = (home / directory / name / "SKILL.md").read_text()
            assert yaml.safe_load(doc.split("---")[1])["name"] == name


def test_conflicting_shortcut_prevents_partial_install(home, capsys):
    shortcut = home / ".gemini/skills/porg/SKILL.md"
    shortcut.parent.mkdir(parents=True)
    shortcut.write_text("custom")
    args = ["install", "codex", "gemini", "--json"]
    assert main(args) == 1
    assert str(shortcut) in json.loads(capsys.readouterr().out)["error"]
    assert not (home / ".agents").exists()
    assert not (home / "profiles").exists()
    assert shortcut.read_text() == "custom"
    assert main(args + ["--force"]) == 0
    assert "name: porg" in shortcut.read_text()


def test_linked_skill_is_never_replaced(home):
    sentinel = home / "original"
    sentinel.write_text("keep")
    linked = home / ".cursor/skills/persona-org/SKILL.md"
    linked.parent.mkdir(parents=True)
    linked.symlink_to(sentinel)
    assert main(["install", "cursor", "--force"]) == 1
    assert sentinel.read_text() == "keep"


def test_unregistered_profile_directory_survives_install(home):
    note = home / "profiles/people/eng_dev/draft.txt"
    note.parent.mkdir(parents=True)
    note.write_text("work in progress")
    assert main(["install", "claude"]) == 1
    assert note.read_text() == "work in progress"


def test_shared_skill_replay_matches_readme(home):
    output = subprocess.check_output(
        [sys.executable, str(ROOT / "examples/replay_sequence.py")], text=True
    )
    readme = (ROOT / "README.md").read_text()
    assert output in readme
    assert "SEQUENCE_COMPLETE 6 unique runs" in output
    opening = readme.split("## Quick start")[0]
    assert all(f"**{name} ·" in opening for name in ("Person", "Skill", "Workflow"))
