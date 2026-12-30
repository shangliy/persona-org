"""Regression tests added by repo-maintainer-studio patrol."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys

import pytest

from persona_org.ablation import audit_prose_bloat
from persona_org.gate import GateSpec, inject_org_shadow_guard, run_gate
from persona_org.triggers import TriggerEntry, _render_host_file


def test_org_shadow_guard_blocks_python310_311_copy_import_without_shadowing_real_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulate Python 3.10/3.11 copy.py (`from org.python.core import PyStringMap`) in an OrgDSL dir."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "org.py").write_text(
        'project = Project("Demo", project_id="demo")\n',
        encoding="utf-8",
    )

    # 1. Verify inject_org_shadow_guard prepends _py_guard only when org.py exists
    env = inject_org_shadow_guard({"PYTHONPATH": str(ws)}, ws)
    parts = env["PYTHONPATH"].split(os.pathsep)
    assert parts[0].endswith("_py_guard")
    assert parts[1] == str(ws)

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    env_empty = inject_org_shadow_guard({}, empty_dir)
    assert "PYTHONPATH" not in env_empty

    # 2. Simulate Python 3.11 child startup loading _py_guard/sitecustomize.py
    guard_script = Path(parts[0]) / "sitecustomize.py"
    assert guard_script.is_file()

    # Subprocess simulates Python 3.11 executing sitecustomize.py then `from org.python.core import PyStringMap`
    sim_code = (
        "import importlib.util, pathlib, sys\n"
        "sys.version_info = (3, 11, 9, 'final', 0)\n"
        "sys.modules.pop('org', None)\n"
        f"spec = importlib.util.spec_from_file_location('sitecustomize', {str(guard_script)!r})\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "try:\n"
        "    from org.python.core import PyStringMap\n"
        "    raise SystemExit('unexpected_success')\n"
        "except ImportError:\n"
        "    print('GUARD_OK')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", sim_code],
        cwd=str(ws),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "GUARD_OK" in proc.stdout

    # 3. Verify run_gate runs python3 subprocess cleanly inside workspace with org.py
    res = run_gate(
        ws,
        GateSpec(name="smoke", cmd=f"{sys.executable} -c \"import copy; print('COPY_OK')\""),
        record_decision=False,
    )
    assert res["ok"] is True

    # 4. Verify a real `org/` package with `__init__.py` is NOT shadowed
    real_ws = tmp_path / "real_org_pkg"
    (real_ws / "org").mkdir(parents=True)
    (real_ws / "org" / "__init__.py").write_text("VALUE = 42\n", encoding="utf-8")
    (real_ws / "org.py").write_text('project = Project("Ignored", project_id="x")\n', encoding="utf-8")
    real_sim = (
        "import importlib.util, sys\n"
        "sys.version_info = (3, 11, 9, 'final', 0)\n"
        "sys.modules.pop('org', None)\n"
        f"spec = importlib.util.spec_from_file_location('sitecustomize', {str(guard_script)!r})\n"
        "mod = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(mod)\n"
        "import org\n"
        "assert org.VALUE == 42\n"
        "print('REAL_PKG_OK')\n"
    )
    proc_real = subprocess.run(
        [sys.executable, "-c", real_sim],
        cwd=str(real_ws),
        env=inject_org_shadow_guard({"PYTHONPATH": str(real_ws)}, real_ws),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc_real.returncode == 0, proc_real.stdout + proc_real.stderr
    assert "REAL_PKG_OK" in proc_real.stdout


def test_audit_prose_bloat_skips_yaml_frontmatter_but_flags_body_dates(tmp_path: Path) -> None:
    cards_dir = tmp_path / "cards"
    cards_dir.mkdir()
    clean_card = cards_dir / "c1.md"
    clean_card.write_text(
        "---\n"
        "id: c1\n"
        "created: '2026-12-29'\n"
        "last_used: '2026-12-29'\n"
        "tags:\n"
        "  - principal_architect_private\n"
        "---\n\n"
        "# Concrete Card\n\n"
        "Always run a failing test before patching.\n",
        encoding="utf-8",
    )
    res_clean = audit_prose_bloat(tmp_path)
    assert res_clean["ephemeral_drift"] == []

    dirty_card = cards_dir / "c2.md"
    dirty_card.write_text(
        "---\n"
        "id: c2\n"
        "created: '2026-12-29'\n"
        "---\n\n"
        "# Body Date Drift\n\n"
        "As of 2026-12-29 all tests pass.\n",
        encoding="utf-8",
    )
    res_dirty = audit_prose_bloat(tmp_path)
    assert len(res_dirty["ephemeral_drift"]) == 1
    assert res_dirty["ephemeral_drift"][0]["file"].endswith("c2.md")


def test_compiled_trigger_defaults_to_public_persona_org_home() -> None:
    entry = TriggerEntry(
        slug="audit-team",
        kind="team",
        scope="pool",
        canonical_id="porg:audit-team",
        qualified_id="pool:audit-team",
        source_path="orgs/audit.org.py",
        description="Run isolated code audit",
    )
    _, content = _render_host_file(entry, "claude-code")
    assert "$HOME/.persona-org" in content
    assert "persona-pool" not in content
