"""Regression test ensuring all 4 cross-domain showcases compile, fail-before/pass-after gates, evolve, and verify ERC receipts."""

from __future__ import annotations

import importlib.util
from pathlib import Path


def test_all_four_cross_domain_showcases_pass_end_to_end() -> None:
    runner_path = Path(__file__).resolve().parent.parent / "examples" / "showcase" / "run_showcase.py"
    spec = importlib.util.spec_from_file_location("showcase_runner", runner_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    rows = mod.run_all_showcases()
    assert len(rows) == 4
    assert [r["id"] for r in rows] == [
        "01-security-pr-audit",
        "02-paper-claim-forensics",
        "03-gtm-launch-copy",
        "04-growth-and-erc-receipt",
    ]
    for r in rows[:3]:
        assert r["gate_before"].startswith("FAIL")
        assert r["gate_after"].startswith("PASS")
        assert r["blind_critics"] >= 1
    assert "ERC verified" in rows[3]["gate_after"]
