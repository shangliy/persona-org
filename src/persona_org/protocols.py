"""Typed inter-persona communication protocols and anti-sycophancy guards."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any
import uuid

from .blackboard import BlackboardStore
from .context import estimate_tokens
from .spec import PersonaSpec, TeamSpec, canonical_sha256, normalize_family


class ProseOnlyRebuttalError(ValueError):
    """Raised when a builder/worker attempts to rebut a verdict without new empirical artifact changes."""


class ProtocolEngine:
    """Validates typed persona outputs, enforces evidence-only rebuttals, and logs decisions."""

    def __init__(self, team: TeamSpec, blackboard: BlackboardStore) -> None:
        self.team = team
        self.bb = blackboard

    def latest_verdict(self, *, persona: str | None = None) -> dict[str, Any] | None:
        rows = [
            r
            for r in self.bb.read_decisions()
            if r.get("record_type") == "DECISION"
            and (persona is None or r.get("persona") == persona)
        ]
        return rows[-1] if rows else None

    def _watched_slots(self) -> tuple[str, ...]:
        raw = self.team.protocols.get("rebuttal_requires_changed_slots")
        if raw:
            return tuple(raw)
        return tuple(
            s for s in self.bb.slot_defs if s not in ("decisions", "portfolio")
        )

    def check_rebuttal_evidence(self) -> dict[str, Any]:
        """Require at least one watched artifact slot digest to change before allowing EVIDENCE_REBUTTAL."""
        prior = self.latest_verdict()
        if prior is None:
            raise ProseOnlyRebuttalError(
                "No prior verdict exists on the blackboard to rebut."
            )
        watched = self._watched_slots()
        prior_digests = prior.get("empirical_digests") or {
            k: v
            for k, v in (prior.get("input_digests") or {}).items()
            if k in watched
        }
        current_digests = self.bb.snapshot_empirical_digests(watched)
        changed = [
            slot
            for slot in watched
            if prior_digests.get(slot) != current_digests.get(slot)
        ]
        if not changed:
            raise ProseOnlyRebuttalError(
                "Prose-only rebuttal rejected: no artifact digest changed since "
                f"decision {prior.get('decision_id')} (watched slots: {list(watched)}). "
                "Modify a watched artifact or produce new verified evidence first."
            )
        return {
            "prior_decision_id": prior["decision_id"],
            "changed_slots": changed,
            "current_empirical_digests": current_digests,
        }

    def validate_response(
        self,
        persona: PersonaSpec,
        protocol: str,
        response: dict[str, Any],
    ) -> dict[str, Any]:
        if protocol not in self.team.protocols["allowed"]:
            raise ValueError(f"Protocol {protocol!r} is disallowed by team {self.team.name!r}")
        if not isinstance(response, dict):
            raise ValueError("Persona response must be a JSON object")

        dc = persona.decision_contract
        missing = [f for f in dc["required_fields"] if f not in response]
        if missing:
            raise ValueError(
                f"Response from {persona.name!r} missing required fields: {missing}"
            )
        verdict = response.get("verdict")
        if verdict not in dc["verdicts"]:
            raise ValueError(
                f"Invalid verdict {verdict!r} from {persona.name!r} (allowed: {dc['verdicts']})"
            )

        if protocol == "HANDOFF":
            cap = int(self.team.protocols.get("handoff_max_tokens") or 2000)
            brief = str(
                response.get("compressed_brief") or response.get("summary") or ""
            )
            est = estimate_tokens(brief)
            if est > cap:
                raise ValueError(
                    f"HANDOFF summary from {persona.name!r} exceeds handoff_max_tokens ({est} > {cap})"
                )

        if protocol == "EVIDENCE_REBUTTAL":
            self.check_rebuttal_evidence()

        return response

    def record_decision(
        self,
        bundle: dict[str, Any],
        persona: PersonaSpec,
        protocol: str,
        response: dict[str, Any],
        *,
        model_family: str,
        provider_name: str | None = None,
        model_id: str | None = None,
        isolation_mode: str | None = None,
        heterogeneity_waiver_reason: str | None = None,
    ) -> dict[str, Any]:
        self.validate_response(persona, protocol, response)
        verdict = str(response["verdict"])
        confirm_verdicts = set(
            self.team.human_gates.get("advisor_verdicts_requiring_confirm") or ()
        )
        confirm_any = set(
            self.team.human_gates.get("verdicts_requiring_confirm") or ()
        )
        needs_human = (
            (persona.role_type == "advisor" and verdict in confirm_verdicts)
            or (verdict in confirm_any)
        )

        self.bb.ensure_dirs(self.team.roster)
        decision_id = f"dec-{uuid.uuid4().hex[:10]}"
        watched = self._watched_slots()
        norm_family = normalize_family(model_family, model=model_id)
        core = {
            "schema_version": 1,
            "record_type": "DECISION",
            "decision_id": decision_id,
            "run_id": bundle["run_id"],
            "bundle_sha256": bundle["bundle_sha256"],
            "persona": persona.name,
            "role_type": persona.role_type,
            "protocol": protocol,
            "provider": provider_name or model_family,
            "model_family": norm_family,
            "model_id": model_id,
            "isolation_mode": isolation_mode or "unspecified",
            "heterogeneity_waived": bool(heterogeneity_waiver_reason),
            "heterogeneity_waiver_reason": str(heterogeneity_waiver_reason or "").strip() or None,
            "verdict": verdict,
            "input_digests": bundle.get("input_digests") or {},
            "empirical_digests": self.bb.snapshot_empirical_digests(watched),
            "requires_human_confirm": needs_human,
            "human_status": "pending" if needs_human else "auto",
            "payload": response,
        }
        record = {
            **core,
            "decision_sha256": canonical_sha256(core),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.bb.decisions_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
        return record

    def record_human_resolution(
        self,
        decision_id: str,
        *,
        action: str,
        reason: str = "",
        actor: str = "human",
    ) -> dict[str, Any]:
        if action not in ("approve", "override"):
            raise ValueError(f"Human action must be 'approve' or 'override', got {action!r}")
        if action == "override" and not str(reason or "").strip():
            raise ValueError("Overriding a gated verdict requires an explicit --reason")
        decisions = self.bb.read_decisions()
        target = next(
            (
                r
                for r in decisions
                if r.get("record_type") == "DECISION"
                and r.get("decision_id") == decision_id
            ),
            None,
        )
        if target is None:
            raise ValueError(f"Decision not found: {decision_id!r}")
        already = next(
            (
                r
                for r in decisions
                if r.get("record_type") == "HUMAN_RESOLUTION"
                and r.get("target_decision_id") == decision_id
            ),
            None,
        )
        if already is not None:
            raise ValueError(f"Decision {decision_id!r} was already resolved ({already['action']})")

        core = {
            "schema_version": 1,
            "record_type": "HUMAN_RESOLUTION",
            "target_decision_id": decision_id,
            "target_decision_sha256": target["decision_sha256"],
            "action": action,
            "reason": str(reason or "").strip(),
            "actor": actor,
        }
        res = {
            **core,
            "resolution_sha256": canonical_sha256(core),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.bb.decisions_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(res, ensure_ascii=False, allow_nan=False) + "\n")
        return res
