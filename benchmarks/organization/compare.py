"""Compare like-for-like process checks. A regression is never offset by a gain."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def checks(report):
    results = {"guard/missing_reviewer": report["missing_reviewer_reported"]}
    for name, row in report["previews"].items():
        for check, value in row["checks"].items():
            results[f"{name}/{check}"] = value
    if report["runtime"] is not None:
        results.update({"runtime/" + k: v for k, v in report["runtime"]["checks"].items()})
    if not all(type(v) is bool for v in results.values()):
        raise ValueError("Non-boolean process check")
    return results


def compare(before, after):
    if before["suite"] != after["suite"] or before["budget_usd"] != after["budget_usd"]:
        raise ValueError("Cannot compare different suites or budgets")
    old, new = checks(before), checks(after)
    if old.keys() - new.keys():
        raise ValueError("Candidate omitted previously measured checks")
    return {
        "gains": sorted(k for k in old if not old[k] and new[k]),
        "regressions": sorted(k for k in old if old[k] and not new[k]),
        "added": sorted(new.keys() - old.keys()),
        "remaining_failures": sorted(k for k in new if not new[k]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--check", action="store_true", help="Fail on any unresolved process check or missing runtime")
    args = parser.parse_args()
    candidate = json.loads(args.after.read_text())
    result = compare(json.loads(args.before.read_text()), candidate)
    print(json.dumps(result, indent=2))
    if args.check and (result["remaining_failures"] or candidate["runtime"] is None):
        raise SystemExit(1)
