"""Typed inter-persona communication protocols and anti-sycophancy guards."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import re
from typing import Any
import uuid

from .blackboard import BlackboardStore
from .context import estimate_tokens
from .leader_review import veto_verdicts, rejection_errors
from .spec import (
    PersonaSpec,
    TeamSpec,
    canonical_sha256,
    lint_prose_anti_slop,
    normalize_family,
)


class ProseOnlyRebuttalError(ValueError):
    """Raised when a builder/worker attempts to rebut a verdict without new empirical artifact changes."""


class ValidatorViolationError(ValueError):
    """Raised when a persona response fails a declarative code-level validator in decision_contract.validators."""


class VetoEvidenceRequired(ValidatorViolationError):
    """A rejection needs more evidence before it can become a vote."""


# Backwards-compatible import for plugins catching the original exception.
LeaderEvidenceRequired = VetoEvidenceRequired


_ANCHOR_RE = re.compile(
    r"(?:\bL\d+\b|\bline\s+\d+\b|:\d+\b"
    r"|\b[A-Za-z0-9_.-]+\.(?:py|tex|md|yaml|yml|json|jsonl|diff|patch|txt|toml|csv|log|ts|js|rs|go|sh)\b"
    r"|\bslot[:=]\s*[a-z0-9_-]+"
    r"|\bslot\s+[a-z][a-z0-9]*(?:[_-][a-z0-9]+)+\b"
    r"|\b[A-Za-z][A-Za-z0-9_.]*=[+-]?\d+(?:\.\d+)?%?x?\b"
    r"|\b[A-Za-z][A-Za-z0-9_]*\.[A-Za-z][A-Za-z0-9_]*=[A-Za-z0-9_.+-]+\b"
    r"|`[A-Za-z0-9_./:-]{2,}`)",
    re.I,
)
_EPISTEMIC_TAG_RE = re.compile(r"\[(?:OBSERVED|EXTRACTED|INFERRED|UNKNOWN)\]")


def _iter_leaf_strings(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            out.extend(_iter_leaf_strings(v))
    elif isinstance(obj, list):
        for x in obj:
            out.extend(_iter_leaf_strings(x))
    return out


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

    def check_rebuttal_evidence(
        self,
        *,
        baseline_digests: dict[str, str] | None = None,
        prior_decision_id: str | None = None,
        watched_override: tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """Require at least one watched artifact slot digest to change before allowing EVIDENCE_REBUTTAL."""
        watched = tuple(watched_override) if watched_override else self._watched_slots()
        if baseline_digests is not None:
            prior_digests = dict(baseline_digests)
            ref_dec_id = prior_decision_id or "pre-parallel-snapshot"
        else:
            prior = self.latest_verdict()
            if prior is None:
                raise ProseOnlyRebuttalError(
                    "No prior verdict exists on the blackboard to rebut."
                )
            prior_digests = prior.get("empirical_digests") or {
                k: v
                for k, v in (prior.get("input_digests") or {}).items()
                if k in watched
            }
            ref_dec_id = str(prior.get("decision_id"))
        current_digests = self.bb.snapshot_empirical_digests(watched)
        changed = [
            slot
            for slot in watched
            if prior_digests.get(slot) != current_digests.get(slot)
        ]
        if not changed:
            raise ProseOnlyRebuttalError(
                "Prose-only rebuttal rejected: no artifact digest changed since "
                f"decision {ref_dec_id} (watched slots: {list(watched)}). "
                "Modify a watched artifact or produce new verified evidence first."
            )
        return {
            "prior_decision_id": ref_dec_id,
            "changed_slots": changed,
            "current_empirical_digests": current_digests,
        }

    def validate_response(
        self,
        persona: PersonaSpec,
        protocol: str,
        response: dict[str, Any],
        *,
        bundle: dict[str, Any] | None = None,
        rebuttal_baseline_digests: dict[str, str] | None = None,
        rebuttal_prior_decision_id: str | None = None,
    ) -> dict[str, Any]:
        if protocol not in self.team.protocols["allowed"]:
            raise ValueError(f"Protocol {protocol!r} is disallowed by team {self.team.name!r}")
        if not isinstance(response, dict):
            raise ValueError("Persona response must be a JSON object")

        dc = persona.decision_contract
        verdict = response.get("verdict")
        missing = [f for f in dc["required_fields"] if f not in response]
        veto = isinstance(verdict, str) and verdict in veto_verdicts(
            self.team, persona, (bundle or {}).get("team_leader"))
        if veto:
            errors = rejection_errors(persona, response, bundle, self.bb)
            if missing:
                errors.append(f"Missing required fields: {missing}")
            try:
                self._run_code_validators(persona, response)
            except ValidatorViolationError as exc:
                errors.append(str(exc))
            if errors:
                raise VetoEvidenceRequired("Rejection incomplete. " + ". ".join(errors))
        if missing:
            raise ValueError(
                f"Response from {persona.name!r} missing required fields: {missing}"
            )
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
            self.check_rebuttal_evidence(
                baseline_digests=rebuttal_baseline_digests,
                prior_decision_id=rebuttal_prior_decision_id,
            )

        if protocol == "TOURNAMENT_JUDGE":
            if not persona.context_contract.get("anonymize_sources"):
                raise ValueError(
                    f"TOURNAMENT_JUDGE persona {persona.name!r} must have context_contract.anonymize_sources: true"
                )
            if verdict in ("REJECT_BOTH", "REJECT"):
                winner_val = response.get("winner")
                if winner_val is not None and (not isinstance(winner_val, str) or not winner_val.strip()):
                    raise ValueError(
                        f"TOURNAMENT_JUDGE response from {persona.name!r} must use None or a non-empty string for 'winner'"
                    )
            else:
                winner_val = response.get("winner")
                if not isinstance(winner_val, str) or not winner_val.strip():
                    raise ValueError(
                        f"TOURNAMENT_JUDGE selection verdict {verdict!r} from {persona.name!r} requires a non-empty string 'winner'"
                    )

        if not veto:
            self._run_code_validators(persona, response)
        return response

    def _run_code_validators(self, persona: PersonaSpec, response: dict[str, Any]) -> None:
        validators = list(persona.decision_contract.get("validators") or ())
        if not validators:
            return
        violations: list[str] = []

        if "evidence_anchor_required" in validators:
            anchor_keys = (
                "findings",
                "verified_defects",
                "verified_reviewer_flaws",
                "leakage_or_hack_flags",
                "required_fixes",
                "issues",
                "claims",
                "comparison",
                "candidate_evaluations",
            )
            explicit_fields = ("slot", "file", "line", "quote", "evidence", "ref", "anchor", "location")
            for key in anchor_keys:
                items = response.get(key)
                if not isinstance(items, list) or not items:
                    continue
                for idx, item in enumerate(items):
                    if isinstance(item, dict):
                        has_anchor = any(
                            str(item.get(k) or "").strip() for k in explicit_fields
                        ) or any(
                            bool(_ANCHOR_RE.search(s)) for s in _iter_leaf_strings(item)
                        )
                    else:
                        has_anchor = bool(_ANCHOR_RE.search(str(item)))
                    if not has_anchor:
                        violations.append(
                            f"evidence_anchor_required: {key}[{idx}] lacks concrete file/line/quote/slot anchor"
                        )

        if "epistemic_tags" in validators:
            checked_any = False
            for key in ("findings", "verified_defects", "claims", "issues"):
                items = response.get(key)
                if isinstance(items, list) and items:
                    checked_any = True
                    for idx, item in enumerate(items):
                        item_text = " ".join(_iter_leaf_strings(item))
                        if not _EPISTEMIC_TAG_RE.search(item_text):
                            violations.append(
                                f"epistemic_tags: {key}[{idx}] must include [OBSERVED], [EXTRACTED], [INFERRED], or [UNKNOWN]"
                            )
            for key in ("rationale", "summary"):
                val = response.get(key)
                if isinstance(val, str) and val.strip():
                    checked_any = True
                    if not _EPISTEMIC_TAG_RE.search(val):
                        violations.append(
                            f"epistemic_tags: {key} must include [OBSERVED], [EXTRACTED], [INFERRED], or [UNKNOWN]"
                        )
            if not checked_any and not _EPISTEMIC_TAG_RE.search(" ".join(_iter_leaf_strings(response))):
                violations.append(
                    "epistemic_tags: response must tag key claims with [OBSERVED], [EXTRACTED], [INFERRED], or [UNKNOWN]"
                )

        if "prose_anti_slop" in validators:
            for key in ("rationale", "summary", "draft", "script", "compressed_brief", "notes", "content"):
                val = response.get(key)
                if isinstance(val, str) and val.strip():
                    for err in lint_prose_anti_slop(val):
                        violations.append(f"prose_anti_slop ({key}): {err}")

        if "execution_proven" in validators:
            exec_keys = (
                "findings",
                "verified_defects",
                "verified_reviewer_flaws",
                "leakage_or_hack_flags",
                "required_fixes",
                "issues",
            )
            pos_verdicts = frozenset({"APPROVE", "PASS", "OK", "COMPLETE", "APPROVE_MERGE"})

            def _strict_str_field(obj: dict[str, Any], names: tuple[str, ...]) -> tuple[str, str | None]:
                for k in names:
                    if k in obj and obj[k] is not None:
                        val = obj[k]
                        if not isinstance(val, str):
                            return "", f"{k} must be a string (got {type(val).__name__})"
                        s = val.strip()
                        if s:
                            return s, None
                return "", None

            total_items = 0
            for key in exec_keys:
                if key not in response or response[key] is None:
                    continue
                items = response[key]
                if not isinstance(items, list):
                    violations.append(
                        f"execution_proven: {key} must be a list of finding objects (got {type(items).__name__})"
                    )
                    continue
                for idx, item in enumerate(items):
                    total_items += 1
                    if not isinstance(item, dict):
                        violations.append(
                            f"execution_proven: {key}[{idx}] must be an object with repro_cmd, observed_output, and expected_output"
                        )
                        continue
                    repro_cmd, err_cmd = _strict_str_field(item, ("repro_cmd", "command"))
                    observed, err_obs = _strict_str_field(item, ("observed_output", "observed", "actual_output"))
                    expected, err_exp = _strict_str_field(item, ("expected_output", "expected"))
                    if err_cmd:
                        violations.append(f"execution_proven: {key}[{idx}].{err_cmd}")
                    elif not repro_cmd:
                        violations.append(
                            f"execution_proven: {key}[{idx}] missing non-empty 'repro_cmd' (unexecuted claims are rejected)"
                        )
                    if err_obs:
                        violations.append(f"execution_proven: {key}[{idx}].{err_obs}")
                    elif not observed:
                        violations.append(
                            f"execution_proven: {key}[{idx}] missing non-empty 'observed_output' from running repro_cmd"
                        )
                    if err_exp:
                        violations.append(f"execution_proven: {key}[{idx}].{err_exp}")
                    elif not expected:
                        violations.append(
                            f"execution_proven: {key}[{idx}] missing non-empty 'expected_output' defining required behavior"
                        )
                    if observed and expected and observed == expected:
                        violations.append(
                            f"execution_proven: {key}[{idx}] observed_output equals expected_output (no failure shown)"
                        )
                    if "exit_code" in item and item["exit_code"] is not None:
                        if type(item["exit_code"]) is not int:
                            violations.append(
                                f"execution_proven: {key}[{idx}].exit_code must be an integer (not bool)"
                            )
                    if "proof_level" in item and item["proof_level"] is not None:
                        lvl = item["proof_level"]
                        if type(lvl) is not int or lvl < 1 or lvl > 5:
                            violations.append(
                                f"execution_proven: {key}[{idx}].proof_level must be an integer in 1..5"
                            )
                        elif lvl < 4:
                            violations.append(
                                f"execution_proven: {key}[{idx}].proof_level={lvl} is below execution-proven minimum 4 (must run real code)"
                            )
            verdict_u = str(response.get("verdict") or "").strip().upper()
            if verdict_u not in pos_verdicts and total_items == 0:
                violations.append(
                    f"execution_proven: negative verdict {verdict_u!r} requires at least one execution-proven finding (no findings is only valid on APPROVE/PASS)"
                )

        if violations:
            raise ValidatorViolationError(
                f"Persona {persona.name!r} failed code-level validators: " + "; ".join(violations)
            )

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
        person_id: str | None = None,
        person_display_name: str | None = None,
        rebuttal_baseline_digests: dict[str, str] | None = None,
        rebuttal_prior_decision_id: str | None = None,
    ) -> dict[str, Any]:
        self.validate_response(
            persona,
            protocol,
            response,
            bundle=bundle,
            rebuttal_baseline_digests=rebuttal_baseline_digests,
            rebuttal_prior_decision_id=rebuttal_prior_decision_id,
        )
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
            "person_id": person_id,
            "person_display_name": person_display_name,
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
        if verdict in veto_verdicts(self.team, persona, bundle.get("team_leader")):
            core["veto_feedback_checked"] = True
            if persona.role_type == "advisor" or bundle.get("team_leader"):
                core["leader_feedback_checked"] = True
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
