"""Declarative sandbox harness policies for Phase 1 local TB-format verification and Phase 2 hardened execution."""

from __future__ import annotations

import ast
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any

from ..billing import TokenUsage
from ..spec import (
    safe_resolve_under,
    safe_validate_contained_path,
    validate_relative_path_str,
)


HARNESS_VERSION = "v2.1_hardened_declarative_harness"

KNOWN_REPAIRS = frozenset({"stdlib_import", "write_parent_mkdir"})
KNOWN_VERIFIERS = frozenset({"json_structural_hygiene"})
IGNORED_SCAN_DIRS = frozenset({".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache"})
_KNOWN_POLICY_KEYS = frozenset(
    {
        "version",
        "entry_script",
        "entry_cmd",
        "max_retries",
        "total_timeout_sec",
        "enabled_repairs",
        "pre_submit_verifiers",
        "output_slice_chars",
    }
)

_NAME_ERR_RE = re.compile(r"NameError:\s+name\s+'([A-Za-z_][A-Za-z0-9_]*)'\s+is not defined")
_FNF_ERR_RE = re.compile(r"FileNotFoundError:\s+\[Errno 2\]\s+No such file or directory:\s+'([^']+)'")
# Matches write/append/create modes ('w', 'a', 'x', 'wb', 'w+', 'a+', 'x+', etc.) in open(..., 'w') or Path.open('w'),
# while explicitly excluding read-only ('r') and read-update ('r+', 'rb+') modes that require an existing file.
_WRITE_OPEN_MODE_RE = re.compile(
    r"(?:\.open\(\s*(?:mode\s*=\s*)?['\"][bt]*[wax][bt+]*['\"]|open\([^)]*,\s*(?:mode\s*=\s*)?['\"][bt]*[wax][bt+]*['\"])"
)
_CODING_RE = re.compile(r"coding[:=]\s*[-\w.]+")


def _coerce_str_sequence(val: Any, *, field_name: str) -> tuple[str, ...]:
    if isinstance(val, (str, bytes)):
        raise TypeError(
            f"HarnessPolicy field {field_name!r} must be a list/tuple of strings, not a bare string ({val!r})."
        )
    if not isinstance(val, (list, tuple)):
        raise TypeError(
            f"HarnessPolicy field {field_name!r} must be a list or tuple of strings, got {type(val).__name__}."
        )
    out: list[str] = []
    for item in val:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"HarnessPolicy field {field_name!r} entries must be non-empty strings.")
        out.append(item.strip())
    return tuple(out)


@dataclass(frozen=True)
class HarnessPolicy:
    """Declarative execution, diagnostic-repair, and pre-submit verification policy (customizable via dict/YAML)."""

    version: str = HARNESS_VERSION
    entry_script: str = "solve.py"
    entry_cmd: tuple[str, ...] | None = None
    max_retries: int = 1
    total_timeout_sec: float = 15.0
    enabled_repairs: tuple[str, ...] = ("stdlib_import", "write_parent_mkdir")
    pre_submit_verifiers: tuple[str, ...] = ("json_structural_hygiene",)
    output_slice_chars: int = 1000

    def __post_init__(self) -> None:
        if (
            isinstance(self.total_timeout_sec, bool)
            or not isinstance(self.total_timeout_sec, (int, float))
            or not math.isfinite(self.total_timeout_sec)
            or self.total_timeout_sec <= 0
        ):
            raise ValueError(f"total_timeout_sec must be a finite number > 0, got {self.total_timeout_sec!r}")
        if isinstance(self.max_retries, bool) or not isinstance(self.max_retries, int) or self.max_retries < 0:
            raise ValueError(f"max_retries must be an int >= 0, got {self.max_retries!r}")
        if (
            isinstance(self.output_slice_chars, bool)
            or not isinstance(self.output_slice_chars, int)
            or self.output_slice_chars < 100
        ):
            raise ValueError(f"output_slice_chars must be an int >= 100, got {self.output_slice_chars!r}")
        if not isinstance(self.entry_script, str):
            raise ValueError(f"entry_script must be a string, got {type(self.entry_script).__name__}")
        if self.entry_script:
            validate_relative_path_str(
                self.entry_script,
                label="HarnessPolicy.entry_script",
                allow_dot=False,
            )
        bad_rep = sorted(set(self.enabled_repairs) - KNOWN_REPAIRS)
        if bad_rep:
            raise ValueError(
                f"Unknown enabled_repairs {bad_rep}; valid options: {sorted(KNOWN_REPAIRS)}"
            )
        bad_ver = sorted(set(self.pre_submit_verifiers) - KNOWN_VERIFIERS)
        if bad_ver:
            raise ValueError(
                f"Unknown pre_submit_verifiers {bad_ver}; valid options: {sorted(KNOWN_VERIFIERS)}"
            )

    @classmethod
    def minimal(
        cls,
        *,
        entry_cmd: list[str] | tuple[str, ...],
        total_timeout_sec: float = 30.0,
        pre_submit_verifiers: tuple[str, ...] = (),
    ) -> "HarnessPolicy":
        """Zero-boilerplate non-Python preset for Coding (Node/Go/Rust/Bash), GTM, and Content workflows."""
        cmd = _coerce_str_sequence(entry_cmd, field_name="entry_cmd")
        if not cmd:
            raise ValueError("entry_cmd must be non-empty for HarnessPolicy.minimal()")
        return cls(
            version="minimal_cli",
            entry_script="",
            entry_cmd=cmd,
            max_retries=0,
            total_timeout_sec=total_timeout_sec,
            enabled_repairs=(),
            pre_submit_verifiers=tuple(pre_submit_verifiers),
        )

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "HarnessPolicy":
        if not raw:
            return cls()
        if not isinstance(raw, dict):
            raise TypeError(f"HarnessPolicy config must be a mapping, got {type(raw).__name__}")
        unknown = sorted(set(raw.keys()) - _KNOWN_POLICY_KEYS)
        if unknown:
            raise ValueError(
                f"Unknown HarnessPolicy keys {unknown}; valid keys: {sorted(_KNOWN_POLICY_KEYS)}"
            )
        ec_raw = raw.get("entry_cmd")
        ec = _coerce_str_sequence(ec_raw, field_name="entry_cmd") if ec_raw is not None else None
        if ec is not None and len(ec) == 0:
            raise ValueError("entry_cmd cannot be empty when specified")

        # When custom non-Python entry_cmd is supplied and enabled_repairs wasn't explicitly set,
        # default enabled_repairs to empty so Python repairs never mutate unrelated files.
        default_repairs: tuple[str, ...] = (
            () if ec is not None and not any(tok.endswith(".py") for tok in ec) else ("stdlib_import", "write_parent_mkdir")
        )
        rep = (
            _coerce_str_sequence(raw["enabled_repairs"], field_name="enabled_repairs")
            if "enabled_repairs" in raw
            else default_repairs
        )
        ver = (
            _coerce_str_sequence(raw["pre_submit_verifiers"], field_name="pre_submit_verifiers")
            if "pre_submit_verifiers" in raw
            else ("json_structural_hygiene",)
        )
        raw_retries = raw.get("max_retries", 1)
        if isinstance(raw_retries, bool) or not isinstance(raw_retries, int):
            raise ValueError(f"max_retries must be an int >= 0, got {raw_retries!r}")
        raw_to = raw.get("total_timeout_sec", 15.0)
        if isinstance(raw_to, bool) or not isinstance(raw_to, (int, float)):
            raise ValueError(f"total_timeout_sec must be a finite number > 0, got {raw_to!r}")
        raw_slice = raw.get("output_slice_chars", 1000)
        if isinstance(raw_slice, bool) or not isinstance(raw_slice, int):
            raise ValueError(f"output_slice_chars must be an int >= 100, got {raw_slice!r}")
        return cls(
            version=str(raw.get("version") or HARNESS_VERSION),
            entry_script=str(raw.get("entry_script", "solve.py")),
            entry_cmd=ec,
            max_retries=raw_retries,
            total_timeout_sec=float(raw_to),
            enabled_repairs=rep,
            pre_submit_verifiers=ver,
            output_slice_chars=raw_slice,
        )


def _decode_stream(val: str | bytes | None) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return val


def _insert_stdlib_import_safely(source: str, module_name: str) -> tuple[str | None, str]:
    """Insert `import <module_name>` strictly after shebang, encoding cookie, module docstring, and `from __future__` imports."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None, "source_syntax_error"

    lines = source.splitlines(keepends=True)
    insert_after_line = 0

    for idx in range(min(2, len(lines))):
        line = lines[idx]
        if idx == 0 and line.startswith("#!"):
            insert_after_line = max(insert_after_line, 1)
        elif line.lstrip().startswith("#") and _CODING_RE.search(line):
            insert_after_line = max(insert_after_line, idx + 1)

    body = tree.body
    stmt_idx = 0
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        insert_after_line = max(insert_after_line, int(body[0].end_lineno or body[0].lineno))
        stmt_idx = 1

    while stmt_idx < len(body):
        node = body[stmt_idx]
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            insert_after_line = max(insert_after_line, int(node.end_lineno or node.lineno))
            stmt_idx += 1
        else:
            break

    import_line = f"import {module_name}\n"
    new_lines = lines[:insert_after_line] + [import_line] + lines[insert_after_line:]
    candidate = "".join(new_lines)
    try:
        ast.parse(candidate)
    except SyntaxError:
        return None, "post_insert_syntax_error"

    diff_note = f"@@ line {insert_after_line + 1} @@ +import {module_name}"
    return candidate, diff_note


def _is_write_mode_fnf(stderr: str) -> bool:
    """Only allow parent-dir creation when FileNotFoundError stems from an explicit write/append/create call."""
    if any(tok in stderr for tok in ("write_text", "write_bytes", ".touch(")):
        return True
    if _WRITE_OPEN_MODE_RE.search(stderr):
        return True
    return False


def _resolve_python_target(pol: HarnessPolicy, sandbox_dir: Path) -> Path | None:
    if pol.entry_cmd is None:
        if not pol.entry_script:
            return None
        return safe_resolve_under(sandbox_dir, pol.entry_script, label="entry_script", allow_dot=False)
    for tok in pol.entry_cmd:
        if tok.endswith(".py"):
            try:
                cand = safe_resolve_under(sandbox_dir, tok, label="entry_cmd python target", allow_dot=False)
            except ValueError:
                continue
            if cand.is_file():
                return cand
    return None


def _attempt_diagnostic_repair(
    stderr: str,
    py_target: Path | None,
    sandbox_dir: Path,
    enabled_repairs: tuple[str, ...],
    applied_repairs: set[str],
) -> tuple[str | None, str]:
    """Apply at most one generalizable, non-duplicate, sandbox-confined repair from runtime stderr diagnostics."""
    if "stdlib_import" in enabled_repairs and py_target is not None:
        try:
            safe_target = safe_validate_contained_path(
                sandbox_dir, py_target, label="repair py_target", allow_root=False
            )
        except ValueError:
            safe_target = None
        if safe_target is not None and safe_target.is_file():
            m_name = _NAME_ERR_RE.search(stderr)
            if m_name:
                sym = m_name.group(1)
                key = f"stdlib_import:{sym}"
                if sym in sys.stdlib_module_names and key not in applied_repairs:
                    original = safe_target.read_text(encoding="utf-8", errors="replace")
                    updated, diff_note = _insert_stdlib_import_safely(original, sym)
                    if updated is not None:
                        safe_target.write_text(updated, encoding="utf-8")
                        return key, diff_note

    if "write_parent_mkdir" in enabled_repairs:
        m_fnf = _FNF_ERR_RE.search(stderr)
        if m_fnf and _is_write_mode_fnf(stderr):
            rel = m_fnf.group(1)
            root = sandbox_dir.resolve()
            try:
                cand = safe_resolve_under(root, rel, label="repair target", allow_dot=False)
            except ValueError:
                return None, ""
            if cand.parent != root and not cand.parent.exists():
                rel_parent = str(cand.parent.relative_to(root))
                key = f"write_parent_mkdir:{rel_parent}"
                if key not in applied_repairs:
                    cand.parent.mkdir(parents=True, exist_ok=True)
                    return key, f"mkdir -p {rel_parent}"

    return None, ""


def sanitize_json_trailing_commas(text: str) -> str:
    """String-literal-aware JSON scanner that removes trailing commas before `}` or `]` outside quoted strings only."""
    out: list[str] = []
    n = len(text)
    i = 0
    in_string = False
    escaped = False

    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue

        if ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1
                continue

        out.append(ch)
        i += 1

    return "".join(out)


def _iter_workspace_json_files(sandbox_dir: Path) -> list[Path]:
    root = sandbox_dir.resolve()
    files: list[Path] = []
    for p in sorted(root.rglob("*.json")):
        if not p.is_file() or p.is_symlink():
            continue
        rel_parts = p.relative_to(root).parts
        if any(part in IGNORED_SCAN_DIRS for part in rel_parts[:-1]):
            continue
        files.append(p)
    return files


def _snapshot_json_files(sandbox_dir: Path) -> dict[str, tuple[int, str]]:
    snap: dict[str, tuple[int, str]] = {}
    root = sandbox_dir.resolve()
    for p in _iter_workspace_json_files(root):
        rel = str(p.relative_to(root))
        raw = p.read_bytes()
        snap[rel] = (len(raw), hashlib.sha256(raw).hexdigest())
    return snap


def _verify_json_structural_hygiene(
    sandbox_dir: Path,
    pre_snapshot: dict[str, tuple[int, str]],
) -> tuple[list[str], int]:
    """Validate only newly created/modified .json files inside sandbox_dir; handle non-UTF-8 safely without crashing."""
    notes: list[str] = []
    verifier_tokens = 0
    root = sandbox_dir.resolve()
    for p in _iter_workspace_json_files(root):
        rel = str(p.relative_to(root))
        raw_bytes = p.read_bytes()
        sig = (len(raw_bytes), hashlib.sha256(raw_bytes).hexdigest())
        if pre_snapshot.get(rel) == sig:
            continue
        try:
            text = raw_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            notes.append(f"json_invalid_unrepaired:{rel}:invalid_utf8")
            verifier_tokens += 16
            continue
        try:
            json.loads(text)
            continue
        except json.JSONDecodeError:
            sanitized = sanitize_json_trailing_commas(text)
            try:
                json.loads(sanitized)
            except json.JSONDecodeError as exc:
                notes.append(f"json_invalid_unrepaired:{rel}:{exc.msg}")
                verifier_tokens += max(16, (len(text[:240]) + 3) // 4)
                continue
            tmp_p = p.with_name(f".{p.name}.porg_tmp")
            tmp_p.write_text(sanitized, encoding="utf-8")
            tmp_p.replace(p)
            notes.append(f"json_trailing_comma_repaired:{rel}")
            verifier_tokens += max(24, (len(text[:240]) + 3) // 4 + 12)
    return notes, verifier_tokens


def run_sandbox_harness(
    task_spec: dict[str, Any],
    sandbox_dir: Path,
    *,
    policy: HarnessPolicy | dict[str, Any] | None = None,
    official_mode: bool = False,
) -> dict[str, Any]:
    """Run declarative HarnessPolicy with bounded multi-retry loop, shared monotonic deadline, and safe verifiers."""
    task_override = (task_spec.get("metadata") or {}).get("harness_policy")
    if official_mode and task_override is not None:
        raise PermissionError(
            "Per-task `metadata.harness_policy` overrides are mechanically forbidden in official evaluation mode."
        )
    pol = (
        policy
        if isinstance(policy, HarnessPolicy)
        else HarnessPolicy.from_dict(policy or (None if official_mode else task_override))
    )
    instruction = str(task_spec.get("instruction") or "")
    if "timeout_sec" in task_spec and task_spec["timeout_sec"] is not None:
        raw_task_to = task_spec["timeout_sec"]
        if (
            isinstance(raw_task_to, bool)
            or not isinstance(raw_task_to, (int, float))
            or not math.isfinite(raw_task_to)
            or raw_task_to <= 0
        ):
            raise ValueError(
                f"task_spec['timeout_sec'] must be a finite number > 0, got {raw_task_to!r}"
            )
        total_timeout = float(raw_task_to)
    else:
        total_timeout = float(pol.total_timeout_sec)
    deadline = time.monotonic() + total_timeout
    prompt_tokens = max(64, (len(instruction) + 3) // 4 + 120)
    slice_n = pol.output_slice_chars

    solve_py: Path | None = None
    if pol.entry_script:
        solve_py = safe_resolve_under(
            sandbox_dir,
            pol.entry_script,
            label="HarnessPolicy.entry_script",
            allow_dot=False,
        )
    if pol.entry_cmd is None and (solve_py is None or not solve_py.is_file()):
        return {
            "model_id": "local-sandbox-harness",
            "usage": TokenUsage(
                input_tokens=prompt_tokens,
                output_tokens=40,
                category="task_inference",
                usage_source="estimated",
            ),
            "trace": f"[{pol.version}] missing entry script: {pol.entry_script}",
            "error": "MISSING_ENTRY_SCRIPT",
            "error_detail": f"Expected entry script `{pol.entry_script}` not found in {sandbox_dir}",
        }

    cmd = list(pol.entry_cmd) if pol.entry_cmd else [sys.executable, str(solve_py)]
    py_target = _resolve_python_target(pol, sandbox_dir)
    pre_json_snap = (
        _snapshot_json_files(sandbox_dir)
        if "json_structural_hygiene" in pol.pre_submit_verifiers
        else {}
    )

    def _exec_once(attempt_idx: int) -> tuple[int | None, str, str, str | None, str | None]:
        rem = deadline - time.monotonic()
        if rem <= 0.0:
            return None, "", "", "TIMEOUT", f"Deadline exceeded before attempt {attempt_idx}"
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(sandbox_dir),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=rem,
            )
            return proc.returncode, proc.stdout, proc.stderr, None, None
        except subprocess.TimeoutExpired as exc:
            return (
                None,
                _decode_stream(exc.stdout),
                _decode_stream(exc.stderr),
                "TIMEOUT",
                f"Attempt {attempt_idx} exceeded shared {total_timeout:.1f}s deadline",
            )
        except (FileNotFoundError, PermissionError) as exc:
            return (
                None,
                "",
                str(exc),
                "ENTRY_CMD_UNEXECUTABLE",
                f"Failed to execute `{cmd[0]}`: {exc}",
            )

    rc, out_cur, err_cur, exec_err, exec_detail = _exec_once(1)
    trace1 = (
        f"[harness={pol.version} attempt=1] rc={rc}\n"
        f"STDOUT:\n{out_cur[:slice_n]}\nSTDERR:\n{err_cur[:slice_n]}"
    )
    traces = [trace1]
    output_tokens = max(48, (len(trace1) + 3) // 4)
    retry_tokens = 0
    error_code: str | None = exec_err
    error_detail: str | None = exec_detail
    applied_repairs: set[str] = set()

    # Bounded multi-retry loop respecting max_retries and shared monotonic deadline
    for attempt in range(2, pol.max_retries + 2):
        if error_code is not None or rc == 0:
            break
        repair, diff_note = _attempt_diagnostic_repair(
            err_cur, py_target, sandbox_dir, pol.enabled_repairs, applied_repairs
        )
        if not repair:
            break
        applied_repairs.add(repair)
        prev_err = err_cur
        rc, out_cur, err_cur, exec_err, exec_detail = _exec_once(attempt)
        trace_n = (
            f"[harness={pol.version} repair={repair} diff={diff_note} attempt={attempt}] rc={rc}\n"
            f"STDOUT:\n{out_cur[:slice_n]}\nSTDERR:\n{err_cur[:slice_n]}"
        )
        traces.append(trace_n)
        diag_ctx = prev_err[:300] + "\n" + diff_note
        retry_tokens += max(32, (len(diag_ctx) + 3) // 4) + max(24, (len(trace_n) + 3) // 4)
        if exec_err is not None:
            error_code = exec_err
            error_detail = exec_detail
            break

    if error_code is None and rc != 0:
        error_code = f"NONZERO_EXIT_{rc}"
        error_detail = err_cur.strip().splitlines()[-1][:200] if err_cur.strip() else f"exit code {rc}"

    if error_code is None and rc == 0 and "json_structural_hygiene" in pol.pre_submit_verifiers:
        v_notes, v_toks = _verify_json_structural_hygiene(sandbox_dir, pre_json_snap)
        if v_notes:
            traces.append(f"[verifier=json_structural_hygiene] {'; '.join(v_notes)}")
            retry_tokens += v_toks

    return {
        "model_id": "local-sandbox-harness",
        "usage": TokenUsage(
            input_tokens=prompt_tokens,
            output_tokens=output_tokens,
            retry_tokens=retry_tokens,
            category="task_inference",
            usage_source="estimated",
        ),
        "trace": "\n---\n".join(traces),
        "error": error_code,
        "error_detail": error_detail,
    }
