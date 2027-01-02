"""Declarative Project Layer (PROJECT.yaml): persona-confirmed goals, context/DB bindings, scoped credentials, and hard money/token budgets."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
from typing import Any

import yaml

from .spec import canonical_sha256, file_sha256


VALID_GOAL_STATUSES = frozenset({"proposed", "confirmed", "active", "achieved", "killed"})
VALID_DB_ENGINES = frozenset({"sqlite", "jsonl", "postgres", "duckdb", "vector", "redis", "custom"})
VALID_SOURCE_TYPES = frozenset({"file", "directory", "git_repo", "url", "benchmark"})

_PROJECT_REQUIRED_KEYS = frozenset(
    {
        "schema_version",
        "project_id",
        "name",
        "domain",
        "team",
        "goal",
        "context",
        "credentials",
        "budget",
    }
)
_PROJECT_OPTIONAL_KEYS = frozenset({"tags", "description", "metadata", "assignments"})
_PROJECT_ALL_KEYS = _PROJECT_REQUIRED_KEYS | _PROJECT_OPTIONAL_KEYS

_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
_SECRET_VALUE_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{20,}|ghp_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|://[^/\s:@]+:[^/\s:@]+@)"
)
_FORBIDDEN_SECRET_KEYS = frozenset({"api_key", "secret", "secret_key", "password", "token", "private_key"})


class BudgetExceededError(RuntimeError):
    """Raised when a project hits its hard money, token, or iteration cap."""


class GoalNotConfirmedError(RuntimeError):
    """Raised when an execution route requires a persona-confirmed goal first."""


def _parse_usd_bound(raw: Any, *, field_name: str, allow_none: bool = True) -> float | None:
    if raw is None:
        if allow_none:
            return None
        raise ValueError(f"{field_name} cannot be None")
    if type(raw) is bool or not isinstance(raw, (int, float)):
        raise ValueError(
            f"{field_name} must be a non-negative finite number or null, got {type(raw).__name__} ({raw!r})"
        )
    val = float(raw)
    if not math.isfinite(val) or val < 0:
        raise ValueError(f"{field_name} must be finite and >= 0, got {raw!r}")
    return val


@dataclass(frozen=True)
class ProjectSpec:
    project_id: str
    name: str
    domain: str
    team: str
    goal: dict[str, Any]
    context: dict[str, Any]
    credentials: tuple[dict[str, Any], ...]
    budget: dict[str, Any]
    tags: dict[str, str]
    description: str
    source_path: Path
    sha256: str
    assignments: dict[str, str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.assignments is None:
            object.__setattr__(self, "assignments", {})


def _scan_no_literal_secrets(obj: Any, *, path_hint: str = "PROJECT.yaml") -> None:
    """Fail-closed scanner preventing hardcoded API keys/passwords in declarative PROJECT.yaml."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).strip().lower()
            if kl in _FORBIDDEN_SECRET_KEYS and v not in (None, ""):
                raise ValueError(
                    f"Hardcoded secret key {k!r} is forbidden in {path_hint}. "
                    "Use `env_var` or `uri_env` referencing an environment variable name instead."
                )
            _scan_no_literal_secrets(v, path_hint=f"{path_hint}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_no_literal_secrets(item, path_hint=f"{path_hint}[{idx}]")
    elif isinstance(obj, str):
        if _SECRET_VALUE_RE.search(obj):
            raise ValueError(
                f"Detected literal credential/secret pattern at {path_hint}. "
                "Store secrets in environment variables and reference them by env_var name only."
            )


def load_project(path: Path) -> ProjectSpec:
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        raise ValueError(f"Missing or indirect PROJECT.yaml: {p}")
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"PROJECT.yaml must be a YAML mapping: {p}")
    _scan_no_literal_secrets(data, path_hint=str(p))

    unknown = set(data) - _PROJECT_ALL_KEYS
    missing = _PROJECT_REQUIRED_KEYS - set(data)
    if unknown:
        raise ValueError(f"Unknown keys in {p}: {sorted(unknown)}")
    if missing:
        raise ValueError(f"Missing required keys in {p}: {sorted(missing)}")
    if data["schema_version"] != 1:
        raise ValueError(f"Unsupported PROJECT.yaml schema_version: {data['schema_version']!r}")

    pid = str(data["project_id"]).strip()
    if not _ID_RE.fullmatch(pid):
        raise ValueError(f"Invalid project_id in {p}: {pid!r}")
    name = str(data["name"] or "").strip()
    if not name:
        raise ValueError(f"Empty project name in {p}")
    domain = str(data["domain"] or "").strip()
    team = str(data["team"] or "").strip()
    if not domain or not team:
        raise ValueError(f"Project domain and team must be non-empty in {p}")

    goal = data["goal"]
    if not isinstance(goal, dict):
        raise ValueError(f"goal must be a mapping in {p}")
    if not str(goal.get("statement") or "").strip():
        raise ValueError(f"goal.statement must be non-empty in {p}")
    gstatus = str(goal.get("status") or "proposed").strip()
    if gstatus not in VALID_GOAL_STATUSES:
        raise ValueError(f"Invalid goal.status {gstatus!r} in {p} (valid: {sorted(VALID_GOAL_STATUSES)})")
    req_conf = goal.get("required_confirmers") or []
    if not isinstance(req_conf, list) or any(not isinstance(x, str) or not x.strip() for x in req_conf):
        raise ValueError(f"goal.required_confirmers must be a list of persona names in {p}")
    ac = goal.get("acceptance_criteria") or []
    if not isinstance(ac, list) or not ac:
        raise ValueError(f"goal.acceptance_criteria must be a non-empty list in {p}")

    ctx = data["context"]
    if not isinstance(ctx, dict):
        raise ValueError(f"context must be a mapping in {p}")
    for src in ctx.get("sources") or []:
        if not isinstance(src, dict) or not src.get("id"):
            raise ValueError(f"Each context.sources item requires an id in {p}")
        stype = str(src.get("type") or "file").strip()
        if stype not in VALID_SOURCE_TYPES:
            raise ValueError(f"Invalid context source type {stype!r} in {p}")
    for db in ctx.get("databases") or []:
        if not isinstance(db, dict) or not db.get("id"):
            raise ValueError(f"Each context.databases item requires an id in {p}")
        eng = str(db.get("engine") or "").strip()
        if eng not in VALID_DB_ENGINES:
            raise ValueError(f"Invalid database engine {eng!r} in {p}")
        uri_env = db.get("uri_env")
        if uri_env is not None and not _ENV_NAME_RE.fullmatch(str(uri_env)):
            raise ValueError(f"Database uri_env must be an UPPER_SNAKE env var name in {p}: {uri_env!r}")

    creds = data["credentials"]
    if not isinstance(creds, list):
        raise ValueError(f"credentials must be a list in {p}")
    norm_creds: list[dict[str, Any]] = []
    for c in creds:
        if not isinstance(c, dict) or not c.get("name") or not c.get("env_var"):
            raise ValueError(f"Each credential entry requires `name` and `env_var` in {p}")
        ev = str(c["env_var"]).strip()
        if not _ENV_NAME_RE.fullmatch(ev):
            raise ValueError(f"Credential env_var must be an UPPER_SNAKE env var name: {ev!r}")
        ap = c.get("allowed_personas") or []
        if not isinstance(ap, list):
            raise ValueError(f"Credential allowed_personas must be a list in {p}")
        norm_creds.append(
            {
                "name": str(c["name"]).strip(),
                "env_var": ev,
                "scope": str(c.get("scope") or "general").strip(),
                "required": bool(c.get("required", False)),
                "allowed_personas": [str(x).strip() for x in ap],
            }
        )

    budget = data["budget"]
    if not isinstance(budget, dict):
        raise ValueError(f"budget must be a mapping in {p}")
    raw_max_usd = budget["max_total_usd"] if "max_total_usd" in budget else 0.0
    max_usd = _parse_usd_bound(raw_max_usd, field_name=f"budget.max_total_usd in {p}", allow_none=True)
    if "max_per_run_usd" in budget:
        max_run_usd = _parse_usd_bound(
            budget["max_per_run_usd"], field_name=f"budget.max_per_run_usd in {p}", allow_none=True
        )
    else:
        max_run_usd = max_usd
    raw_max_tok = budget.get("max_total_tokens", 0)
    raw_max_iter = budget.get("max_iterations", 1)
    if type(raw_max_tok) is bool or not isinstance(raw_max_tok, int) or raw_max_tok < 0:
        raise ValueError(f"Invalid budget.max_total_tokens in {p}: {raw_max_tok!r}")
    if type(raw_max_iter) is bool or not isinstance(raw_max_iter, int) or raw_max_iter < 1:
        raise ValueError(f"Invalid budget.max_iterations in {p}: {raw_max_iter!r}")
    max_tok = int(raw_max_tok)
    max_iter = int(raw_max_iter)

    tags_raw = data.get("tags") or {}
    if not isinstance(tags_raw, dict):
        raise ValueError(f"tags must be a mapping in {p}")
    tags = {str(k).strip(): str(v).strip() for k, v in tags_raw.items()}

    assign_raw = data.get("assignments") or {}
    if not isinstance(assign_raw, dict):
        raise ValueError(f"assignments must be a role -> person_id mapping in {p}")
    assignments: dict[str, str] = {}
    for k, v in assign_raw.items():
        if not str(v or "").strip():
            continue
        role_k = str(k).strip()
        pid_v = str(v).strip()
        if not _ID_RE.fullmatch(pid_v):
            raise ValueError(f"Invalid person_id {pid_v!r} in assignments.{role_k} of {p}")
        assignments[role_k] = pid_v

    return ProjectSpec(
        project_id=pid,
        name=name,
        domain=domain,
        team=team,
        goal=dict(goal),
        context=dict(ctx),
        credentials=tuple(norm_creds),
        budget={
            "currency": str(budget.get("currency") or "USD"),
            "max_total_usd": max_usd,
            "max_per_run_usd": max_run_usd,
            "max_total_tokens": max_tok,
            "max_iterations": max_iter,
            "enforce_hard_stop": bool(budget.get("enforce_hard_stop", True)),
        },
        tags=tags,
        description=str(data.get("description") or "").strip(),
        source_path=p.resolve(),
        sha256=file_sha256(p),
        assignments=assignments,
    )


class ProjectRuntime:
    """Manages project goal confirmation, scoped credentials/DBs, and hard money/token budget ledger."""

    def __init__(self, project_path: Path, *, state_dirname: str = ".team") -> None:
        self.project_path = Path(project_path).resolve()
        self.project_dir = self.project_path.parent
        self.spec = load_project(self.project_path)
        self.team_dir = self.project_dir / state_dirname
        self.budget_ledger_path = self.team_dir / "budget_ledger.jsonl"
        self.goal_log_path = self.team_dir / "goal_confirmations.jsonl"

    def reload(self) -> ProjectSpec:
        self.spec = load_project(self.project_path)
        return self.spec

    def _read_jsonl(self, path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        rows: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s:
                rows.append(json.loads(s))
        return rows

    def budget_summary(self) -> dict[str, Any]:
        rows = self._read_jsonl(self.budget_ledger_path)
        spent_usd = round(sum(float(r.get("cost_usd") or 0.0) for r in rows), 6)
        spent_tokens = sum(int(r.get("all_in_tokens") or r.get("total_tokens") or 0) for r in rows)
        cached_tokens = sum(int(r.get("cached_tokens") or 0) for r in rows)
        inf_rows = [r for r in rows if r.get("category") == "task_inference"]
        rsi_rows = [r for r in rows if r.get("category") != "task_inference"]
        inf_usd = round(sum(float(r.get("cost_usd") or 0.0) for r in inf_rows), 6)
        inf_tok = sum(int(r.get("all_in_tokens") or r.get("total_tokens") or 0) for r in inf_rows)
        rsi_usd = round(sum(float(r.get("cost_usd") or 0.0) for r in rsi_rows), 6)
        rsi_tok = sum(int(r.get("all_in_tokens") or r.get("total_tokens") or 0) for r in rsi_rows)
        iterations = len(rows)
        b = self.spec.budget
        max_total_usd = b["max_total_usd"]
        remaining_usd = (
            None if max_total_usd is None else round(max(0.0, max_total_usd - spent_usd), 6)
        )
        return {
            "currency": b["currency"],
            "spent_usd": spent_usd,
            "max_total_usd": max_total_usd,
            "max_per_run_usd": b["max_per_run_usd"],
            "remaining_usd": remaining_usd,
            "unlimited_usd": max_total_usd is None,
            "spent_tokens": spent_tokens,
            "cached_tokens": cached_tokens,
            "max_total_tokens": b["max_total_tokens"],
            "inference_usd": inf_usd,
            "inference_tokens": inf_tok,
            "rsi_search_usd": rsi_usd,
            "rsi_search_tokens": rsi_tok,
            "iterations": iterations,
            "max_iterations": b["max_iterations"],
            "enforce_hard_stop": b["enforce_hard_stop"],
        }

    def check_budget(self, *, estimated_run_usd: float = 0.0) -> dict[str, Any]:
        est = _parse_usd_bound(estimated_run_usd, field_name="estimated_run_usd", allow_none=False)
        assert est is not None
        s = self.budget_summary()
        if not s["enforce_hard_stop"]:
            return s
        b = self.spec.budget
        held = 0
        if (self.team_dir / "organization.json").is_file():
            from .checkpoints import reserved
            from .organization import read_project
            organization = read_project(self)
            held = reserved(organization)
            pending = sum(bool(j.get("reserved")) for j in organization.get("jobs", {}).values())
            if s["iterations"] + pending >= b["max_iterations"]:
                raise BudgetExceededError("Iteration limit including active reservations")
        if b["max_total_usd"] is not None and (s["spent_usd"] + held + est) > b["max_total_usd"]:
            raise BudgetExceededError(
                f"Project {self.spec.project_id!r} exceeded money cap: "
                f"${s['spent_usd']:.4f} + ${est:.4f} > ${b['max_total_usd']:.4f}"
            )
        if b["max_per_run_usd"] is not None and est > b["max_per_run_usd"]:
            raise BudgetExceededError(
                f"Single run estimate ${est:.4f} exceeds max_per_run_usd=${b['max_per_run_usd']:.4f}"
            )
        if b["max_total_tokens"] > 0 and s["spent_tokens"] >= b["max_total_tokens"]:
            raise BudgetExceededError(
                f"Project {self.spec.project_id!r} exceeded token cap: "
                f"{s['spent_tokens']} >= {b['max_total_tokens']}"
            )
        if s["iterations"] >= b["max_iterations"]:
            raise BudgetExceededError(
                f"Project {self.spec.project_id!r} exceeded max_iterations: "
                f"{s['iterations']} >= {b['max_iterations']}"
            )
        return s

    def record_spend(
        self,
        *,
        run_id: str,
        persona: str,
        provider: str,
        cost_usd: float = 0.0,
        input_tokens: int = 0,
        cached_tokens: int = 0,
        output_tokens: int = 0,
        reasoning_tokens: int = 0,
        orchestrator_tokens: int = 0,
        critic_tokens: int = 0,
        retry_tokens: int = 0,
        wall_clock_sec: float = 0.0,
        category: str = "offline_rsi_search",
        settlement_sha256: str | None = None,
    ) -> dict[str, Any]:
        self.team_dir.mkdir(parents=True, exist_ok=True)
        all_in = (
            int(input_tokens)
            + int(output_tokens)
            + int(reasoning_tokens)
            + int(orchestrator_tokens)
            + int(critic_tokens)
            + int(retry_tokens)
        )
        core = {
            "schema_version": 1,
            "project_id": self.spec.project_id,
            "run_id": run_id,
            "persona": persona,
            "provider": provider,
            "category": category,
            "cost_usd": round(float(cost_usd), 6),
            "input_tokens": int(input_tokens),
            "cached_tokens": int(cached_tokens),
            "output_tokens": int(output_tokens),
            "reasoning_tokens": int(reasoning_tokens),
            "orchestrator_tokens": int(orchestrator_tokens),
            "critic_tokens": int(critic_tokens),
            "retry_tokens": int(retry_tokens),
            "all_in_tokens": all_in,
            "total_tokens": all_in,
            "wall_clock_sec": round(float(wall_clock_sec), 4),
        }
        if settlement_sha256:
            core["settlement_sha256"] = settlement_sha256
        rec = {
            **core,
            "entry_sha256": canonical_sha256(core),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.budget_ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, allow_nan=False) + "\n")
        return rec

    def inspect_credentials(self) -> list[dict[str, Any]]:
        """Report credential readiness without ever exposing secret values."""
        out: list[dict[str, Any]] = []
        for c in self.spec.credentials:
            present = bool(os.environ.get(c["env_var"], "").strip())
            out.append(
                {
                    "name": c["name"],
                    "env_var": c["env_var"],
                    "scope": c["scope"],
                    "required": c["required"],
                    "present": present,
                    "allowed_personas": c["allowed_personas"],
                }
            )
        return out

    def scoped_env_for_persona(self, persona_name: str) -> dict[str, str]:
        """Return ONLY the credential env vars explicitly granted to `persona_name`."""
        granted: dict[str, str] = {}
        for c in self.spec.credentials:
            allowed = c["allowed_personas"]
            if persona_name in allowed or "*" in allowed:
                val = os.environ.get(c["env_var"], "").strip()
                if val:
                    granted[c["env_var"]] = val
        return granted

    def ungranted_credential_env_vars(self, persona_name: str) -> list[str]:
        """Return credential env_vars declared in PROJECT.yaml that are NOT granted to `persona_name`."""
        denied: list[str] = []
        for c in self.spec.credentials:
            allowed = c["allowed_personas"]
            if persona_name not in allowed and "*" not in allowed:
                denied.append(c["env_var"])
        return denied

    def scoped_databases_for_persona(self, persona_name: str) -> list[dict[str, Any]]:
        """Return ONLY database bindings visible to `persona_name` (never exposing secret values)."""
        dbs = self.spec.context.get("databases") or []
        visible: list[dict[str, Any]] = []
        for db in dbs:
            allowed = db.get("allowed_personas") or []
            if not allowed or persona_name in allowed or "*" in allowed:
                visible.append(
                    {
                        "id": db["id"],
                        "engine": db["engine"],
                        "path": db.get("path"),
                        "uri_env": db.get("uri_env"),
                        "access": db.get("access", "read_only"),
                    }
                )
        return visible

    def goal_confirmations(self) -> list[dict[str, Any]]:
        return self._read_jsonl(self.goal_log_path)

    def record_goal_confirmation(
        self,
        *,
        persona: str,
        verdict: str,
        decision_id: str,
        revised_criteria: list[str] | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        """Record a persona agent's confirmation/critique of the project goal; auto-update PROJECT.yaml when all required confirmers approve."""
        if verdict not in ("GOAL_CONFIRMED", "GOAL_REVISE", "GOAL_REJECTED"):
            raise ValueError(
                f"Invalid goal confirmation verdict {verdict!r} (expected GOAL_CONFIRMED, GOAL_REVISE, or GOAL_REJECTED)"
            )
        req_check = set(self.spec.goal.get("required_confirmers") or ())
        if req_check and persona not in req_check:
            raise ValueError(
                f"Persona {persona!r} is not in goal.required_confirmers ({sorted(req_check)})"
            )
        self.team_dir.mkdir(parents=True, exist_ok=True)
        core = {
            "schema_version": 1,
            "project_id": self.spec.project_id,
            "project_sha256": self.spec.sha256,
            "persona": persona,
            "verdict": verdict,
            "decision_id": decision_id,
            "revised_criteria": list(revised_criteria or ()),
            "notes": notes.strip(),
        }
        rec = {
            **core,
            "confirmation_sha256": canonical_sha256(core),
            "recorded_at": datetime.now(timezone.utc).isoformat(),
        }
        with self.goal_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, allow_nan=False) + "\n")

        # Update PROJECT.yaml goal status deterministically; invalidate stale confirmations on revision
        raw = yaml.safe_load(self.project_path.read_text(encoding="utf-8"))
        goal = raw["goal"]
        old_criteria = list(goal.get("acceptance_criteria") or [])
        criteria_mutated = bool(revised_criteria) and list(revised_criteria) != old_criteria
        if verdict == "GOAL_REVISE" or criteria_mutated:
            confirmed_list: list[dict[str, Any]] = []
        else:
            confirmed_list = [
                c for c in (goal.get("confirmed_by") or []) if c.get("persona") != persona
            ]
        if verdict == "GOAL_CONFIRMED":
            confirmed_list.append(
                {
                    "persona": persona,
                    "decision_id": decision_id,
                    "confirmed_at": rec["recorded_at"],
                }
            )
        goal["confirmed_by"] = confirmed_list
        if revised_criteria:
            goal["acceptance_criteria"] = list(revised_criteria)

        req = set(goal.get("required_confirmers") or ())
        done = {c["persona"] for c in confirmed_list}
        if verdict == "GOAL_REJECTED":
            goal["status"] = "killed"
        elif verdict == "GOAL_REVISE":
            goal["status"] = "proposed"
        elif req.issubset(done):
            goal["status"] = "confirmed"

        self.project_path.write_text(
            yaml.safe_dump(raw, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        self.reload()
        return {
            "confirmation": rec,
            "goal_status": self.spec.goal["status"],
            "confirmed_personas": sorted(done),
            "pending_confirmers": sorted(req - done),
        }

    def set_goal_status(self, new_status: str) -> dict[str, Any]:
        if new_status not in VALID_GOAL_STATUSES:
            raise ValueError(f"Invalid goal status: {new_status!r}")
        raw = yaml.safe_load(self.project_path.read_text(encoding="utf-8"))
        raw["goal"]["status"] = new_status
        self.project_path.write_text(
            yaml.safe_dump(raw, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        self.reload()
        return {"project_id": self.spec.project_id, "goal_status": self.spec.goal["status"]}

    def assign_person(self, role: str, person_id: str) -> dict[str, Any]:
        """Bind a concrete Person instance to a Persona role in PROJECT.yaml."""
        pid = person_id.strip()
        if not _ID_RE.fullmatch(pid):
            raise ValueError(f"Invalid person_id {pid!r} (expected lowercase slug)")
        raw = yaml.safe_load(self.project_path.read_text(encoding="utf-8"))
        assign = dict(raw.get("assignments") or {})
        assign[role.strip()] = pid
        raw["assignments"] = assign
        self.project_path.write_text(
            yaml.safe_dump(raw, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        self.reload()
        return {
            "project_id": self.spec.project_id,
            "role": role.strip(),
            "person_id": pid,
            "assignments": dict(self.spec.assignments),
        }

    def require_confirmed_goal(self) -> None:
        status = self.spec.goal.get("status")
        if status not in ("confirmed", "active"):
            req = set(self.spec.goal.get("required_confirmers") or ())
            done = {c.get("persona") for c in (self.spec.goal.get("confirmed_by") or [])}
            raise GoalNotConfirmedError(
                f"Project {self.spec.project_id!r} goal status is {status!r} (must be 'confirmed' or 'active'). "
                f"Pending persona confirmers: {sorted(req - done)}"
            )

    def render_summary_for_persona(self, persona_name: str) -> str:
        """Render a scoped, secret-free Markdown view of PROJECT.yaml for blackboard injection."""
        g = self.spec.goal
        dbs = self.scoped_databases_for_persona(persona_name)
        creds = [
            c["name"] + f" (env:{c['env_var']})"
            for c in self.spec.credentials
            if persona_name in c["allowed_personas"] or "*" in c["allowed_personas"]
        ]
        b = self.budget_summary()
        budget_line = (
            f"Budget Spent: ${b['spent_usd']:.4f} / unlimited {b['currency']} | Iterations: {b['iterations']}/{b['max_iterations']}"
            if b["max_total_usd"] is None
            else f"Budget Remaining: ${b['remaining_usd']:.2f} / ${b['max_total_usd']:.2f} {b['currency']} | Iterations: {b['iterations']}/{b['max_iterations']}"
        )
        lines = [
            f"Project: {self.spec.name} (`{self.spec.project_id}` | domain={self.spec.domain})",
            f"Goal Status: {g.get('status')} | Target Benchmark: {g.get('target_benchmark', 'N/A')}",
            f"Goal Statement: {g.get('statement')}",
            "Acceptance Criteria:",
            *[f"  - {c}" for c in (g.get("acceptance_criteria") or [])],
            budget_line,
            f"Scoped Databases: {json.dumps(dbs, ensure_ascii=False)}",
            f"Scoped Credentials (env refs only): {creds}",
        ]
        return "\n".join(lines)


def delivery_template(goal: str) -> tuple[str, str] | None:
    """Prefer an explicit action and output to a topic noun. Leave ties to existing routing."""
    rules = {
        ("software-dev", "coding-software"): (
            r"(?:交付|提交|只交)(?:代码)?(?:补丁|单元测试|回归测试)|"
            r"\b(?:deliver|submit|provide|open) (?:an? )?(?:code patch|patch|pull request|unit tests?)\b"
        ),
        ("auto-research", "auto-research"): (
            r"(?:交付|提交|只交)(?:原始)?(?:实验记录|实验结果|复验报告)|"
            r"\b(?:replicate|reproduce|rerun)\b[^.,;]{0,60}\b(?:experiments?|ablations?|results?)\b"
        ),
        ("gtm-brand", "gtm-brand"): (
            r"(?:设计|交付|只交|准备|制定)(?:开发者|用户)?(?:触达方案|获客方案|市场验证计划)|"
            r"\b(?:prepare|write|draft|deliver) (?:an? )?(?:developer )?(?:outreach|go-to-market) plan\b"
        ),
    }
    matches = [output for output, pattern in rules.items() if re.search(pattern, goal.casefold())]
    return matches[0] if len(matches) == 1 else None


def development_trace(goal: str) -> bool:
    """A software delivery with a separately requested development record."""
    text = re.sub(r"https?://\S+", " ", goal.casefold())
    return bool(
        not re.search(r"readme|只修复|仅修复|\bfix only\b", text)
        and re.search(r"architecture|架构|实现|开发系统|\b(?:build|implement)\b", text)
        and re.search(r"(?:开发|实施|执行)(?:过程)?(?:轨迹|记录|历史)|"
                      r"(?:development|execution)[ -](?:trace|history|record|trail)", text)
    )


def organization_research(goal: str) -> bool:
    """Identify exploration of porg itself, not incidental benchmark or README topics."""
    text = re.sub(r"https?://\S+", " ", goal.casefold())
    product = r"(?<![a-z0-9])(?:porg|persona-org)(?![a-z0-9])"
    if not re.search(product, text) or re.search(r"readme|项目主页|只修复|仅修复|\bfix only\b", text):
        return False
    from .consolidation import learned_research

    if learned_research(text) or development_trace(text):
        return True
    # An explicit redesign of porg's organization also needs research, even
    # when the user never calls it self-improvement.
    if not re.search(r"文档|页面|已知错误|\b(?:docs?|documentation|typos?)\b", text) and re.search(
        rf"(?:改进|优化|重构|重新设计)\s*(?:我们的\s*)?{product}\s*的?\s*"
        rf"(?:组织(?:与分工|形式|架构|方案|方式)|组队(?:策略|方式|流程)|团队(?:分工|协作|交接))|"
        rf"\b(?:improve|redesign|optimi[sz]e)\s+{product}(?:'s)?\s+"
        rf"(?:team (?:designs?|handoffs?|structure|coordination)|staffing (?:strateg(?:y|ies)|process))\b",
        text,
    ):
        return True
    return bool(re.search(
        rf"{product}\s*(?:的|进行|实现|:)?\s*(?:持续|长期|不断|自动)?\s*(?:自己优化自己|自我?优化|自我改进|自我进化|self[ -]improv\w*)|"
        rf"\bself[ -]improv\w*\s+(?:of\s+)?{product}|"
        rf"(?:自我?优化|改进)\s*{product}\s*(?:本身|自身)|"
        rf"(?:比较|调研|对比).{{0,16}}{product}\s*的?(?:组织方案|组队策略|组织形式)|"
        rf"\b(?:compare|investigate|research)\b.{{0,40}}{product}(?:'s)? (?:team designs|staffing strategies)\b",
        text,
    ))


def infer_template_for_goal(goal_text: str, domain_hint: str | None = None) -> tuple[str, str]:
    """Deterministically infer the best template and domain from a plain-language goal."""
    if domain_hint:
        dh = domain_hint.strip().lower()
        mapping = {
            "rsi": ("rsi-library-dev", "rsi-benchmark"),
            "rsi-benchmark": ("rsi-library-dev", "rsi-benchmark"),
            "benchmark": ("rsi-library-dev", "rsi-benchmark"),
            "autoresearch": ("auto-research", "auto-research"),
            "auto-research": ("auto-research", "auto-research"),
            "research": ("paper-iteration", "research-paper"),
            "research-paper": ("paper-iteration", "research-paper"),
            "paper": ("paper-iteration", "research-paper"),
            "coding": ("software-dev", "coding-software"),
            "software": ("software-dev", "coding-software"),
            "coding-software": ("software-dev", "coding-software"),
            "gtm": ("gtm-brand", "gtm-brand"),
            "gtm-brand": ("gtm-brand", "gtm-brand"),
            "brand": ("gtm-brand", "gtm-brand"),
            "content": ("content-creator", "content-creator"),
            "content-creator": ("content-creator", "content-creator"),
            "creator": ("content-creator", "content-creator"),
        }
        if dh in mapping:
            return mapping[dh]

    # Prefer the requested deliverable to background terms such as "benchmark".
    gl = re.sub(r"https?://[a-z0-9./_?%&=+#~-]+", " ", goal_text.casefold())
    if re.search(r"(?<![a-z0-9])readme(?![a-z0-9])|项目主页", gl):
        return "software-dev", "coding-software"
    if delivery := delivery_template(gl):
        return delivery
    if re.search(r"论文|稿件|审稿意见|同行评审|(?<![a-z])(?:paper|manuscript|rebuttal)s?(?![a-z])", gl):
        return "paper-iteration", "research-paper"
    if re.search(r"(?<![a-z])gtm(?![a-z])|go[ -]to[ -]market|市场验证|市场定位|获客实验|用户触达", gl):
        return "gtm-brand", "gtm-brand"
    if re.search(r"(?<![a-z])auto(?:mated)?[ _-]?research(?![a-z])|自动化?研究|自动科研|等预算复验|预注册.{0,12}假设|留出集.{0,8}复验", gl):
        return "auto-research", "auto-research"
    if organization_research(goal_text):
        return "software-dev", "coding-software"
    if re.search(r"\b(?:rsi|self-improv\w*|benchmark|sota|terminal-bench|swe-bench|harness|library)\b", gl):
        return "rsi-library-dev", "rsi-benchmark"
    if re.search(r"\b(?:gtm|brand|linkedin|reputation|positioning|launch post|growth|outbound)\b", gl):
        return "gtm-brand", "gtm-brand"
    if re.search(r"\b(?:youtube|video|script|newsletter|podcast|content creator|retention|hook)\b", gl):
        return "content-creator", "content-creator"
    if re.search(r"\b(?:paper|sigir|icml|neurips|arxiv|manuscript|research|ablation)\b", gl):
        return "paper-iteration", "research-paper"
    return "software-dev", "coding-software"


DEFAULT_CRITERIA = (
    "All required persona confirmers approve and refine the project goal before full execution.",
    "Deliverables pass blind critic verification with zero unresolved P0 defects.",
    "Total spend remains within configured project budget caps.",
)


def generate_project_yaml(
    *,
    project_id: str,
    name: str,
    goal_statement: str,
    template: str,
    domain: str,
    required_confirmers: list[str],
    target_benchmark: str = "",
    target_metric: str = "",
    acceptance_criteria: list[str] | None = None,
    max_total_usd: float | None = 25.0,
    max_per_run_usd: float | None = 2.0,
    max_iterations: int = 20,
    tags: dict[str, str] | None = None,
    databases: list[dict[str, Any]] | None = None,
    credentials: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Synthesize a clean, schema-valid PROJECT.yaml mapping ready to write to disk."""
    criteria = acceptance_criteria or list(DEFAULT_CRITERIA)
    default_creds = credentials or [
        {
            "name": "anthropic_api",
            "env_var": "ANTHROPIC_API_KEY",
            "scope": "llm_api",
            "required": False,
            "allowed_personas": ["*"],
        },
        {
            "name": "openai_api",
            "env_var": "OPENAI_API_KEY",
            "scope": "llm_api",
            "required": False,
            "allowed_personas": ["*"],
        },
        {
            "name": "gemini_api",
            "env_var": "GEMINI_API_KEY",
            "scope": "llm_api",
            "required": False,
            "allowed_personas": ["*"],
        },
    ]
    default_dbs = databases or [
        {
            "id": "eval_ledger",
            "engine": "jsonl",
            "path": ".team/decisions.jsonl",
            "access": "read_only",
            "allowed_personas": list(required_confirmers),
        }
    ]
    return {
        "schema_version": 1,
        "project_id": project_id,
        "name": name,
        "domain": domain,
        "team": template,
        "description": f"Auto-generated persona-org project using template `{template}`.",
        "goal": {
            "statement": goal_statement.strip(),
            "status": "proposed",
            "required_confirmers": list(required_confirmers),
            "confirmed_by": [],
            "target_benchmark": target_benchmark or "Domain-specific held-out evaluation",
            "target_metric": target_metric or "Blind critic acceptance + verified acceptance criteria",
            "acceptance_criteria": criteria,
            "non_goals": [
                "No unverified claims or test-gaming shortcuts.",
                "No bypassing hard budget or credential-scoping policies.",
            ],
        },
        "context": {
            "sources": [
                {"id": "workspace_readme", "type": "file", "path": "README.md", "access": "read_only"}
            ],
            "databases": default_dbs,
        },
        "credentials": default_creds,
        "budget": {
            "currency": "USD",
            "max_total_usd": _parse_usd_bound(max_total_usd, field_name="max_total_usd", allow_none=True),
            "max_per_run_usd": _parse_usd_bound(max_per_run_usd, field_name="max_per_run_usd", allow_none=True),
            "max_total_tokens": 2000000,
            "max_iterations": int(max_iterations),
            "enforce_hard_stop": True,
        },
        "tags": dict(tags or {}),
    }
