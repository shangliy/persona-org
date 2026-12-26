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

from .spec import canonical_sha256


class GateExecutionError(RuntimeError):
    """Raised when a gate configuration is unsafe or invalid at runtime."""


@dataclass(frozen=True)
class GateSpec:
    name: str
    cmd: str = ""
    cwd: str = "."
    require_non_empty_diff: bool = False
    require_diff_changed_slot: str = ""
    timeout_sec: int = 180
    output_slot: str = ""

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
        return cls(
            name=name,
            cmd=str(data.get("cmd") or "").strip(),
            cwd=str(data.get("cwd") or ".").strip() or ".",
            require_non_empty_diff=bool(data.get("require_non_empty_diff", False)),
            require_diff_changed_slot=str(data.get("require_diff_changed_slot") or "").strip(),
            timeout_sec=int(data.get("timeout_sec", 180)),
            output_slot=str(data.get("output_slot") or "").strip(),
        )


def _safe_resolve_under(root: Path, rel: str) -> Path:
    """Resolve `rel` strictly inside `root`, rejecting absolute paths, `..`, and symlinks."""
    raw = Path(rel)
    if raw.is_absolute():
        raise GateExecutionError(f"Gate cwd must be relative to workspace, got absolute path: {rel!r}")
    root_resolved = root.resolve()
    candidate = root_resolved / raw
    # Walk components to reject symlink hops outside workspace
    cur = root_resolved
    for part in raw.parts:
        if part in ("", "."):
            continue
        if part == "..":
            raise GateExecutionError(f"Gate cwd traversal disallowed: {rel!r}")
        cur = cur / part
        if cur.is_symlink():
            raise GateExecutionError(f"Gate cwd symlink disallowed: {cur}")
    resolved = candidate.resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise GateExecutionError(f"Gate cwd escapes workspace: {rel!r}") from exc
    return resolved


def run_gate(
    workspace_root: Path,
    gate: GateSpec,
    *,
    work_dir: Path | None = None,
    slot_paths: dict[str, Path] | None = None,
    prior_diff_sha256: str = "",
    record_decision: bool = True,
    env_extra: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Execute a deterministic GateSpec and optionally persist report + decision log."""
    ws = workspace_root.resolve()
    wdir = (work_dir or ws).resolve()
    cwd_path = _safe_resolve_under(ws, gate.cwd)
    if not cwd_path.exists():
        raise GateExecutionError(f"Gate cwd does not exist: {cwd_path}")

    failures: list[str] = []
    diff_bytes = 0
    diff_sha = ""

    # 1. Diff-based deterministic checks
    if gate.require_non_empty_diff or gate.require_diff_changed_slot:
        proc_diff = subprocess.run(
            ["git", "diff"],
            cwd=cwd_path,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc_diff.returncode != 0:
            failures.append(
                f"GIT_DIFF_ERROR (rc={proc_diff.returncode}): {(proc_diff.stderr or proc_diff.stdout).strip()[:400]}"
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
            if not compare_sha and gate.require_diff_changed_slot and slot_paths:
                sp = slot_paths.get(gate.require_diff_changed_slot)
                if sp and sp.exists():
                    compare_sha = hashlib.sha256(sp.read_bytes()).hexdigest()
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
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                gate.cmd,
                cwd=cwd_path,
                env=env,
                shell=True,
                capture_output=True,
                text=True,
                timeout=max(1, int(gate.timeout_sec)),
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
        except subprocess.TimeoutExpired:
            elapsed = round(time.monotonic() - t0, 3)
            cmd_result = {
                "cmd": gate.cmd,
                "returncode": 124,
                "elapsed_s": elapsed,
                "output_tail": f"Command timed out after {gate.timeout_sec}s",
            }
            failures.append(f"GATE_CMD_TIMEOUT: `{gate.cmd}` exceeded {gate.timeout_sec}s")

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

    # 3. Persist structured report to output_slot if configured
    if gate.output_slot and slot_paths and gate.output_slot in slot_paths:
        out_path = slot_paths[gate.output_slot]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        report["output_path"] = str(out_path)

    # 4. Append auditable decision record to .team/decisions.jsonl
    if record_decision:
        team_dir = wdir / ".team"
        team_dir.mkdir(parents=True, exist_ok=True)
        dec_path = team_dir / "decisions.jsonl"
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
            "payload": report,
        }
        rec = {
            **core,
            "decision_sha256": canonical_sha256(core),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        with dec_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        report["decision_id"] = core["decision_id"]

    return report
