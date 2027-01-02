"""Task-driven state machine, automated multi-round loop, heterogeneity tracker, HITL gates, and circuit breaker."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import wraps
import json
from pathlib import Path
import time
from typing import Any

from .blackboard import BlackboardStore, SlotVerifierRegistry
from .context import ContextAssembler
from .memory import MemoryManager, T3CommitHook
from .people import PeopleRegistry, PersonRuntime
from .project import BudgetExceededError, ProjectRuntime
from .leader_review import DEFAULT_NEGATIVE_VERDICTS, can_veto
from .protocols import VetoEvidenceRequired, ProseOnlyRebuttalError, ProtocolEngine, ValidatorViolationError
from .spec import (
    PersonaSpec,
    TeamSpec,
    canonical_sha256,
    discover_teams,
    load_persona,
    load_team,
    normalize_family,
    safe_resolve_under,
)


def _is_gate_step(step: dict[str, Any]) -> bool:
    return bool(step.get("protocol") == "GATE" or step.get("gate"))


def _group_route_steps(steps: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group consecutive steps sharing the same non-empty `parallel_group` into concurrent batches."""
    batches: list[list[dict[str, Any]]] = []
    idx = 0
    while idx < len(steps):
        pg = steps[idx].get("parallel_group")
        if pg:
            grp = [steps[idx]]
            j = idx + 1
            while j < len(steps) and steps[j].get("parallel_group") == pg:
                grp.append(steps[j])
                j += 1
            batches.append(grp)
            idx = j
        else:
            batches.append([steps[idx]])
            idx += 1
    return batches


DEFAULT_POSITIVE_VERDICTS = frozenset(
    {
        "GO",
        "Clear Accept",
        "Borderline Accept",
        "READY_TO_SUBMIT",
        "APPROVE",
        "APPROVE_MERGE",
        "LGTM",
        "READY_TO_PUBLISH",
        "HIGH_TRUST_SHARE",
        "HIGH_RETENTION_SHIP",
        "READY_TO_PRODUCE",
    }
)


def _serialize_sequence_event(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        # Sequence dispatch is already inside durable.writer. Governed
        # non-sequence dispatch and ingestion must serialize with revocation.
        governed = self.project and (self.project.team_dir / "organization.json").exists()
        preparing = method.__name__ == "prepare_step"
        if (governed and not (preparing and kwargs.get("sequence_dispatch"))) or (
            not preparing and any("sequence" in spec for spec in self.team.task_routes.values())
        ):
            from .durable import writer
            with writer(self):
                return method(self, *args, **kwargs)
        return method(self, *args, **kwargs)
    return wrapped


class TaskScheduler:
    """State-machine orchestrator enforcing task routing, HITL pauses, heterogeneity, and circuit breakers."""

    def __init__(
        self,
        work_dir: Path,
        *,
        workspace_root: Path | None = None,
        team_name: str | None = None,
        project_path: Path | None = None,
        verifiers: SlotVerifierRegistry | None = None,
        t3_sink_path: Path | None = None,
        t3_commit_hook: T3CommitHook | None = None,
        strict_skills: bool = False,
    ) -> None:
        self.work_dir = Path(work_dir).resolve()
        self.workspace_root = (workspace_root or self.work_dir).resolve()
        self.project: ProjectRuntime | None = None
        cand_proj = Path(project_path) if project_path else (self.work_dir / "PROJECT.yaml")
        if cand_proj.is_file():
            self.project = ProjectRuntime(cand_proj)
            if not team_name:
                team_name = self.project.spec.team
        self.personas: dict[str, PersonaSpec] = {}
        for pfile in sorted((self.workspace_root / "personas").glob("*/PERSONA.md")):
            spec = load_persona(
                pfile,
                workspace_root=self.workspace_root,
                strict_skills=strict_skills,
            )
            self.personas[spec.name] = spec

        chosen_team = team_name
        if not chosen_team:
            teams = discover_teams(self.workspace_root)
            if not teams:
                raise ValueError(f"No teams/*/TEAM.yaml found under {self.workspace_root}")
            chosen_team = teams[0]

        self.team: TeamSpec = load_team(
            self.workspace_root / "teams" / chosen_team / "TEAM.yaml",
            personas=self.personas,
        )
        self.bb = BlackboardStore(
            self.work_dir,
            workspace_root=self.workspace_root,
            state_dirname=str(self.team.blackboard.get("state_dirname") or ".team"),
            public_slots=self.team.blackboard.get("public_slots"),
            verifiers=verifiers,
        )
        self.assembler = ContextAssembler(self.team, self.bb)
        self.protocols = ProtocolEngine(self.team, self.bb)
        self.memory = MemoryManager(
            self.team,
            self.personas,
            self.bb,
            t3_sink_path=t3_sink_path,
            t3_commit_hook=t3_commit_hook,
        )
        self.people = PeopleRegistry(self.workspace_root)

    def resolve_person_for_role(self, persona_name: str) -> PersonRuntime | None:
        """Resolve an assigned concrete Person instance for `persona_name` from PROJECT.yaml (if configured)."""
        if self.project is None:
            return None
        pid = (self.project.spec.assignments or {}).get(persona_name)
        if not pid:
            return None
        person = self.people.require(pid)
        if person.spec.status != "active":
            raise ValueError(
                f"Assigned person {pid!r} for role {persona_name!r} is not active (status={person.spec.status!r})"
            )
        if person.spec.persona != persona_name:
            raise ValueError(
                f"Assigned person {pid!r} instantiates persona {person.spec.persona!r}, "
                f"cannot be assigned to role {persona_name!r}"
            )
        return person

    def resolve_provider(
        self,
        registry: Any,
        persona: PersonaSpec,
        *,
        disallowed_families: list[str] | None = None,
        explicit_provider: str | None = None,
        provider_map: dict[str, str] | None = None,
        model: str | None = None,
        base_url: str | None = None,
    ) -> Any:
        """Shared provider resolver that wires assigned Person.model_binding cleanly into ProviderRegistry."""
        person = self.resolve_person_for_role(persona.name)
        return registry.resolve_for_persona(
            persona,
            disallowed_families=disallowed_families,
            explicit_provider=explicit_provider,
            provider_map=provider_map,
            person_model_binding=(person.spec.model_binding if person is not None else None),
            model=model,
            base_url=base_url,
        )

    def load_state(self) -> dict[str, Any]:
        if not self.bb.state_path.exists():
            return {
                "schema_version": 1,
                "team": self.team.name,
                "work_dir": str(self.work_dir),
                "workspace_root": str(self.workspace_root),
                "status": "IDLE",
                "active_route": None,
                "rejected_rounds": 0,
                "stagnant_rounds": 0,
                "pending_decision_id": None,
                "pending_run_id": None,
                "last_model_by_persona": {},
                "updated_at": None,
            }
        return json.loads(self.bb.state_path.read_text(encoding="utf-8"))

    def _save_state(self, state: dict[str, Any]) -> dict[str, Any]:
        self.bb.ensure_dirs(self.team.roster)
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.bb.state_path.write_text(
            json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return state

    def _resolve_persona_and_protocol(
        self,
        task_route: str,
        persona_name: str | None,
        protocol: str | None,
    ) -> tuple[PersonaSpec, str]:
        if task_route not in self.team.task_routes:
            raise ValueError(
                f"Unknown task_route {task_route!r} (valid: {sorted(self.team.task_routes)})"
            )
        steps = self.team.task_routes[task_route]["steps"]
        persona_steps = [s for s in steps if not _is_gate_step(s)]
        if not persona_steps:
            raise ValueError(
                f"Task route {task_route!r} contains only GATE steps; no persona step available."
            )
        chosen_step = None
        if persona_name is None:
            for st in persona_steps:
                opt_slot = st.get("optional_if_present")
                if opt_slot and self.bb.resolve_public_slot(opt_slot) is not None:
                    continue
                chosen_step = st
                break
            chosen_step = chosen_step or persona_steps[-1]
            persona_name = chosen_step["persona"]
        else:
            chosen_step = next(
                (s for s in persona_steps if s.get("persona") == persona_name),
                persona_steps[0],
            )

        if persona_name not in self.personas:
            raise ValueError(f"Unknown persona: {persona_name!r}")
        spec = self.personas[persona_name]
        chosen_protocol = protocol or chosen_step["protocol"]
        return spec, chosen_protocol

    def _disallowed_families(self, persona: PersonaSpec, state: dict[str, Any]) -> list[str]:
        last_models = state.get("last_model_by_persona") or {}
        excluded: list[str] = []
        for other in persona.model_policy.get("distinct_family_from") or []:
            fam = last_models.get(other)
            if fam:
                nf = normalize_family(fam)
                if nf not in excluded:
                    excluded.append(nf)
        return excluded

    @_serialize_sequence_event
    def prepare_step(
        self,
        task_route: str,
        *,
        task_prompt: str,
        persona_name: str | None = None,
        protocol: str | None = None,
        domain: str = "general",
        context_tags: dict[str, str] | None = None,
        requested_slots: list[str] | None = None,
        require_confirmed_goal: bool = False,
        sequence_dispatch: bool = False,
        extra_disallowed_families: list[str] | None = None,
    ) -> dict[str, Any]:
        """Validate state guards, project budget/goal gates, heterogeneity, and seal context_bundle."""
        if "sequence" in self.team.task_routes.get(task_route, {}) and not sequence_dispatch:
            raise ValueError("Use porg run --resume for Sequence routes")
        state = self.load_state()
        spec, chosen_protocol = self._resolve_persona_and_protocol(
            task_route, persona_name, protocol
        )

        if self.project is not None:
            self.project.reload()
            self.project.check_budget()
            if require_confirmed_goal:
                self.project.require_confirmed_goal()

        if state["status"] == "AWAITING_HUMAN_DECISION":
            raise RuntimeError(
                f"Workdir is paused at AWAITING_HUMAN_DECISION ({state['pending_decision_id']}). "
                "Resolve via `persona-org decide` before continuing."
            )
        if set(state.get("decision_evidence", {})).intersection(state.get("pending_run_ids", [])):
            raise RuntimeError("REQUEST_DECISION_EVIDENCE: correct the pending review before new dispatch")
        trip_persona = self.team.circuit_breakers["on_trip_persona"]
        if (
            state["status"] == "CIRCUIT_BROKEN_PIVOT_REQUIRED"
            and spec.name != trip_persona
        ):
            raise RuntimeError(
                f"Circuit breaker tripped ({state['rejected_rounds']} rejected rounds). "
                f"Only `{trip_persona}` may run to authorize a pivot."
            )

        # Note: EVIDENCE_REBUTTAL digest change is strictly enforced at ingest_response()
        # (via protocols.validate_response -> check_rebuttal_evidence) so write-capable
        # builder/student agents (e.g. CLIAgentProvider or SubagentBridge) can actually
        # modify workspace artifacts during their turn before rebuttal ingestion is gated.

        from .organization import authorize
        delegation = authorize(self, task_route, spec.name, chosen_protocol)
        methods = {}
        if task_route == "dev_cycle" and "development_trace" in self.bb.slot_defs:
            if spec.name == "engineer":
                task_prompt += ("\nDeliver changes.diff, test_report.txt and a redacted development-trace.md. "
                                "Record assignments, versions, attempts, corrections and unresolved questions. "
                                "Exclude private prompts, credentials and identifying details.")
            if spec.name == "scout" and self.project:
                from .coverage import trace_index
                task_prompt += ("\nRuntime evidence index (anonymous run hashes, no vote text)\n"
                                + json.dumps(trace_index(self, delegation))
                                + "\nCompare the chronology against the indexed receipts and charges. "
                                "Flag omitted attempts, including superseded ones. Identify a missing event, "
                                "unverified assumption or counterexample. Request revision if unsupported.")
        if self.project and spec.name == "principal_architect" and task_route == "dev_cycle":
            goal = self.project.spec.goal
            task_prompt += "\nRequested outcome and acceptance criteria:\n" + json.dumps(
                [goal["statement"], *goal["acceptance_criteria"]], ensure_ascii=False)
        if delegation and spec.context_contract["anonymize_sources"]:
            criteria = self.project.spec.goal["acceptance_criteria"]
            task_prompt += ("\nFor a positive assessment supply a concrete counterexample to test, "
                            "using fields counterexample and criteria_sha256. Criteria digest "
                            + canonical_sha256(criteria) + "\n" + json.dumps(criteria, ensure_ascii=False))
        if delegation and not spec.context_contract["anonymize_sources"]:
            from .lessons import relevant
            methods = relevant(self, delegation, spec.name)
            if methods:
                task_prompt += "\nProject methods (advisory only): " + json.dumps(list(methods.values()))
            proposal = json.loads((self.project.team_dir / "workflow-proposal.json").read_text())
            method = "recommended" if delegation["method"] == "primary" else "alternative"
            task_prompt += "\nApproved method: " + proposal[method] + "\n" + proposal["evidence"]
            if delegation.get("profile"):
                task_prompt += "\nPreferences only: " + json.dumps(delegation["profile"]["resolved"])
                conflicts = delegation["profile"].get("conflicts")
                if conflicts:
                    task_prompt += ("\nUnresolved preferences: " + ", ".join(sorted(conflicts))
                                    + ". Ask for clarification if these affect the work.")
        merged_tags = dict(self.project.spec.tags) if self.project is not None else {}
        merged_tags.update(context_tags or {})
        eff_domain = domain if domain != "general" else (self.project.spec.domain if self.project is not None else domain)

        disallowed = self._disallowed_families(spec, state)
        for fam in extra_disallowed_families or ():
            nf = normalize_family(fam)
            if nf not in disallowed:
                disallowed.append(nf)
        person = self.resolve_person_for_role(spec.name)
        route_steps = (self.team.task_routes.get(task_route) or {}).get("steps") or []
        step_skills: list[str] = []
        for st in route_steps:
            if st.get("persona") == spec.name and st.get("protocol") == chosen_protocol and st.get("skills"):
                step_skills = [str(x).strip() for x in st["skills"] if str(x).strip()]
                break
        if not step_skills:
            for st in route_steps:
                if st.get("persona") == spec.name and st.get("skills"):
                    step_skills = [str(x).strip() for x in st["skills"] if str(x).strip()]
                    break
        bundle = self.assembler.compile(
            spec,
            task_route=task_route,
            task_prompt=task_prompt,
            domain=eff_domain,
            context_tags=merged_tags,
            requested_slots=requested_slots,
            disallowed_families=disallowed,
            person=person,
            project_id=(self.project.spec.project_id if self.project else None),
            step_skills=step_skills,
            team_leader=bool(delegation and person and delegation["leader"] == person.spec.person_id),
        )
        bundle_path = self.bb.bundles_dir / bundle["run_id"] / "context_bundle.json"
        from .coverage import revision
        binding = revision(self, task_route)
        if binding:
            if delegation:
                bundle["delegation"] = delegation["grant"]
                bundle["lesson_versions"] = sorted(methods)
            bundle["plan_revision"] = binding
            bundle["bundle_sha256"] = canonical_sha256(
                {k: v for k, v in bundle.items() if k not in ("created_at", "bundle_sha256")}
            )
        bundle_with_proto = {**bundle, "protocol": chosen_protocol}
        bundle_path.write_text(
            json.dumps(bundle_with_proto, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        state["active_route"] = task_route
        pending_runs = [str(r) for r in (state.get("pending_run_ids") or []) if r]
        if not pending_runs and state.get("pending_run_id"):
            pending_runs = [str(state["pending_run_id"])]
        if bundle["run_id"] not in pending_runs:
            pending_runs.append(bundle["run_id"])
        state["pending_run_ids"] = pending_runs
        state["pending_run_id"] = pending_runs[0]
        state["status"] = "RUNNING"
        self._save_state(state)
        if methods:
            from .organization import record_use
            record_use(self, bundle)
        self._sync_board_markdown()
        return bundle_with_proto

    @_serialize_sequence_event
    def ingest_response(
        self,
        run_id: str,
        response: dict[str, Any],
        *,
        model_family: str,
        protocol: str | None = None,
        provider_name: str | None = None,
        model_id: str | None = None,
        isolation_mode: str | None = None,
        usage: dict[str, Any] | None = None,
        cost_usd: float | None = None,
        heterogeneity_waiver_reason: str | None = None,
        defer_batch_state: bool = False,
        rebuttal_baseline_digests: dict[str, str] | None = None,
        rebuttal_prior_decision_id: str | None = None,
    ) -> dict[str, Any]:
        """Verify bundle integrity, enforce model heterogeneity, record decision, and transition state."""
        bpath = self.bb.bundles_dir / run_id / "context_bundle.json"
        if not bpath.is_file():
            raise ValueError(f"Unknown run_id bundle: {run_id!r}")
        raw = json.loads(bpath.read_text(encoding="utf-8"))
        recorded_sha = raw.get("bundle_sha256")
        core = {
            k: v
            for k, v in raw.items()
            if k not in ("bundle_sha256", "created_at", "protocol")
        }
        if canonical_sha256(core) != recorded_sha:
            raise ValueError(f"Tampered context_bundle.json for {run_id}")

        from .organization import authorize
        if raw.get("delegation") and canonical_sha256(
                (bpath.parent / "prompt.md").read_text(encoding="utf-8")) != raw["prompt_sha256"]:
            raise ValueError("Dispatch prompt changed")
        if raw.get("delegation"):
            from .organization import quarantine_late
            quarantine_late(self, raw, response)
        authorize(self, raw["task_route"], raw["persona"], protocol or raw["protocol"], receipt=raw)
        siblings = []
        if "sequence" in self.team.task_routes.get(raw.get("task_route"), {}):
            from .durable import sequence_siblings
            siblings, defer_batch_state = sequence_siblings(self, raw, run_id)
            if protocol and protocol != raw["protocol"]:
                raise ValueError("Sequence protocol mismatch")
        persona = self.personas[raw["persona"]]
        if can_veto(persona, raw.get("team_leader")):
            if any(row.get("record_type") == "DECISION" and row.get("run_id") == run_id
                   for row in self.bb.read_decisions()):
                raise ValueError("Review already resolved")
            if self.project and run_id in self.load_state().get("decision_evidence", {}):
                self.project.reload()
                self.project.check_budget()
        eligible = raw["model_policy"]["eligible_families"]
        disallowed = set(raw["model_policy"].get("disallowed_families") or ())
        norm_fam = normalize_family(model_family, model=model_id)

        for row in siblings:
            peer = self.personas[row["persona"]]
            if (peer.name in persona.model_policy.get("distinct_family_from", [])
                    or persona.name in peer.model_policy.get("distinct_family_from", [])):
                disallowed.add(row["model_family"])
        if norm_fam in disallowed and not str(heterogeneity_waiver_reason or "").strip():
            raise ValueError(
                f"Model family {norm_fam!r} (from {model_family!r}) violates distinct_family_from "
                f"for {persona.name!r} (disallowed: {sorted(disallowed)})"
            )
        if "any" not in eligible:
            eligible_norm = {normalize_family(f) for f in eligible}
            if norm_fam not in eligible_norm:
                raise ValueError(
                    f"Model family {norm_fam!r} (from {model_family!r}) not in allowed_families "
                    f"for {persona.name!r} (eligible: {eligible})"
                )

        chosen_protocol = protocol or raw.get("protocol") or "HANDOFF"
        # Strictly bind calibration to the sealed bundle's person_id (never fall back to live PROJECT.yaml)
        person: PersonRuntime | None = (
            self.people.get(str(raw["person_id"])) if raw.get("person_id") else None
        )

        u = usage or {}
        est_in = int(u.get("input_tokens") or raw.get("estimated_tokens") or 0)
        est_out = int(
            u.get("output_tokens")
            or max(1, (len(json.dumps(response, ensure_ascii=False)) + 3) // 4)
        )
        default_cat = (
            "offline_rsi_search"
            if (self.project is not None and self.project.spec.domain == "rsi-benchmark")
            else "workflow_step"
        )

        charge = None
        # Record real API spend BEFORE raising on per-step cap / validator / rebuttal rejections
        if self.project is not None:
            charge = self.project.record_spend(
                run_id=run_id,
                persona=persona.name,
                provider=provider_name or norm_fam,
                cost_usd=float(cost_usd or 0.0),
                input_tokens=est_in,
                cached_tokens=int(u.get("cached_tokens") or 0),
                output_tokens=est_out,
                reasoning_tokens=int(u.get("reasoning_tokens") or 0),
                orchestrator_tokens=int(u.get("orchestrator_tokens") or 0),
                critic_tokens=int(u.get("critic_tokens") or 0),
                retry_tokens=int(u.get("retry_tokens") or 0),
                wall_clock_sec=float(u.get("wall_clock_sec") or 0.0),
                category=str(u.get("category") or default_cat),
            )

        max_step_usd = persona.budget_policy.get("max_cost_per_step_usd")
        if max_step_usd is not None and float(cost_usd or 0.0) > float(max_step_usd):
            raise BudgetExceededError(
                f"Persona {persona.name!r} step cost ${float(cost_usd):.4f} exceeds "
                f"budget_policy.max_cost_per_step_usd=${float(max_step_usd):.4f}"
            )

        proj_id = self.project.spec.project_id if self.project is not None else self.work_dir.name
        total_step_tokens = est_in + est_out + int(u.get("reasoning_tokens") or 0)
        try:
            decision = self.protocols.record_decision(
                raw,
                persona,
                chosen_protocol,
                response,
                model_family=norm_fam,
                provider_name=provider_name or model_family,
                model_id=model_id,
                isolation_mode=isolation_mode,
                heterogeneity_waiver_reason=heterogeneity_waiver_reason,
                person_id=person.spec.person_id if person is not None else None,
                person_display_name=person.spec.display_name if person is not None else None,
                rebuttal_baseline_digests=rebuttal_baseline_digests,
                rebuttal_prior_decision_id=rebuttal_prior_decision_id,
            )
        except ProseOnlyRebuttalError:
            if person is not None:
                person.record_step_outcome(
                    project_id=proj_id,
                    verdict="PROSE_ONLY_REJECTED",
                    cost_usd=float(cost_usd or 0.0),
                    tokens=total_step_tokens,
                    validator_ok=False,
                    prose_only_rebuttal=True,
                )
            raise
        except ValidatorViolationError as exc:
            if isinstance(exc, VetoEvidenceRequired):
                state = self.load_state()
                state.setdefault("decision_evidence", {}).setdefault(run_id, {}).update(
                    reason=str(exc), response_sha256=canonical_sha256(response))
                self._save_state(state)
                if charge:
                    from .leader_review import record_return
                    record_return(self.project, raw, state["decision_evidence"][run_id], charge)
            if person is not None:
                person.record_step_outcome(
                    project_id=proj_id,
                    verdict="VALIDATOR_FAILED",
                    cost_usd=float(cost_usd or 0.0),
                    tokens=total_step_tokens,
                    validator_ok=False,
                )
            raise

        state = self.load_state()
        returned = state.get("decision_evidence", {}).pop(run_id, {})
        batch = returned.get("parallel_reviews")
        if batch:
            # The last corrected review resolves the original parallel round once.
            defer_batch_state = any(r in state["decision_evidence"] for r in batch)
            siblings = [r for r in self.bb.read_decisions()
                        if r.get("record_type") == "DECISION" and r.get("run_id") in batch]
        state.setdefault("last_model_by_persona", {})[persona.name] = norm_fam
        pending_runs = [str(r) for r in (state.get("pending_run_ids") or []) if r]
        if not pending_runs and state.get("pending_run_id"):
            pending_runs = [str(state["pending_run_id"])]
        pending_runs = [r for r in pending_runs if r != run_id]
        state["pending_run_ids"] = pending_runs
        state["pending_run_id"] = pending_runs[0] if pending_runs else None

        neg_verdicts = set(
            self.team.circuit_breakers.get("negative_verdicts") or DEFAULT_NEGATIVE_VERDICTS
        )
        pos_verdicts = set(
            self.team.circuit_breakers.get("positive_verdicts") or DEFAULT_POSITIVE_VERDICTS
        )

        verdict = decision["verdict"]
        if not defer_batch_state:
            votes = {verdict} | {row["verdict"] for row in siblings}
            if votes & neg_verdicts:
                state["rejected_rounds"] = int(state.get("rejected_rounds") or 0) + 1
            elif votes & pos_verdicts:
                state["rejected_rounds"] = 0

        if verdict == "ESCALATE_ADVISOR":
            state["stagnant_rounds"] = int(state.get("stagnant_rounds") or 0) + 1

        pending_decs = [str(d) for d in (state.get("pending_decision_ids") or []) if d]
        if not pending_decs and state.get("pending_decision_id"):
            pending_decs = [str(state["pending_decision_id"])]
        if decision["requires_human_confirm"] and decision["decision_id"] not in pending_decs:
            pending_decs.append(decision["decision_id"])
        state["pending_decision_ids"] = pending_decs
        state["pending_decision_id"] = pending_decs[0] if pending_decs else None

        max_rej = int(self.team.circuit_breakers["max_rejected_rounds"])
        if pending_decs:
            state["status"] = "AWAITING_HUMAN_DECISION"
        elif state.get("status") == "CIRCUIT_BROKEN_PIVOT_REQUIRED" or (
            not defer_batch_state and int(state.get("rejected_rounds") or 0) >= max_rej
        ):
            state["status"] = "CIRCUIT_BROKEN_PIVOT_REQUIRED"
        elif pending_runs:
            state["status"] = "RUNNING"
        else:
            state["status"] = "IDLE"

        self._save_state(state)
        if person is not None:
            person.record_step_outcome(
                project_id=proj_id,
                verdict=verdict,
                cost_usd=float(cost_usd or 0.0),
                tokens=total_step_tokens,
                decision_id=decision["decision_id"],
                validator_ok=True,
            )
        if self.project is not None:
            # If the persona emitted a goal confirmation verdict, record it automatically
            if verdict in ("GOAL_CONFIRMED", "GOAL_REVISE", "GOAL_REJECTED"):
                self.project.record_goal_confirmation(
                    persona=persona.name,
                    verdict=verdict,
                    decision_id=decision["decision_id"],
                    revised_criteria=response.get("revised_acceptance_criteria"),
                    notes=str(response.get("rationale") or response.get("notes") or ""),
                )
        self._sync_board_markdown()
        return {"bundle": raw, "decision": decision, "state": state}

    @_serialize_sequence_event
    def resolve_human_decision(
        self,
        decision_id: str,
        *,
        action: str,
        reason: str = "",
        actor: str = "human",
    ) -> dict[str, Any]:
        res = self.protocols.record_human_resolution(
            decision_id, action=action, reason=reason, actor=actor
        )
        target_dec = next(
            (
                r
                for r in self.bb.read_decisions()
                if r.get("record_type") == "DECISION" and r.get("decision_id") == decision_id
            ),
            None,
        )
        if target_dec and target_dec.get("person_id"):
            p_rt = self.people.get(str(target_dec["person_id"]))
            if p_rt is not None:
                p_rt.record_human_outcome(action=action, decision_id=decision_id)
        state = self.load_state()
        pending_decs = [str(d) for d in (state.get("pending_decision_ids") or []) if d]
        if not pending_decs and state.get("pending_decision_id"):
            pending_decs = [str(state["pending_decision_id"])]
        if decision_id in pending_decs:
            pending_decs = [d for d in pending_decs if d != decision_id]
            state["pending_decision_ids"] = pending_decs
            state["pending_decision_id"] = pending_decs[0] if pending_decs else None
            if action == "override":
                state["rejected_rounds"] = 0
            if not pending_decs:
                pending_runs = [str(r) for r in (state.get("pending_run_ids") or []) if r]
                state["status"] = "RUNNING" if pending_runs else "IDLE"
            self._save_state(state)
        self._sync_board_markdown()
        return {"resolution": res, "state": state}

    def _sync_board_markdown(self) -> None:
        """Best-effort live BOARD.md sync on every state transition."""
        try:
            from .board import write_board_markdown
            write_board_markdown(self)
        except Exception:
            return

    def _resolve_gate_inputs(self, gate_name: str) -> tuple[Any, dict[str, Path]]:
        from .gate import GateExecutionError, GateSpec

        gates = getattr(self.team, "gates", None) or {}
        if gate_name not in gates:
            raise ValueError(f"Unknown gate {gate_name!r} (declared: {sorted(gates)})")
        gspec = GateSpec.from_dict(gate_name, gates[gate_name])
        referenced_slots = {s for s in (gspec.output_slot, gspec.require_diff_changed_slot) if s}
        slot_paths: dict[str, Path] = {}
        for sname, sdef in self.bb.slot_defs.items():
            if not sdef.path:
                continue
            base = self.workspace_root if sdef.scope == "workspace" else self.work_dir
            try:
                slot_paths[sname] = safe_resolve_under(
                    base,
                    sdef.path,
                    label=f"Slot {sname!r} path",
                    allow_dot=False,
                )
            except ValueError as exc:
                if sname in referenced_slots:
                    raise GateExecutionError(str(exc)) from exc
        return gspec, slot_paths

    def run_gate(self, gate_name: str, *, prior_diff_sha256: str = "") -> dict[str, Any]:
        """Execute a declared deterministic Gate from TEAM.yaml / org.py."""
        from .gate import run_gate as _exec_gate

        gspec, slot_paths = self._resolve_gate_inputs(gate_name)
        rep = _exec_gate(
            self.workspace_root,
            gspec,
            work_dir=self.work_dir,
            slot_paths=slot_paths,
            prior_diff_sha256=prior_diff_sha256,
            record_decision=True,
            state_dirname=str(self.team.blackboard.get("state_dirname") or ".team"),
        )
        self._sync_board_markdown()
        return rep

    def run_step(
        self,
        task_route: str,
        *,
        provider: Any,
        task_prompt: str,
        persona_name: str | None = None,
        protocol: str | None = None,
        domain: str = "general",
        context_tags: dict[str, str] | None = None,
        requested_slots: list[str] | None = None,
    ) -> dict[str, Any]:
        """Compile isolated bundle, execute via provider adapter, and ingest if completed."""
        bundle = self.prepare_step(
            task_route,
            task_prompt=task_prompt,
            persona_name=persona_name,
            protocol=protocol,
            domain=domain,
            context_tags=context_tags,
            requested_slots=requested_slots,
        )
        prompt_path = Path(bundle["prompt_path"])
        runtime_bundle = dict(bundle)
        if self.project is not None:
            pname = str(bundle["persona"])
            runtime_bundle["_scoped_env"] = self.project.scoped_env_for_persona(pname)
            runtime_bundle["_strip_env_vars"] = self.project.ungranted_credential_env_vars(pname)
        run_out = provider.run(runtime_bundle, prompt_path)
        if run_out.get("status") == "COMPLETED":
            ingested = self.ingest_response(
                bundle["run_id"],
                run_out["response"],
                model_family=run_out["model_family"],
                protocol=bundle["protocol"],
                provider_name=run_out.get("provider"),
                model_id=run_out.get("model_id"),
                isolation_mode=run_out.get("isolation_mode"),
                usage=run_out.get("usage"),
                cost_usd=run_out.get("cost_usd"),
            )
            return {"status": "COMPLETED", **ingested}
        return {"status": run_out.get("status", "PENDING"), "bundle": bundle, "dispatch": run_out}

    def run_loop(
        self,
        task_route: str,
        *,
        provider_resolver: Any,
        task_prompt: str,
        max_rounds: int = 3,
        domain: str = "general",
        context_tags: dict[str, str] | None = None,
        stop_verdicts: set[str] | None = None,
    ) -> dict[str, Any]:
        """Execute a multi-step task_route cyclically across personas until stop verdict, HITL pause, or max_rounds."""
        if task_route not in self.team.task_routes:
            raise ValueError(
                f"Unknown task_route {task_route!r} (valid: {sorted(self.team.task_routes)})"
            )
        if "sequence" in self.team.task_routes[task_route]:
            raise ValueError("Use porg run --resume for Sequence routes")
        steps = self.team.task_routes[task_route]["steps"]
        terminal = (
            set(stop_verdicts)
            if stop_verdicts is not None
            else set(
                self.team.loop_policy.get("stop_verdicts")
                or ("READY_TO_SUBMIT", "Clear Accept", "APPROVE", "GO", "KILL")
            )
        )
        history: list[dict[str, Any]] = []
        stop_reason = "MAX_ROUNDS_REACHED"
        last_gate_feedback = ""
        batches = _group_route_steps(steps)

        for rnd in range(1, max_rounds + 1):
            for batch in batches:
                state = self.load_state()
                if state["status"] in ("AWAITING_HUMAN_DECISION", "CIRCUIT_BROKEN_PIVOT_REQUIRED"):
                    stop_reason = state["status"]
                    return {
                        "status": stop_reason,
                        "rounds_executed": rnd,
                        "steps_executed": len(history),
                        "history": history,
                        "state": state,
                    }

                # ── Concurrent Parallel(...) Batch Execution ──
                if len(batch) >= 2 and batch[0].get("parallel_group"):
                    pg = str(batch[0]["parallel_group"])
                    par_out = self._run_parallel_batch(
                        task_route,
                        batch,
                        parallel_group=pg,
                        rnd=rnd,
                        max_rounds=max_rounds,
                        state=state,
                        provider_resolver=provider_resolver,
                        task_prompt=task_prompt,
                        last_gate_feedback=last_gate_feedback,
                        domain=domain,
                        context_tags=context_tags,
                    )
                    history.extend(par_out["history_entries"])
                    if par_out["gate_ran"]:
                        last_gate_feedback = par_out["gate_feedback"]
                    if par_out["pending_bundles"]:
                        return {
                            "status": par_out["pending_status"],
                            "rounds_executed": rnd,
                            "steps_executed": len(history),
                            "parallel_group": pg,
                            "parallel_bundles": par_out["pending_bundles"],
                            "history": history,
                            "state": self.load_state(),
                        }
                    new_state = self.load_state()
                    if new_state["status"] in ("AWAITING_HUMAN_DECISION", "CIRCUIT_BROKEN_PIVOT_REQUIRED"):
                        return {
                            "status": new_state["status"],
                            "rounds_executed": rnd,
                            "steps_executed": len(history),
                            "history": history,
                            "state": new_state,
                        }
                    neg_verdicts = set(
                        self.team.circuit_breakers.get("negative_verdicts") or DEFAULT_NEGATIVE_VERDICTS
                    )
                    batch_verdicts = [
                        e["verdict"]
                        for e in par_out["history_entries"]
                        if e.get("status") == "COMPLETED"
                        and e.get("verdict")
                        and not e.get("advisory")
                    ]
                    if "KILL" in batch_verdicts and "KILL" in terminal:
                        return {
                            "status": "STOP_VERDICT:KILL",
                            "rounds_executed": rnd,
                            "steps_executed": len(history),
                            "history": history,
                            "state": new_state,
                        }
                    has_veto = any(v in neg_verdicts for v in batch_verdicts)
                    hit_stop = (
                        None
                        if has_veto
                        else next((v for v in batch_verdicts if v in terminal), None)
                    )
                    if hit_stop is not None:
                        return {
                            "status": f"STOP_VERDICT:{hit_stop}",
                            "rounds_executed": rnd,
                            "steps_executed": len(history),
                            "history": history,
                            "state": new_state,
                        }
                    continue

                # ── Serial Single-Step Execution ──
                st = batch[0]
                if _is_gate_step(st):
                    gname = str(st["gate"])
                    grep = self.run_gate(gname)
                    is_adv = bool(grep.get("advisory", False))
                    history.append(
                        {
                            "round": rnd,
                            "persona": f"gate:{gname}",
                            "protocol": "GATE",
                            "advisory": is_adv,
                            "status": "COMPLETED",
                            "verdict": grep["verdict"],
                            "decision_id": grep.get("decision_id"),
                            "ok": grep["ok"],
                        }
                    )
                    if not grep["ok"]:
                        if is_adv:
                            rc = (grep.get("cmd_result") or {}).get("returncode")
                            oslot = grep.get("output_slot") or ""
                            last_gate_feedback = (
                                f"[Advisory Gate {gname!r} returned rc={rc}; full output written to slot {oslot!r}]"
                            )
                        else:
                            last_gate_feedback = "\n".join(grep.get("failures") or [])
                    else:
                        last_gate_feedback = ""
                    continue
                opt_slot = st.get("optional_if_present")
                if opt_slot and self.bb.resolve_public_slot(opt_slot) is not None:
                    continue
                pname = st["persona"]
                proto = st["protocol"]

                spec = self.personas[pname]
                disallowed = self._disallowed_families(spec, state)
                provider = (
                    provider_resolver(spec, disallowed)
                    if callable(provider_resolver)
                    else provider_resolver
                )
                is_blind = bool(spec.context_contract.get("anonymize_sources"))
                gate_block = (
                    f"\n[Deterministic Gate Failures from Previous Round]\n{last_gate_feedback}\n"
                    if (last_gate_feedback and not is_blind)
                    else ""
                )
                step_prompt = (
                    f"[Round {rnd}/{max_rounds} | Step: {pname} ({proto})]\n"
                    f"{task_prompt}{gate_block}"
                )
                out = self.run_step(
                    task_route,
                    provider=provider,
                    task_prompt=step_prompt,
                    persona_name=pname,
                    protocol=proto,
                    domain=domain,
                    context_tags=context_tags,
                )
                history.append(
                    {
                        "round": rnd,
                        "persona": pname,
                        "protocol": proto,
                        "status": out["status"],
                        "verdict": (out.get("decision") or {}).get("verdict"),
                        "decision_id": (out.get("decision") or {}).get("decision_id"),
                        "run_id": out["bundle"]["run_id"],
                    }
                )
                if out["status"] != "COMPLETED":
                    stop_reason = out["status"]
                    return {
                        "status": stop_reason,
                        "rounds_executed": rnd,
                        "steps_executed": len(history),
                        "history": history,
                        "state": self.load_state(),
                    }
                verdict = out["decision"]["verdict"]
                new_state = out["state"]
                if new_state["status"] in ("AWAITING_HUMAN_DECISION", "CIRCUIT_BROKEN_PIVOT_REQUIRED"):
                    stop_reason = new_state["status"]
                    return {
                        "status": stop_reason,
                        "rounds_executed": rnd,
                        "steps_executed": len(history),
                        "history": history,
                        "state": new_state,
                    }
                if verdict in terminal:
                    stop_reason = f"STOP_VERDICT:{verdict}"
                    return {
                        "status": stop_reason,
                        "rounds_executed": rnd,
                        "steps_executed": len(history),
                        "history": history,
                        "state": new_state,
                    }

        return {
            "status": stop_reason,
            "rounds_executed": max_rounds,
            "steps_executed": len(history),
            "history": history,
            "state": self.load_state(),
        }

    def _run_parallel_batch(
        self,
        task_route: str,
        batch: list[dict[str, Any]],
        *,
        parallel_group: str,
        rnd: int,
        max_rounds: int,
        state: dict[str, Any],
        provider_resolver: Any,
        task_prompt: str,
        last_gate_feedback: str,
        domain: str,
        context_tags: dict[str, str] | None,
    ) -> dict[str, Any]:
        """Execute a Parallel(...) group concurrently with thread-safe serial prep and ordered ingestion."""
        from .gate import record_gate_decision, run_gate as _exec_gate

        # Phase A: Serial preparation on main thread so all sibling branches share the exact same pre-parallel snapshot.
        watched_slots = self.protocols._watched_slots()
        pre_batch_digests = self.bb.snapshot_empirical_digests(watched_slots)
        pre_batch_prior = self.protocols.latest_verdict()
        pre_batch_prior_id = str(pre_batch_prior["decision_id"]) if pre_batch_prior else None

        prepared: list[dict[str, Any]] = []
        sibling_families: dict[str, str] = {}
        for st in batch:
            if _is_gate_step(st):
                gname = str(st["gate"])
                gspec, slot_paths = self._resolve_gate_inputs(gname)
                prepared.append({"kind": "gate", "gate_name": gname, "gspec": gspec, "slot_paths": slot_paths})
                continue
            opt_slot = st.get("optional_if_present")
            if opt_slot and self.bb.resolve_public_slot(opt_slot) is not None:
                continue
            pname = st["persona"]
            proto = st["protocol"]
            spec = self.personas[pname]
            disallowed = self._disallowed_families(spec, state)
            extra_disallowed: list[str] = []
            for dep in spec.model_policy.get("distinct_family_from") or []:
                sib_fam = sibling_families.get(dep)
                if sib_fam:
                    nf = normalize_family(sib_fam)
                    if nf not in disallowed:
                        disallowed.append(nf)
                    if nf not in extra_disallowed:
                        extra_disallowed.append(nf)
            provider = provider_resolver(spec, disallowed) if callable(provider_resolver) else provider_resolver
            prov_fam = getattr(provider, "family", None)
            if prov_fam and str(prov_fam) not in ("subagent", "dry-run", "any"):
                sibling_families[pname] = normalize_family(str(prov_fam))
            is_blind = bool(spec.context_contract.get("anonymize_sources"))
            gate_block = (
                f"\n[Deterministic Gate Failures from Previous Round]\n{last_gate_feedback}\n"
                if (last_gate_feedback and not is_blind)
                else ""
            )
            step_prompt = (
                f"[Round {rnd}/{max_rounds} | Parallel {parallel_group} | Step: {pname} ({proto})]\n"
                f"{task_prompt}{gate_block}"
            )
            bundle = self.prepare_step(
                task_route,
                task_prompt=step_prompt,
                persona_name=pname,
                protocol=proto,
                domain=domain,
                context_tags=context_tags,
                extra_disallowed_families=extra_disallowed,
            )
            runtime_bundle = dict(bundle)
            if self.project is not None:
                runtime_bundle["_scoped_env"] = self.project.scoped_env_for_persona(pname)
                runtime_bundle["_strip_env_vars"] = self.project.ungranted_credential_env_vars(pname)
            prepared.append(
                {
                    "kind": "persona",
                    "persona": pname,
                    "protocol": proto,
                    "spec": spec,
                    "provider": provider,
                    "bundle": bundle,
                    "runtime_bundle": runtime_bundle,
                    "prompt_path": Path(bundle["prompt_path"]),
                }
            )

        if not prepared:
            return {
                "history_entries": [],
                "gate_ran": False,
                "gate_feedback": last_gate_feedback,
                "pending_bundles": [],
                "pending_status": "COMPLETED",
            }

        # Phase B: True concurrent execution (zero writes to shared state.json / decisions.jsonl inside workers).
        state_dirname = str(self.team.blackboard.get("state_dirname") or ".team")

        def _exec_item(item: dict[str, Any]) -> Any:
            if item["kind"] == "gate":
                return _exec_gate(
                    self.workspace_root,
                    item["gspec"],
                    work_dir=self.work_dir,
                    slot_paths=item["slot_paths"],
                    record_decision=False,
                    state_dirname=state_dirname,
                )
            return item["provider"].run(item["runtime_bundle"], item["prompt_path"])

        t0 = time.monotonic()
        raw_results: list[tuple[dict[str, Any], Any, BaseException | None]] = []
        with ThreadPoolExecutor(max_workers=len(prepared)) as pool:
            futs = [(item, pool.submit(_exec_item, item)) for item in prepared]
            for item, fut in futs:
                try:
                    raw_results.append((item, fut.result(), None))
                except BaseException as exc:
                    raw_results.append((item, None, exc))
        wall_s = round(time.monotonic() - t0, 3)

        # If any branch raised in Phase B, reconcile pending_run_ids & preserve completed siblings' spend before re-raising.
        first_exc = next((exc for _, _, exc in raw_results if exc is not None), None)
        if first_exc is not None:
            st_clean = self.load_state()
            batch_rids = {
                item["bundle"]["run_id"] for item in prepared if item["kind"] == "persona"
            }
            rem_runs = [
                str(r)
                for r in (st_clean.get("pending_run_ids") or [])
                if r and str(r) not in batch_rids
            ]
            st_clean["pending_run_ids"] = rem_runs
            st_clean["pending_run_id"] = rem_runs[0] if rem_runs else None
            if st_clean.get("status") == "RUNNING" and not rem_runs:
                st_clean["status"] = "IDLE"
            self._save_state(st_clean)
            if self.project is not None:
                for item, res, exc in raw_results:
                    if exc is None and item["kind"] == "persona" and isinstance(res, dict) and res.get("status") == "COMPLETED":
                        u = res.get("usage") or {}
                        self.project.record_spend(
                            run_id=item["bundle"]["run_id"],
                            persona=item["persona"],
                            provider=res.get("provider") or res.get("model_family") or "unknown",
                            cost_usd=float(res.get("cost_usd") or 0.0),
                            input_tokens=int(u.get("input_tokens") or item["bundle"].get("estimated_tokens") or 0),
                            cached_tokens=int(u.get("cached_tokens") or 0),
                            output_tokens=int(u.get("output_tokens") or 0),
                            reasoning_tokens=int(u.get("reasoning_tokens") or 0),
                            wall_clock_sec=float(u.get("wall_clock_sec") or 0.0),
                            category="workflow_step",
                        )
            raise first_exc

        # Phase C: Deterministic ordered ingestion on main thread + pairwise sibling heterogeneity verification.
        history_entries: list[dict[str, Any]] = []
        gate_failures: list[str] = []
        gate_ran = False
        pending_bundles: list[dict[str, Any]] = []
        pending_status = "COMPLETED"
        actual_families_by_role: dict[str, str] = {}
        completed_persona_verdicts: list[str] = []
        incomplete: list[VetoEvidenceRequired] = []

        for item, res, _ in raw_results:
            if item["kind"] == "gate":
                gate_ran = True
                gname = item["gate_name"]
                record_gate_decision(self.work_dir, item["gspec"], res, state_dirname=state_dirname)
                history_entries.append(
                    {
                        "round": rnd,
                        "parallel_group": parallel_group,
                        "parallel_wall_s": wall_s,
                        "persona": f"gate:{gname}",
                        "protocol": "GATE",
                        "advisory": bool(res.get("advisory", False)),
                        "status": "COMPLETED",
                        "verdict": res["verdict"],
                        "decision_id": res.get("decision_id"),
                        "ok": res["ok"],
                    }
                )
                if not res["ok"]:
                    if res.get("advisory"):
                        rc = (res.get("cmd_result") or {}).get("returncode")
                        oslot = res.get("output_slot") or ""
                        gate_failures.append(
                            f"[Advisory Gate {gname!r} returned rc={rc}; full output written to slot {oslot!r}]"
                        )
                    else:
                        gate_failures.append(f"[{gname}] " + "\n".join(res.get("failures") or []))
            else:
                bundle = item["bundle"]
                if res.get("status") == "COMPLETED":
                    norm_actual = normalize_family(res["model_family"], model=res.get("model_id"))
                    for dep in item["spec"].model_policy.get("distinct_family_from") or []:
                        if dep in actual_families_by_role and actual_families_by_role[dep] == norm_actual:
                            raise ValueError(
                                f"Parallel heterogeneity violation in {parallel_group!r}: "
                                f"{item['persona']!r} ({norm_actual}) matched sibling {dep!r} ({actual_families_by_role[dep]})"
                            )
                    actual_families_by_role[item["persona"]] = norm_actual
                    try:
                        ingested = self.ingest_response(
                            bundle["run_id"],
                            res["response"],
                            model_family=res["model_family"],
                            protocol=bundle["protocol"],
                            provider_name=res.get("provider"),
                            model_id=res.get("model_id"),
                            isolation_mode=res.get("isolation_mode"),
                            usage=res.get("usage"),
                            cost_usd=res.get("cost_usd"),
                            defer_batch_state=True,
                            rebuttal_baseline_digests=(
                                pre_batch_digests if bundle["protocol"] == "EVIDENCE_REBUTTAL" else None
                            ),
                            rebuttal_prior_decision_id=(
                                pre_batch_prior_id if bundle["protocol"] == "EVIDENCE_REBUTTAL" else None
                            ),
                        )
                    except VetoEvidenceRequired as exc:
                        # Siblings already ran. Preserve their decisions and cost before returning the error.
                        incomplete.append(exc)
                        continue
                    v_str = (ingested.get("decision") or {}).get("verdict")
                    if v_str:
                        completed_persona_verdicts.append(str(v_str))
                    history_entries.append(
                        {
                            "round": rnd,
                            "parallel_group": parallel_group,
                            "parallel_wall_s": wall_s,
                            "persona": item["persona"],
                            "protocol": item["protocol"],
                            "status": "COMPLETED",
                            "verdict": v_str,
                            "decision_id": (ingested.get("decision") or {}).get("decision_id"),
                            "run_id": bundle["run_id"],
                        }
                    )
                else:
                    st_val = str(res.get("status") or "PENDING")
                    pending_status = st_val
                    pending_bundles.append({"bundle": bundle, "dispatch": res})
                    history_entries.append(
                        {
                            "round": rnd,
                            "parallel_group": parallel_group,
                            "parallel_wall_s": wall_s,
                            "persona": item["persona"],
                            "protocol": item["protocol"],
                            "status": st_val,
                            "verdict": None,
                            "decision_id": None,
                            "run_id": bundle["run_id"],
                        }
                    )

        if incomplete:
            state = self.load_state()
            runs = [item["bundle"]["run_id"] for item, res, _ in raw_results
                    if item["kind"] == "persona" and res.get("status") == "COMPLETED"]
            for run in runs:
                if run in state["decision_evidence"]:
                    state["decision_evidence"][run]["parallel_reviews"] = runs
            self._save_state(state)
            raise incomplete[0]

        # Batch-level circuit-breaker & rejected_rounds update (once per parallel batch, never per branch!)
        if completed_persona_verdicts:
            st_post = self.load_state()
            neg_verdicts = set(
                self.team.circuit_breakers.get("negative_verdicts") or DEFAULT_NEGATIVE_VERDICTS
            )
            pos_verdicts = set(
                self.team.circuit_breakers.get("positive_verdicts") or DEFAULT_POSITIVE_VERDICTS
            )
            if any(v in neg_verdicts for v in completed_persona_verdicts):
                st_post["rejected_rounds"] = int(st_post.get("rejected_rounds") or 0) + 1
            elif all(v in pos_verdicts for v in completed_persona_verdicts):
                st_post["rejected_rounds"] = 0
            max_rej = int(self.team.circuit_breakers["max_rejected_rounds"])
            pending_decs = [str(d) for d in (st_post.get("pending_decision_ids") or []) if d]
            if not pending_decs and st_post.get("pending_decision_id"):
                pending_decs = [str(st_post["pending_decision_id"])]
            if pending_decs:
                st_post["status"] = "AWAITING_HUMAN_DECISION"
            elif int(st_post.get("rejected_rounds") or 0) >= max_rej:
                st_post["status"] = "CIRCUIT_BROKEN_PIVOT_REQUIRED"
            self._save_state(st_post)
            self._sync_board_markdown()
        elif gate_ran:
            self._sync_board_markdown()

        return {
            "history_entries": history_entries,
            "gate_ran": gate_ran,
            "gate_feedback": "\n".join(gate_failures),
            "pending_bundles": pending_bundles,
            "pending_status": pending_status,
        }
