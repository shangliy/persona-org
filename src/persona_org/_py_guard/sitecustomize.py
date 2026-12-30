"""Prevent Python 3.10/3.11 stdlib ``copy.py`` (``from org.python.core import PyStringMap``)
from accidentally executing a persona-org workspace ``org.py`` OrgDSL blueprint as a Jython
``org`` package.

Active only when ``sys.version_info < (3, 12)`` and a standalone ``org.py`` OrgDSL file (not a
real ``org/`` package) is present on ``cwd`` or ``sys.path``. Safely chains any downstream
``sitecustomize.py`` on ``sys.path``.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

_THIS_DIR = os.path.abspath(str(Path(__file__).resolve().parent))
_ORG_DSL_MARKERS = ("Project(", "Person.use(", "Loop(", "Slot(", "Gate(")


def _has_standalone_org_dsl() -> bool:
    search_dirs: list[Path] = [Path.cwd()]
    for entry in sys.path:
        if not entry:
            search_dirs.append(Path.cwd())
        else:
            p = Path(entry)
            if p.is_dir():
                search_dirs.append(p)
    seen: set[str] = set()
    for base in search_dirs:
        try:
            key = str(base.resolve())
        except OSError:
            continue
        if key in seen:
            continue
        seen.add(key)
        if (base / "org" / "__init__.py").is_file():
            # Real `org` package takes precedence; never shadow it.
            return False
        org_file = base / "org.py"
        if org_file.is_file():
            try:
                head = org_file.read_text(encoding="utf-8", errors="ignore")[:4096]
            except OSError:
                return False
            if any(tok in head for tok in _ORG_DSL_MARKERS):
                return True
    return False


if sys.version_info < (3, 12) and "org" not in sys.modules and _has_standalone_org_dsl():
    # Causes `from org.python.core import PyStringMap` in Python 3.10/3.11 copy.py to raise
    # ModuleNotFoundError (subclass of ImportError), which copy.py catches cleanly.
    sys.modules["org"] = None  # type: ignore[assignment]

# Chain any existing downstream sitecustomize.py so user/venv customization still executes.
for _p in list(sys.path):
    if not _p:
        continue
    if os.path.abspath(_p) == _THIS_DIR:
        continue
    _cand = Path(_p) / "sitecustomize.py"
    if _cand.is_file():
        _spec = importlib.util.spec_from_file_location("_persona_org_downstream_sitecustomize", _cand)
        if _spec is not None and _spec.loader is not None:
            _mod = importlib.util.module_from_spec(_spec)
            _spec.loader.exec_module(_mod)
        break
