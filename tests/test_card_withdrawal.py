import json

import pytest

from persona_org.cli import main
from persona_org.people import PeopleRegistry


@pytest.fixture
def pool(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "home"))
    (tmp_path / "teams").mkdir()
    registry = PeopleRegistry(tmp_path)
    for scope in ("global", "local"):
        person = registry.create("editor", persona="engineer", scope=scope)
        person.add_card(card_id="focus", title="Positioning", body="Check differentiation")
        person.add_card(card_id="other", title="Other", body="Unrelated", today="2000-01-01")
    return person, ["--workspace", str(tmp_path), "--json", "people", "evolve", "editor"]


def test_withdraw_one_card_preview_then_apply(pool, capsys):
    person, cmd = pool
    for flags, status in [([], "preview"), (["--apply"], "evicted")]:
        assert main([*cmd, "--card", "focus", *flags]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["scope"] == "local"
        assert result["card_id"] == "focus"
        assert result["title"] == "Positioning"
        assert result["status"] == status
        assert result["applied"] == bool(flags)
        assert [c.id for c in person.list_cards()] == (["other"] if flags else ["focus", "other"])

    assert main([*cmd, "--card", "focus", "--apply"]) == 1
    assert [c.id for c in person.list_cards()] == ["other"]
    assert [c.id for c in PeopleRegistry().require("editor").list_cards()] == ["focus", "other"]


def test_invalid_target_never_runs_bulk_eviction(pool):
    person, cmd = pool
    for invalid in ("", "unknown"):
        assert main([*cmd, "--card", invalid, "--apply"]) == 1
    with pytest.raises(SystemExit) as error:
        main([*cmd, "--card", "focus", "--stale-days", "0", "--apply"])
    assert error.value.code == 2
    assert [c.id for c in person.list_cards()] == ["focus", "other"]


def test_bulk_eviction_is_unchanged(pool, capsys):
    person, cmd = pool
    assert main(cmd) == 0
    result = json.loads(capsys.readouterr().out)
    assert [c["id"] for c in result["eviction_candidates"]] == ["other"]
    assert [c.id for c in person.list_cards()] == ["focus", "other"]
    assert main([*cmd, "--stale-days", "30", "--apply"]) == 0
    assert [c.id for c in person.list_cards()] == ["focus"]
