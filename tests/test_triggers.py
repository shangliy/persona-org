"""Tests for 5-layer cross-host Trigger Compiler and collision-free disambiguation."""

from __future__ import annotations

import json
from pathlib import Path

from persona_org.cli import main as cli_main
from persona_org.triggers import (
    TriggerEntry,
    compile_host_triggers,
    discover_triggers,
    lint_triggers,
    parse_trigger_prompt,
)


def _make_entry(slug: str, *, kind: str = "team", scope: str = "pool") -> TriggerEntry:
    cid = f"porg:{slug}" if kind == "team" else f"porg:@{slug}"
    return TriggerEntry(
        slug=slug,
        kind=kind,
        scope=scope,
        canonical_id=cid,
        qualified_id=f"{scope}:{slug}",
        source_path=f"/tmp/{scope}/{slug}.org.py",
        description=f"Test {kind} {slug}",
    )


def test_explicit_namespaced_triggers_dispatch_across_all_sigils() -> None:
    entries = [_make_entry("openai-interview-studio"), _make_entry("rev_code", kind="person")]
    for sigil in (
        "/porg:openai-interview-studio run Drill 1A",
        "$porg-openai-interview-studio run Drill 1A",
        "/porg-openai-interview-studio run Drill 1A",
        "@@openai-interview-studio run Drill 1A",
        "@porg/openai-interview-studio run Drill 1A",
        "@porg:openai-interview-studio run Drill 1A",
    ):
        res = parse_trigger_prompt(sigil, entries)
        assert res["ok"] is True, sigil
        assert res["mode"] == "explicit_dispatch", sigil
        assert res["trigger"]["canonical_id"] == "porg:openai-interview-studio"
        assert res["task"] == "run Drill 1A"


def test_layer2_lexer_ignores_code_blocks_emails_decorators_and_mid_sentence_mentions() -> None:
    entries = [_make_entry("review"), _make_entry("dataclass"), _make_entry("team")]
    safe_inputs = [
        "```python\n@@review\n@team\n```",
        "`@@review` should not fire inside inline code",
        "Contact alice@team.example.com about the PR",
        "Please ask @team to check this later in the sentence",
        "@dataclass\nclass Payload:\n    x: int",
        "@team(strict=True)\ndef helper():\n    pass",
    ]
    for prompt in safe_inputs:
        res = parse_trigger_prompt(prompt, entries)
        assert res["ok"] is True and res["mode"] == "none", f"Unexpected trigger on: {prompt!r} -> {res}"


def test_layer4_bare_at_mention_never_auto_executes_requires_confirmation() -> None:
    entries = [_make_entry("tech-report-studio")]
    res = parse_trigger_prompt("@tech-report-studio polish Section 5", entries)
    assert res["ok"] is False
    assert res["mode"] == "confirm_required"
    assert res["requires_confirmation"] is True
    assert "@@tech-report-studio" in res["suggested_explicit"]
    assert res["task"] == "polish Section 5"


def test_layer3_fail_closed_duplicate_slug_and_scope_qualification() -> None:
    entries = [
        _make_entry("audit", scope="local"),
        _make_entry("audit", scope="pool"),
    ]
    lint_res = lint_triggers(entries)
    assert lint_res["ok"] is False
    assert any(e["code"] == "DUPLICATE_SLUG" for e in lint_res["errors"])

    # Unqualified explicit trigger must fail closed instead of silently shadowing
    blocked = parse_trigger_prompt("@@audit check auth.py", entries)
    assert blocked["ok"] is False
    assert blocked["mode"] == "collision_blocked"
    assert "@@local:audit" in blocked["disambiguate_hints"]
    assert "@@pool:audit" in blocked["disambiguate_hints"]

    # Qualified explicit trigger resolves deterministically
    resolved = parse_trigger_prompt("@@local:audit check auth.py", entries)
    assert resolved["ok"] is True
    assert resolved["mode"] == "explicit_dispatch"
    assert resolved["trigger"]["qualified_id"] == "local:audit"


def test_lint_flags_host_reserved_keywords_and_strict_mode() -> None:
    entries = [_make_entry("review"), _make_entry("workspace")]
    warn_res = lint_triggers(entries, strict=False)
    assert warn_res["ok"] is True
    assert len(warn_res["warnings"]) == 2
    assert all(w["code"] == "HOST_RESERVED_COLLISION" for w in warn_res["warnings"])

    strict_res = lint_triggers(entries, strict=True)
    assert strict_res["ok"] is False
    assert len(strict_res["errors"]) == 2


def test_compile_host_triggers_emits_idiomatic_collision_free_files(tmp_path: Path) -> None:
    entries = [_make_entry("tech-report-studio"), _make_entry("rev_code", kind="person")]
    res = compile_host_triggers(entries, host="all", dest=tmp_path)
    assert res["ok"] is True
    assert res["compiled_count"] == 8  # 2 entries x 4 hosts

    claude_file = tmp_path / ".claude" / "commands" / "porg" / "tech-report-studio.md"
    codex_file = tmp_path / ".codex" / "skills" / "porg-tech-report-studio" / "SKILL.md"
    cursor_file = tmp_path / ".cursor" / "commands" / "porg-tech-report-studio.md"
    agy_file = tmp_path / ".agents" / "workflows" / "porg-tech-report-studio.md"
    assert claude_file.is_file()
    assert "disable-model-invocation: true" in claude_file.read_text(encoding="utf-8")
    assert codex_file.is_file()
    assert "$porg-tech-report-studio" in codex_file.read_text(encoding="utf-8")
    assert cursor_file.is_file()
    assert agy_file.is_file()


def test_compile_blocks_on_duplicate_slug_collision(tmp_path: Path) -> None:
    entries = [_make_entry("dup", scope="local"), _make_entry("dup", scope="pool")]
    res = compile_host_triggers(entries, host="all", dest=tmp_path)
    assert res["ok"] is False
    assert res["compiled_files"] == []


def test_discover_and_cli_trigger_subcommands(tmp_path: Path, capsys) -> None:
    pool = tmp_path / "pool"
    (pool / "orgs" / "blueprints").mkdir(parents=True)
    (pool / "orgs" / "blueprints" / "porg-radar-evolve-studio.org.py").write_text(
        '"""Radar studio."""\n', encoding="utf-8"
    )
    (pool / "people" / "rev_code").mkdir(parents=True)
    (pool / "people" / "rev_code" / "PERSON.yaml").write_text(
        "person_id: rev_code\ndisplay_name: Reviewer\npersona: blind_reviewer\n",
        encoding="utf-8",
    )

    entries = discover_triggers(workspace=tmp_path / "empty_ws", pool_home=pool)
    assert {e.slug for e in entries} == {"porg-radar-evolve-studio", "rev_code"}

    rc = cli_main(["--json", "trigger", "lint", "--pool-home", str(pool)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["total_triggers"] == 2

    rc_res = cli_main(
        ["--json", "trigger", "resolve", "@@porg-radar-evolve-studio scan 2026 papers", "--pool-home", str(pool)]
    )
    assert rc_res == 0
    res_out = json.loads(capsys.readouterr().out)
    assert res_out["mode"] == "explicit_dispatch"
    assert res_out["trigger"]["canonical_id"] == "porg:porg-radar-evolve-studio"

    out_dir = tmp_path / "compiled"
    rc_cmp = cli_main(
        ["--json", "trigger", "compile", "--host", "claude-code", "--dest", str(out_dir), "--pool-home", str(pool)]
    )
    assert rc_cmp == 0
    cmp_out = json.loads(capsys.readouterr().out)
    assert cmp_out["ok"] is True and cmp_out["compiled_count"] == 2
