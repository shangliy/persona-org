"""Self-describing runtime schema inspector (`porg schema [target]`).

Reflects directly off live constants in `spec.py`, `org_dsl.py`, `growth.py`, and
`board.py` so coding agents never hallucinate JSON contracts or DSL invariants.
"""

from __future__ import annotations

from typing import Any

from .growth import SAFE_AUTO_APPLY_KINDS, VALID_OUTCOME_RESULTS
from .org_dsl import (
    _DEFAULT_REQUIRED_FIELDS_BY_ROLE,
    _DEFAULT_VERDICTS_BY_ROLE,
    _METHOD_TO_PROTOCOL,
)
from .project import (
    VALID_DB_ENGINES,
    VALID_GOAL_STATUSES,
    VALID_SOURCE_TYPES,
    _PROJECT_OPTIONAL_KEYS,
    _PROJECT_REQUIRED_KEYS,
)
from .spec import (
    MAX_PERSONA_BODY_BYTES,
    VALID_MEMORY_MODES,
    VALID_OUTPUT_FORMATS,
    VALID_PROTOCOLS,
    VALID_ROLE_TYPES,
    VALID_TOOL_MODES,
    VALID_UPDATE_GATES,
    VALID_VALIDATORS,
    _PERSONA_OPTIONAL_KEYS,
    _PERSONA_REQUIRED_KEYS,
)

SCHEMA_TARGETS: tuple[str, ...] = ("org-dsl", "ingest", "persona", "project", "board", "growth")


def list_schema_targets() -> list[str]:
    """Return the supported `porg schema <target>` names."""
    return list(SCHEMA_TARGETS)


def _schema_org_dsl() -> dict[str, Any]:
    methods = dict(sorted(_METHOD_TO_PROTOCOL.items()))
    invariants = [
        "Safely AST-compiled with zero exec()/eval().",
        "blind=True forbids write=True, reading blind_hidden=True slots, and reading 'decisions'.",
        "EVIDENCE_REBUTTAL steps require non-empty must_modify=[...] slots (anti-prose-only rebuttal).",
        "TOURNAMENT_JUDGE steps require a blind=True judge reading >= 2 distinct candidate slots.",
        "Parallel(...) branches are statically checked for write-write and read-write slot races.",
        "distinct_from=[...] enforces cross-family model heterogeneity at runtime.",
    ]
    md = "\n".join(
        [
            "# Schema: `org.py` Org-as-Code DSL",
            "",
            "## Primitives",
            "- `Project(goal, domain=..., budget_usd=..., project_id=..., max_iterations=...)`",
            "- `Person.use(person_id, Persona.<role>, write=False, blind=False, skills=[...], distinct_from=[...], validators=[...])`",
            "- `Slot(name, path, write=[...], read=[...], blind_hidden=False, format='markdown'|'json')`",
            "- `Gate(name, cmd='pytest -q', cwd='.', require_non_empty_diff=True, require_diff_changed_slot=slot, output_slot=slot)`",
            "- `Loop(name=..., max_rounds=3, human_gate=['APPROVE_MERGE'], steps=[...])`",
            "- `Parallel(step1, step2, ...)` or `Parallel(steps=[step1, step2, ...])`",
            "",
            "## Step Methods -> Protocols",
            *[f"- `person.{m}(reads=[...], must_modify=[...])` -> `{p}`" for m, p in methods.items()],
            "- `gate.check()` -> `GATE`",
            "",
            "## Fail-Closed Compile-Time Invariants",
            *[f"- {inv}" for inv in invariants],
        ]
    )
    return {
        "target": "org-dsl",
        "primitives": ["Project", "Person.use", "Slot", "Gate", "Loop", "Parallel"],
        "step_methods": methods,
        "invariants": invariants,
        "markdown": md,
    }


def _schema_ingest() -> dict[str, Any]:
    protocols = sorted(VALID_PROTOCOLS)
    validators = sorted(VALID_VALIDATORS)
    by_role = {
        role: {
            "verdicts": list(_DEFAULT_VERDICTS_BY_ROLE[role]),
            "required_fields": list(_DEFAULT_REQUIRED_FIELDS_BY_ROLE[role]),
        }
        for role in sorted(_DEFAULT_VERDICTS_BY_ROLE.keys())
    }
    envelope = {
        "verdict": "Required string matching persona.decision_contract.verdicts",
        "required_fields": "Must satisfy every key in persona.decision_contract.required_fields",
        "veto": "Negative votes by a veto holder, Advisor or delegated Leader require a reason, corrective steps and verified_defects with requirement, counterexample, slot and quote.",
        "HANDOFF": "Optional compressed_brief/summary capped at team.protocols.handoff_max_tokens",
        "EVIDENCE_REBUTTAL": "Requires >= 1 watched slot SHA-256 digest change since prior verdict (else ProseOnlyRebuttalError)",
        "TOURNAMENT_JUDGE": "Requires anonymize_sources=True and non-empty string 'winner' (unless verdict is REJECT/REJECT_BOTH)",
    }
    md = "\n".join(
        [
            "# Schema: `porg ingest` Response Contract",
            "",
            "Command: `porg ingest --run-id <run_id> --response <response.json> --model-family <family>`",
            "",
            f"## Allowed Protocols: {', '.join(f'`{p}`' for p in protocols)}",
            f"## Code Validators: {', '.join(f'`{v}`' for v in validators)}",
            "",
            "## Default Per-Role Verdicts & Required Fields",
            *[
                f"- **`{r}`**: verdicts={cfg['verdicts']} | required_fields={cfg['required_fields']}"
                for r, cfg in by_role.items()
            ],
            "",
            "## Validation Rules",
            "- Response must be a JSON object containing `verdict` + all `decision_contract.required_fields`.",
            "- For veto_power roles, Advisors and delegated Leaders, a rejection requires a reason, corrective steps in the named action field and nonempty verified_defects. Cite a requirement, counterexample, supplied input slot and exact quote.",
            "- `evidence_anchor_required`: every finding/fix item must include a file/line/slot/backtick anchor.",
            "- `epistemic_tags`: claims must carry `[OBSERVED]`, `[EXTRACTED]`, `[INFERRED]`, or `[UNKNOWN]`.",
            "- `prose_anti_slop`: rejects banned AI-slop phrasing and >50% bold walls.",
            "- `execution_proven`: every finding must carry runnable `repro_cmd`, `observed_output`, and `expected_output` (`proof_level >= 4`); negative verdicts cannot have empty findings.",
            "- Live repro re-verification: `porg run --verify-findings <response.json>` re-runs each `repro_cmd` in an allowlisted env and drops unreproducible findings.",
            "- `EVIDENCE_REBUTTAL`: fails closed (`ProseOnlyRebuttalError`) unless watched artifact SHA-256 changed.",
            "- `TOURNAMENT_JUDGE`: requires `anonymize_sources: true` and a non-empty `winner` on selection verdicts.",
        ]
    )
    return {
        "target": "ingest",
        "protocols": protocols,
        "validators": validators,
        "default_contracts_by_role": by_role,
        "rules": envelope,
        "markdown": md,
    }


def _schema_persona() -> dict[str, Any]:
    req = sorted(_PERSONA_REQUIRED_KEYS)
    opt = sorted(_PERSONA_OPTIONAL_KEYS)
    md = "\n".join(
        [
            "# Schema: `PERSONA.md` Declarative Contract",
            "",
            f"YAML frontmatter + Markdown cognitive lens (max body: {MAX_PERSONA_BODY_BYTES} bytes).",
            "",
            f"- **Required keys**: {', '.join(f'`{k}`' for k in req)}",
            f"- **Optional keys**: {', '.join(f'`{k}`' for k in opt)}",
            f"- **role_type**: {', '.join(f'`{v}`' for v in sorted(VALID_ROLE_TYPES))}",
            f"- **tools.mode**: {', '.join(f'`{v}`' for v in sorted(VALID_TOOL_MODES))}",
            f"- **memory_policy.mode**: {', '.join(f'`{v}`' for v in sorted(VALID_MEMORY_MODES))}",
            f"- **memory_policy.update_gate**: {', '.join(f'`{v}`' for v in sorted(VALID_UPDATE_GATES))}",
            f"- **decision_contract.output_format**: {', '.join(f'`{v}`' for v in sorted(VALID_OUTPUT_FORMATS))}",
            f"- **decision_contract.validators**: {', '.join(f'`{v}`' for v in sorted(VALID_VALIDATORS))}",
        ]
    )
    return {
        "target": "persona",
        "required_keys": req,
        "optional_keys": opt,
        "role_types": sorted(VALID_ROLE_TYPES),
        "tool_modes": sorted(VALID_TOOL_MODES),
        "memory_modes": sorted(VALID_MEMORY_MODES),
        "update_gates": sorted(VALID_UPDATE_GATES),
        "output_formats": sorted(VALID_OUTPUT_FORMATS),
        "validators": sorted(VALID_VALIDATORS),
        "max_body_bytes": MAX_PERSONA_BODY_BYTES,
        "markdown": md,
    }


def _schema_project() -> dict[str, Any]:
    req = sorted(_PROJECT_REQUIRED_KEYS)
    opt = sorted(_PROJECT_OPTIONAL_KEYS)
    goal_statuses = sorted(VALID_GOAL_STATUSES)
    db_engines = sorted(VALID_DB_ENGINES)
    source_types = sorted(VALID_SOURCE_TYPES)
    fields = {
        "schema_version": "int (1)",
        "project_id": "lowercase slug identifier",
        "name": "human-readable project title",
        "domain": "domain identifier (coding-software, research-paper, gtm-brand, ...)",
        "team": "TEAM.yaml name",
        "goal": f"{{statement, status: {'|'.join(goal_statuses)}, acceptance_criteria: [...], non_goals: [...], required_confirmers: [...]}}",
        "context": f"{{sources: [{{type: {'|'.join(source_types)}, path/url, allowed_personas}}], databases: [{{name, engine: {'|'.join(db_engines)}, uri_env, allowed_personas}}]}}",
        "credentials": "list of {name, env_var, allowed_personas: [...]} — literal secrets FAIL CLOSED",
        "budget": "{max_total_usd, max_per_run_usd, max_iterations, currency}",
        "assignments": "(optional) dict mapping persona_role -> person_id",
        "tags": "(optional) arbitrary key/value context tags",
        "description": "(optional) extended project summary",
        "metadata": "(optional) arbitrary non-secret metadata dict",
    }
    md = "\n".join(
        [
            "# Schema: `PROJECT.yaml`",
            "",
            f"- **Required top-level keys**: {', '.join(f'`{k}`' for k in req)}",
            f"- **Optional top-level keys**: {', '.join(f'`{k}`' for k in opt)}",
            f"- **goal.status**: {', '.join(f'`{s}`' for s in goal_statuses)}",
            f"- **context.sources[].type**: {', '.join(f'`{s}`' for s in source_types)}",
            f"- **context.databases[].engine**: {', '.join(f'`{e}`' for e in db_engines)}",
            "",
            "## Field Details",
            *[f"- **`{k}`**: {v}" for k, v in fields.items()],
            "",
            "## Security Invariant",
            "- Literal API keys/tokens/passwords anywhere in `PROJECT.yaml` fail closed on load; use `env_var` / `uri_env` only.",
        ]
    )
    return {
        "target": "project",
        "required_keys": req,
        "optional_keys": opt,
        "goal_statuses": goal_statuses,
        "source_types": source_types,
        "db_engines": db_engines,
        "fields": fields,
        "markdown": md,
    }


def _schema_board() -> dict[str, Any]:
    contract = {
        "state_status": "IDLE | RUNNING | AWAITING_HUMAN_DECISION | CIRCUIT_BROKEN_PIVOT_REQUIRED",
        "project": "{project_id, name, domain, goal_statement, goal_status, acceptance_criteria, ...}",
        "budget": "{max_total_usd, spent_usd, remaining_usd, spent_tokens, iterations, max_iterations}",
        "roster": "list of {name, role_type, anonymized, status, assigned_person, last_verdict, ...}",
        "inbox": "{pending_decisions: [...], pending_memory_proposals: [...], queued_approvals: [...], total_actionable: int}",
        "recent_decisions": "list of {decision_id, persona, person_id, protocol, verdict, model_family, isolation_mode, human_resolution, requires_human_confirm}",
        "warnings": "list of board warning strings",
    }
    md = "\n".join(
        [
            "# Schema: `collect_board_data()` / `Mission Studio /api/state` Board Contract",
            "",
            *[f"- **`{k}`**: {v}" for k, v in contract.items()],
            "",
            "Note: `board.inbox` is a structured object (not a flat array) containing `pending_decisions`, `pending_memory_proposals`, `queued_approvals`, and `total_actionable`.",
        ]
    )
    return {
        "target": "board",
        "fields": contract,
        "markdown": md,
    }


def _schema_growth() -> dict[str, Any]:
    safe_kinds = sorted(SAFE_AUTO_APPLY_KINDS)
    outcomes = sorted(VALID_OUTCOME_RESULTS)
    proposal_kinds = ["person_card", "skill_graduate", "org_mutation"]
    ablation_decisions = ["PROMOTE", "PRUNE", "INCONCLUSIVE"]
    ablation_schema = {
        "direct_replicate": {"minimal": "float", "domain_only": "optional float (all or none)", "full": "float"},
        "blinded_replicate": {
            "scores": {"Candidate A": "float", "Candidate B": "float"},
            "reveal_key": {"Candidate A": "minimal", "Candidate B": "full"},
        },
        "defaults": {
            "min_replicates": 3,
            "min_delta_vs_minimal": 0.05,
            "max_regression_vs_domain": 0.0,
            "min_win_rate": 0.5,
        },
        "decisions": ablation_decisions,
    }
    md = "\n".join(
        [
            "# Schema: `GrowthDirector` & Auto-Evolution Contract",
            "",
            f"- **Outcome results (`porg evolve outcome --result`)**: {', '.join(f'`{o}`' for o in outcomes)}",
            f"- **Proposal kinds**: {', '.join(f'`{k}`' for k in proposal_kinds)}",
            f"- **Safe auto-approve tier (`--auto-approve-safe` / `--approve-safe`)**: {', '.join(f'`{k}`' for k in safe_kinds)} only",
            "- **HITL-protected tier**: `skill_graduate`, `org_mutation` (never auto-applied under `--auto-approve-safe`)",
            "- **Anti-Goodhart Gate**: `reflect()` requires >= 1 objective signal (`OUTCOME`, `GATE`, `HUMAN_RESOLUTION`, or hard validator failure) before proposing cognitive cards.",
            "- **Periodic review**: `evolve consolidate --root DIR --every N` archives observed records. "
            "A staffing trial needs two projects, a blind review receipt and explicit adoption. "
            "Use `--withdraw ID` to deactivate it without erasing evidence.",
            "- **Prose Bloat Audit**: `porg evolve audit-prose --path <dir|file>` flags mechanical rules masquerading as prose, ephemeral drift, slop, and duplicates.",
            "- **Blinded Ablation Gate**: `porg evolve ablate --results <ablation.json>` evaluates direct (`minimal`/`domain_only`/`full`) or blinded (`scores` + `reveal_key`) replicates -> `PROMOTE` | `PRUNE` | `INCONCLUSIVE`.",
            "- **Ablation-Gated Approval**: `porg evolve growth --approve <proposal_id> --ablation-json <report.json>` (rejects/prunes on `PRUNE`; requires cross-family valid replicates on `PROMOTE`).",
            "- **Hook installer**: `porg evolve install-hooks --target git|github-ci|all`",
        ]
    )
    return {
        "target": "growth",
        "valid_outcome_results": outcomes,
        "proposal_kinds": proposal_kinds,
        "safe_auto_apply_kinds": safe_kinds,
        "ablation_schema": ablation_schema,
        "markdown": md,
    }


_BUILDERS = {
    "org-dsl": _schema_org_dsl,
    "ingest": _schema_ingest,
    "persona": _schema_persona,
    "project": _schema_project,
    "board": _schema_board,
    "growth": _schema_growth,
}


def render_schema_doc(target: str = "list") -> dict[str, Any]:
    """Render live schema documentation for `target` (`list`, `all`, or a specific target name)."""
    key = (target or "list").strip().lower()
    if key == "list":
        rows = [
            ("org-dsl", "org.py Org-as-Code primitives, built-in roles, and AST compile-time invariants"),
            ("ingest", "porg ingest JSON response contract, protocols, and code validators"),
            ("persona", "PERSONA.md YAML frontmatter keys and allowed enums"),
            ("project", "PROJECT.yaml goal, budget, credential, and assignment fields"),
            ("board", "collect_board_data() / Mission Studio /api/state JSON contract"),
            ("growth", "GrowthDirector outcomes, tiered safe auto-approve, and hooks"),
        ]
        md = "\n".join(
            [
                "# `persona-org` Live Schemas (`porg schema <target>`)",
                "",
                *[f"- `{name:<10}` — {desc}" for name, desc in rows],
                "",
                "Run `porg schema <target>` for Markdown or `porg schema <target> --json` for structured JSON.",
            ]
        )
        return {
            "target": "list",
            "targets": list(SCHEMA_TARGETS),
            "descriptions": dict(rows),
            "markdown": md,
        }
    if key == "all":
        docs = {name: _BUILDERS[name]() for name in SCHEMA_TARGETS}
        md = "\n\n---\n\n".join(docs[name]["markdown"] for name in SCHEMA_TARGETS)
        return {"target": "all", "targets": list(SCHEMA_TARGETS), "schemas": docs, "markdown": md}
    if key not in _BUILDERS:
        valid = ", ".join(["list", "all", *SCHEMA_TARGETS])
        raise ValueError(f"Unknown schema target {target!r} (expected one of: {valid})")
    return _BUILDERS[key]()
