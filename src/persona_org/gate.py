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
import stat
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
    audit_file: str = ""
    advisory: bool = False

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
        if not isinstance(self.audit_file, str):
            raise ValueError(
                f"Gate {self.name!r} audit_file must be a string, got {type(self.audit_file).__name__}"
            )
        if type(self.advisory) is not bool:
            raise ValueError(
                f"Gate {self.name!r} advisory must be a strict bool, got {self.advisory!r}"
            )
        if self.audit_file:
            validate_relative_path_str(self.audit_file, label=f"Gate {self.name!r} audit_file", allow_dot=False)
        if self.advisory:
            if not self.cmd.strip():
                raise ValueError(f"Advisory Gate {self.name!r} requires a non-empty `cmd`")
            if not self.output_slot.strip():
                raise ValueError(f"Advisory Gate {self.name!r} requires a non-empty `output_slot`")
            if self.audit_file or self.require_non_empty_diff or self.require_diff_changed_slot:
                raise ValueError(
                    f"Advisory Gate {self.name!r} cannot combine `advisory=True` with "
                    "`audit_file`, `require_non_empty_diff`, or `require_diff_changed_slot`"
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
        if self.audit_file:
            out["audit_file"] = self.audit_file
        if self.advisory:
            out["advisory"] = True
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
        raw_audit_file = data.get("audit_file", "")
        if raw_audit_file is None:
            raw_audit_file = ""
        if not isinstance(raw_audit_file, str):
            raise ValueError(
                f"Gate {name!r} audit_file must be a string, got {type(raw_audit_file).__name__}"
            )
        raw_advisory = data.get("advisory", False)
        if type(raw_advisory) is not bool:
            raise ValueError(
                f"Gate {name!r} advisory must be a strict bool, got {raw_advisory!r}"
            )
        return cls(
            name=name,
            cmd=raw_cmd.strip(),
            cwd=raw_cwd.strip() or ".",
            require_non_empty_diff=raw_req_diff,
            require_diff_changed_slot=raw_diff_slot.strip(),
            timeout_sec=raw_timeout,
            output_slot=raw_out_slot.strip(),
            audit_file=raw_audit_file.strip(),
            advisory=raw_advisory,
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
        if validated_diff_slot.exists():
            st_diff = os.lstat(validated_diff_slot)
            if not stat.S_ISREG(st_diff.st_mode):
                raise GateExecutionError(
                    f"Gate require_diff_changed_slot must be a regular file (not dir/symlink/FIFO): {validated_diff_slot}"
                )

    raw_out_slot_path: Path | None = None
    if gate.output_slot:
        if not slot_paths or gate.output_slot not in slot_paths:
            if gate.advisory:
                raise GateExecutionError(
                    f"Advisory Gate {gate.name!r} output_slot {gate.output_slot!r} is not mapped to a workspace path"
                )
        else:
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
    validated_audit_path: Path | None = None
    if gate.audit_file:
        try:
            # Always resolve audit_file relative to workspace_root (matching Slot paths)
            # so Gate(cwd="sub", audit_file=slot) can never silently hash a stale file under cwd!
            validated_audit_path = safe_resolve_under(
                ws, gate.audit_file, label=f"Gate audit_file ({gate.audit_file!r})", allow_dot=False
            )
            safe_validate_contained_path(
                ws, validated_audit_path, label=f"Gate audit_file ({gate.audit_file!r})", allow_root=False
            )
        except ValueError as exc:
            raise GateExecutionError(str(exc)) from exc
        if validated_audit_path.exists():
            st_audit = os.lstat(validated_audit_path)
            if not stat.S_ISREG(st_audit.st_mode):
                raise GateExecutionError(
                    f"Gate audit_file must be a regular file (not dir/symlink/FIFO): {validated_audit_path}"
                )

    # 1. Artifact / diff-based deterministic checks
    if validated_audit_path is not None:
        if not validated_audit_path.exists():
            failures.append(f"AUDIT_FILE_MISSING: `{gate.audit_file}` does not exist under workspace root")
        else:
            st_audit = os.lstat(validated_audit_path)
            if not stat.S_ISREG(st_audit.st_mode):
                raise GateExecutionError(
                    f"Gate audit_file must be a regular file (not dir/symlink/FIFO): {validated_audit_path}"
                )
            raw_bytes = validated_audit_path.read_bytes()
            diff_bytes = len(raw_bytes)
            diff_sha = hashlib.sha256(raw_bytes).hexdigest()
            if gate.require_non_empty_diff and not raw_bytes.strip():
                failures.append(
                    f"NON_EMPTY_DIFF_FAILED: audit_file `{gate.audit_file}` is empty (0 non-whitespace bytes)."
                )
            compare_sha = prior_diff_sha256
            if not compare_sha and validated_diff_slot is not None and validated_diff_slot.exists():
                st_diff = os.lstat(validated_diff_slot)
                if not stat.S_ISREG(st_diff.st_mode):
                    raise GateExecutionError(
                        f"Gate require_diff_changed_slot must be a regular file: {validated_diff_slot}"
                    )
                compare_sha = hashlib.sha256(validated_diff_slot.read_bytes()).hexdigest()
            if compare_sha and diff_sha == compare_sha:
                failures.append(
                    f"MUST_MODIFY_FAILED: audit_file `{gate.audit_file}` SHA-256 ({diff_sha[:12]}) is identical to prior "
                    f"({compare_sha[:12]}). Prose-only completion is disallowed."
                )
    elif gate.require_non_empty_diff or gate.require_diff_changed_slot:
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
            tail_limit = 16384 if gate.advisory else 2000
            cmd_result = {
                "cmd": gate.cmd,
                "returncode": proc.returncode,
                "elapsed_s": elapsed,
                "output_tail": combined[-tail_limit:],
            }
            if proc.returncode != 0:
                failures.append(
                    f"GATE_CMD_FAILED (rc={proc.returncode}, {elapsed}s):\n{combined[-1200:]}"
                )
        except subprocess.TimeoutExpired as exc:
            elapsed = round(time.monotonic() - t0, 3)
            partial = (_decode_stream(exc.stdout) + "\n" + _decode_stream(exc.stderr)).strip()
            tail_limit = 16384 if gate.advisory else 2000
            tail = (
                f"Command timed out after {gate.timeout_sec}s\n{partial[-(tail_limit - 120):]}"
                if partial
                else f"Command timed out after {gate.timeout_sec}s"
            )
            cmd_result = {
                "cmd": gate.cmd,
                "returncode": 124,
                "elapsed_s": elapsed,
                "output_tail": tail[-tail_limit:],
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
        "advisory": gate.advisory,
        "cwd": gate.cwd,
        "diff_bytes": diff_bytes,
        "diff_sha256": diff_sha,
        "failures": failures,
        "cmd_result": cmd_result,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    if gate.audit_file:
        report["audit_file"] = gate.audit_file
    if gate.output_slot:
        report["output_slot"] = gate.output_slot

    # 3. Atomically persist structured report to output_slot if configured (re-validated after cmd execution!)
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
        out_bytes = json.dumps(report, indent=2, ensure_ascii=False).encode("utf-8")
        report["output_sha256"] = hashlib.sha256(out_bytes).hexdigest()
        tmp_path = out_path.parent / f".{out_path.name}.tmp-{uuid.uuid4().hex[:8]}"
        try:
            tmp_fd = os.open(
                str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644
            )
            try:
                view = memoryview(out_bytes)
                written = 0
                while written < len(out_bytes):
                    n = os.write(tmp_fd, view[written:])
                    if n <= 0:
                        raise GateExecutionError(f"Short write persisting gate output to {tmp_path}")
                    written += n
                os.fsync(tmp_fd)
            finally:
                os.close(tmp_fd)
            # Re-validate destination right before atomic swap (blocks TOCTOU symlink creation)
            _validate_gate_slot_path(
                ws,
                wdir,
                raw_out_slot_path,
                label=f"Gate output_slot ({gate.output_slot!r})",
            )
            os.replace(tmp_path, out_path)
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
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
    if gate.advisory:
        # Keep decisions.jsonl lean for advisory action gates: store metadata + output_sha256, never raw output_tail.
        cr = payload_snapshot.get("cmd_result")
        if isinstance(cr, dict):
            payload_snapshot["cmd_result"] = {
                "cmd": cr.get("cmd"),
                "returncode": cr.get("returncode"),
                "elapsed_s": cr.get("elapsed_s"),
            }
        raw_fails = payload_snapshot.get("failures") or []
        payload_snapshot["failures"] = [
            str(f).splitlines()[0][:240] for f in raw_fails
        ]
    core = {
        "schema_version": 1,
        "record_type": "DECISION",
        "decision_id": f"gate-{uuid.uuid4().hex[:10]}",
        "persona": f"gate:{gate.name}",
        "role_type": "gate",
        "protocol": "GATE",
        "advisory": bool(gate.advisory),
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

