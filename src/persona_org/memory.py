"""Three-tier Memory Lifecycle Manager with HITL gates and Experience-Rot safeguards."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Callable
import uuid

import yaml

from .blackboard import BlackboardStore
from .spec import PersonaSpec, TeamSpec, canonical_sha256, load_memory_file


STOP_LOSS_SCOPES = frozenset(
    {
        "Measurement",
        "Method",
        "Explanation",
        "Question",
        "Direction",
        "Architecture",
        "Process",
        "Security",
        "Positioning",
        "Voice",
        "Distribution",
        "Editorial",
        "Retention",
    }
)

T3CommitHook = Callable[[dict[str, Any], Path], dict[str, Any]]


def _default_t3_append(entry: dict[str, Any], sink_path: Path) -> dict[str, Any]:
    sink_path.parent.mkdir(parents=True, exist_ok=True)
    row = dict(entry)
    row.setdefault("id", f"pub-{uuid.uuid4().hex[:8]}")
    row.setdefault("recorded_at", datetime.now(timezone.utc).isoformat())
    with sink_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
    return row


class MemoryManager:
    """Manages T2 persona private memory and T3 public verified memory proposals with HITL gates."""

    def __init__(
        self,
        team: TeamSpec,
        personas: dict[str, PersonaSpec],
        blackboard: BlackboardStore,
        *,
        t3_sink_path: Path | None = None,
        t3_commit_hook: T3CommitHook | None = None,
    ) -> None:
        self.team = team
        self.personas = personas
        self.bb = blackboard
        cfg_sink = self.team.blackboard.get("public_memory_file")
        if t3_sink_path is not None:
            self.t3_sink_path = Path(t3_sink_path).resolve()
        elif cfg_sink:
            self.t3_sink_path = (self.bb.workspace_root / str(cfg_sink)).resolve()
        else:
            self.t3_sink_path = (self.bb.workspace_root / ".persona_org" / "public_memory.jsonl").resolve()
        self.t3_commit_hook = t3_commit_hook or _default_t3_append

    def _read_events(self) -> list[dict[str, Any]]:
        if not self.bb.proposals_path.exists():
            return []
        rows = []
        for line in self.bb.proposals_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s:
                rows.append(json.loads(s))
        return rows

    def list_proposals(self, *, status: str | None = None) -> list[dict[str, Any]]:
        events = self._read_events()
        by_id: dict[str, dict[str, Any]] = {}
        for ev in events:
            if ev.get("event_type") == "PROPOSAL":
                by_id[ev["proposal_id"]] = dict(ev, status="pending")
            elif ev.get("event_type") == "RESOLUTION":
                pid = ev["proposal_id"]
                if pid in by_id:
                    by_id[pid]["status"] = ev["resolution"]
                    by_id[pid]["resolved_at"] = ev.get("recorded_at")
                    by_id[pid]["resolution_note"] = ev.get("note", "")
        out = list(by_id.values())
        if status:
            out = [p for p in out if p["status"] == status]
        return out

    def propose(
        self,
        tier: str,
        *,
        entry: dict[str, Any],
        target_persona: str | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        """Queue a T2 or T3 memory proposal; never mutates long-term memory without explicit approval."""
        if tier not in ("T2", "T3"):
            raise ValueError(f"Memory tier must be 'T2' or 'T3', got {tier!r}")
        if not isinstance(entry, dict):
            raise ValueError("Memory entry must be a JSON object")

        if tier == "T2":
            if not target_persona or target_persona not in self.personas:
                raise ValueError(f"Unknown target_persona for T2 memory: {target_persona!r}")
            spec = self.personas[target_persona]
            if spec.memory_policy["mode"] != "private_persistent":
                raise ValueError(
                    f"Persona {target_persona!r} is stateless and cannot hold T2 memory"
                )
            if not str(entry.get("rule") or "").strip():
                raise ValueError("T2 memory entry requires non-empty `rule`")
            vw = entry.get("valid_when")
            if not isinstance(vw, dict) or not vw:
                raise ValueError("T2 memory entry requires non-empty `valid_when` preconditions")
            if not str(entry.get("invalidated_if") or "").strip():
                raise ValueError(
                    "T2 memory entry requires non-empty `invalidated_if` expiry condition (anti-Experience-Rot)"
                )
            if not entry.get("evidence_refs"):
                raise ValueError("T2 memory entry requires at least one `evidence_refs` reference")
        else:
            # Support both domain-agnostic playbook/postmortem fields and legacy research fields
            scope = str(entry.get("scope") or entry.get("stop_loss_scope") or entry.get("category") or "").strip()
            if not scope:
                raise ValueError(
                    "T3 memory entry requires non-empty `scope` (or `stop_loss_scope` / `category`)"
                )
            if "stop_loss_scope" in entry and entry["stop_loss_scope"] not in STOP_LOSS_SCOPES:
                raise ValueError(
                    f"T3 memory entry stop_loss_scope must be in {sorted(STOP_LOSS_SCOPES)}"
                )
            for req in ("title", "domain"):
                if not str(entry.get(req) or "").strip():
                    raise ValueError(f"T3 memory entry requires non-empty `{req}`")
            evidence = str(entry.get("evidence") or entry.get("empirical_falsification") or "").strip()
            guardrail = str(entry.get("guardrail") or entry.get("do_not_retry_unless") or "").strip()
            if not evidence:
                raise ValueError(
                    "T3 memory entry requires non-empty `evidence` (or `empirical_falsification`)"
                )
            if not guardrail:
                raise ValueError(
                    "T3 memory entry requires non-empty `guardrail` (or `do_not_retry_unless`)"
                )
            digests = self.bb.snapshot_empirical_digests()
            if not digests:
                raise ValueError(
                    "T3 public memory requires at least one verified blackboard artifact on disk in the work directory"
                )
            rel = (
                str(self.bb.work_dir.relative_to(self.bb.workspace_root))
                if self.bb.work_dir.is_relative_to(self.bb.workspace_root)
                else str(self.bb.work_dir)
            )
            entry = {
                **entry,
                "scope": scope,
                "evidence": evidence,
                "guardrail": guardrail,
                "work_dir": rel,
                "verified_evidence_digests": digests,
            }

        self.bb.ensure_dirs(self.team.roster)
        proposal_id = f"mem-{uuid.uuid4().hex[:10]}"
        core = {
            "schema_version": 1,
            "event_type": "PROPOSAL",
            "proposal_id": proposal_id,
            "tier": tier,
            "target_persona": target_persona,
            "entry": entry,
            "reason": str(reason or "").strip(),
        }
        rec = {
            **core,
            "proposal_sha256": canonical_sha256(core),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.bb.proposals_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, allow_nan=False) + "\n")
        return {**rec, "status": "pending"}

    def approve(
        self, proposal_id: str, *, actor: str = "human", note: str = ""
    ) -> dict[str, Any]:
        proposals = {p["proposal_id"]: p for p in self.list_proposals()}
        if proposal_id not in proposals:
            raise ValueError(f"Unknown memory proposal: {proposal_id!r}")
        prop = proposals[proposal_id]
        if prop["status"] != "pending":
            raise ValueError(
                f"Memory proposal {proposal_id!r} already resolved ({prop['status']})"
            )

        committed: dict[str, Any]
        if prop["tier"] == "T2":
            pname = prop["target_persona"]
            spec = self.personas[pname]
            mem_path = self.bb.workspace_root / spec.memory_policy["private_file"]
            mem = load_memory_file(
                mem_path,
                expected_persona=pname,
                max_entries=spec.memory_policy["max_entries"],
            )
            if len(mem["entries"]) >= spec.memory_policy["max_entries"]:
                raise ValueError(
                    f"Persona {pname!r} memory is at capacity ({spec.memory_policy['max_entries']}); consolidate/expire entries first"
                )
            now_s = datetime.now(timezone.utc).isoformat()
            raw_entry = dict(prop["entry"])
            eid = str(
                raw_entry.get("id") or f"{pname[:3]}-{len(mem['entries']) + 1:03d}"
            ).strip()
            if any(e.get("id") == eid for e in mem["entries"]):
                eid = f"{eid}-{uuid.uuid4().hex[:4]}"
            new_entry = {
                "id": eid,
                "rule": raw_entry["rule"],
                "valid_when": raw_entry["valid_when"],
                "invalidated_if": raw_entry["invalidated_if"],
                "evidence_refs": list(raw_entry["evidence_refs"]),
                "status": "active",
                "created_at": now_s,
                "last_verified_at": now_s,
            }
            mem["entries"].append(new_entry)
            mem_path.write_text(
                yaml.safe_dump(mem, sort_keys=False, allow_unicode=True),
                encoding="utf-8",
            )
            committed = {"target": str(mem_path), "entry": new_entry}
        else:
            row = self.t3_commit_hook(prop["entry"], self.t3_sink_path)
            committed = {"target": str(self.t3_sink_path), "entry": row}

        res = {
            "schema_version": 1,
            "event_type": "RESOLUTION",
            "proposal_id": proposal_id,
            "resolution": "approved",
            "actor": actor,
            "note": str(note or "").strip(),
            "committed": committed,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.bb.proposals_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(res, ensure_ascii=False, allow_nan=False) + "\n")
        return res

    def reject(
        self, proposal_id: str, *, reason: str, actor: str = "human"
    ) -> dict[str, Any]:
        if not str(reason or "").strip():
            raise ValueError("Rejecting a memory proposal requires a reason")
        proposals = {p["proposal_id"]: p for p in self.list_proposals()}
        if proposal_id not in proposals:
            raise ValueError(f"Unknown memory proposal: {proposal_id!r}")
        if proposals[proposal_id]["status"] != "pending":
            raise ValueError(f"Memory proposal {proposal_id!r} already resolved")
        res = {
            "schema_version": 1,
            "event_type": "RESOLUTION",
            "proposal_id": proposal_id,
            "resolution": "rejected",
            "actor": actor,
            "note": reason.strip(),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.bb.proposals_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(res, ensure_ascii=False, allow_nan=False) + "\n")
        return res

    def consolidate(self, persona_name: str) -> dict[str, Any]:
        """Audit a persona's T2 memory for missing evidence references and capacity usage."""
        if persona_name not in self.personas:
            raise ValueError(f"Unknown persona: {persona_name!r}")
        spec = self.personas[persona_name]
        if spec.memory_policy["mode"] != "private_persistent":
            return {
                "persona": persona_name,
                "mode": "stateless",
                "entries": 0,
                "stale_candidates": [],
            }
        mem_path = self.bb.workspace_root / spec.memory_policy["private_file"]
        mem = load_memory_file(
            mem_path,
            expected_persona=persona_name,
            max_entries=spec.memory_policy["max_entries"],
        )
        stale: list[dict[str, Any]] = []
        active_count = 0
        for e in mem["entries"]:
            if e.get("status") == "active":
                active_count += 1
            missing_refs = [
                ref
                for ref in (e.get("evidence_refs") or [])
                if not (self.bb.workspace_root / str(ref)).exists()
            ]
            if missing_refs:
                stale.append({"id": e["id"], "missing_evidence_refs": missing_refs})
        return {
            "persona": persona_name,
            "memory_file": str(mem_path),
            "total_entries": len(mem["entries"]),
            "active_entries": active_count,
            "max_entries": spec.memory_policy["max_entries"],
            "stale_candidates": stale,
        }
