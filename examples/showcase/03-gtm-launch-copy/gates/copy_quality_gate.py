#!/usr/bin/env python3
"""Deterministic Anti-Slop & Launch Copy Quality Gate for Showcase 03."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

SLOP_PATTERNS = [
    (r"\brevolutionary\b", "revolutionary"),
    (r"\bgame[- ]chang(?:er|ing)\b", "game-changing"),
    (r"\bseamless(?:ly)?\b", "seamless"),
    (r"\bnext[- ]gen(?:eration)?\b", "next-gen"),
    (r"\bunleash(?:es|ing)?\b", "unleash"),
    (r"\bsupercharge(?:s|d)?\b", "supercharge"),
]
PLACEHOLDER_PATTERNS = [
    (r"\b(?:TODO|TBD|FIXME)\b", "TODO/TBD"),
    (r"https?://example\.com\b", "example.com"),
]
EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def audit_copy(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    errors: list[str] = []

    slop = [lbl for pat, lbl in SLOP_PATTERNS if re.search(pat, text, re.I)]
    if slop:
        errors.append(f"AI-slop clichés detected: {slop}")

    placeholders = [lbl for pat, lbl in PLACEHOLDER_PATTERNS if re.search(pat, text)]
    if placeholders:
        errors.append(f"Unresolved placeholders detected: {placeholders}")

    for m in re.finditer(r"(?m)^(?:Title:\s*)?(Show HN:\s*.+)$", text):
        title = m.group(1).strip()
        if len(title) > 80:
            errors.append(f"Show HN title exceeds 80 chars ({len(title)})")
        if EMOJI_RE.search(title):
            errors.append("Show HN title contains emoji")

    if not re.search(r"```(?:bash|sh)\s+[\s\S]*?(?:uv|pip|porg|curl)", text, re.I):
        errors.append("Missing runnable 1-command CLI install snippet")

    if not re.search(r"\b\d+(?:\.\d+)?%|\b\d+/\d+\b", text):
        errors.append("Missing concrete numeric proof metric")

    return {"status": "PASS" if not errors else "FAIL", "errors": errors}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    res = audit_copy(args.input)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    print(f"[copy_quality_gate] {res['status']} | errors={len(res['errors'])}")
    for e in res["errors"]:
        print(f"  ERROR: {e}", file=sys.stderr)
    return 0 if res["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
