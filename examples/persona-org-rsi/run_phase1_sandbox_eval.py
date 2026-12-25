#!/usr/bin/env python3
"""Run segregated Phase 1 local Python-sandboxed TB-format evaluation (writes ONLY local_sandbox_eval_report.json)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from persona_org import ParetoArchive, ProjectRuntime, audit_harness_diff, verify_split_manifest
from persona_org.plugins import TerminalBenchAdapter
from persona_org.plugins.sandbox_harness import HARNESS_VERSION, run_sandbox_harness


PROJ_DIR = Path(__file__).resolve().parent
TASKS_ROOT = PROJ_DIR / "local_tb_suite" / "tasks"
MANIFEST_PATH = PROJ_DIR / "local_tb_suite" / "split_manifest.json"
ARCHIVE_DB = PROJ_DIR / ".team" / "eval_archive.db"
DEV_TRACES_ROOT = PROJ_DIR / ".team" / "dev_traces"


def _paired_comparison(cur_tasks: list[dict[str, Any]], base_report_path: Path) -> dict[str, Any] | None:
    if not base_report_path.is_file():
        return None
    base = json.loads(base_report_path.read_text(encoding="utf-8"))
    base_by_id = {t["task_id"]: bool(t["passed"]) for t in (base.get("tasks") or [])}
    wins: list[str] = []
    losses: list[str] = []
    ties: list[str] = []
    for t in cur_tasks:
        tid = t["task_id"]
        cur_p = bool(t["passed"])
        base_p = base_by_id.get(tid, False)
        if cur_p and not base_p:
            wins.append(tid)
        elif not cur_p and base_p:
            losses.append(tid)
        else:
            ties.append(tid)
    return {
        "baseline_manifest_sha256": base.get("manifest_sha256"),
        "baseline_all_in_tokens": base.get("all_in_tokens"),
        "baseline_cost_usd": base.get("cost_usd"),
        "baseline_pass_rate": base.get("pass_rate"),
        "wins": len(wins),
        "losses": len(losses),
        "ties": len(ties),
        "won_tasks": wins,
        "lost_tasks": losses,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--candidate-id", required=True)
    ap.add_argument("--parent-id", default=None)
    ap.add_argument("--hypothesis", default="baseline")
    ap.add_argument("--diff-path", type=Path, default=None)
    args = ap.parse_args()

    manifest = verify_split_manifest(MANIFEST_PATH, TASKS_ROOT)
    diff_audit = {"passed": True, "flag_count": 0, "flags": []}
    diff_sha = "baseline"
    if args.diff_path and args.diff_path.is_file():
        diff_text = args.diff_path.read_text(encoding="utf-8")
        diff_audit = audit_harness_diff(diff_text, manifest)
        if not diff_audit["passed"]:
            raise RuntimeError(f"harness_diff anti-hack audit FAILED: {diff_audit}")
        from persona_org.spec import file_sha256
        diff_sha = file_sha256(args.diff_path)

    adapter = TerminalBenchAdapter(
        tasks_root=TASKS_ROOT,
        manifest_path=MANIFEST_PATH,
        execution_mode="phase1_local_sandbox",
        iso_model_pin={
            "base_model_id": "local-sandbox-harness",
            "solver_type": "deterministic_offline_harness_policy",
            "harness_version": HARNESS_VERSION,
        },
    )
    archive = ParetoArchive(ARCHIVE_DB)

    dev_report = adapter.evaluate(
        candidate_id=args.candidate_id,
        parent_id=args.parent_id,
        hypothesis=args.hypothesis,
        diff_sha256=diff_sha,
        split="dev",
        solver=run_sandbox_harness,
        output_report_path=PROJ_DIR / ".team" / f"local_sandbox_{args.candidate_id}_dev.json",
        archive=archive,
        dev_traces_root=DEV_TRACES_ROOT,
    )
    ho_report = adapter.evaluate(
        candidate_id=args.candidate_id,
        parent_id=args.parent_id,
        hypothesis=args.hypothesis,
        diff_sha256=diff_sha,
        split="held_out",
        solver=run_sandbox_harness,
        output_report_path=PROJ_DIR / ".team" / f"local_sandbox_{args.candidate_id}_held_out.json",
        archive=archive,
        dev_traces_root=None,
    )

    rt = ProjectRuntime(PROJ_DIR / "PROJECT.yaml")
    rt.record_spend(
        run_id=f"local-eval-{args.candidate_id}",
        persona="rsi_engineer",
        provider="local-sandbox-harness",
        cost_usd=dev_report["cost_usd"] + ho_report["cost_usd"],
        input_tokens=sum(t["usage"]["input_tokens"] for t in dev_report["tasks"] + ho_report["tasks"]),
        cached_tokens=dev_report["cached_tokens"] + ho_report["cached_tokens"],
        output_tokens=sum(t["usage"]["output_tokens"] for t in dev_report["tasks"] + ho_report["tasks"]),
        retry_tokens=sum(t["usage"]["retry_tokens"] for t in dev_report["tasks"] + ho_report["tasks"]),
        wall_clock_sec=round(dev_report["wall_clock_sec"] + ho_report["wall_clock_sec"], 4),
        category="task_inference",
    )

    promo_dev = archive.evaluate_promotion_and_stoploss(baseline_id="v0:dev", split="dev") if args.candidate_id != "v0" else None
    promo_ho = archive.evaluate_promotion_and_stoploss(baseline_id="v0:held_out", split="held_out") if args.candidate_id != "v0" else None
    paired_dev = _paired_comparison(dev_report["tasks"], PROJ_DIR / ".team" / "local_sandbox_v0_dev.json") if args.candidate_id != "v0" else None
    paired_ho = _paired_comparison(ho_report["tasks"], PROJ_DIR / ".team" / "local_sandbox_v0_held_out.json") if args.candidate_id != "v0" else None

    combined = {
        "schema_version": 1,
        "execution_mode": "phase1_local_sandbox",
        "official_leaderboard_eligible": False,
        "usage_source": "estimated",
        "grader_integrity_verified": True,
        "provenance_notice": (
            "Phase 1 local Python-sandboxed Terminal-Bench-format validation using deterministic offline harness policies. "
            "NOT an official Terminal-Bench leaderboard run and mechanically prevented from writing eval_report.json."
        ),
        "candidate_id": args.candidate_id,
        "parent_id": args.parent_id,
        "harness_version": HARNESS_VERSION,
        "hypothesis": args.hypothesis,
        "diff_sha256": diff_sha,
        "diff_anti_hack_audit": diff_audit,
        "manifest_sha256": manifest["manifest_sha256"],
        "dev_summary": {
            "passed": dev_report["passed"],
            "total": dev_report["total"],
            "pass_rate": dev_report["pass_rate"],
            "all_in_tokens": dev_report["all_in_tokens"],
            "cached_tokens": dev_report["cached_tokens"],
            "cost_usd": dev_report["cost_usd"],
            "wall_clock_sec": dev_report["wall_clock_sec"],
            "paired_vs_v0": paired_dev,
            "tasks": [
                {
                    "task_id": t["task_id"],
                    "passed": t["passed"],
                    "solver_error": t["solver_error"],
                    "all_in_tokens": t["usage"]["all_in_tokens"],
                    "retry_tokens": t["usage"]["retry_tokens"],
                    "usage_source": t["usage"].get("usage_source", "estimated"),
                    "wall_clock_sec": t["wall_clock_sec"],
                    "grader_sha256s": t["grader_sha256s"],
                }
                for t in dev_report["tasks"]
            ],
        },
        "held_out_summary": {
            "passed": ho_report["passed"],
            "total": ho_report["total"],
            "pass_rate": ho_report["pass_rate"],
            "all_in_tokens": ho_report["all_in_tokens"],
            "cached_tokens": ho_report["cached_tokens"],
            "cost_usd": ho_report["cost_usd"],
            "wall_clock_sec": ho_report["wall_clock_sec"],
            "sealed_traces_redacted": True,
            "paired_vs_v0": paired_ho,
            "tasks": [
                {
                    "task_id": t["task_id"],
                    "passed": t["passed"],
                    "solver_error": t["solver_error"],
                    "all_in_tokens": t["usage"]["all_in_tokens"],
                    "retry_tokens": t["usage"]["retry_tokens"],
                    "usage_source": t["usage"].get("usage_source", "estimated"),
                    "wall_clock_sec": t["wall_clock_sec"],
                    "grader_sha256s": t["grader_sha256s"],
                }
                for t in ho_report["tasks"]
            ],
        },
        "promotion_check_dev": promo_dev,
        "promotion_check_held_out": promo_ho,
    }
    out_file = PROJ_DIR / "local_sandbox_eval_report.json"
    out_file.write_text(json.dumps(combined, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(combined, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
