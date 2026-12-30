"""First-class deterministic verification gates (`Gate(...)`) for persona-org.

Replaces ad-hoc external glue scripts with a native, fail-closed verification primitive:
  - Enforces workspace path containment for `cwd` (blocks `..` & symlink escapes)
  - Optional `require_non_empty_diff=True` (rejects 0-byte / unedited git trees)
  - Optional `require_diff_changed_slot=<slot>` (rejects SHA-256 unchanged re-submissions)
  - Optional `cmd="..."` deterministic test/check command (must exit 0 within `timeout_sec`)
  - Automatically writes structured JSON report to `output_slot` and appends a `GATE_PASS`/`GATE_FAIL`
    decision record into `.team/decisions.jsonl` so `BOARD.md` and `porg evolve` see real gate traces.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
from typing import Any
import uuid

from .spec import (
    canonical_sha256,
    safe_resolve_under,
    safe_validate_contained_path,
    validate_relative_path_str,
)


class GateExecutionError(RuntimeError):
    """Raised when a gate configuration is unsafe or invalid at runtime."""


def _decode_stream(val: str | bytes | None) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return val


@dataclass(frozen=True)
class GateSpec:
    name: str
    cmd: str = ""
    cwd: str = "."
    require_non_empty_diff: bool = False
    require_diff_changed_slot: str = ""
    timeout_sec: int = 180
    output_slot: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError(f"Gate name must be a non-empty string, got {self.name!r}")
        if not isinstance(self.cmd, str):
            raise ValueError(f"Gate {self.name!r} cmd must be a string, got {type(self.cmd).__name__}")
        validate_relative_path_str(self.cwd, label=f"Gate {self.name!r} cwd", allow_dot=True)
        if type(self.require_non_empty_diff) is not bool:
            raise ValueError(
                f"Gate {self.name!r} require_non_empty_diff must be a strict bool, got {self.require_non_empty_diff!r}"
            )
        if not isinstance(self.require_diff_changed_slot, str):
            raise ValueError(
                f"Gate {self.name!r} require_diff_changed_slot must be a string, got {type(self.require_diff_changed_slot).__name__}"
            )
        if type(self.timeout_sec) is not int or self.timeout_sec <= 0:
            raise ValueError(
                f"Gate {self.name!r} timeout_sec must be a positive int (not bool), got {self.timeout_sec!r}"
            )
        if not isinstance(self.output_slot, str):
            raise ValueError(
                f"Gate {self.name!r} output_slot must be a string, got {type(self.output_slot).__name__}"
            )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name}
        if self.cmd:
            out["cmd"] = self.cmd
        if self.cwd and self.cwd != ".":
            out["cwd"] = self.cwd
        if self.require_non_empty_diff:
            out["require_non_empty_diff"] = True
        if self.require_diff_changed_slot:
            out["require_diff_changed_slot"] = self.require_diff_changed_slot
        if self.timeout_sec != 180:
            out["timeout_sec"] = int(self.timeout_sec)
        if self.output_slot:
            out["output_slot"] = self.output_slot
        return out

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any]) -> "GateSpec":
        if not isinstance(data, dict):
            raise ValueError(f"Gate {name!r} spec must be a mapping, got {type(data).__name__}")
        raw_cmd = data.get("cmd", "")
        if raw_cmd is None:
            raw_cmd = ""
        if not isinstance(raw_cmd, str):
            raise ValueError(f"Gate {name!r} cmd must be a string, got {type(raw_cmd).__name__}")
        raw_cwd = data.get("cwd", ".")
        if raw_cwd is None:
            raw_cwd = "."
        if not isinstance(raw_cwd, str):
            raise ValueError(f"Gate {name!r} cwd must be a string, got {type(raw_cwd).__name__}")
        raw_req_diff = data.get("require_non_empty_diff", False)
        if type(raw_req_diff) is not bool:
            raise ValueError(
                f"Gate {name!r} require_non_empty_diff must be a strict bool, got {raw_req_diff!r}"
            )
        raw_timeout = data.get("timeout_sec", 180)
        if type(raw_timeout) is not int or raw_timeout <= 0:
            raise ValueError(
                f"Gate {name!r} timeout_sec must be a positive int (not bool), got {raw_timeout!r}"
            )
        raw_diff_slot = data.get("require_diff_changed_slot", "")
        if raw_diff_slot is None:
            raw_diff_slot = ""
        if not isinstance(raw_diff_slot, str):
            raise ValueError(
                f"Gate {name!r} require_diff_changed_slot must be a string, got {type(raw_diff_slot).__name__}"
            )
        raw_out_slot = data.get("output_slot", "")
        if raw_out_slot is None:
            raw_out_slot = ""
        if not isinstance(raw_out_slot, str):
            raise ValueError(
                f"Gate {name!r} output_slot must be a string, got {type(raw_out_slot).__name__}"
            )
        return cls(
            name=name,
            cmd=raw_cmd.strip(),
            cwd=raw_cwd.strip() or ".",
            require_non_empty_diff=raw_req_diff,
            require_diff_changed_slot=raw_diff_slot.strip(),
            timeout_sec=raw_timeout,
            output_slot=raw_out_slot.strip(),
        )


def _safe_resolve_under(root: Path, rel: str) -> Path:
    """Resolve `rel` strictly inside `root`, rejecting absolute paths, `..`, and symlinks."""
    try:
        return safe_resolve_under(root, rel, label="Gate cwd", allow_dot=True)
    except ValueError as exc:
        raise GateExecutionError(str(exc)) from exc


def _validate_gate_slot_path(ws: Path, wdir: Path, raw_path: Path, *, label: str) -> Path:
    """Ensure a gate slot path stays strictly inside work_dir or workspace_root with zero symlink hops."""
    roots = [wdir] if wdir == ws else [wdir, ws]
    last_err: Exception | None = None
    for root in roots:
        try:
            return safe_validate_contained_path(root, raw_path, label=label, allow_root=False)
        except ValueError as exc:
            msg_l = str(exc).lower()
            if "symlink" in msg_l or "traversal" in msg_l or "nul" in msg_l:
                raise GateExecutionError(str(exc)) from exc
            last_err = exc
    raise GateExecutionError(str(last_err)) from last_err


_PY_GUARD_DIR = Path(__file__).resolve().parent / "_py_guard"


def inject_org_shadow_guard(env: dict[str, str], cwd: Path) -> dict[str, str]:
    """Prepend `_py_guard` to `PYTHONPATH` when `cwd/org.py` exists.

    In Python 3.10 and 3.11, stdlib ``copy.py`` executes ``from org.python.core import PyStringMap``
    for legacy Jython detection. When a subprocess runs inside a persona-org workspace containing
    ``org.py``, Python imports the OrgDSL file as module ``org`` and crashes with ``NameError``.
    Injecting ``_py_guard/sitecustomize.py`` blocks that false import cleanly without hiding
    the workspace's own packages.
    """
    out = dict(env)
    if not _PY_GUARD_DIR.is_dir():
        return out
    try:
        has_org_dsl = (Path(cwd) / "org.py").is_file()
    except OSError:
        has_org_dsl = False
    if not has_org_dsl:
        return out
    guard_str = str(_PY_GUARD_DIR)
    existing = out.get("PYTHONPATH", "")
    parts = [p for p in existing.split(os.pathsep) if p]
    if guard_str not in parts:
        out["PYTHONPATH"] = os.pathsep.join([guard_str, *parts]) if parts else guard_str
    return out


def run_gate(
    workspace_root: Path,
    gate: GateSpec,
    *,
    work_dir: Path | None = None,
    slot_paths: dict[str, Path] | None = None,
    prior_diff_sha256: str = "",
    record_decision: bool = True,
    env_extra: dict[str, str] | None = None,
    state_dirname: str = ".team",
) -> dict[str, Any]:
    """Execute a deterministic GateSpec and optionally persist report + decision log."""
    ws = workspace_root.resolve()
    wdir = (work_dir or ws).resolve()
    cwd_path = _safe_resolve_under(ws, gate.cwd)
    if not cwd_path.exists():
        raise GateExecutionError(f"Gate cwd does not exist: {cwd_path}")
    if not cwd_path.is_dir():
        raise GateExecutionError(f"Gate cwd is not a directory: {cwd_path}")

    # Pre-validate referenced slot paths fail-closed before executing any commands
    validated_diff_slot: Path | None = None
    if gate.require_diff_changed_slot and slot_paths and gate.require_diff_changed_slot in slot_paths:
        validated_diff_slot = _validate_gate_slot_path(
            ws,
            wdir,
            slot_paths[gate.require_diff_changed_slot],
            label=f"Gate require_diff_changed_slot ({gate.require_diff_changed_slot!r})",
        )
        if validated_diff_slot.exists() and validated_diff_slot.is_dir():
            raise GateExecutionError(
                f"Gate require_diff_changed_slot points to a directory: {validated_diff_slot}"
            )

    raw_out_slot_path: Path | None = None
    if gate.output_slot and slot_paths and gate.output_slot in slot_paths:
        raw_out_slot_path = slot_paths[gate.output_slot]
        pre_out = _validate_gate_slot_path(
            ws,
            wdir,
            raw_out_slot_path,
            label=f"Gate output_slot ({gate.output_slot!r})",
        )
        if pre_out.exists() and pre_out.is_dir():
            raise GateExecutionError(f"Gate output_slot points to a directory: {pre_out}")

    failures: list[str] = []
    diff_bytes = 0
    diff_sha = ""

    # 1. Diff-based deterministic checks
    if gate.require_non_empty_diff or gate.require_diff_changed_slot:
        try:
            proc_diff = subprocess.run(
                ["git", "diff"],
                cwd=cwd_path,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            failures.append("GIT_DIFF_TIMEOUT: `git diff` exceeded 30s")
        except (FileNotFoundError, OSError) as exc:
            failures.append(f"GIT_DIFF_ERROR: {exc}")
        else:
            if proc_diff.returncode != 0:
                raw_err = (proc_diff.stderr or proc_diff.stdout).strip()
                if "not a git repository" in raw_err.lower():
                    failures.append(
                        f"GIT_DIFF_ERROR (rc={proc_diff.returncode}): Workspace '{cwd_path}' is not a git repository. "
                        "Run `git init` (or set `require_non_empty_diff=False` in Gate) before running diff-based checks."
                    )
                else:
                    failures.append(
                        f"GIT_DIFF_ERROR (rc={proc_diff.returncode}): {raw_err[:400]}"
                    )
            else:
                diff_text = proc_diff.stdout
                diff_bytes = len(diff_text.encode("utf-8"))
                diff_sha = hashlib.sha256(diff_text.encode("utf-8")).hexdigest()
                if gate.require_non_empty_diff and not diff_text.strip():
                    failures.append(
                        "NON_EMPTY_DIFF_FAILED: `git diff` is empty (0 bytes). Apply concrete source edits before submitting."
                    )
                compare_sha = prior_diff_sha256
                if not compare_sha and validated_diff_slot is not None and validated_diff_slot.exists():
                    compare_sha = hashlib.sha256(validated_diff_slot.read_bytes()).hexdigest()
                if compare_sha and diff_sha == compare_sha:
                    failures.append(
                        f"MUST_MODIFY_FAILED: `git diff` SHA-256 ({diff_sha[:12]}) is identical to prior patch "
                        f"({compare_sha[:12]}). Prose-only completion is disallowed."
                    )

    # 2. Command-based deterministic check (runs only if diff checks passed or weren't violated)
    cmd_result: dict[str, Any] | None = None
    if gate.cmd and not failures:
        env = os.environ.copy()
        if env_extra:
            env.update(env_extra)
        env = inject_org_shadow_guard(env, cwd_path)
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                gate.cmd,
                cwd=cwd_path,
                env=env,
                shell=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=int(gate.timeout_sec),
            )
            elapsed = round(time.monotonic() - t0, 3)
            combined = (proc.stdout + "\n" + proc.stderr).strip()
            cmd_result = {
                "cmd": gate.cmd,
                "returncode": proc.returncode,
                "elapsed_s": elapsed,
                "output_tail": combined[-2000:],
            }
            if proc.returncode != 0:
                failures.append(
                    f"GATE_CMD_FAILED (rc={proc.returncode}, {elapsed}s):\n{combined[-1200:]}"
                )
        except subprocess.TimeoutExpired as exc:
            elapsed = round(time.monotonic() - t0, 3)
            partial = (_decode_stream(exc.stdout) + "\n" + _decode_stream(exc.stderr)).strip()
            tail = (
                f"Command timed out after {gate.timeout_sec}s\n{partial[-1800:]}"
                if partial
                else f"Command timed out after {gate.timeout_sec}s"
            )
            cmd_result = {
                "cmd": gate.cmd,
                "returncode": 124,
                "elapsed_s": elapsed,
                "output_tail": tail[-2000:],
            }
            fail_msg = f"GATE_CMD_TIMEOUT: `{gate.cmd}` exceeded {gate.timeout_sec}s"
            if partial:
                fail_msg += f"\n{partial[-1200:]}"
            failures.append(fail_msg)
        except OSError as exc:
            elapsed = round(time.monotonic() - t0, 3)
            cmd_result = {
                "cmd": gate.cmd,
                "returncode": 127,
                "elapsed_s": elapsed,
                "output_tail": str(exc)[:2000],
            }
            failures.append(f"GATE_CMD_ERROR: {exc}")

    ok = len(failures) == 0
    verdict = "GATE_PASS" if ok else "GATE_FAIL"
    report: dict[str, Any] = {
        "gate": gate.name,
        "ok": ok,
        "verdict": verdict,
        "cwd": gate.cwd,
        "diff_bytes": diff_bytes,
        "diff_sha256": diff_sha,
        "failures": failures,
        "cmd_result": cmd_result,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }

    # 3. Persist structured report to output_slot if configured (re-validated after cmd execution!)
    if raw_out_slot_path is not None:
        out_path = _validate_gate_slot_path(
            ws,
            wdir,
            raw_out_slot_path,
            label=f"Gate output_slot ({gate.output_slot!r})",
        )
        if out_path.exists() and out_path.is_dir():
            raise GateExecutionError(f"Gate output_slot points to a directory: {out_path}")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        report["output_path"] = str(out_path)

    # 4. Append auditable decision record to <state_dirname>/decisions.jsonl
    if record_decision:
        record_gate_decision(wdir, gate, report, state_dirname=state_dirname)

    return report


def record_gate_decision(
    work_dir: Path,
    gate: GateSpec,
    report: dict[str, Any],
    *,
    state_dirname: str = ".team",
) -> dict[str, Any]:
    """Append an auditable GATE_PASS / GATE_FAIL decision record to <state_dirname>/decisions.jsonl."""
    team_dir = work_dir / state_dirname
    team_dir.mkdir(parents=True, exist_ok=True)
    dec_path = team_dir / "decisions.jsonl"
    verdict = str(report.get("verdict") or ("GATE_PASS" if report.get("ok") else "GATE_FAIL"))
    payload_snapshot = dict(report)
    core = {
        "schema_version": 1,
        "record_type": "DECISION",
        "decision_id": f"gate-{uuid.uuid4().hex[:10]}",
        "persona": f"gate:{gate.name}",
        "role_type": "gate",
        "protocol": "GATE",
        "provider": "deterministic",
        "model_family": "deterministic",
        "model_id": "local-gate",
        "isolation_mode": "deterministic_local",
        "verdict": verdict,
        "requires_human_confirm": False,
        "human_status": "auto",
        "payload": payload_snapshot,
    }
    rec = {
        **core,
        "decision_sha256": canonical_sha256(core),
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    with dec_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    report["decision_id"] = core["decision_id"]
    return rec


_FINDING_LIST_KEYS = (
    "findings",
    "verified_defects",
    "verified_reviewer_flaws",
    "leakage_or_hack_flags",
    "required_fixes",
    "issues",
)

_POSITIVE_FINDING_VERDICTS = frozenset({"APPROVE", "PASS", "OK", "COMPLETE", "APPROVE_MERGE"})

_SAFE_REPRO_ENV_KEYS = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TEMP",
    "TMP",
    "PYTHONPATH",
    "VIRTUAL_ENV",
    "PYTHONUTF8",
    "SYSTEMROOT",
)


def _strict_str_field(obj: dict[str, Any], names: tuple[str, ...]) -> tuple[str, str | None]:
    for k in names:
        if k in obj and obj[k] is not None:
            val = obj[k]
            if not isinstance(val, str):
                return "", f"invalid_{k}_type"
            s = val.strip()
            if s:
                return s, None
    return "", None


def _build_safe_repro_env(env_extra: dict[str, str] | None = None) -> dict[str, str]:
    """Build a minimal allowlisted environment so repro commands cannot leak host API keys/tokens."""
    env = {k: os.environ[k] for k in _SAFE_REPRO_ENV_KEYS if k in os.environ}
    if env_extra:
        env.update(env_extra)
    return env


def verify_execution_proven_findings(
    workspace_root: Path,
    response: dict[str, Any],
    *,
    cwd: str = ".",
    timeout_sec: int = 30,
    work_dir: Path | None = None,
    record_decision: bool = False,
    env_extra: dict[str, str] | None = None,
    state_dirname: str = ".team",
) -> dict[str, Any]:
    """Re-execute critic `repro_cmd` findings against real workspace code and keep only proven failures.

    Inspired by `/interrogate`: any finding whose `repro_cmd` does not actually reproduce the
    claimed failure output (and differs from expected output) is dropped as unverified.
    """
    if not isinstance(response, dict):
        raise GateExecutionError("Critic response must be a JSON object")
    if type(timeout_sec) is not int or timeout_sec <= 0 or timeout_sec > 300:
        raise GateExecutionError(f"timeout_sec must be an int in 1..300, got {timeout_sec!r}")

    ws = workspace_root.resolve()
    wdir = (work_dir or ws).resolve()
    cwd_path = _safe_resolve_under(ws, cwd)
    if not cwd_path.exists() or not cwd_path.is_dir():
        raise GateExecutionError(f"Findings verification cwd is not an existing directory: {cwd_path}")

    env = inject_org_shadow_guard(_build_safe_repro_env(env_extra), cwd_path)

    confirmed: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    total = 0

    for key in _FINDING_LIST_KEYS:
        if key not in response or response[key] is None:
            continue
        items = response[key]
        if not isinstance(items, list):
            total += 1
            dropped.append(
                {
                    "ref": key,
                    "reason": f"invalid_findings_container ({type(items).__name__})",
                    "item_preview": repr(items)[:200],
                }
            )
            continue
        for idx, item in enumerate(items):
            total += 1
            ref = f"{key}[{idx}]"
            if not isinstance(item, dict):
                dropped.append(
                    {
                        "ref": ref,
                        "reason": "not_an_object",
                        "item_preview": repr(item)[:200],
                    }
                )
                continue
            title_val = item.get("title")
            title_str = title_val.strip() if isinstance(title_val, str) and title_val.strip() else ref

            repro_cmd, err_cmd = _strict_str_field(item, ("repro_cmd", "command"))
            observed_claim, err_obs = _strict_str_field(item, ("observed_output", "observed", "actual_output"))
            expected_claim, err_exp = _strict_str_field(item, ("expected_output", "expected"))

            raw_exit = item.get("exit_code")
            if raw_exit is not None and type(raw_exit) is not int:
                dropped.append(
                    {
                        "ref": ref,
                        "title": title_str,
                        "repro_cmd": repro_cmd,
                        "reason": "invalid_exit_code_type",
                    }
                )
                continue
            if err_cmd or not repro_cmd:
                dropped.append(
                    {
                        "ref": ref,
                        "title": title_str,
                        "reason": err_cmd or "missing_repro_cmd",
                    }
                )
                continue
            if err_obs or err_exp or not observed_claim or not expected_claim:
                dropped.append(
                    {
                        "ref": ref,
                        "title": title_str,
                        "repro_cmd": repro_cmd,
                        "reason": err_obs or err_exp or "missing_observed_or_expected_output",
                    }
                )
                continue
            if observed_claim == expected_claim:
                dropped.append(
                    {
                        "ref": ref,
                        "title": title_str,
                        "repro_cmd": repro_cmd,
                        "reason": "observed_equals_expected",
                    }
                )
                continue

            t0 = time.monotonic()
            try:
                proc = subprocess.run(
                    repro_cmd,
                    cwd=cwd_path,
                    env=env,
                    shell=True,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                )
            except subprocess.TimeoutExpired:
                dropped.append(
                    {
                        "ref": ref,
                        "title": title_str,
                        "repro_cmd": repro_cmd,
                        "reason": f"repro_timeout ({timeout_sec}s)",
                    }
                )
                continue
            except OSError as exc:
                dropped.append(
                    {
                        "ref": ref,
                        "title": title_str,
                        "repro_cmd": repro_cmd,
                        "reason": f"repro_os_error: {exc}",
                    }
                )
                continue

            elapsed = round(time.monotonic() - t0, 3)
            combined = (proc.stdout + "\n" + proc.stderr).strip()
            entry = {
                "ref": ref,
                "title": title_str,
                "repro_cmd": repro_cmd,
                "claimed_observed": observed_claim,
                "expected_output": expected_claim,
                "actual_returncode": proc.returncode,
                "actual_output_tail": combined[-1200:],
                "elapsed_s": elapsed,
            }

            if raw_exit is not None and proc.returncode != raw_exit:
                dropped.append({**entry, "reason": f"exit_code_mismatch (claimed {raw_exit}, got {proc.returncode})"})
                continue

            if proc.returncode in (126, 127) and raw_exit != proc.returncode:
                dropped.append({**entry, "reason": f"shell_exec_error (rc={proc.returncode})"})
                continue

            if observed_claim not in combined:
                dropped.append({**entry, "reason": "observed_output_not_found_in_run"})
                continue

            if proc.returncode != 0:
                confirmed.append({**entry, "proof_mode": "nonzero_exit"})
            else:
                confirmed.append({**entry, "proof_mode": "observed_output_match"})

    raw_verdict = response.get("verdict")
    verdict_u = raw_verdict.strip().upper() if isinstance(raw_verdict, str) else ""
    if not verdict_u:
        ok = False
    elif verdict_u in _POSITIVE_FINDING_VERDICTS:
        ok = len(dropped) == 0
    else:
        ok = len(confirmed) > 0 and len(dropped) == 0

    report: dict[str, Any] = {
        "gate": "verify_execution_proven_findings",
        "ok": ok,
        "verdict": "FINDINGS_VERIFIED" if ok else "FINDINGS_UNVERIFIED",
        "critic_verdict": verdict_u or "MISSING",
        "total_findings": total,
        "confirmed_count": len(confirmed),
        "dropped_count": len(dropped),
        "confirmed": confirmed,
        "dropped": dropped,
        "cwd": cwd,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }

    if record_decision:
        record_gate_decision(
            wdir,
            GateSpec(name="verify_execution_proven_findings", cwd=cwd, timeout_sec=timeout_sec),
            report,
            state_dirname=state_dirname,
        )
    return report

