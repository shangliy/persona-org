"""Checks on frozen benchmark receipts. This suite never dispatches a model."""
from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest


SUITE = Path(__file__).parents[1] / "benchmarks" / "organization"
compare = runpy.run_path(str(SUITE / "compare.py"))["compare"]


def report(name):
    return json.loads((SUITE / "results" / f"{name}.json").read_text())


def test_same_suite_and_explicit_denominator():
    runner = runpy.run_path(str(SUITE / "run.py"))
    fingerprint = runner["digest"](SUITE, [
        SUITE / f for f in ("cases.json", "people.json", "sequence.org.py", "run.py")
    ])
    cases = json.loads((SUITE / "cases.json").read_text())
    keys = {f"{family}/{variant}" for family, case in cases.items() for variant in case["goals"]}
    for name in ("main", "planning", "runtime", "combined", "candidate"):
        data = report(name)
        assert data["suite"] == fingerprint
        assert set(data["previews"]) == keys
        assert data["independently_accepted_task_rate"] is None
        assert data["budget_usd"] == 0
        for key, row in data["previews"].items():
            case = cases[key.split("/")[0]]
            assert row["checks"]["route"] == (row["route"] == case["route"])
            assert row["checks"]["preview_only"]


def test_dont_hide_regressions_behind_gains():
    diff = compare(report("main"), report("combined"))
    assert "porg/mixed/route" in diff["regressions"]
    assert "paper/zh/route" in diff["gains"]
    assert "runtime/terminal" in diff["added"]
    fixed = compare(report("combined"), report("candidate"))
    assert not fixed["regressions"] and not fixed["remaining_failures"]


@pytest.mark.parametrize("field", ["budget_usd", "suite", "runtime", "previews"])
def test_reject_incomparable_runs(field):
    baseline = report("combined")
    invalid = deepcopy(baseline)
    invalid[field] = {"budget_usd": 1, "suite": "other", "runtime": None, "previews": {}}[field]
    with pytest.raises(ValueError):
        compare(baseline, invalid)
