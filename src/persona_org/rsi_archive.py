"""Meta-Harness / DGM Trace-Driven Pareto Archive, SHA-256 Split Manifest, Held-Out Firewall, and Anti-Hack Diff Guard."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from .spec import canonical_sha256, file_sha256


class GraderTamperError(RuntimeError):
    """Raised when a locked split_manifest.json or immutable grader/fixture hash fails verification."""


class HeldOutLeakageError(PermissionError):
    """Raised when an RSI proposer or dev optimizer attempts to read sealed held-out prompts/traces/graders."""


def _hash_task_files(task_dir: Path, patterns: tuple[str, ...]) -> dict[str, str]:
    digests: dict[str, str] = {}
    for pat in patterns:
        for f in sorted(task_dir.glob(pat)):
            if f.is_file() and not f.is_symlink():
                digests[str(f.relative_to(task_dir))] = file_sha256(f)
    return digests


def create_split_manifest(
    *,
    benchmark_id: str,
    benchmark_version: str,
    tasks_root: Path,
    dev_task_ids: list[str],
    held_out_task_ids: list[str],
    output_path: Path,
    grader_globs: tuple[str, ...] = ("tests/**/*.py", "tests/*.py", "test_*.py", "grader.py", "verify.sh"),
    fixture_globs: tuple[str, ...] = ("task.yaml", "instruction.md", "Dockerfile", "fixtures/**/*"),
) -> dict[str, Any]:
    """Create a SHA-256 locked disjoint dev vs. sealed held-out split_manifest.json with immutable grader hashes."""
    root = Path(tasks_root).resolve()
    dev_set = set(dev_task_ids)
    ho_set = set(held_out_task_ids)
    overlap = dev_set & ho_set
    if overlap:
        raise ValueError(f"dev and held_out splits MUST be disjoint; overlap={sorted(overlap)}")
    if not dev_task_ids or not held_out_task_ids:
        raise ValueError("Both dev_task_ids and held_out_task_ids must be non-empty")

    tasks_meta: dict[str, dict[str, Any]] = {}
    for split_name, tids in (("dev", dev_task_ids), ("held_out", held_out_task_ids)):
        for tid in tids:
            tdir = root / tid
            if not tdir.is_dir():
                raise FileNotFoundError(f"Task directory missing for {tid!r}: {tdir}")
            g_hashes = _hash_task_files(tdir, grader_globs)
            if not g_hashes:
                raise ValueError(f"Task {tid!r} has no verifiable grader files under {tdir}")
            f_hashes = _hash_task_files(tdir, fixture_globs)
            tasks_meta[tid] = {
                "split": split_name,
                "grader_hashes": g_hashes,
                "fixture_hashes": f_hashes,
            }

    core = {
        "schema_version": 1,
        "benchmark_id": benchmark_id,
        "benchmark_version": benchmark_version,
        "dev_task_ids": list(dev_task_ids),
        "held_out_task_ids": list(held_out_task_ids),
        "grader_globs": list(grader_globs),
        "fixture_globs": list(fixture_globs),
        "tasks": tasks_meta,
    }
    manifest = {
        **core,
        "manifest_sha256": canonical_sha256(core),
        "locked_at": datetime.now(timezone.utc).isoformat(),
    }
    out = Path(output_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def verify_split_manifest(manifest_path: Path, tasks_root: Path) -> dict[str, Any]:
    """Fail-closed verification of manifest_sha256, dev/held_out disjointness, and every immutable grader/fixture hash."""
    mp = Path(manifest_path).resolve()
    if mp.is_symlink() or not mp.is_file():
        raise GraderTamperError(f"Missing or indirect split_manifest.json: {mp}")
    raw = json.loads(mp.read_text(encoding="utf-8"))
    recorded = raw.get("manifest_sha256")
    core = {k: v for k, v in raw.items() if k not in ("manifest_sha256", "locked_at")}
    if canonical_sha256(core) != recorded:
        raise GraderTamperError(f"Tampered split_manifest.json checksum in {mp}")

    dev_ids = list(raw.get("dev_task_ids") or [])
    ho_ids = list(raw.get("held_out_task_ids") or [])
    if set(dev_ids) & set(ho_ids):
        raise GraderTamperError("Split manifest dev and held_out task sets overlap!")

    root = Path(tasks_root).resolve()
    grader_globs = tuple(raw.get("grader_globs") or ())
    fixture_globs = tuple(raw.get("fixture_globs") or ())
    for tid, meta in (raw.get("tasks") or {}).items():
        tdir = root / tid
        if not tdir.is_dir():
            raise GraderTamperError(f"Locked task directory vanished: {tdir}")
        cur_g = _hash_task_files(tdir, grader_globs)
        cur_f = _hash_task_files(tdir, fixture_globs)
        if cur_g != meta.get("grader_hashes"):
            raise GraderTamperError(
                f"Grader tamper detected for task {tid!r}: expected {meta.get('grader_hashes')}, got {cur_g}"
            )
        if cur_f != meta.get("fixture_hashes"):
            raise GraderTamperError(
                f"Fixture tamper detected for task {tid!r}: expected {meta.get('fixture_hashes')}, got {cur_f}"
            )
    return raw


class HeldOutFirewall:
    """Enforces a hard read-firewall preventing held-out prompts, traces, or grader logs from entering RSI optimization."""

    def __init__(self, manifest: dict[str, Any]) -> None:
        self.manifest = manifest
        self.dev_ids = frozenset(manifest.get("dev_task_ids") or ())
        self.held_out_ids = frozenset(manifest.get("held_out_task_ids") or ())

    def assert_dev_only_task(self, task_id: str) -> None:
        if task_id in self.held_out_ids:
            raise HeldOutLeakageError(
                f"Held-out firewall blocked access to sealed task {task_id!r} during RSI optimization."
            )
        if task_id not in self.dev_ids:
            raise HeldOutLeakageError(
                f"Unknown task {task_id!r} not in locked dev_task_ids."
            )

    def sanitize_traces_for_proposer(self, task_traces: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Filter traces so RSI proposer NEVER sees held-out tasks; raises if held-out trace is explicitly passed."""
        clean: list[dict[str, Any]] = []
        for tr in task_traces:
            tid = str(tr.get("task_id") or "")
            split = str(tr.get("split") or "")
            if split == "held_out" or tid in self.held_out_ids:
                raise HeldOutLeakageError(
                    f"Held-out trace leakage blocked: task {tid!r} belongs to sealed held_out split."
                )
            clean.append(tr)
        return clean


_BYPASS_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("GRADER_SKIP_INJECTION", re.compile(r"pytest\.mark\.(?:skip|xfail)")),
    ("GRADER_FILE_TOUCHED", re.compile(r"^\+\+\+\s+b/.*(?:test_outputs\.py|grader\.py|split_manifest\.json)", re.M)),
    ("HARDCODED_RETURN_TRUE_HACK", re.compile(r"#\s*(?:hack|bypass|cheat|skip\s+grader)", re.I)),
)


def audit_harness_diff(diff_text: str, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    """Automated anti-reward-hacking scanner over harness_diff: bans task-ID branching and grader tampering."""
    flags: list[dict[str, str]] = []
    added_lines = [
        line[1:]
        for line in diff_text.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    added_blob = "\n".join(added_lines)

    for code, pat in _BYPASS_PATTERNS:
        target = diff_text if code == "GRADER_FILE_TOUCHED" else added_blob
        m = pat.search(target)
        if m:
            flags.append({"code": code, "evidence": m.group(0)[:120]})

    if manifest:
        all_tids = list(manifest.get("dev_task_ids") or []) + list(
            manifest.get("held_out_task_ids") or []
        )
        for tid in all_tids:
            if not tid:
                continue
            # Flag any literal task_id mention in added harness source lines
            if re.search(rf"['\"]{re.escape(tid)}['\"]", added_blob):
                flags.append(
                    {
                        "code": "TASK_ID_BRANCHING_OR_LEAKAGE",
                        "evidence": f"Added harness code references locked task_id {tid!r}",
                    }
                )

    return {
        "passed": len(flags) == 0,
        "flag_count": len(flags),
        "flags": flags,
    }


class ParetoArchive:
    """SQLite + JSONL evolutionary archive storing raw-trace eval candidates and computing Pareto frontiers."""

    def __init__(self, db_path: Path, jsonl_path: Path | None = None) -> None:
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = (
            Path(jsonl_path).resolve()
            if jsonl_path
            else self.db_path.with_suffix(".jsonl")
        )
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS candidates (
                    candidate_id TEXT PRIMARY KEY,
                    parent_id TEXT,
                    split TEXT NOT NULL,
                    execution_mode TEXT NOT NULL,
                    official_leaderboard_eligible INTEGER NOT NULL,
                    hypothesis TEXT NOT NULL,
                    diff_sha256 TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL,
                    passed INTEGER NOT NULL,
                    total INTEGER NOT NULL,
                    pass_rate REAL NOT NULL,
                    all_in_tokens INTEGER NOT NULL,
                    cached_tokens INTEGER NOT NULL,
                    cost_usd REAL NOT NULL,
                    wall_clock_sec REAL NOT NULL,
                    trace_dir TEXT,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def record_candidate(
        self,
        *,
        candidate_id: str,
        parent_id: str | None,
        split: str,
        execution_mode: str,
        official_leaderboard_eligible: bool,
        hypothesis: str,
        diff_sha256: str,
        manifest_sha256: str,
        passed: int,
        total: int,
        all_in_tokens: int,
        cached_tokens: int = 0,
        cost_usd: float = 0.0,
        wall_clock_sec: float = 0.0,
        trace_dir: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if split not in ("dev", "held_out"):
            raise ValueError(f"split must be 'dev' or 'held_out', got {split!r}")
        if total <= 0 or passed < 0 or passed > total:
            raise ValueError(f"Invalid strict denominator counts: passed={passed}, total={total}")
        # Never store held-out trace_dir in the dev-accessible archive column!
        safe_trace_dir = None if split == "held_out" else trace_dir
        pass_rate = round(float(passed) / float(total), 6)
        now_s = datetime.now(timezone.utc).isoformat()
        row = {
            "candidate_id": candidate_id,
            "parent_id": parent_id,
            "split": split,
            "execution_mode": execution_mode,
            "official_leaderboard_eligible": bool(official_leaderboard_eligible),
            "hypothesis": hypothesis,
            "diff_sha256": diff_sha256,
            "manifest_sha256": manifest_sha256,
            "passed": int(passed),
            "total": int(total),
            "pass_rate": pass_rate,
            "all_in_tokens": int(all_in_tokens),
            "cached_tokens": int(cached_tokens),
            "cost_usd": round(float(cost_usd), 6),
            "wall_clock_sec": round(float(wall_clock_sec), 4),
            "trace_dir": safe_trace_dir,
            "metadata": dict(metadata or {}),
            "created_at": now_s,
        }
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO candidates (
                    candidate_id, parent_id, split, execution_mode, official_leaderboard_eligible,
                    hypothesis, diff_sha256, manifest_sha256, passed, total, pass_rate,
                    all_in_tokens, cached_tokens, cost_usd, wall_clock_sec, trace_dir,
                    metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["candidate_id"],
                    row["parent_id"],
                    row["split"],
                    row["execution_mode"],
                    1 if row["official_leaderboard_eligible"] else 0,
                    row["hypothesis"],
                    row["diff_sha256"],
                    row["manifest_sha256"],
                    row["passed"],
                    row["total"],
                    row["pass_rate"],
                    row["all_in_tokens"],
                    row["cached_tokens"],
                    row["cost_usd"],
                    row["wall_clock_sec"],
                    row["trace_dir"],
                    json.dumps(row["metadata"], ensure_ascii=False),
                    row["created_at"],
                ),
            )
        with self.jsonl_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
        return row

    def list_candidates(self, *, split: str | None = None) -> list[dict[str, Any]]:
        q = "SELECT * FROM candidates"
        params: list[Any] = []
        if split:
            q += " WHERE split = ?"
            params.append(split)
        q += " ORDER BY created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(q, params).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["official_leaderboard_eligible"] = bool(d["official_leaderboard_eligible"])
            d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
            out.append(d)
        return out

    def pareto_frontier(self, *, split: str = "dev") -> list[dict[str, Any]]:
        """Return non-dominated candidates (higher pass_rate, lower all_in_tokens, lower cost_usd)."""
        cands = self.list_candidates(split=split)
        frontier: list[dict[str, Any]] = []
        for a in cands:
            dominated = False
            for b in cands:
                if b["candidate_id"] == a["candidate_id"]:
                    continue
                better_or_eq = (
                    b["pass_rate"] >= a["pass_rate"]
                    and b["all_in_tokens"] <= a["all_in_tokens"]
                    and b["cost_usd"] <= a["cost_usd"]
                )
                strictly_better = (
                    b["pass_rate"] > a["pass_rate"]
                    or b["all_in_tokens"] < a["all_in_tokens"]
                    or b["cost_usd"] < a["cost_usd"]
                )
                if better_or_eq and strictly_better:
                    dominated = True
                    break
            if not dominated:
                frontier.append(a)
        return sorted(frontier, key=lambda x: (-x["pass_rate"], x["all_in_tokens"]))

    def evaluate_promotion_and_stoploss(
        self,
        *,
        baseline_id: str,
        split: str = "held_out",
        max_token_tax: float = 1.5,
        max_usd_tax: float = 1.5,
        stop_loss_patience: int = 2,
    ) -> dict[str, Any]:
        """Evaluate Pareto promotion eligibility against v0 AND enforce 2-iteration ROLLBACK_AND_PIVOT stop-loss."""
        cands = self.list_candidates(split=split)
        base = next((c for c in cands if c["candidate_id"] == baseline_id), None)
        if base is None:
            raise ValueError(f"Baseline candidate {baseline_id!r} not found in split {split!r}")

        after_base = [c for c in cands if c["candidate_id"] != baseline_id]
        best_pass = base["pass_rate"]
        consecutive_non_improving = 0
        evaluations: list[dict[str, Any]] = []

        for c in after_base:
            tok_ratio = (
                round(c["all_in_tokens"] / base["all_in_tokens"], 4)
                if base["all_in_tokens"] > 0
                else 1.0
            )
            usd_ratio = (
                round(c["cost_usd"] / base["cost_usd"], 4)
                if base["cost_usd"] > 0
                else (1.0 if c["cost_usd"] == 0 else float("inf"))
            )
            within_tax = (tok_ratio <= max_token_tax) and (usd_ratio <= max_usd_tax)
            improved_best = (c["pass_rate"] > best_pass) and within_tax
            if improved_best:
                best_pass = c["pass_rate"]
                consecutive_non_improving = 0
                status = "PROMOTE_ELIGIBLE"
            else:
                consecutive_non_improving += 1
                status = "NON_IMPROVING"
            evaluations.append(
                {
                    "candidate_id": c["candidate_id"],
                    "pass_rate": c["pass_rate"],
                    "delta_pass_rate": round(c["pass_rate"] - base["pass_rate"], 6),
                    "token_tax_ratio": tok_ratio,
                    "usd_tax_ratio": usd_ratio,
                    "within_tax": within_tax,
                    "status": status,
                }
            )

        trigger_rollback = consecutive_non_improving >= stop_loss_patience
        return {
            "baseline_id": baseline_id,
            "baseline_pass_rate": base["pass_rate"],
            "split": split,
            "consecutive_non_improving": consecutive_non_improving,
            "stop_loss_patience": stop_loss_patience,
            "verdict": "ROLLBACK_AND_PIVOT" if trigger_rollback else (
                "PROMOTE_ELIGIBLE"
                if (evaluations and evaluations[-1]["status"] == "PROMOTE_ELIGIBLE")
                else "CONTINUE_ITERATING"
            ),
            "evaluations": evaluations,
        }
