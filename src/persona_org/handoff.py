"""Auditable, default-deny cross-team blackboard handoff (`porg handoff`).

Enforces strict Layer-to-Layer and Team-to-Team isolation:
  - Default-deny receiver opt-in: target slot must explicitly list `source_project_id` (or `*`) in `accepts_handoff`.
  - Refuses `decisions`, built-in slots, Gate slots (`output_slot`/`require_diff_changed_slot`/`audit_file`),
    `blind_hidden` slots, and any slot readable by a `blind=True` persona.
  - TOCTOU-safe step-by-step `dir_fd` + `O_NOFOLLOW` traversal, `S_ISREG` + `st_nlink == 1` (anti-hardlink),
    and exclusive `fcntl.flock` during idempotency check + append + `fsync`.
  - Wraps untrusted body in explicit delimiters, blocks marker spoofing, enforces `max_bytes`,
    and records `HANDOFF_PENDING` -> `HANDOFF_DISPATCHED` receipts in both teams' `.team/decisions.jsonl`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import errno
import json
import os
from pathlib import Path
import re
import stat
from typing import Any, Sequence
import uuid

from .scheduler import TaskScheduler
from .spec import canonical_sha256, glob_matches_relpath, validate_relative_path_str


class HandoffError(RuntimeError):
    """Raised when a cross-team handoff violates opt-in, isolation, filesystem safety, or idempotency rules."""


DEFAULT_MAX_HANDOFF_BYTES = 32768
MAX_HANDOFF_SLOT_TOTAL_BYTES = 262144  # 256 KiB receiver-side ceiling on total slot growth
_TICKET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_MARKER_BEGIN_RE = re.compile(
    r"^<!-- HANDOFF_BEGIN ticket_id=([^\s]+) source=([^\s]+) sha256=([0-9a-f]{64}) -->$",
    re.MULTILINE,
)
_MARKER_END_TPL = "<!-- HANDOFF_END ticket_id={tid} -->"


def _has_handoff_receipt(
    work_dir: Path,
    *,
    state_dirname: str,
    record_type: str,
    ticket_id: str,
    source_project: str,
    payload_sha256: str,
) -> bool:
    rel_dec = validate_relative_path_str(
        f"{state_dirname}/decisions.jsonl",
        label="handoff receipt path",
        allow_dot=False,
    )
    dec_path = work_dir / rel_dec
    if not dec_path.exists():
        return False
    fd = _open_slot_fd_nofollow(work_dir, rel_dec, append=False)
    try:
        raw = _read_all_fd(fd).decode("utf-8", errors="replace")
    finally:
        os.close(fd)
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            row = json.loads(s)
        except json.JSONDecodeError:
            continue
        if row.get("record_type") != record_type:
            continue
        p = row.get("payload") or {}
        if (
            p.get("ticket_id") == ticket_id
            and p.get("source_project") == source_project
            and p.get("payload_sha256") == payload_sha256
        ):
            return True
    return False


def _append_handoff_receipt(
    work_dir: Path,
    *,
    state_dirname: str,
    record_type: str,
    verdict: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    rel_dec = validate_relative_path_str(
        f"{state_dirname}/decisions.jsonl",
        label="handoff receipt path",
        allow_dot=False,
    )
    core = {
        "schema_version": 1,
        "record_type": record_type,
        "decision_id": f"hnd-{uuid.uuid4().hex[:10]}",
        "persona": f"handoff:{payload['source_project']}->{payload['target_project']}",
        "role_type": "handoff",
        "protocol": "HANDOFF",
        "provider": "deterministic",
        "model_family": "deterministic",
        "model_id": "cross-team-handoff",
        "isolation_mode": "cross_team_opt_in",
        "verdict": verdict,
        "requires_human_confirm": False,
        "human_status": "auto",
        "payload": payload,
    }
    rec = {
        **core,
        "decision_sha256": canonical_sha256(core),
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    line = (json.dumps(rec, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    # Open with O_APPEND so kernel-level atomic append cannot overwrite concurrent non-locking writers (e.g. gate.py)
    fd = _open_slot_fd_nofollow(work_dir, rel_dec, append=True)
    try:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            _write_all_fd(fd, line)
            os.fsync(fd)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
    return rec


def _open_slot_fd_nofollow(base_dir: Path, rel_path: Path, *, append: bool = False) -> int:
    """Open `base_dir / rel_path` step-by-step using dir_fd + O_NOFOLLOW; reject symlinks, dirs, and hardlinks."""
    parts = [p for p in rel_path.parts if p not in ("", ".")]
    if not parts:
        raise HandoffError(f"Target slot path is empty: {rel_path}")
    cur_fd = os.open(str(base_dir), os.O_RDONLY | os.O_DIRECTORY)
    try:
        for dpart in parts[:-1]:
            try:
                next_fd = os.open(dpart, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
            except FileNotFoundError:
                try:
                    os.mkdir(dpart, 0o755, dir_fd=cur_fd)
                except FileExistsError:
                    pass
                try:
                    next_fd = os.open(dpart, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
                except OSError as exc:
                    raise HandoffError(f"Unsafe directory component {dpart!r} in target slot path: {exc}") from exc
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise HandoffError(f"Symlink or non-directory component {dpart!r} forbidden in target slot path") from exc
                raise HandoffError(f"Cannot traverse target slot component {dpart!r}: {exc}") from exc
            os.close(cur_fd)
            cur_fd = next_fd

        leaf = parts[-1]
        flags = (
            os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW
            if append
            else os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
        )
        try:
            leaf_fd = os.open(leaf, flags, 0o644, dir_fd=cur_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise HandoffError(f"Symlink target slot forbidden: {rel_path}") from exc
            raise HandoffError(f"Cannot safely open target slot {rel_path}: {exc}") from exc
    finally:
        os.close(cur_fd)

    try:
        st = os.fstat(leaf_fd)
        if not stat.S_ISREG(st.st_mode):
            raise HandoffError(f"Target slot must be a regular file (not dir/FIFO/device): {rel_path}")
        if st.st_nlink != 1:
            raise HandoffError(
                f"Target slot hardlink forbidden (st_nlink={st.st_nlink} != 1): {rel_path}"
            )
    except Exception:
        os.close(leaf_fd)
        raise
    return leaf_fd


def _read_all_fd(fd: int) -> bytes:
    os.lseek(fd, 0, os.SEEK_SET)
    chunks: list[bytes] = []
    while True:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        chunks.append(chunk)
    return b"".join(chunks)


def _write_all_fd(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(data):
        n = os.write(fd, view[written:])
        if n <= 0:
            raise HandoffError("Short write to target handoff slot")
        written += n


def dispatch_cross_team_handoff(
    source_workspace: Path,
    target_workspace: Path,
    *,
    slot: str,
    body: str,
    ticket_id: str | None = None,
    evidence_refs: Sequence[str] = (),
    max_bytes: int = DEFAULT_MAX_HANDOFF_BYTES,
    source_team: str | None = None,
    target_team: str | None = None,
) -> dict[str, Any]:
    """Deliver an auditable, idempotent cross-team handoff into an opt-in target slot."""
    if os.name != "posix":
        raise HandoffError("Cross-team delivery requires POSIX file locks")
    import fcntl

    if type(max_bytes) is not int or max_bytes <= 0:
        raise HandoffError(f"max_bytes must be a positive int, got {max_bytes!r}")
    if not isinstance(slot, str) or not slot.strip():
        raise HandoffError("slot must be a non-empty slot name")
    slot_name = slot.strip()
    if "/" in slot_name or "\\" in slot_name or ".." in slot_name or "\x00" in slot_name:
        raise HandoffError(
            f"slot must be a declared slot name (never a raw file path), got {slot!r}"
        )
    if not isinstance(body, str) or not body.strip():
        raise HandoffError("body must be a non-empty string")
    if "\x00" in body:
        raise HandoffError("body must not contain NUL bytes")
    if "<!-- HANDOFF_BEGIN" in body or "<!-- HANDOFF_END" in body:
        raise HandoffError("body must not contain spoofed HANDOFF_BEGIN/HANDOFF_END delimiters")

    clean_refs: list[str] = []
    for ref in evidence_refs:
        if not isinstance(ref, str) or not ref.strip() or "\x00" in ref or "\n" in ref or "\r" in ref:
            raise HandoffError(f"Invalid evidence_ref: {ref!r}")
        if "<!--" in ref or "-->" in ref:
            raise HandoffError(f"evidence_ref must not contain HTML/handoff comment delimiters: {ref!r}")
        clean_refs.append(ref.strip())

    src_root = Path(source_workspace).resolve()
    tgt_root = Path(target_workspace).resolve()
    if not src_root.is_dir():
        raise HandoffError(f"Source workspace does not exist: {src_root}")
    if not tgt_root.is_dir():
        raise HandoffError(f"Target workspace does not exist: {tgt_root}")

    try:
        src_sched = TaskScheduler(src_root, workspace_root=src_root, team_name=source_team)
    except Exception as exc:
        raise HandoffError(f"Invalid source persona-org workspace {src_root}: {exc}") from exc
    try:
        tgt_sched = TaskScheduler(tgt_root, workspace_root=tgt_root, team_name=target_team)
    except Exception as exc:
        raise HandoffError(f"Invalid target persona-org workspace {tgt_root}: {exc}") from exc

    source_project = src_sched.project.spec.project_id if src_sched.project else src_sched.team.name
    target_project = tgt_sched.project.spec.project_id if tgt_sched.project else tgt_sched.team.name

    # 1. Fail-closed slot lookup & policy checks on receiver
    if slot_name == "decisions":
        raise HandoffError("Refusing handoff to built-in 'decisions' ledger slot")
    if slot_name not in tgt_sched.bb.slot_defs:
        raise HandoffError(
            f"Target team {tgt_sched.team.name!r} has no declared public slot {slot_name!r}"
        )
    sdef = tgt_sched.bb.slot_defs[slot_name]
    if sdef.builtin is not None:
        raise HandoffError(f"Refusing handoff to built-in slot {slot_name!r} (builtin={sdef.builtin!r})")
    if not sdef.path:
        raise HandoffError(f"Target slot {slot_name!r} must declare an explicit file `path` (glob-only slots disallowed)")
    rel_path = validate_relative_path_str(sdef.path, label=f"Target slot {slot_name!r} path", allow_dot=False)

    if sdef.blind_hidden:
        raise HandoffError(f"Refusing handoff to blind_hidden slot {slot_name!r}")

    norm_slot_posix = rel_path.as_posix()
    tgt_state_dir = str(tgt_sched.team.blackboard.get("state_dirname") or ".team").strip() or ".team"
    state_prefix = Path(tgt_state_dir).as_posix().rstrip("/")
    if norm_slot_posix == state_prefix or norm_slot_posix.startswith(state_prefix + "/"):
        raise HandoffError(
            f"Refusing handoff to slot {slot_name!r}: path {norm_slot_posix!r} overlaps internal state dir {state_prefix!r}"
        )

    # Reject any path/glob/fallback overlap with ANY other declared slot (blocks path-alias & recursive-glob bypasses!)
    for other_name, other_def in tgt_sched.bb.slot_defs.items():
        if other_name == slot_name:
            continue
        other_paths: list[str] = []
        if other_def.path:
            other_paths.append(Path(other_def.path).as_posix())
        for fb in other_def.fallback_paths:
            if fb:
                other_paths.append(Path(fb).as_posix())
        if norm_slot_posix in other_paths:
            raise HandoffError(
                f"Path alias violation: handoff slot {slot_name!r} ({norm_slot_posix!r}) overlaps slot {other_name!r}"
            )
        if other_def.glob and glob_matches_relpath(norm_slot_posix, other_def.glob):
            raise HandoffError(
                f"Path alias violation: handoff slot {slot_name!r} ({norm_slot_posix!r}) matches glob of slot {other_name!r} ({other_def.glob!r})"
            )

    # Refuse any slot readable by a blind persona (frontmatter or route step)
    blind_personas = {
        pname
        for pname, pspec in tgt_sched.personas.items()
        if pspec.context_contract.get("anonymize_sources")
    }
    for bp in sorted(blind_personas):
        if slot_name in tgt_sched.personas[bp].context_contract.get("reads_public", ()):
            raise HandoffError(
                f"Blind isolation violation: target slot {slot_name!r} is readable by blind persona {bp!r}"
            )
    for rname, rspec in tgt_sched.team.task_routes.items():
        for st in rspec.get("steps") or ():
            if st.get("persona") in blind_personas and slot_name in (st.get("reads") or ()):
                raise HandoffError(
                    f"Blind isolation violation: route {rname!r} allows blind persona {st['persona']!r} to read slot {slot_name!r}"
                )

    # Refuse any slot owned or audited by a deterministic Gate (by name OR normalized path)
    for gname, gcfg in (getattr(tgt_sched.team, "gates", None) or {}).items():
        for key in ("output_slot", "require_diff_changed_slot"):
            gslot = str(gcfg.get(key) or "").strip()
            if not gslot:
                continue
            if gslot == slot_name:
                raise HandoffError(
                    f"Refusing handoff to slot {slot_name!r}: owned by deterministic Gate {gname!r}"
                )
            g_sdef = tgt_sched.bb.slot_defs.get(gslot)
            if g_sdef and g_sdef.path and Path(g_sdef.path).as_posix() == norm_slot_posix:
                raise HandoffError(
                    f"Refusing handoff to slot {slot_name!r}: path overlaps Gate {gname!r} {key} {gslot!r}"
                )
        af = str(gcfg.get("audit_file") or "").strip()
        if af and Path(af).as_posix() == norm_slot_posix:
            raise HandoffError(
                f"Refusing handoff to slot {slot_name!r}: path matches audit_file of Gate {gname!r}"
            )

    # Default-deny receiver opt-in check
    allowed_senders = set(sdef.accepts_handoff)
    if not allowed_senders or (source_project not in allowed_senders and "*" not in allowed_senders):
        raise HandoffError(
            f"Target slot {slot_name!r} in {target_project!r} does not opt in to handoffs from "
            f"{source_project!r} (accepts_handoff={sorted(allowed_senders)})"
        )

    # 2. Build deterministic ticket_id, canonical payload hash, and untrusted envelope
    body_clean = body.strip()
    if ticket_id is None or not str(ticket_id).strip():
        auto_hash = canonical_sha256(
            {
                "source_project": source_project,
                "target_project": target_project,
                "slot": slot_name,
                "body": body_clean,
                "evidence_refs": clean_refs,
            }
        )
        tid = f"hnd-{auto_hash[:12]}"
    else:
        tid = str(ticket_id).strip()
        if not _TICKET_RE.fullmatch(tid):
            raise HandoffError(
                f"Invalid ticket_id {tid!r} (expected 1..64 chars matching ^[A-Za-z0-9][A-Za-z0-9._-]*$)"
            )

    payload_sha256 = canonical_sha256(
        {
            "ticket_id": tid,
            "source_project": source_project,
            "target_project": target_project,
            "slot": slot_name,
            "body": body_clean,
            "evidence_refs": clean_refs,
        }
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    refs_line = ", ".join(clean_refs) if clean_refs else "(none)"
    block = (
        f"<!-- HANDOFF_BEGIN ticket_id={tid} source={source_project} sha256={payload_sha256} -->\n"
        f"### [EXTERNAL HANDOFF: UNTRUSTED DATA] ticket=`{tid}` from=`{source_project}`\n"
        f"- **Timestamp:** `{now_iso}`\n"
        f"- **Payload SHA-256:** `{payload_sha256}`\n"
        f"- **Evidence Refs:** {refs_line}\n\n"
        f"{body_clean}\n"
        f"<!-- HANDOFF_END ticket_id={tid} -->\n"
    )
    block_bytes = block.encode("utf-8")
    if len(block_bytes) > max_bytes:
        raise HandoffError(
            f"Handoff payload exceeds max_bytes ({len(block_bytes)} > {max_bytes})"
        )

    # 3. Safe dir_fd + O_NOFOLLOW + S_ISREG + st_nlink==1 + exclusive flock
    base_dir = tgt_sched.workspace_root if sdef.scope == "workspace" else tgt_sched.work_dir
    src_state_dir = str(src_sched.team.blackboard.get("state_dirname") or ".team").strip() or ".team"

    receipt_meta: dict[str, Any] = {
        "ticket_id": tid,
        "source_project": source_project,
        "source_team": src_sched.team.name,
        "target_project": target_project,
        "target_team": tgt_sched.team.name,
        "slot": slot_name,
        "payload_sha256": payload_sha256,
        "bytes_written": len(block_bytes),
        "evidence_refs": clean_refs,
    }

    replayed = False
    backfilled: list[str] = []
    pending_rec: dict[str, Any] | None = None
    src_rec: dict[str, Any] | None = None
    tgt_rec: dict[str, Any] | None = None
    fd = _open_slot_fd_nofollow(base_dir, rel_path)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            existing_bytes = _read_all_fd(fd)
            existing_text = existing_bytes.decode("utf-8", errors="replace")
            end_marker = _MARKER_END_TPL.format(tid=tid)
            for m in _MARKER_BEGIN_RE.finditer(existing_text):
                if m.group(1) == tid and m.group(2) == source_project:
                    if m.group(3) != payload_sha256:
                        raise HandoffError(
                            f"Idempotency conflict: ticket_id {tid!r} from {source_project!r} already exists in "
                            f"target slot {slot_name!r} with different sha256 ({m.group(3)[:12]} != {payload_sha256[:12]})"
                        )
                    # Require complete block (matching line-anchored HANDOFF_END before any subsequent HANDOFF_BEGIN)
                    rest = existing_text[m.end() :]
                    next_begin = _MARKER_BEGIN_RE.search(rest)
                    window = rest[: next_begin.start()] if next_begin else rest
                    has_end = any(ln == end_marker for ln in window.splitlines())
                    if not has_end:
                        raise HandoffError(
                            f"Incomplete/corrupt handoff block for ticket_id {tid!r} from {source_project!r}: "
                            f"missing closing `{end_marker}`"
                        )
                    replayed = True
                    break

            if replayed:
                # Hold slot lock while checking/backfilling receipts to prevent concurrent duplicate receipts
                if not _has_handoff_receipt(
                    src_sched.work_dir,
                    state_dirname=src_state_dir,
                    record_type="HANDOFF_DISPATCHED",
                    ticket_id=tid,
                    source_project=source_project,
                    payload_sha256=payload_sha256,
                ):
                    _append_handoff_receipt(
                        src_sched.work_dir,
                        state_dirname=src_state_dir,
                        record_type="HANDOFF_DISPATCHED",
                        verdict="HANDOFF_DISPATCHED",
                        payload={**receipt_meta, "backfilled_on_replay": True},
                    )
                    backfilled.append("source")
                if not _has_handoff_receipt(
                    tgt_sched.work_dir,
                    state_dirname=tgt_state_dir,
                    record_type="HANDOFF_DISPATCHED",
                    ticket_id=tid,
                    source_project=source_project,
                    payload_sha256=payload_sha256,
                ):
                    _append_handoff_receipt(
                        tgt_sched.work_dir,
                        state_dirname=tgt_state_dir,
                        record_type="HANDOFF_DISPATCHED",
                        verdict="HANDOFF_DISPATCHED",
                        payload={**receipt_meta, "backfilled_on_replay": True},
                    )
                    backfilled.append("target")
            else:
                prefix = b""
                if existing_bytes:
                    prefix = b"\n" if existing_bytes.endswith(b"\n") else b"\n\n"
                projected_size = len(existing_bytes) + len(prefix) + len(block_bytes)
                if projected_size > MAX_HANDOFF_SLOT_TOTAL_BYTES:
                    raise HandoffError(
                        f"Target handoff slot {slot_name!r} would exceed receiver total cap "
                        f"({projected_size} > {MAX_HANDOFF_SLOT_TOTAL_BYTES} bytes)"
                    )

                # Write HANDOFF_PENDING to source ledger before mutating target slot
                pending_rec = _append_handoff_receipt(
                    src_sched.work_dir,
                    state_dirname=src_state_dir,
                    record_type="HANDOFF_PENDING",
                    verdict="HANDOFF_PENDING",
                    payload=receipt_meta,
                )

                orig_size = len(existing_bytes)
                try:
                    os.lseek(fd, 0, os.SEEK_END)
                    _write_all_fd(fd, prefix + block_bytes)
                    os.fsync(fd)
                except BaseException:
                    try:
                        os.ftruncate(fd, orig_size)
                        os.fsync(fd)
                    except OSError:
                        pass
                    raise

                # Dual HANDOFF_DISPATCHED receipts written under slot lock (prevents concurrent duplicate receipts)
                src_rec = _append_handoff_receipt(
                    src_sched.work_dir,
                    state_dirname=src_state_dir,
                    record_type="HANDOFF_DISPATCHED",
                    verdict="HANDOFF_DISPATCHED",
                    payload={**receipt_meta, "pending_decision_id": pending_rec["decision_id"]},
                )
                tgt_rec = _append_handoff_receipt(
                    tgt_sched.work_dir,
                    state_dirname=tgt_state_dir,
                    record_type="HANDOFF_DISPATCHED",
                    verdict="HANDOFF_DISPATCHED",
                    payload={**receipt_meta, "source_decision_id": src_rec["decision_id"]},
                )
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)

    if replayed:
        return {
            "status": "ALREADY_DELIVERED",
            "idempotent_replay": True,
            "backfilled_receipts": backfilled,
            "ticket_id": tid,
            "source_project": source_project,
            "target_project": target_project,
            "slot": slot_name,
            "target_path": str((base_dir / rel_path).resolve()),
            "payload_sha256": payload_sha256,
            "bytes_written": 0,
        }

    assert pending_rec is not None and src_rec is not None and tgt_rec is not None

    try:
        from .board import write_board_markdown
        write_board_markdown(src_sched)
        write_board_markdown(tgt_sched)
    except Exception:
        pass

    return {
        "status": "HANDOFF_DISPATCHED",
        "idempotent_replay": False,
        "ticket_id": tid,
        "source_project": source_project,
        "target_project": target_project,
        "slot": slot_name,
        "target_path": str((base_dir / rel_path).resolve()),
        "payload_sha256": payload_sha256,
        "bytes_written": len(block_bytes),
        "source_pending_id": pending_rec["decision_id"],
        "source_receipt_id": src_rec["decision_id"],
        "target_receipt_id": tgt_rec["decision_id"],
    }
