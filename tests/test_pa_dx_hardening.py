"""Regression tests for PA-caught DX hardening (`--version`, non-git Gate hint, `--synth --dest` UX)."""

from __future__ import annotations

from pathlib import Path

import pytest

from persona_org import __version__
from persona_org.cli import main as cli_main
from persona_org.gate import GateSpec, run_gate


def test_cli_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli_main(["--version"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert f"persona-org {__version__}" in out


def test_non_git_workspace_gate_returns_actionable_hint(tmp_path: Path) -> None:
    ws = tmp_path / "plain_dir"
    ws.mkdir()
    rep = run_gate(
        ws,
        GateSpec(name="verify_gate", cmd="true", require_non_empty_diff=True),
        record_decision=False,
    )
    assert rep["ok"] is False
    assert any("GIT_DIFF_ERROR" in f and "git init" in f for f in rep["failures"])
    assert not any("--no-index" in f for f in rep["failures"])


def test_new_synth_with_dest_prints_compile_summary_and_without_dest_prints_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / ".porg_home"))

    dest = tmp_path / "my_app"
    rc = cli_main(["new", "Fix FastAPI auth bug", "--synth", "--dest", str(dest)])
    assert rc == 0
    out_dest = capsys.readouterr().out
    assert "Compiled org.py ->" in out_dest
    assert (dest / "PROJECT.yaml").is_file()

    rc_stdout = cli_main(["new", "Fix FastAPI auth bug", "--synth"])
    assert rc_stdout == 0
    out_raw = capsys.readouterr().out
    assert "project = Project(" in out_raw
