#!/usr/bin/env python3
"""Deterministic Paper Claim-to-Log Forensics Gate for Showcase 02."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys


def audit_paper(draft_path: Path, logs_path: Path) -> dict:
    draft = draft_path.read_text(encoding="utf-8")
    logs = json.loads(logs_path.read_text(encoding="utf-8"))
    errors: list[str] = []

    if re.search(r"\b(?:TODO|TBD|FIXME|XX%)\b", draft):
        errors.append("Unresolved TODO/TBD/XX% placeholder present in manuscript")

    # Check claimed percentage delta against raw logs delta_f1
    true_delta = float(logs["delta_f1"])
    for m in re.finditer(r"\+(\d+(?:\.\d+)?)%\s*F1", draft, re.I):
        claimed = float(m.group(1))
        if abs(claimed - true_delta) > 0.15:
            errors.append(
                f"Claimed delta +{claimed}% F1 contradicts raw eval_logs.json delta_f1=+{true_delta}%"
            )

    # Forbid "statistical significance" claim when 95% CIs overlap
    if logs.get("ci_overlaps") and re.search(r"(?:clear\s+)?statistical\s+significance|statistically\s+significant", draft, re.I):
        errors.append(
            "Overclaim: draft claims statistical significance while eval_logs.json reports overlapping 95% CIs"
        )

    # Require explicit seed count & CI mention
    if str(logs["seeds"]) not in draft or "CI" not in draft:
        errors.append("Missing explicit seed count or 95% CI reporting in manuscript")

    if not re.search(r"(?im)^##\s+Limitations", draft):
        errors.append("Missing Limitations section")

    return {
        "status": "PASS" if not errors else "FAIL",
        "true_delta_f1": true_delta,
        "ci_overlaps": bool(logs.get("ci_overlaps")),
        "errors": errors,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--draft", type=Path, required=True)
    ap.add_argument("--logs", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    res = audit_paper(args.draft, args.logs)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    print(f"[paper_forensics_gate] {res['status']} | errors={len(res['errors'])}")
    for e in res["errors"]:
        print(f"  ERROR: {e}", file=sys.stderr)
    return 0 if res["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
