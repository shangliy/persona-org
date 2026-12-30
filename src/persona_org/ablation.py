"""Blinded ablation pruning & prose-bloat audit for self-evolving personas and skills.

Inspired by `/no-prose` and `/reflect`:
1. `audit_prose_bloat`: flags prose rules in `SKILL.md` / `PERSONA.md` / `AGENTS.md` / cards
   that should be converted into deterministic `Gate(...)` or `validators=[...]` checks and deleted,
   plus ephemeral drift (commit SHAs, hardcoded counts/dates), AI-slop, and duplicate bullets.
2. `strip_identifying_metadata` & `blind_ablation_candidates`: strips SHAs, branches, arm labels,
   and author trailers, then deterministically shuffles arms into anonymized `Candidate A/B/C`.
3. `evaluate_blinded_ablation`: enforces a pre-registered prune bar across replicates
   (`full` vs `minimal` and optional `domain_only`) with cross-family judge verification,
   emitting a fail-closed `PROMOTE`, `PRUNE`, or `INCONCLUSIVE` verdict.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
from typing import Any

from .context import estimate_tokens
from .spec import MAX_PERSONA_BODY_BYTES, lint_prose_anti_slop, normalize_family


_MECHANICAL_RULE_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "test_command_in_prose",
        "Move test execution into `Gate(cmd='...')` instead of repeating it in prose.",
        re.compile(r"\b(?:always\s+run|must\s+run|run|make\s+sure\s+to\s+run)\s+`?(?:pytest|npm\s+test|cargo\s+test|go\s+test|vitest|jest|unittest)\b", re.I),
    ),
    (
        "lint_format_in_prose",
        "Enforce lint/format/typecheck via `Gate(cmd='...')` or repo linter config and delete the prose.",
        re.compile(r"\b(?:always\s+run|must\s+pass|run|enforce)\s+`?(?:ruff|mypy|flake8|black|eslint|prettier|tsc|pyright|clippy|gofmt)\b", re.I),
    ),
    (
        "diff_requirement_in_prose",
        "Enforce non-empty/changed diffs via `Gate(require_non_empty_diff=True)` instead of prose.",
        re.compile(r"\b(?:must\s+not\s+be\s+empty\s+diff|non-?empty\s+diff|make\s+concrete\s+code\s+edits\s+before\s+submitting)\b", re.I),
    ),
    (
        "secret_ban_in_prose",
        "Enforce secret hygiene via Answer-Guard / pre-commit scanner rather than prose reminders.",
        re.compile(r"\b(?:never\s+commit|do\s+not\s+commit)\s+(?:api\s+keys?|secrets?|\.env|credentials|tokens?)\b", re.I),
    ),
    (
        "line_limit_in_prose",
        "Enforce file/function line limits via linter config (`Gate`) instead of prose.",
        re.compile(r"\b(?:keep|stay|limit)\s+(?:files?|functions?|lines?)\s+(?:under|below|<=)\s+\d+\s+(?:lines?|chars?|characters)\b", re.I),
    ),
)

_EPHEMERAL_DRIFT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hardcoded_commit_sha", re.compile(r"\b(?:commit|sha|rev)\s+[0-9a-f]{7,40}\b", re.I)),
    ("hardcoded_calendar_date", re.compile(r"\b202\d-\d{2}-\d{2}\b")),
    ("hardcoded_test_or_line_count", re.compile(r"\b\d{2,5}\s+(?:passed|tests?\s+pass(?:ed|ing)?|lines?\s+of\s+code)\b", re.I)),
    ("hardcoded_pr_number", re.compile(r"\bPR\s*#\d{1,5}\b")),
)

_SHA_REDACT_RE = re.compile(r"\b(?:commit\s+|index\s+)?[0-9a-f]{7,40}\b", re.I)
_BRANCH_REDACT_RE = re.compile(
    r"(?:On branch\s+\S+|HEAD\s*->\s*\S+|refs/heads/\S+|\bbranch[:=]\s*[\w./-]+)",
    re.I,
)
_ARM_LABEL_REDACT_RE = re.compile(
    r"(?:\[(?:arm|variant|condition)=[^\]]+\]|\b(?:full|domain[_-]?only|minimal)[-_ ]?(?:arm|variant|candidate|branch|run|prompt)\b)",
    re.I,
)
_TRAILER_REDACT_RE = re.compile(
    r"^(?:Author|Signed-off-by|Co-authored-by|Reviewed-by):.*$",
    re.I | re.M,
)

_SKIP_DIR_NAMES = frozenset({".git", ".team", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache"})


def strip_identifying_metadata(text: str) -> str:
    """Strip SHAs, branch names, arm labels, and author trailers before blinded judging."""
    out = str(text or "")
    out = _TRAILER_REDACT_RE.sub("[REDACTED_TRAILER]", out)
    out = _BRANCH_REDACT_RE.sub("[REDACTED_BRANCH]", out)
    out = _ARM_LABEL_REDACT_RE.sub("[REDACTED_ARM]", out)
    out = _SHA_REDACT_RE.sub("[REDACTED_SHA]", out)
    return out


def blind_ablation_candidates(
    arm_artifacts: dict[str, str],
    *,
    seed: str = "",
) -> dict[str, Any]:
    """Anonymize and deterministically shuffle ablation arms into `Candidate A/B/C`.

    The judge receives only `candidates` (stripped of identifying metadata); the caller keeps
    `reveal_key` to unblind judge scores afterward.
    """
    if not isinstance(arm_artifacts, dict) or len(arm_artifacts) < 2:
        raise ValueError("blind_ablation_candidates requires a mapping of at least 2 arms")
    clean_arms: list[tuple[str, str]] = []
    seen_arms: set[str] = set()
    for k, v in arm_artifacts.items():
        if not isinstance(k, str) or not k.strip():
            raise ValueError("Ablation arm name must be a non-empty string")
        arm = k.strip()
        if arm in seen_arms:
            raise ValueError(f"Duplicate ablation arm name after stripping whitespace: {arm!r}")
        seen_arms.add(arm)
        clean_arms.append((arm, strip_identifying_metadata(str(v or ""))))

    # Deterministic permutation keyed by seed + arm names
    def _sort_key(pair: tuple[str, str]) -> str:
        raw = f"{seed}|{pair[0]}|{len(clean_arms)}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    shuffled = sorted(clean_arms, key=_sort_key)
    candidates: list[dict[str, str]] = []
    reveal_key: dict[str, str] = {}
    for idx, (arm_name, blinded_text) in enumerate(shuffled):
        label = f"Candidate {chr(ord('A') + idx)}"
        candidates.append({"label": label, "content": blinded_text})
        reveal_key[label] = arm_name

    return {
        "candidates": candidates,
        "reveal_key": reveal_key,
        "arm_count": len(candidates),
    }


def _canonical_family(raw: str) -> str:
    """Normalize provider aliases AND model slugs (e.g. 'claude-3-7-sonnet' -> 'anthropic')."""
    txt = str(raw or "").strip()
    if not txt:
        return ""
    via_model = normalize_family("openrouter", model=txt)
    if via_model != "openrouter":
        return via_model
    return normalize_family(txt)


def _strict_float(val: Any, *, label: str) -> float:
    if type(val) is bool or not isinstance(val, (int, float)):
        raise ValueError(f"{label} must be a real number (not bool), got {val!r}")
    f = float(val)
    if f != f or f in (float("inf"), float("-inf")):
        raise ValueError(f"{label} must be finite, got {val!r}")
    return f


def _extract_replicate_scores(rep: dict[str, Any], idx: int) -> dict[str, float]:
    """Extract normalized arm scores from either direct arm dict or blinded scores + reveal_key."""
    if not isinstance(rep, dict):
        raise ValueError(f"Replicate[{idx}] must be an object, got {type(rep).__name__}")
    if "scores" in rep and "reveal_key" in rep:
        raw_scores = rep["scores"]
        reveal = rep["reveal_key"]
        if not isinstance(raw_scores, dict) or not isinstance(reveal, dict):
            raise ValueError(f"Replicate[{idx}] 'scores' and 'reveal_key' must be dicts")
        unblinded: dict[str, float] = {}
        for cand_label, score in raw_scores.items():
            if cand_label not in reveal:
                raise ValueError(f"Replicate[{idx}] candidate {cand_label!r} missing from reveal_key")
            raw_arm = reveal[cand_label]
            if not isinstance(raw_arm, str) or not raw_arm.strip():
                raise ValueError(f"Replicate[{idx}] reveal_key[{cand_label!r}] must be a non-empty string")
            arm_name = raw_arm.strip()
            if arm_name in unblinded:
                raise ValueError(f"Replicate[{idx}] duplicate arm {arm_name!r} in reveal_key")
            unblinded[arm_name] = _strict_float(score, label=f"Replicate[{idx}].scores[{cand_label!r}]")
        return unblinded

    out: dict[str, float] = {}
    for arm in ("minimal", "domain_only", "full"):
        if arm in rep and rep[arm] is not None:
            out[arm] = _strict_float(rep[arm], label=f"Replicate[{idx}].{arm}")
    return out


def evaluate_blinded_ablation(
    replicates: list[dict[str, Any]],
    *,
    min_replicates: int = 3,
    min_delta_vs_minimal: float = 0.05,
    max_regression_vs_domain: float = 0.0,
    min_win_rate: float = 0.5,
    judge_family: str = "",
    author_family: str = "",
    target_name: str = "",
) -> dict[str, Any]:
    """Evaluate blinded ablation replicates against a pre-registered prune bar.

    Returns a fail-closed verdict:
      - `PROMOTE` (`ok=True`): enough replicates, cross-family judge (if specified),
        `full` beats `minimal` by `>= min_delta_vs_minimal` with win rate passing `min_win_rate`,
        and does not regress vs `domain_only` beyond `max_regression_vs_domain`.
      - `PRUNE` (`ok=False`): enough valid replicates, but candidate prose failed the bar -> delete/reject!
      - `INCONCLUSIVE` (`ok=False`): insufficient replicates or same-family judge contamination.
    """
    if not isinstance(replicates, list):
        raise ValueError("replicates must be a list of replicate score dicts")
    if type(min_replicates) is not int or min_replicates < 1:
        raise ValueError(f"min_replicates must be a positive int, got {min_replicates!r}")
    min_delta = _strict_float(min_delta_vs_minimal, label="min_delta_vs_minimal")
    max_reg = _strict_float(max_regression_vs_domain, label="max_regression_vs_domain")
    if max_reg < 0.0:
        raise ValueError("max_regression_vs_domain must be >= 0")
    win_bar = _strict_float(min_win_rate, label="min_win_rate")
    if win_bar < 0.0 or win_bar > 1.0:
        raise ValueError("min_win_rate must be within [0.0, 1.0]")

    minimal_vals: list[float] = []
    full_vals: list[float] = []
    domain_vals: list[float] = []
    wins_vs_minimal = 0
    ties_vs_minimal = 0

    for idx, rep in enumerate(replicates):
        scores = _extract_replicate_scores(rep, idx)
        if "minimal" not in scores or "full" not in scores:
            raise ValueError(
                f"Replicate[{idx}] must include both 'minimal' and 'full' arm scores (got {sorted(scores)})"
            )
        m_val = scores["minimal"]
        f_val = scores["full"]
        minimal_vals.append(m_val)
        full_vals.append(f_val)
        if f_val > m_val:
            wins_vs_minimal += 1
        elif f_val == m_val:
            ties_vs_minimal += 1
        if "domain_only" in scores:
            domain_vals.append(scores["domain_only"])

    n = len(replicates)
    if 0 < len(domain_vals) < n:
        raise ValueError(
            f"Inconsistent domain_only coverage across replicates ({len(domain_vals)}/{n}); "
            "include domain_only in either all or none of the replicates"
        )
    mean_min = round(sum(minimal_vals) / n, 4) if n else None
    mean_full = round(sum(full_vals) / n, 4) if n else None
    mean_dom = round(sum(domain_vals) / n, 4) if (domain_vals and n > 0) else None
    delta_min = round(mean_full - mean_min, 4) if (mean_full is not None and mean_min is not None) else None
    delta_dom = round(mean_full - mean_dom, 4) if (mean_full is not None and mean_dom is not None) else None
    win_rate = round(wins_vs_minimal / n, 4) if n else 0.0

    norm_judge = _canonical_family(judge_family) if judge_family else ""
    norm_author = _canonical_family(author_family) if author_family else ""
    cross_family_ok = True
    if norm_judge and norm_author and norm_judge == norm_author:
        cross_family_ok = False

    reasons: list[str] = []
    if n < min_replicates:
        decision = "INCONCLUSIVE"
        reasons.append(f"insufficient_replicates ({n} < {min_replicates})")
    elif not cross_family_ok:
        decision = "INCONCLUSIVE"
        reasons.append(
            f"same_family_judge_disallowed (judge={norm_judge!r}, author={norm_author!r})"
        )
    else:
        passed_delta = delta_min is not None and delta_min >= min_delta
        passed_win = (win_rate >= win_bar) if win_bar == 1.0 else (win_rate > win_bar)
        passed_dom = delta_dom is None or delta_dom >= -max_reg
        if not passed_delta:
            reasons.append(f"delta_vs_minimal_below_bar ({delta_min} < {min_delta})")
        if not passed_win:
            op = "<" if win_bar == 1.0 else "<="
            reasons.append(f"win_rate_vs_minimal_below_bar ({win_rate} {op} {win_bar})")
        if not passed_dom:
            reasons.append(f"regressed_vs_domain_only ({delta_dom} < {-max_reg})")
        decision = "PROMOTE" if (passed_delta and passed_win and passed_dom) else "PRUNE"

    return {
        "target": target_name or "unnamed_prose_candidate",
        "decision": decision,
        "ok": decision == "PROMOTE",
        "n_replicates": n,
        "min_replicates": min_replicates,
        "mean_minimal": mean_min,
        "mean_domain_only": mean_dom,
        "mean_full": mean_full,
        "delta_vs_minimal": delta_min,
        "delta_vs_domain_only": delta_dom,
        "win_rate_vs_minimal": win_rate,
        "wins_vs_minimal": wins_vs_minimal,
        "ties_vs_minimal": ties_vs_minimal,
        "cross_family_ok": cross_family_ok,
        "judge_family": norm_judge or None,
        "author_family": norm_author or None,
        "prune_bar": {
            "min_replicates": min_replicates,
            "min_delta_vs_minimal": min_delta,
            "max_regression_vs_domain": max_reg,
            "min_win_rate": win_bar,
        },
        "reasons": reasons,
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
    }


def _collect_prose_files(target: Path) -> list[Path]:
    """Collect candidate prose instruction files without traversing symlinks or build dirs."""
    if target.is_symlink():
        raise ValueError(f"Refusing to audit symlink target: {target}")
    if target.is_file():
        return [target]
    if not target.is_dir():
        raise ValueError(f"Audit target does not exist: {target}")

    found: list[Path] = []
    target_names = {"AGENTS.md", "CLAUDE.md", "SKILL.md", "PERSONA.md"}

    def _walk(cur: Path) -> None:
        try:
            entries = sorted(cur.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if entry.name in _SKIP_DIR_NAMES:
                    continue
                _walk(entry)
            elif entry.is_file():
                if entry.name in target_names or (
                    entry.suffix.lower() == ".md" and entry.parent.name == "cards"
                ):
                    found.append(entry)

    _walk(target)
    return found


def audit_prose_bloat(
    target: Path,
    *,
    max_bytes: int = MAX_PERSONA_BODY_BYTES,
) -> dict[str, Any]:
    """Audit AGENTS.md / SKILL.md / PERSONA.md / cards for prose that should become code or be pruned."""
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ValueError(f"max_bytes must be a positive int, got {max_bytes!r}")

    files = _collect_prose_files(target)
    base_dir = target.parent if target.is_file() else target

    mechanical_findings: list[dict[str, Any]] = []
    ephemeral_findings: list[dict[str, Any]] = []
    slop_findings: list[dict[str, Any]] = []
    oversized_files: list[dict[str, Any]] = []
    bullet_owners: dict[str, list[str]] = {}

    total_tokens = 0
    flagged_lines_tokens = 0

    for fpath in files:
        try:
            rel = str(fpath.relative_to(base_dir))
        except ValueError:
            rel = fpath.name
        text = fpath.read_text(encoding="utf-8", errors="replace")
        raw_bytes = len(text.encode("utf-8"))
        total_tokens += estimate_tokens(text)

        if raw_bytes > max_bytes:
            oversized_files.append(
                {
                    "file": rel,
                    "bytes": raw_bytes,
                    "max_bytes": max_bytes,
                    "recommendation": "Prune or split into executable Gate/validator rules before adding more prose.",
                }
            )

        for err in lint_prose_anti_slop(text):
            slop_findings.append({"file": rel, "issue": err})

        lines = text.splitlines()
        in_fence = False
        in_frontmatter = bool(lines and lines[0].strip() == "---")
        for lineno, line in enumerate(lines, start=1):
            stripped = line.strip()
            if in_frontmatter:
                if lineno > 1 and stripped == "---":
                    in_frontmatter = False
                continue
            if stripped.startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence or not stripped:
                continue

            line_flagged = False
            for rule_id, rec, pat in _MECHANICAL_RULE_PATTERNS:
                if pat.search(stripped):
                    mechanical_findings.append(
                        {
                            "file": rel,
                            "line": lineno,
                            "rule": rule_id,
                            "snippet": stripped[:180],
                            "recommendation": rec,
                        }
                    )
                    line_flagged = True
                    break

            for drift_id, pat in _EPHEMERAL_DRIFT_PATTERNS:
                if pat.search(stripped):
                    ephemeral_findings.append(
                        {
                            "file": rel,
                            "line": lineno,
                            "kind": drift_id,
                            "snippet": stripped[:180],
                            "recommendation": "Remove ephemeral counts/SHAs/dates from durable instructions.",
                        }
                    )
                    line_flagged = True

            if line_flagged:
                flagged_lines_tokens += estimate_tokens(stripped)

            if stripped.startswith(("- ", "* ")) and len(stripped) >= 28:
                norm_bullet = re.sub(r"\s+", " ", stripped[2:].strip().lower())
                bullet_owners.setdefault(norm_bullet, []).append(f"{rel}:L{lineno}")

    duplicate_rules = [
        {"bullet": bullet[:180], "locations": locs}
        for bullet, locs in sorted(bullet_owners.items())
        if len(locs) >= 2
    ]

    issue_count = (
        len(mechanical_findings)
        + len(ephemeral_findings)
        + len(slop_findings)
        + len(oversized_files)
        + len(duplicate_rules)
    )

    return {
        "target": str(target),
        "files_scanned": len(files),
        "total_estimated_tokens": total_tokens,
        "estimated_prunable_tokens": flagged_lines_tokens,
        "issue_count": issue_count,
        "clean": issue_count == 0,
        "mechanically_enforceable": mechanical_findings,
        "ephemeral_drift": ephemeral_findings,
        "slop_violations": slop_findings,
        "oversized_files": oversized_files,
        "duplicate_rules": duplicate_rules,
        "audited_at": datetime.now(timezone.utc).isoformat(),
    }
