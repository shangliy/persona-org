"""Optional Terminal-Bench-format adapter plugin with strict Phase 1/Phase 2 provenance segregation and anti-hack locks."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable
import yaml

from ..billing import TokenUsage, compute_cost_usd
from ..rsi_archive import (
    GraderTamperError,
    HeldOutFirewall,
    ParetoArchive,
    verify_split_manifest,
)
from ..spec import canonical_sha256


class OfficialReportContaminationError(PermissionError):
    """Raised when a Phase 1 local sandbox run attempts to write to official eval_report.json."""


class Phase2EntryGateError(RuntimeError):
    """Raised when Phase 2 official live evaluation prerequisites (Docker, live API key, iso-model pin) are missing."""


TaskSolver = Callable[[dict[str, Any], Path], dict[str, Any]]
"""Callable(task_spec, sandbox_work_dir) -> {'usage': TokenUsage|dict, 'trace': str, 'model_id': str, 'error': str|None}."""


def verify_phase2_entry_gate(
    *,
    live_api_key_envs: tuple[str, ...] = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY"),
    iso_model_pin: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Fail-closed AC5 gate for official Docker + live cloud API Terminal-Bench runs."""
    docker_bin = shutil.which("docker")
    if not docker_bin:
        raise Phase2EntryGateError(
            "Phase 2 Entry Gate failed: Docker is not installed on this host. "
            "Install Docker or run strictly in segregated Phase 1 local sandbox mode."
        )
    present_keys = [k for k in live_api_key_envs if os.environ.get(k, "").strip()]
    if not present_keys:
        raise Phase2EntryGateError(
            f"Phase 2 Entry Gate failed: No live cloud API key present among {list(live_api_key_envs)}."
        )
    pin = iso_model_pin or {}
    missing_pin = [
        k for k in ("base_model_id", "decoding_params", "container_digest", "per_task_timeout_sec")
        if not pin.get(k)
    ]
    if missing_pin:
        raise Phase2EntryGateError(
            f"Phase 2 Entry Gate failed: Missing required iso-model pin fields: {missing_pin}"
        )
    return {
        "status": "gate_passed",
        "docker": docker_bin,
        "present_api_keys": present_keys,
        "iso_model_pin": pin,
    }


class TerminalBenchAdapter:
    """Isolated Terminal-Bench-format evaluator enforcing grader hashing, strict denominator, and Phase 1/2 segregation."""

    def __init__(
        self,
        *,
        tasks_root: Path,
        manifest_path: Path,
        execution_mode: str = "phase1_local_sandbox",
        iso_model_pin: dict[str, Any] | None = None,
    ) -> None:
        if execution_mode not in ("phase1_local_sandbox", "phase2_official_live"):
            raise ValueError(
                f"execution_mode must be 'phase1_local_sandbox' or 'phase2_official_live', got {execution_mode!r}"
            )
        self.tasks_root = Path(tasks_root).resolve()
        self.manifest_path = Path(manifest_path).resolve()
        self.execution_mode = execution_mode
        self.official_eligible = execution_mode == "phase2_official_live"
        self.iso_model_pin = dict(iso_model_pin or {})

    def _run_grader(self, task_dir: Path, sandbox_dir: Path, timeout_sec: int) -> tuple[bool, str]:
        """Run immutable tests/test_outputs.py against sandbox_dir; timeouts/crashes count strictly as False (0)."""
        test_file = task_dir / "tests" / "test_outputs.py"
        if not test_file.is_file():
            raise GraderTamperError(f"Missing grader file: {test_file}")
        env = {
            "PATH": os.environ.get("PATH", ""),
            "SANDBOX_DIR": str(sandbox_dir),
            "TASK_DIR": str(task_dir),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        try:
            proc = subprocess.run(
                [sys.executable, str(test_file)],
                cwd=str(sandbox_dir),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                env=env,
            )
            passed = proc.returncode == 0
            out = (proc.stdout + "\n" + proc.stderr).strip()[:2000]
            return passed, out
        except subprocess.TimeoutExpired:
            return False, f"GRADER_TIMEOUT ({timeout_sec}s)"
        except Exception as exc:
            return False, f"GRADER_EXCEPTION: {exc}"

    def evaluate(
        self,
        *,
        candidate_id: str,
        split: str,
        solver: TaskSolver,
        output_report_path: Path,
        parent_id: str | None = None,
        hypothesis: str = "",
        diff_sha256: str = "baseline",
        archive: ParetoArchive | None = None,
        dev_traces_root: Path | None = None,
        per_task_timeout_sec: int = 30,
    ) -> dict[str, Any]:
        if split not in ("dev", "held_out"):
            raise ValueError(f"split must be 'dev' or 'held_out', got {split!r}")

        out_path = Path(output_report_path).resolve()
        # Mechanical provenance guard (AC4): Phase 1 local sandbox CANNOT write official eval_report.json!
        if not self.official_eligible and out_path.name == "eval_report.json":
            raise OfficialReportContaminationError(
                "Phase 1 local sandbox runs are mechanically blocked from writing to official `eval_report.json`. "
                "Write to `local_sandbox_eval_report.json` instead."
            )
        if self.official_eligible:
            verify_phase2_entry_gate(iso_model_pin=self.iso_model_pin)

        # Pre-run cryptographic verification of split_manifest + all immutable graders/fixtures
        manifest = verify_split_manifest(self.manifest_path, self.tasks_root)
        task_ids = list(
            manifest["dev_task_ids"] if split == "dev" else manifest["held_out_task_ids"]
        )
        firewall = HeldOutFirewall(manifest)

        # Dev-only trace directory (NEVER write held-out traces to proposer-visible dir!)
        trace_dir: Path | None = None
        if split == "dev" and dev_traces_root is not None:
            trace_dir = (Path(dev_traces_root).resolve() / candidate_id)
            trace_dir.mkdir(parents=True, exist_ok=True)

        results: list[dict[str, Any]] = []
        total_all_in = 0
        total_cached = 0
        total_usd = 0.0
        total_wall = 0.0
        passed_count = 0

        for tid in task_ids:
            tdir = self.tasks_root / tid
            task_yaml = yaml.safe_load((tdir / "task.yaml").read_text(encoding="utf-8"))
            task_spec = {
                "task_id": tid,
                "split": split,
                "instruction": str(task_yaml.get("instruction") or ""),
                "timeout_sec": int(task_yaml.get("timeout_sec") or per_task_timeout_sec),
                "metadata": task_yaml.get("metadata") or {},
            }

            t0 = time.monotonic()
            solver_error: str | None = None
            raw_trace = ""
            usage = TokenUsage(category="task_inference")
            model_id = self.iso_model_pin.get("base_model_id") or "local-sandbox-harness"
            passed = False
            grader_out = ""

            with tempfile.TemporaryDirectory(prefix=f"porg_tb_{tid}_") as tmpdir:
                sandbox_dir = Path(tmpdir) / "workspace"
                src_ws = tdir / "workspace"
                if src_ws.is_dir():
                    shutil.copytree(src_ws, sandbox_dir)
                else:
                    sandbox_dir.mkdir(parents=True)

                try:
                    # In official Phase 2 mode, mechanically forbid per-task harness_policy overrides
                    if self.official_eligible and (task_spec.get("metadata") or {}).get("harness_policy") is not None:
                        raise Phase2EntryGateError(
                            f"Task {tid!r} attempted a per-task metadata.harness_policy override in official mode."
                        )
                    sout = solver(task_spec, sandbox_dir)
                    raw_u = sout.get("usage")
                    if isinstance(raw_u, TokenUsage):
                        usage = raw_u
                    elif isinstance(raw_u, dict):
                        usage = TokenUsage.from_dict({**raw_u, "category": "task_inference"})
                    if self.official_eligible and usage.usage_source != "provider_reported":
                        raise Phase2EntryGateError(
                            f"Official Phase 2 evaluation requires real provider-reported API telemetry "
                            f"(got usage_source={usage.usage_source!r} on task {tid!r})."
                        )
                    model_id = str(sout.get("model_id") or model_id)
                    raw_trace = str(sout.get("trace") or "")
                    solver_error = sout.get("error")
                except Phase2EntryGateError:
                    raise
                except Exception as exc:
                    solver_error = f"SOLVER_EXCEPTION: {exc}"
                    raw_trace = solver_error

                # Strict denominator: solver crash/timeout still grades and scores 0 on failure
                if solver_error:
                    passed = False
                    grader_out = f"SKIPPED_AFTER_SOLVER_ERROR: {solver_error}"
                else:
                    passed, grader_out = self._run_grader(
                        tdir, sandbox_dir, task_spec["timeout_sec"]
                    )

            elapsed = round(time.monotonic() - t0, 4)
            cost_usd = float(
                compute_cost_usd(
                    model_id,
                    usage,
                    provider="dry-run" if not self.official_eligible and model_id == "local-sandbox-harness" else None,
                )
            )
            if passed:
                passed_count += 1
            total_all_in += usage.all_in_tokens
            total_cached += usage.cached_tokens
            total_usd = round(total_usd + cost_usd, 6)
            total_wall = round(total_wall + elapsed, 4)

            task_row = {
                "task_id": tid,
                "split": split,
                "passed": bool(passed),
                "solver_error": solver_error,
                "usage": usage.to_dict(),
                "cost_usd": cost_usd,
                "wall_clock_sec": elapsed,
                "grader_sha256s": manifest["tasks"][tid]["grader_hashes"],
            }
            if split == "dev":
                task_row["grader_output"] = grader_out
                if trace_dir is not None:
                    (trace_dir / f"{tid}.trace.txt").write_text(
                        f"TASK: {tid}\nPASSED: {passed}\nGRADER:\n{grader_out}\n\nTRACE:\n{raw_trace}\n",
                        encoding="utf-8",
                    )
            else:
                # Sealed held-out: NEVER persist raw trace or grader logs to proposer-readable dir
                task_row["grader_output"] = "[SEALED_HELD_OUT]"
            results.append(task_row)

        # Post-run cryptographic verification: prove NO grader or fixture was modified during execution!
        verify_split_manifest(self.manifest_path, self.tasks_root)

        if split == "dev":
            # Sanity-check firewall on emitted dev rows
            firewall.sanitize_traces_for_proposer(results)

        total_tasks = len(task_ids)
        pass_rate = round(float(passed_count) / float(total_tasks), 6) if total_tasks else 0.0
        core = {
            "schema_version": 1,
            "candidate_id": candidate_id,
            "parent_id": parent_id,
            "hypothesis": hypothesis,
            "diff_sha256": diff_sha256,
            "benchmark_id": manifest["benchmark_id"],
            "benchmark_version": manifest["benchmark_version"],
            "manifest_sha256": manifest["manifest_sha256"],
            "split": split,
            "execution_mode": self.execution_mode,
            "official_leaderboard_eligible": self.official_eligible,
            "strict_denominator": True,
            "passed": passed_count,
            "total": total_tasks,
            "pass_rate": pass_rate,
            "all_in_tokens": total_all_in,
            "cached_tokens": total_cached,
            "cost_usd": total_usd,
            "wall_clock_sec": total_wall,
            "tasks": results,
        }
        report = {
            **core,
            "report_sha256": canonical_sha256(core),
            "evaluated_at": datetime.now(timezone.utc).isoformat(),
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )

        if archive is not None:
            archive.record_candidate(
                candidate_id=f"{candidate_id}:{split}",
                parent_id=f"{parent_id}:{split}" if parent_id else None,
                split=split,
                execution_mode=self.execution_mode,
                official_leaderboard_eligible=self.official_eligible,
                hypothesis=hypothesis,
                diff_sha256=diff_sha256,
                manifest_sha256=manifest["manifest_sha256"],
                passed=passed_count,
                total=total_tasks,
                all_in_tokens=total_all_in,
                cached_tokens=total_cached,
                cost_usd=total_usd,
                wall_clock_sec=total_wall,
                trace_dir=str(trace_dir) if trace_dir is not None else None,
                metadata={"report_path": str(out_path), "report_sha256": report["report_sha256"]},
            )
        return report
