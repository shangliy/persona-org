"""Safe AST-based Org-as-Code DSL compiler (`org.py` -> validated PROJECT.yaml + TEAM.yaml + PERSONA.md + zero-copy People).

Zero `exec()` / `eval()`: parses a strict declarative Python AST subset supporting 5 core primitives:
  - `Project(goal, ...)`
  - `Person(id, role, ...)` / `Person.use(id, role, ...)`
  - `Slot(name, path, ...)`
  - `Step(...)` / `person.blind_review(...)` / `person.verdict(...)` / `person.evidence_rebuttal(...)` / `person.handoff(...)`
  - `Sequence(...)` / `Loop(...)` / `Parallel(...)` / terminal `Retrospect()`
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
import math
from pathlib import Path
import re
from typing import Any

import yaml

from .people import PeopleRegistry
from .project import generate_project_yaml, infer_template_for_goal
from .spec import (
    VALID_PROTOCOLS,
    VALID_ROLE_TYPES,
    VALID_VALIDATORS,
    canonical_sha256,
    check_answer_guard,
    normalize_family,
    safe_resolve_under,
    validate_organization,
    validate_relative_path_str,
)


def _require_list(val: Any, *, field_name: str) -> list[Any]:
    if val is None:
        return []
    if isinstance(val, (str, bytes)) or not isinstance(val, (list, tuple)):
        raise OrgDSLCompileError(
            f"Field {field_name!r} must be a list/tuple, not {type(val).__name__} ({val!r})"
        )
    return list(val)

_ID_RE = re.compile(r"^[a-z][a-z0-9_-]*$")

_METHOD_TO_PROTOCOL: dict[str, str] = {
    "blind_review": "BLIND_REVIEW",
    "verdict": "VERDICT",
    "evidence_rebuttal": "EVIDENCE_REBUTTAL",
    "handoff": "HANDOFF",
    "tournament_judge": "TOURNAMENT_JUDGE",
}

_DEFAULT_VERDICTS_BY_ROLE: dict[str, list[str]] = {
    "referee": ["APPROVE", "REQUEST_CHANGES", "REJECT"],
    "advisor": ["REVISION_PLAN", "READY_TO_SUBMIT", "APPROVE_MERGE", "KILL"],
    "builder": ["REVISION_READY", "PATCH_READY", "ESCALATE_ADVISOR"],
    "scout": ["BRIEF_READY"],
    "reviewer": ["APPROVE", "REQUEST_CHANGES", "REJECT"],
    "worker": ["TASK_DONE", "ESCALATE_ADVISOR"],
}

_DEFAULT_REQUIRED_FIELDS_BY_ROLE: dict[str, list[str]] = {
    "referee": ["verdict", "severity", "findings", "required_fixes"],
    "advisor": ["verdict", "verified_defects", "action_plan", "rationale"],
    "builder": ["verdict", "changes_made", "verification_summary"],
    "scout": ["verdict", "compressed_brief", "key_sources"],
    "reviewer": ["verdict", "severity", "findings", "required_fixes"],
    "worker": ["verdict", "summary"],
}


class OrgDSLCompileError(ValueError):
    """Raised when an org.py DSL program violates syntax, safety, isolation, heterogeneity, or gate invariants."""


@dataclass
class OrgProjectDef:
    goal: str
    project_id: str = ""
    name: str = ""
    domain: str = ""
    team: str = "custom-org"
    budget_usd: float | None = 25.0
    max_per_run_usd: float | None = 2.5
    max_iterations: int = 20
    acceptance_criteria: list[str] = field(default_factory=list)
    tags: dict[str, str] = field(default_factory=dict)


@dataclass
class OrgPersonDef:
    var_name: str
    person_id: str
    role: str
    role_type: str
    display_name: str
    blind: bool = False
    write: bool = False
    provider: str | None = None
    model: str | None = None
    skills: list[str] = field(default_factory=list)
    denied_skills: list[str] = field(default_factory=list)
    mounts: list[str] = field(default_factory=list)
    traits: list[str] = field(default_factory=list)
    validators: list[str] = field(default_factory=list)
    verdicts: list[str] = field(default_factory=list)
    explicit_verdicts: bool = False
    required_fields: list[str] = field(default_factory=list)
    distinct_from: list[str] = field(default_factory=list)
    max_cost_per_step_usd: float | None = None
    max_output_tokens: int | None = None
    timeout_sec: int | None = None
    objective: str = ""
    error_aversion: str = ""
    mission: str = ""


@dataclass
class OrgSlotDef:
    var_name: str
    name: str
    path: str
    read: list[str] = field(default_factory=list)
    write: list[str] = field(default_factory=list)
    blind_hidden: bool = False
    format: str = "text"
    accepts_handoff: list[str] = field(default_factory=list)


@dataclass
class OrgGateDef:
    var_name: str
    name: str
    cmd: str = ""
    cwd: str = "."
    require_non_empty_diff: bool = False
    require_diff_changed_slot: str = ""
    timeout_sec: int = 180
    output_slot: str = ""
    audit_file: str = ""
    advisory: bool = False


@dataclass
class OrgStepDef:
    role: str
    protocol: str
    reads: list[str] = field(default_factory=list)
    must_modify: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    validators: list[str] = field(default_factory=list)
    parallel_group: str | None = None
    gate: str | None = None


@dataclass
class OrgLoopDef:
    name: str = "main_cycle"
    max_rounds: int = 3
    human_gate: list[str] = field(default_factory=list)
    stop_on: list[str] = field(default_factory=list)
    steps: list[OrgStepDef] = field(default_factory=list)
    sequence: list[dict[str, Any]] | None = None
    retrospect: bool = False
    min_rounds: int = 1


@dataclass
class CompiledOrgIR:
    project: OrgProjectDef
    people: list[OrgPersonDef]
    slots: list[OrgSlotDef]
    loop: OrgLoopDef
    source_sha256: str
    gates: list[OrgGateDef] = field(default_factory=list)


def _slugify_id(text: str, fallback: str = "org-project") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    if not s or not s[0].isalpha():
        s = f"org-{s}" if s else fallback
    return s[:36].rstrip("-") or fallback


def _infer_role_type(role: str, *, blind: bool, write: bool) -> str:
    rl = role.lower()
    if blind or any(k in rl for k in ("review", "critic", "referee", "audit", "buyer", "audience")):
        return "referee"
    if any(k in rl for k in ("prof", "advisor", "arch", "director", "strategist")):
        return "advisor"
    if any(k in rl for k in ("scout", "researcher", "trend")):
        return "scout"
    if write or any(k in rl for k in ("eng", "student", "writer", "builder", "operator", "author")):
        return "builder"
    return "worker"


def _split_provider_model(raw_model: str | None, raw_provider: str | None) -> tuple[str | None, str | None]:
    prov = str(raw_provider).strip() if raw_provider else None
    mod = str(raw_model).strip() if raw_model else None
    if mod and "/" in mod and not prov:
        p_part, m_part = mod.split("/", 1)
        if p_part.lower() in ("openai", "anthropic", "gemini", "google", "deepseek", "openrouter", "ollama", "vllm", "claude-cli", "codex-cli", "gemini-cli"):
            prov = "gemini" if p_part.lower() == "google" else p_part.lower()
            mod = m_part.strip() or None
    return prov, mod


class _SafeOrgASTEvaluator:
    """Strictly whitelisted AST interpreter (zero exec/eval, zero imports, zero dunder access)."""

    def __init__(self) -> None:
        self.env: dict[str, Any] = {}
        self.project: OrgProjectDef | None = None
        self.people: list[OrgPersonDef] = []
        self.slots: list[OrgSlotDef] = []
        self.gates: list[OrgGateDef] = []
        self.loop: OrgLoopDef | None = None
        self.loops: list[OrgLoopDef] = []
        self.retrospect = None
        self._parallel_idx = 0

    def parse(self, source: str) -> CompiledOrgIR:
        try:
            tree = ast.parse(source, filename="org.py", mode="exec")
        except SyntaxError as exc:
            raise OrgDSLCompileError(f"org.py syntax error at line {exc.lineno}: {exc.msg}") from exc

        for node in tree.body:
            if isinstance(node, ast.Expr):
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    continue  # module docstring
                self._eval_expr(node.value)
            elif isinstance(node, ast.Assign):
                if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
                    raise OrgDSLCompileError(
                        f"Line {node.lineno}: only simple `var = ...` assignments are allowed in org.py"
                    )
                var_name = node.targets[0].id
                if var_name.startswith("_"):
                    raise OrgDSLCompileError(f"Line {node.lineno}: private/dunder variable {var_name!r} disallowed")
                val = self._eval_expr(node.value, assigned_var=var_name)
                self.env[var_name] = val
            else:
                raise OrgDSLCompileError(
                    f"Line {getattr(node, 'lineno', '?')}: disallowed statement `{type(node).__name__}` in org.py "
                    "(only declarative assignments and Project/Person/Slot/Step/Loop/Parallel calls are permitted)"
                )

        if self.project is None:
            raise OrgDSLCompileError("org.py must declare a `Project(...)`")
        if not self.people:
            raise OrgDSLCompileError("org.py must declare at least one `Person(...)`")
        if self.loop is None or not self.loop.steps:
            raise OrgDSLCompileError("org.py must declare a `Loop(..., steps=[...])` with at least one step")

        if self.loop.sequence is None and any(loop.min_rounds > 1 for loop in self.loops):
            raise OrgDSLCompileError("min_rounds > 1 requires a Loop inside Sequence")
        if self.retrospect is not None and not self.loop.retrospect:
            raise OrgDSLCompileError("Retrospect() must terminate the root Sequence")
        ir = CompiledOrgIR(
            project=self.project,
            people=self.people,
            slots=self.slots,
            loop=self.loop,
            source_sha256=canonical_sha256(source),
            gates=self.gates,
        )
        _static_check_ir(ir)
        return ir

    def _eval_literal(self, node: ast.AST) -> Any:
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (str, int, float, bool)) or node.value is None:
                return node.value
            raise OrgDSLCompileError(f"Unsupported constant type: {type(node.value).__name__}")
        if isinstance(node, (ast.List, ast.Tuple)):
            return [self._eval_expr(el) for el in node.elts]
        if isinstance(node, ast.Dict):
            out: dict[str, Any] = {}
            for k, v in zip(node.keys, node.values):
                if k is None:
                    raise OrgDSLCompileError("Dict unpacking (**d) is not allowed in org.py")
                out[str(self._eval_literal(k))] = self._eval_expr(v)
            return out
        if isinstance(node, ast.Name):
            if node.id not in self.env:
                raise OrgDSLCompileError(f"Line {node.lineno}: unknown identifier {node.id!r}")
            return self.env[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
            return -node.operand.value
        raise OrgDSLCompileError(f"Line {getattr(node, 'lineno', '?')}: unsupported expression `{type(node).__name__}`")

    def _eval_expr(self, node: ast.AST, *, assigned_var: str = "") -> Any:
        if isinstance(node, ast.Call):
            return self._eval_call(node, assigned_var=assigned_var)
        if isinstance(node, ast.Attribute):
            # Support `Persona.reviewer` -> "reviewer" shorthand (no dunder attributes!)
            if isinstance(node.value, ast.Name) and node.value.id == "Persona":
                if node.attr.startswith("_"):
                    raise OrgDSLCompileError(f"Dunder attribute access disallowed: Persona.{node.attr}")
                return node.attr
            raise OrgDSLCompileError(
                f"Line {node.lineno}: arbitrary attribute access `{ast.unparse(node)}` is disallowed in org.py"
            )
        return self._eval_literal(node)

    def _eval_kwargs(self, call: ast.Call) -> tuple[list[Any], dict[str, Any]]:
        args = [self._eval_expr(a) for a in call.args]
        kwargs: dict[str, Any] = {}
        for kw in call.keywords:
            if kw.arg is None:
                raise OrgDSLCompileError(f"Line {call.lineno}: **kwargs unpacking is disallowed in org.py")
            kwargs[kw.arg] = self._eval_expr(kw.value)
        return args, kwargs

    def _resolve_role_ref(self, item: Any) -> str:
        if isinstance(item, OrgPersonDef):
            return item.role
        if isinstance(item, str):
            return item.strip()
        raise OrgDSLCompileError(f"Expected Person or role string, got {type(item).__name__}")

    def _resolve_slot_ref(self, item: Any) -> str:
        if isinstance(item, OrgSlotDef):
            return item.name
        if isinstance(item, str):
            return item.strip()
        raise OrgDSLCompileError(f"Expected Slot or slot name string, got {type(item).__name__}")

    def _eval_call(self, call: ast.Call, *, assigned_var: str = "") -> Any:
        func = call.func
        # 1. Top-level constructor calls: Project, Person, Slot, Step, Loop, Parallel
        if isinstance(func, ast.Name):
            fname = func.id
            args, kw = self._eval_kwargs(call)
            if fname == "Project":
                return self._build_project(args, kw)
            if fname == "Person":
                return self._build_person(args, kw, var_name=assigned_var)
            if fname == "Slot":
                return self._build_slot(args, kw, var_name=assigned_var)
            if fname == "Gate":
                return self._build_gate(args, kw, var_name=assigned_var)
            if fname == "Step":
                return self._build_step(args, kw)
            if fname == "Parallel":
                return self._build_parallel(args, kw)
            if fname == "Retrospect":
                if args or kw or self.retrospect is not None:
                    raise OrgDSLCompileError("Use one Retrospect() with no arguments")
                self.retrospect = object()
                return self.retrospect
            if fname == "Sequence":
                return self._build_sequence(args, kw)
            if fname == "Loop":
                return self._build_loop(args, kw)
            raise OrgDSLCompileError(
                f"Line {call.lineno}: unknown/disallowed function `{fname}` "
                "(allowed: Project, Person, Slot, Gate, Step, Parallel, Loop, Sequence, Retrospect)"
            )

        # 2. Method calls: Person.use(...) or <person_var>.<protocol>(...) or <gate_var>.check(...)
        if isinstance(func, ast.Attribute):
            if func.attr.startswith("_"):
                raise OrgDSLCompileError(f"Line {call.lineno}: dunder method `{func.attr}` is disallowed")
            if isinstance(func.value, ast.Name) and func.value.id == "Person" and func.attr in ("use", "create", "recruit"):
                args, kw = self._eval_kwargs(call)
                return self._build_person(args, kw, var_name=assigned_var)
            if isinstance(func.value, ast.Name) and func.value.id in self.env:
                target = self.env[func.value.id]
                if isinstance(target, OrgPersonDef) and func.attr in _METHOD_TO_PROTOCOL:
                    args, kw = self._eval_kwargs(call)
                    return self._build_step([target, _METHOD_TO_PROTOCOL[func.attr], *args], kw)
                if isinstance(target, OrgGateDef) and func.attr == "check":
                    return OrgStepDef(role=f"gate:{target.name}", protocol="GATE", gate=target.name)
            raise OrgDSLCompileError(
                f"Line {call.lineno}: disallowed method call `{ast.unparse(func)}(...)`"
            )

        raise OrgDSLCompileError(f"Line {call.lineno}: disallowed call expression in org.py")

    def _build_project(self, args: list[Any], kw: dict[str, Any]) -> OrgProjectDef:
        if self.project is not None:
            raise OrgDSLCompileError("Duplicate Project(...) declaration in org.py")
        goal = str(args[0] if args else kw.get("goal") or "").strip()
        if not goal:
            raise OrgDSLCompileError("Project(...) requires a non-empty goal string")
        _, inferred_dom = infer_template_for_goal(goal, domain_hint=kw.get("domain"))
        pid = str(kw.get("project_id") or _slugify_id(goal)).strip()
        name = str(kw.get("name") or goal[:72].rstrip(".")).strip()
        raw_ac = _require_list(kw.get("acceptance_criteria"), field_name="acceptance_criteria")
        raw_tags = kw.get("tags")
        if raw_tags is not None and not isinstance(raw_tags, dict):
            raise OrgDSLCompileError(
                f"Field 'tags' must be a dict, not {type(raw_tags).__name__} ({raw_tags!r})"
            )

        def _parse_budget(raw: Any, fname: str) -> float | None:
            if raw is None:
                return None
            if type(raw) is bool or not isinstance(raw, (int, float)):
                raise OrgDSLCompileError(
                    f"Project {fname} must be a non-negative finite number or None, got {type(raw).__name__} ({raw!r})"
                )
            val = float(raw)
            if not math.isfinite(val) or val < 0:
                raise OrgDSLCompileError(f"Project {fname} must be finite and >= 0, got {raw!r}")
            return val

        budget_usd = _parse_budget(kw["budget_usd"], "budget_usd") if "budget_usd" in kw else 25.0
        if "max_per_run_usd" in kw:
            max_per_run_usd = _parse_budget(kw["max_per_run_usd"], "max_per_run_usd")
        else:
            max_per_run_usd = None if budget_usd is None else min(2.5, budget_usd)
        raw_max_iter = kw.get("max_iterations", 20)
        if type(raw_max_iter) is bool or not isinstance(raw_max_iter, int) or raw_max_iter < 1:
            raise OrgDSLCompileError(
                f"Project max_iterations must be an int >= 1 (not bool), got {raw_max_iter!r}"
            )
        pdef = OrgProjectDef(
            goal=goal,
            project_id=pid,
            name=name,
            domain=str(kw.get("domain") or inferred_dom).strip(),
            team=str(kw.get("team") or f"{pid}-team").strip(),
            budget_usd=budget_usd,
            max_per_run_usd=max_per_run_usd,
            max_iterations=int(raw_max_iter),
            acceptance_criteria=[str(x).strip() for x in raw_ac if str(x).strip()],
            tags={str(k): str(v) for k, v in (raw_tags or {}).items()},
        )
        self.project = pdef
        return pdef

    def _build_person(self, args: list[Any], kw: dict[str, Any], *, var_name: str) -> OrgPersonDef:
        person_id = str(args[0] if len(args) >= 1 else kw.get("id") or kw.get("person_id") or "").strip()
        role = str(args[1] if len(args) >= 2 else kw.get("role") or kw.get("persona") or person_id).strip()
        if not person_id or not _ID_RE.fullmatch(person_id):
            raise OrgDSLCompileError(f"Invalid Person id {person_id!r} (expected lowercase slug)")
        if not role or not _ID_RE.fullmatch(role):
            raise OrgDSLCompileError(f"Invalid Person role {role!r} (expected lowercase slug)")

        blind = bool(kw.get("blind", False))
        write = bool(kw.get("write", False))
        role_type = str(kw.get("role_type") or _infer_role_type(role, blind=blind, write=write)).strip()
        if role_type not in VALID_ROLE_TYPES:
            raise OrgDSLCompileError(f"Invalid role_type {role_type!r} for {person_id!r}")
        if role_type in ("builder", "worker") and "write" not in kw and not blind:
            write = True

        prov, mod = _split_provider_model(kw.get("model"), kw.get("provider"))
        raw_verdicts = (
            _require_list(kw["verdicts"], field_name="verdicts")
            if "verdicts" in kw and kw["verdicts"] is not None
            else list(_DEFAULT_VERDICTS_BY_ROLE[role_type])
        )
        verdicts = [str(v).strip() for v in raw_verdicts if str(v).strip()]
        if not verdicts:
            raise OrgDSLCompileError(f"Person {person_id!r} verdicts must be a non-empty list")

        raw_req_fields = (
            _require_list(kw["required_fields"], field_name="required_fields")
            if "required_fields" in kw and kw["required_fields"] is not None
            else list(_DEFAULT_REQUIRED_FIELDS_BY_ROLE[role_type])
        )
        req_fields = [str(f).strip() for f in raw_req_fields if str(f).strip()]
        if not req_fields:
            raise OrgDSLCompileError(f"Person {person_id!r} required_fields must be a non-empty list")

        validators = [str(v).strip() for v in _require_list(kw.get("validators"), field_name="validators") if str(v).strip()]
        distinct_raw = _require_list(kw.get("distinct_from"), field_name="distinct_from")
        distinct_from = [self._resolve_role_ref(x) for x in distinct_raw]
        skills = [str(s).strip() for s in _require_list(kw.get("skills"), field_name="skills") if str(s).strip()]
        denied_skills = [
            str(s).strip() for s in _require_list(kw.get("denied_skills"), field_name="denied_skills") if str(s).strip()
        ]
        mounts = [str(m).strip() for m in _require_list(kw.get("mounts"), field_name="mounts") if str(m).strip()]
        traits = [str(t).strip() for t in _require_list(kw.get("traits"), field_name="traits") if str(t).strip()]

        pdef = OrgPersonDef(
            var_name=var_name or person_id,
            person_id=person_id,
            role=role,
            role_type=role_type,
            display_name=str(kw.get("name") or kw.get("display_name") or person_id).strip(),
            blind=blind,
            write=write,
            provider=prov,
            model=mod,
            skills=skills,
            denied_skills=denied_skills,
            mounts=mounts,
            traits=traits,
            validators=validators,
            verdicts=verdicts,
            explicit_verdicts=("verdicts" in kw and kw.get("verdicts") is not None),
            required_fields=req_fields,
            distinct_from=distinct_from,
            max_cost_per_step_usd=(
                float(kw["max_cost_per_step_usd"]) if kw.get("max_cost_per_step_usd") is not None else None
            ),
            max_output_tokens=(
                int(kw["max_output_tokens"]) if kw.get("max_output_tokens") is not None else None
            ),
            timeout_sec=(int(kw["timeout_sec"]) if kw.get("timeout_sec") is not None else None),
            objective=str(kw.get("objective") or "").strip(),
            error_aversion=str(kw.get("error_aversion") or "").strip(),
            mission=str(kw.get("mission") or "").strip(),
        )
        self.people.append(pdef)
        return pdef

    def _build_slot(self, args: list[Any], kw: dict[str, Any], *, var_name: str) -> OrgSlotDef:
        if len(args) >= 2:
            name, path = str(args[0]).strip(), str(args[1]).strip()
        elif len(args) == 1:
            path = str(args[0]).strip()
            name = str(kw.get("name") or var_name or Path(path).stem).strip().lower()
        else:
            name = str(kw.get("name") or var_name).strip().lower()
            path = str(kw.get("path") or "").strip()
        if not name or not _ID_RE.fullmatch(name):
            raise OrgDSLCompileError(f"Invalid Slot name {name!r}")
        if not path:
            raise OrgDSLCompileError(f"Slot {name!r} requires a non-empty file path")
        raw_ah = _require_list(kw.get("accepts_handoff"), field_name="accepts_handoff")
        accepts_handoff: list[str] = []
        for item in raw_ah:
            if not isinstance(item, str) or (item.strip() != "*" and not _ID_RE.fullmatch(item.strip())):
                raise OrgDSLCompileError(
                    f"Slot {name!r} accepts_handoff entry must be a project slug or '*', got {item!r}"
                )
            s_item = item.strip()
            if s_item not in accepts_handoff:
                accepts_handoff.append(s_item)
        sdef = OrgSlotDef(
            var_name=var_name or name,
            name=name,
            path=path,
            read=[self._resolve_role_ref(x) for x in _require_list(kw.get("read"), field_name="read")],
            write=[self._resolve_role_ref(x) for x in _require_list(kw.get("write"), field_name="write")],
            blind_hidden=bool(kw.get("blind_hidden", False)),
            format=str(kw.get("format") or "text").strip(),
            accepts_handoff=accepts_handoff,
        )
        self.slots.append(sdef)
        return sdef

    def _build_gate(self, args: list[Any], kw: dict[str, Any], *, var_name: str) -> OrgGateDef:
        if len(args) > 2:
            raise OrgDSLCompileError(
                f"Gate(...) accepts at most 2 positional arguments (name, cmd), got {len(args)}"
            )
        if len(args) == 2:
            if "name" in kw:
                raise OrgDSLCompileError("Gate(...) received both positional name and keyword 'name'")
            if "cmd" in kw:
                raise OrgDSLCompileError("Gate(...) received both positional cmd and keyword 'cmd'")
            name, cmd = str(args[0]).strip(), str(args[1]).strip()
        elif len(args) == 1:
            if "cmd" not in kw:
                raise OrgDSLCompileError(
                    f"Ambiguous 1-positional-argument Gate({args[0]!r}, ...): specify "
                    "Gate(name, cmd), Gate(name, cmd=...), or Gate(name=..., ...)"
                )
            if "name" in kw:
                raise OrgDSLCompileError("Gate(...) received both positional name and keyword 'name'")
            name = str(args[0]).strip()
            cmd = str(kw.get("cmd") or "").strip()
        else:
            name = str(kw.get("name") or var_name or "verify_gate").strip().lower()
            cmd = str(kw.get("cmd") or "").strip()
        if not name or not _ID_RE.fullmatch(name):
            raise OrgDSLCompileError(f"Invalid Gate name {name!r} (expected lowercase slug)")
        req_non_empty = kw.get("require_non_empty_diff", False)
        if type(req_non_empty) is not bool:
            raise OrgDSLCompileError(
                f"Gate {name!r} require_non_empty_diff must be a bool, got {req_non_empty!r}"
            )
        raw_timeout = kw.get("timeout_sec", 180)
        if type(raw_timeout) is not int or raw_timeout <= 0:
            raise OrgDSLCompileError(
                f"Gate {name!r} timeout_sec must be a positive int (not bool), got {raw_timeout!r}"
            )
        diff_slot = kw.get("require_diff_changed_slot")
        out_slot = kw.get("output_slot")
        raw_audit = kw.get("audit_file")
        if isinstance(raw_audit, OrgSlotDef):
            audit_file = raw_audit.path
        elif raw_audit is None:
            audit_file = ""
        elif isinstance(raw_audit, str):
            audit_file = raw_audit.strip()
        else:
            raise OrgDSLCompileError(
                f"Gate {name!r} audit_file must be a Slot or relative path string, got {type(raw_audit).__name__}"
            )
        raw_advisory = kw.get("advisory", False)
        if type(raw_advisory) is not bool:
            raise OrgDSLCompileError(
                f"Gate {name!r} advisory must be a strict bool, got {raw_advisory!r}"
            )
        gdef = OrgGateDef(
            var_name=var_name or name,
            name=name,
            cmd=cmd,
            cwd=str(kw.get("cwd") or ".").strip() or ".",
            require_non_empty_diff=req_non_empty,
            require_diff_changed_slot=self._resolve_slot_ref(diff_slot) if diff_slot else "",
            timeout_sec=raw_timeout,
            output_slot=self._resolve_slot_ref(out_slot) if out_slot else "",
            audit_file=audit_file,
            advisory=raw_advisory,
        )
        self.gates.append(gdef)
        return gdef

    def _build_step(self, args: list[Any], kw: dict[str, Any]) -> OrgStepDef:
        if len(args) < 2:
            raise OrgDSLCompileError("Step requires (person, protocol)")
        role = self._resolve_role_ref(args[0])
        protocol = str(args[1]).strip().upper()
        if protocol not in VALID_PROTOCOLS:
            raise OrgDSLCompileError(f"Invalid protocol {protocol!r} (allowed: {sorted(VALID_PROTOCOLS)})")
        return OrgStepDef(
            role=role,
            protocol=protocol,
            reads=[self._resolve_slot_ref(x) for x in _require_list(kw.get("reads"), field_name="reads")],
            must_modify=[
                self._resolve_slot_ref(x) for x in _require_list(kw.get("must_modify"), field_name="must_modify")
            ],
            skills=[str(s).strip() for s in _require_list(kw.get("skills"), field_name="skills") if str(s).strip()],
            validators=[
                str(v).strip() for v in _require_list(kw.get("validators"), field_name="validators") if str(v).strip()
            ],
        )

    def _build_parallel(self, args: list[Any], kw: dict[str, Any]) -> list[OrgStepDef]:
        self._parallel_idx += 1
        gid = f"par-{self._parallel_idx}"
        out: list[OrgStepDef] = []
        items = args if args else _require_list(kw.get("steps"), field_name="steps")
        if len(items) < 2:
            raise OrgDSLCompileError("Parallel(...) requires at least 2 steps")
        for it in items:
            if not isinstance(it, OrgStepDef):
                raise OrgDSLCompileError(f"Parallel(...) expects Step objects, got {type(it).__name__}")
            it.parallel_group = gid
            out.append(it)
        return out

    def _build_loop(self, args: list[Any], kw: dict[str, Any]) -> OrgLoopDef:
        if "retrospect" in kw:
            raise OrgDSLCompileError("Place Retrospect() at the end of Sequence, outside Loop")
        raw_steps = _require_list(
            kw.get("steps") if "steps" in kw else (args[0] if args else []),
            field_name="steps",
        )
        flat_steps: list[OrgStepDef] = []
        for item in raw_steps:
            if isinstance(item, list):
                flat_steps.extend(item)
            elif isinstance(item, OrgStepDef):
                flat_steps.append(item)
            else:
                raise OrgDSLCompileError(f"Loop steps must be Step or Parallel(...), got {type(item).__name__}")
        minimum = kw.get("min_rounds", 1)
        maximum = kw.get("max_rounds", 3)
        if "min_rounds" in kw and (type(minimum) is not int or type(maximum) is not int
                                   or not 1 <= minimum <= maximum):
            raise OrgDSLCompileError("Expected integers 1 <= min_rounds <= max_rounds")
        ldef = OrgLoopDef(
            min_rounds=minimum,
            name=str(kw.get("name") or "main_cycle").strip(),
            max_rounds=int(maximum),
            human_gate=[
                str(v).strip() for v in _require_list(kw.get("human_gate"), field_name="human_gate") if str(v).strip()
            ],
            stop_on=[
                str(v).strip() for v in _require_list(kw.get("stop_on"), field_name="stop_on") if str(v).strip()
            ],
            steps=flat_steps,
        )
        if self.loop and self.loop.sequence:
            raise OrgDSLCompileError("Sequence must be the only root workflow")
        self.loops.append(ldef)
        self.loop = ldef
        return ldef

    def _build_sequence(self, args: list[Any], kw: dict[str, Any]) -> OrgLoopDef:
        if args or set(kw) - {"name", "steps", "human_gate"} or (self.loop and self.loop.sequence):
            raise OrgDSLCompileError("Expected one Sequence(name=..., steps=..., human_gate=...)")
        items = _require_list(kw.get("steps"), field_name="steps")
        terminal = self.retrospect is not None and bool(items) and items[-1] is self.retrospect
        if terminal:
            items = items[:-1]
            if not self.loops:
                raise OrgDSLCompileError("Retrospect() requires a declared Loop in this Sequence")
        if {id(x) for x in self.loops} != {id(x) for x in items if isinstance(x, OrgLoopDef)}:
            raise OrgDSLCompileError("All loops must belong directly to Sequence")
        root = OrgLoopDef(name=str(kw.get("name") or "main_sequence"), max_rounds=1, sequence=[])
        root.retrospect = terminal
        root.human_gate = [str(v).strip() for v in _require_list(kw.get("human_gate"), field_name="human_gate")]
        for item in items:
            if isinstance(item, OrgLoopDef):
                if item.max_rounds < 1 or not item.stop_on:
                    raise OrgDSLCompileError("Sequence loop requires positive max_rounds and stop_on")
                body, limit, exits = item.steps, item.max_rounds, item.stop_on
                root.human_gate.extend(item.human_gate)
                root.max_rounds = max(root.max_rounds, limit)
            else:
                body = item if isinstance(item, list) else [item]
                limit, exits = 1, []
            if not body or not all(isinstance(st, OrgStepDef) for st in body):
                raise OrgDSLCompileError("Expected Step, Parallel or non-empty Loop in Sequence")
            if any(st.parallel_group and st.gate for st in body):
                raise OrgDSLCompileError("Parallel gates are unsupported in Sequence")
            root.steps.extend(body)
            root.sequence.append({"end": len(root.steps), "max_rounds": limit, "stop_on": exits})
            if isinstance(item, OrgLoopDef) and item.min_rounds > 1:
                root.sequence[-1]["min_rounds"] = item.min_rounds
        self.loop = root
        return root


def _static_check_ir(ir: CompiledOrgIR) -> None:
    """Fail-closed static compiler checks BEFORE spending a single LLM token."""
    by_role: dict[str, OrgPersonDef] = {}
    for p in ir.people:
        if p.role in by_role:
            raise OrgDSLCompileError(
                f"Duplicate role {p.role!r} in org.py (use distinct role names like `rev_theory` and `rev_empiric` for parallel peers)"
            )
        by_role[p.role] = p
        if p.blind and p.write:
            raise OrgDSLCompileError(f"Blind isolation violation: blind person {p.person_id!r} cannot have write=True")
        bad_vals = set(p.validators) - VALID_VALIDATORS
        if bad_vals:
            raise OrgDSLCompileError(f"Unknown validators on {p.person_id!r}: {sorted(bad_vals)}")
        overlap_sk = set(p.skills) & set(p.denied_skills)
        if overlap_sk:
            raise OrgDSLCompileError(f"Overlapping skills and denied_skills on {p.person_id!r}: {sorted(overlap_sk)}")
        if p.mission:
            ag = check_answer_guard(p.mission)
            if ag:
                raise OrgDSLCompileError(f"Answer-Guard violation in mission of {p.person_id!r}: {ag}")

    # Static heterogeneity check across bound providers
    for p in ir.people:
        if not p.distinct_from:
            continue
        p_fam = normalize_family(p.provider, model=p.model) if p.provider else None
        for other_role in p.distinct_from:
            if other_role not in by_role:
                raise OrgDSLCompileError(f"Person {p.person_id!r} distinct_from unknown role {other_role!r}")
            other = by_role[other_role]
            o_fam = normalize_family(other.provider, model=other.model) if other.provider else None
            if p_fam and o_fam and p_fam == o_fam:
                raise OrgDSLCompileError(
                    f"Heterogeneity violation: `{p.person_id}` ({p_fam}) and `{other.person_id}` ({o_fam}) "
                    f"bind the same model family despite distinct_from=[{other_role!r}]"
                )

    slots_by_name: dict[str, OrgSlotDef] = {}
    for s in ir.slots:
        if s.name in slots_by_name:
            raise OrgDSLCompileError(f"Duplicate Slot name {s.name!r} in org.py")
        try:
            validate_relative_path_str(s.path, label=f"Slot {s.name!r} path", allow_dot=False)
        except ValueError as exc:
            raise OrgDSLCompileError(str(exc)) from exc
        slots_by_name[s.name] = s
        for w_role in s.write:
            if w_role not in by_role:
                raise OrgDSLCompileError(f"Slot {s.name!r} references unknown writer {w_role!r}")
            if by_role[w_role].blind:
                raise OrgDSLCompileError(
                    f"Blind isolation violation: blind role {w_role!r} cannot write to slot {s.name!r}"
                )
        for r_role in s.read:
            if r_role not in by_role:
                raise OrgDSLCompileError(f"Slot {s.name!r} references unknown reader {r_role!r}")
            if s.blind_hidden and by_role[r_role].blind:
                raise OrgDSLCompileError(
                    f"Blind isolation violation: blind_hidden slot {s.name!r} cannot be read by blind role {r_role!r}"
                )
            if s.accepts_handoff and by_role[r_role].blind:
                raise OrgDSLCompileError(
                    f"Blind isolation violation: handoff-enabled slot {s.name!r} cannot be read by blind role {r_role!r}"
                )
        if s.accepts_handoff and s.blind_hidden:
            raise OrgDSLCompileError(
                f"Handoff isolation violation: blind_hidden slot {s.name!r} cannot declare accepts_handoff"
            )
        if s.accepts_handoff and s.name == "decisions":
            raise OrgDSLCompileError("Built-in slot 'decisions' cannot declare accepts_handoff")
        if s.accepts_handoff:
            norm_s = Path(s.path).as_posix()
            if norm_s == ".team" or norm_s.startswith(".team/"):
                raise OrgDSLCompileError(
                    f"Handoff isolation violation: slot {s.name!r} path {s.path!r} overlaps internal .team/ ledger"
                )

    # Reject path-alias overlaps involving any handoff-enabled slot (blocks blind/gate bypass via shared file path)
    for s in ir.slots:
        if not s.accepts_handoff:
            continue
        norm_s = Path(s.path).as_posix()
        for other in ir.slots:
            if other.name != s.name and Path(other.path).as_posix() == norm_s:
                raise OrgDSLCompileError(
                    f"Path alias violation: handoff-enabled slot {s.name!r} ({s.path!r}) overlaps slot {other.name!r}"
                )

    gates_by_name: dict[str, OrgGateDef] = {}
    for g in ir.gates:
        if g.name in gates_by_name:
            raise OrgDSLCompileError(f"Duplicate Gate name {g.name!r} in org.py")
        if g.advisory:
            if not g.cmd:
                raise OrgDSLCompileError(f"Advisory Gate {g.name!r} requires a non-empty `cmd`")
            if not g.output_slot:
                raise OrgDSLCompileError(f"Advisory Gate {g.name!r} requires a non-empty `output_slot`")
            if g.audit_file or g.require_non_empty_diff or g.require_diff_changed_slot:
                raise OrgDSLCompileError(
                    f"Advisory Gate {g.name!r} cannot combine `advisory=True` with "
                    "`audit_file`, `require_non_empty_diff`, or `require_diff_changed_slot`"
                )
        if not (g.cmd or g.require_non_empty_diff or g.require_diff_changed_slot or g.audit_file):
            raise OrgDSLCompileError(
                f"Gate {g.name!r} must specify at least one check (`cmd`, `audit_file`, `require_non_empty_diff=True`, or `require_diff_changed_slot`)"
            )
        try:
            validate_relative_path_str(g.cwd, label=f"Gate {g.name!r} cwd", allow_dot=True)
            if g.audit_file:
                validate_relative_path_str(g.audit_file, label=f"Gate {g.name!r} audit_file", allow_dot=False)
        except ValueError as exc:
            raise OrgDSLCompileError(str(exc)) from exc
        if g.output_slot and g.output_slot not in slots_by_name:
            raise OrgDSLCompileError(f"Gate {g.name!r} output_slot references undeclared slot {g.output_slot!r}")
        if g.require_diff_changed_slot and g.require_diff_changed_slot not in slots_by_name:
            raise OrgDSLCompileError(
                f"Gate {g.name!r} require_diff_changed_slot references undeclared slot {g.require_diff_changed_slot!r}"
            )
        if g.output_slot and slots_by_name[g.output_slot].accepts_handoff:
            raise OrgDSLCompileError(
                f"Gate {g.name!r} output_slot {g.output_slot!r} cannot also enable accepts_handoff"
            )
        if g.require_diff_changed_slot and slots_by_name[g.require_diff_changed_slot].accepts_handoff:
            raise OrgDSLCompileError(
                f"Gate {g.name!r} require_diff_changed_slot {g.require_diff_changed_slot!r} cannot also enable accepts_handoff"
            )
        if g.audit_file:
            norm_audit = Path(g.audit_file).as_posix()
            for s in ir.slots:
                if s.accepts_handoff and Path(s.path).as_posix() == norm_audit:
                    raise OrgDSLCompileError(
                        f"Gate {g.name!r} audit_file {g.audit_file!r} overlaps handoff-enabled slot {s.name!r}"
                    )
        gates_by_name[g.name] = g

    # Validate loop steps, rebuttal evidence enforcement, and step-level reads
    for st in ir.loop.steps:
        if st.protocol == "GATE" or st.gate:
            if not st.gate or st.gate not in gates_by_name:
                raise OrgDSLCompileError(f"Loop gate step references unknown Gate {st.gate!r}")
            continue
        if st.role not in by_role:
            raise OrgDSLCompileError(f"Loop step references unknown role {st.role!r}")
        p = by_role[st.role]
        for rs in st.reads:
            if rs == "decisions":
                if p.blind:
                    raise OrgDSLCompileError(
                        f"Blind isolation violation: blind role {p.role!r} cannot read `decisions` history"
                    )
                continue
            if rs not in slots_by_name:
                raise OrgDSLCompileError(f"Loop step for {p.role!r} reads undeclared slot {rs!r}")
            if slots_by_name[rs].blind_hidden and p.blind:
                raise OrgDSLCompileError(
                    f"Blind isolation violation: blind role {p.role!r} reads blind_hidden slot {rs!r}"
                )
            if slots_by_name[rs].accepts_handoff and p.blind:
                raise OrgDSLCompileError(
                    f"Blind isolation violation: blind role {p.role!r} reads handoff-enabled slot {rs!r}"
                )
        if st.protocol == "EVIDENCE_REBUTTAL" and not st.must_modify:
            raise OrgDSLCompileError(
                f"Anti-sycophancy violation: EVIDENCE_REBUTTAL step for {p.role!r} must declare `must_modify=[...]`"
            )
        if st.protocol == "TOURNAMENT_JUDGE":
            if not p.blind:
                raise OrgDSLCompileError(
                    f"Tournament bias violation: TOURNAMENT_JUDGE role {p.role!r} must be `blind=True`"
                )
            readable_candidates = {
                rs for rs in st.reads if rs != "decisions"
            } or {
                s.name for s in ir.slots if p.role in s.read and not s.blind_hidden
            }
            if len(readable_candidates) < 2:
                raise OrgDSLCompileError(
                    f"Tournament violation: TOURNAMENT_JUDGE step for {p.role!r} must read at least 2 distinct candidate slots"
                )
        for ms in st.must_modify:
            if ms not in slots_by_name:
                raise OrgDSLCompileError(f"must_modify references undeclared slot {ms!r}")

    # Static Parallel(...) group safety: no duplicate actors, no write-write or read-write path/slot races
    par_groups: dict[str, list[OrgStepDef]] = {}
    for st in ir.loop.steps:
        if st.parallel_group:
            par_groups.setdefault(st.parallel_group, []).append(st)
    for gid, grp in par_groups.items():
        if len(grp) < 2:
            raise OrgDSLCompileError(f"Parallel group {gid!r} must contain at least 2 steps")
        seen_actors: set[str] = set()
        branch_writes: list[tuple[str, set[str]]] = []
        branch_reads: list[tuple[str, set[str]]] = []

        def _slot_key(sname: str) -> str:
            sdef = slots_by_name.get(sname)
            return Path(sdef.path).as_posix() if sdef is not None else f"slot:{sname}"

        for st in grp:
            actor = f"gate:{st.gate}" if (st.protocol == "GATE" or st.gate) else st.role
            if actor in seen_actors:
                raise OrgDSLCompileError(
                    f"Parallel conflict in {gid!r}: duplicate actor {actor!r} cannot run concurrently with itself"
                )
            seen_actors.add(actor)
            w_keys: set[str] = set()
            r_keys: set[str] = set()
            if st.protocol == "GATE" or st.gate:
                gdef = gates_by_name[st.gate]
                if gdef.output_slot:
                    w_keys.add(_slot_key(gdef.output_slot))
                if gdef.require_diff_changed_slot:
                    r_keys.add(_slot_key(gdef.require_diff_changed_slot))
                if gdef.audit_file:
                    r_keys.add(Path(gdef.audit_file).as_posix())
            else:
                for ms in st.must_modify:
                    w_keys.add(_slot_key(ms))
                for rs in st.reads:
                    if rs != "decisions":
                        r_keys.add(_slot_key(rs))
            branch_writes.append((actor, w_keys))
            branch_reads.append((actor, r_keys))

        # Check write-write overlaps across concurrent branches
        seen_write_paths: dict[str, str] = {}
        for actor, w_keys in branch_writes:
            for wk in w_keys:
                if wk in seen_write_paths:
                    raise OrgDSLCompileError(
                        f"Parallel write conflict in {gid!r}: target {wk!r} is writable by both "
                        f"{seen_write_paths[wk]!r} and {actor!r}"
                    )
                seen_write_paths[wk] = actor

        # Check intra-batch read-write overlaps across distinct concurrent branches
        for r_actor, r_keys in branch_reads:
            for rk in r_keys:
                w_actor = seen_write_paths.get(rk)
                if w_actor is not None and w_actor != r_actor:
                    raise OrgDSLCompileError(
                        f"Parallel read-write race in {gid!r}: {r_actor!r} reads {rk!r} "
                        f"while concurrent sibling {w_actor!r} writes it"
                    )

    if ir.project.budget_usd is not None and (
        not math.isfinite(ir.project.budget_usd) or ir.project.budget_usd < 0
    ):
        raise OrgDSLCompileError("Project budget_usd must be >= 0 or None")
    if ir.project.max_per_run_usd is not None and (
        not math.isfinite(ir.project.max_per_run_usd) or ir.project.max_per_run_usd < 0
    ):
        raise OrgDSLCompileError("Project max_per_run_usd must be >= 0 or None")


def parse_org_dsl(source: str) -> CompiledOrgIR:
    """Parse and statically validate an `org.py` program without executing arbitrary code."""
    return _SafeOrgASTEvaluator().parse(source)


def compiled_steps(loop: OrgLoopDef) -> list[dict[str, Any]]:
    route_steps: list[dict[str, Any]] = []
    for st in loop.steps:
        if st.protocol == "GATE" or st.gate:
            g_step: dict[str, Any] = {"gate": st.gate, "protocol": "GATE"}
            if st.parallel_group:
                g_step["parallel_group"] = st.parallel_group
            route_steps.append(g_step)
            continue
        step_dict: dict[str, Any] = {"persona": st.role, "protocol": st.protocol}
        if st.skills:
            step_dict["skills"] = list(st.skills)
        if st.parallel_group:
            step_dict["parallel_group"] = st.parallel_group
        route_steps.append(step_dict)
    return route_steps


def compile_org_source(
    source: str,
    dest_dir: Path,
    *,
    people_scope: str = "global",
    force: bool = False,
) -> dict[str, Any]:
    """Compile an `org.py` program into a complete, schema-verified persona-org workspace + zero-copy People bindings."""
    ir = parse_org_dsl(source)
    dest = Path(dest_dir).resolve()
    proj_yaml_path = dest / "PROJECT.yaml"
    if proj_yaml_path.exists() and not force:
        raise FileExistsError(f"PROJECT.yaml already exists at {dest}; pass --force to overwrite")
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "org.py").write_text(source.strip() + "\n", encoding="utf-8")

    # Collect per-role reads/validators/protocols from Slots + Loop Steps
    reads_by_role: dict[str, list[str]] = {p.role: [] for p in ir.people}
    step_validators: dict[str, list[str]] = {p.role: list(p.validators) for p in ir.people}
    protocols_by_role: dict[str, set[str]] = {p.role: set() for p in ir.people}
    watched_rebuttal_slots: list[str] = []

    for s in ir.slots:
        for r in s.read:
            if s.name not in reads_by_role[r]:
                reads_by_role[r].append(s.name)
        for w in s.write:
            if s.name not in reads_by_role[w]:
                reads_by_role[w].append(s.name)
    for st in ir.loop.steps:
        if st.protocol == "GATE" or st.gate:
            continue
        protocols_by_role[st.role].add(st.protocol)
        for rs in st.reads:
            if rs not in reads_by_role[st.role]:
                reads_by_role[st.role].append(rs)
        for v in st.validators:
            if v not in step_validators[st.role]:
                step_validators[st.role].append(v)
        for ms in st.must_modify:
            if ms not in watched_rebuttal_slots:
                watched_rebuttal_slots.append(ms)

    # Ensure TOURNAMENT_JUDGE roles include standard tournament verdicts ONLY when user did not pass explicit verdicts
    for p in ir.people:
        if "TOURNAMENT_JUDGE" in protocols_by_role[p.role] and not p.explicit_verdicts:
            for tv in ("SELECT_A", "SELECT_B", "SYNTHESIZE_HYBRID", "REJECT_BOTH"):
                if tv not in p.verdicts:
                    p.verdicts.append(tv)

    # Non-blind advisors get `decisions` by default so they can triage blind reviews
    for p in ir.people:
        if not p.blind and p.role_type == "advisor" and "decisions" not in reads_by_role[p.role]:
            reads_by_role[p.role].append("decisions")

    all_slot_names = {s.name for s in ir.slots} | {"decisions"}
    # Write Persona v2 files + starter memory.yaml
    for p in ir.people:
        pdir = dest / "personas" / p.role
        pdir.mkdir(parents=True, exist_ok=True)
        forbids: list[str] = []
        if p.blind:
            forbids.append("decisions")
            for s in ir.slots:
                if s.blind_hidden and s.name not in forbids:
                    forbids.append(s.name)
        for other in ir.people:
            if other.role != p.role:
                forbids.append(f"{other.role}_private")
        forbids = [f for f in forbids if f not in reads_by_role[p.role]]

        mem_mode = "stateless" if p.blind else "private_persistent"
        mem_file = None if p.blind else f"personas/{p.role}/memory.yaml"
        if mem_file:
            (dest / mem_file).write_text(
                yaml.safe_dump(
                    {"schema_version": 1, "persona": p.role, "entries": []},
                    sort_keys=False,
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )

        effective_verdicts = list(p.verdicts)
        if p.role_type == "advisor":
            for hg in ir.loop.human_gate:
                if hg not in effective_verdicts:
                    effective_verdicts.append(hg)
        fm: dict[str, Any] = {
            "schema_version": 2,
            "name": p.role,
            "description": f"Compiled org.py role `{p.role}` ({p.role_type}) instantiated by `{p.display_name}`.",
            "role_type": p.role_type,
            "model_policy": {
                "preferred": "fast" if p.role_type == "scout" else "pro",
                "allowed_families": ["any"],
                "distinct_family_from": list(p.distinct_from),
            },
            "skills": list(p.skills),
            "denied_skills": list(p.denied_skills),
            "tools": {
                "mode": "workspace_write" if p.write else "read_only",
                "allow": ["read_file", "write_file", "edit_file"] if p.write else ["read_file"],
                "deny": [] if p.write else ["write_file", "edit_file", "run_command"],
            },
            "context_contract": {
                "reads_public": list(reads_by_role[p.role]),
                "forbids": forbids,
                "anonymize_sources": bool(p.blind),
                "max_input_tokens": 64000,
            },
            "memory_policy": {
                "mode": mem_mode,
                "private_file": mem_file,
                "max_entries": 0 if p.blind else 40,
                "can_write_public": [] if p.blind else ["decisions"],
                "update_gate": "none" if p.blind else "human_confirm",
            },
            "decision_contract": {
                "output_format": "json",
                "verdicts": effective_verdicts,
                "required_fields": list(p.required_fields),
                "validators": list(step_validators[p.role]),
                "veto_power": p.role_type in ("referee", "advisor"),
            },
        }
        if p.objective or p.error_aversion:
            fm["cognitive_profile"] = {
                "objective": p.objective or f"fulfill_{p.role_type}_contract",
                "error_aversion": p.error_aversion or ("prefer_false_positive_over_missed_flaw" if p.blind else "balanced"),
                "forbidden_behaviors": ["Do not bypass isolation or emit ungrounded claims."],
            }
        bp: dict[str, Any] = {}
        if p.max_cost_per_step_usd is not None:
            bp["max_cost_per_step_usd"] = p.max_cost_per_step_usd
        if p.max_output_tokens is not None:
            bp["max_output_tokens"] = p.max_output_tokens
        if p.timeout_sec is not None:
            bp["timeout_sec"] = p.timeout_sec
        if bp:
            fm["budget_policy"] = bp

        mission_body = p.mission or (
            f"# Persona: `{p.role}` ({p.role_type})\n\n"
            f"Execute assigned protocol steps rigorously and return a single valid JSON object "
            f"matching `decision_contract.required_fields`."
        )
        (pdir / "PERSONA.md").write_text(
            "---\n" + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip() + "\n---\n\n" + mission_body.strip() + "\n",
            encoding="utf-8",
        )

    # Write TEAM.yaml
    public_slots: dict[str, Any] = {}
    for s in ir.slots:
        s_entry: dict[str, Any] = {"path": s.path, "format": s.format}
        if s.blind_hidden:
            s_entry["blind_hidden"] = True
        if s.accepts_handoff:
            s_entry["accepts_handoff"] = list(s.accepts_handoff)
        public_slots[s.name] = s_entry
    public_slots["decisions"] = {"builtin": "decisions"}
    used_protocols = sorted({st.protocol for st in ir.loop.steps} | {"HANDOFF", "VERDICT"})
    trip_persona = next((p.role for p in ir.people if p.role_type == "advisor"), ir.people[0].role)

    route_steps = compiled_steps(ir.loop)

    gates_doc: dict[str, dict[str, Any]] = {}
    for g in ir.gates:
        g_entry: dict[str, Any] = {}
        if g.cmd:
            g_entry["cmd"] = g.cmd
        if g.cwd and g.cwd != ".":
            g_entry["cwd"] = g.cwd
        if g.require_non_empty_diff:
            g_entry["require_non_empty_diff"] = True
        if g.require_diff_changed_slot:
            g_entry["require_diff_changed_slot"] = g.require_diff_changed_slot
        if g.timeout_sec != 180:
            g_entry["timeout_sec"] = g.timeout_sec
        if g.output_slot:
            g_entry["output_slot"] = g.output_slot
        if g.audit_file:
            g_entry["audit_file"] = g.audit_file
        if g.advisory:
            g_entry["advisory"] = True
        gates_doc[g.name] = g_entry

    team_doc: dict[str, Any] = {
        "schema_version": 1,
        "name": ir.project.team,
        "description": f"Compiled from org.py for project `{ir.project.project_id}`.",
        "roster": [p.role for p in ir.people],
        "blackboard": {
            "state_dirname": ".team",
            "public_slots": public_slots,
        },
        "protocols": {
            "free_form_debate": False,
            "allowed": used_protocols,
            "rebuttal_requires_changed_slots": watched_rebuttal_slots or [s.name for s in ir.slots],
            "handoff_max_tokens": 2000,
        },
        "human_gates": {
            "advisor_verdicts_requiring_confirm": list(ir.loop.human_gate),
            "verdicts_requiring_confirm": list(ir.loop.human_gate),
            "memory_tiers_requiring_confirm": ["T2", "T3"],
        },
        "circuit_breakers": {
            "max_rejected_rounds": max(2, ir.loop.max_rounds),
            "max_stagnant_rounds": 2,
            "on_trip_persona": trip_persona,
        },
        "loop_policy": {
            "stop_verdicts": list(ir.loop.stop_on or ir.loop.human_gate or ["READY_TO_SUBMIT", "APPROVE_MERGE"]),
        },
        "task_routes": {
            ir.loop.name: {
                "description": f"Compiled OrgDSL loop `{ir.loop.name}` (max_rounds={ir.loop.max_rounds}).",
                "steps": route_steps,
            }
        },
    }
    if ir.loop.sequence:
        team_doc["task_routes"][ir.loop.name].update(
            sequence=ir.loop.sequence,
            source_sha256=canonical_sha256(source.strip()),
        )
    if ir.loop.retrospect:
        team_doc["task_routes"][ir.loop.name]["retrospect"] = True
    if gates_doc:
        team_doc["gates"] = gates_doc
    tdir = dest / "teams" / ir.project.team
    tdir.mkdir(parents=True, exist_ok=True)
    (tdir / "TEAM.yaml").write_text(
        yaml.safe_dump(team_doc, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )

    # Zero-copy People resolution: reuse existing global/local Person if present, else instantiate
    ppl_reg = PeopleRegistry(dest)
    assignments: dict[str, str] = {}
    reused_people: list[str] = []
    created_people: list[str] = []
    for p in ir.people:
        existing = ppl_reg.get(p.person_id)
        if existing is not None:
            # Never mutate global/reused PERSON.yaml on project compile; project-local role/skills live in PERSONA.md.
            reused_people.append(p.person_id)
        else:
            mounts = [{"path": m, "tags": [], "read_only": True, "max_cards": 4} for m in p.mounts]
            ppl_reg.create(
                p.person_id,
                persona=p.role,
                display_name=p.display_name,
                provider=p.provider,
                model=p.model,
                traits=p.traits,
                skills=p.skills,
                knowledge_mounts=mounts,
                scope=people_scope,
                force=False,
            )
            created_people.append(p.person_id)
        assignments[p.role] = p.person_id

    # Write PROJECT.yaml with zero-copy assignments
    confirmers = [p.role for p in ir.people if p.role_type in ("advisor", "referee")]
    proj_doc = generate_project_yaml(
        project_id=ir.project.project_id,
        name=ir.project.name,
        goal_statement=ir.project.goal,
        template=ir.project.team,
        domain=ir.project.domain,
        required_confirmers=confirmers,
        acceptance_criteria=ir.project.acceptance_criteria or None,
        max_total_usd=ir.project.budget_usd,
        max_per_run_usd=ir.project.max_per_run_usd,
        max_iterations=ir.project.max_iterations,
        tags=ir.project.tags,
    )
    proj_doc["assignments"] = assignments
    proj_yaml_path.write_text(
        yaml.safe_dump(proj_doc, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )

    # Touch starter files for declared slots if missing (strictly contained, zero symlink escape)
    created_slots: list[str] = []
    for s in ir.slots:
        try:
            spath = safe_resolve_under(dest, s.path, label=f"Slot {s.name!r} path", allow_dot=False)
        except ValueError as exc:
            raise OrgDSLCompileError(str(exc)) from exc
        if spath.exists() and spath.is_dir():
            raise OrgDSLCompileError(f"Slot {s.name!r} path points to an existing directory: {spath}")
        if not spath.exists():
            spath.parent.mkdir(parents=True, exist_ok=True)
            spath.write_text(f"# Slot: {s.name}\n\nTODO: Populate `{s.path}` for: {ir.project.goal}\n", encoding="utf-8")
            created_slots.append(str(spath))

    # Fail-closed validation of compiled org + live BOARD.md generation
    val = validate_organization(dest, team_name=ir.project.team)
    from .board import write_board_markdown
    from .scheduler import TaskScheduler
    sched = TaskScheduler(dest, workspace_root=dest)
    board_path = write_board_markdown(sched)

    return {
        "status": "compiled",
        "project_id": ir.project.project_id,
        "project_dir": str(dest),
        "team": ir.project.team,
        "org_py_path": str(dest / "org.py"),
        "org_sha256": ir.source_sha256,
        "assignments": assignments,
        "reused_people": reused_people,
        "created_people": created_people,
        "slots": sorted(all_slot_names - {"decisions"}),
        "created_slot_files": created_slots,
        "board_path": str(board_path),
        "validation": val["status"],
    }


def decompile_project_to_org_py(workspace_root: Path, *, team_name: str | None = None) -> str:
    """Decompile an existing persona-org project into a clean, readable 25-line `org.py` OrgDSL source."""
    from .scheduler import TaskScheduler
    from .dx import pick_primary_route

    sched = TaskScheduler(workspace_root, workspace_root=workspace_root, team_name=team_name)
    route_spec = sched.team.task_routes[pick_primary_route(sched)]
    if "sequence" in route_spec:
        original = Path(workspace_root) / "org.py"
        if original.is_file():
            source = original.read_text(encoding="utf-8")
            if canonical_sha256(source.strip()) == route_spec.get("source_sha256"):
                return source
        raise ValueError("Cannot reconstruct Sequence without the original compiled org.py")
    goal_stmt = sched.project.spec.goal["statement"] if sched.project else sched.team.description
    budget = sched.project.spec.budget["max_total_usd"] if sched.project else 25.0
    max_per_run = sched.project.spec.budget.get("max_per_run_usd") if sched.project else None
    domain = sched.project.spec.domain if sched.project else "general"
    assigns = sched.project.spec.assignments if sched.project else {}
    budget_repr = "None" if budget is None else repr(budget)
    proj_kw = [f"domain={domain!r}", f"budget_usd={budget_repr}"]
    default_per_run = None if budget is None else min(2.5, budget)
    if sched.project is not None and max_per_run != default_per_run:
        proj_kw.append(f"max_per_run_usd={'None' if max_per_run is None else repr(max_per_run)}")

    lines = [
        '"""Decompiled persona-org OrgDSL specification."""',
        "",
        f"project = Project({goal_stmt!r}, {', '.join(proj_kw)})",
        "",
    ]

    var_by_role: dict[str, str] = {}
    for role in sched.team.roster:
        pspec = sched.personas[role]
        pid = assigns.get(role) or role
        vname = re.sub(r"[^a-z0-9_]", "_", role.lower())
        var_by_role[role] = vname
        p_rt = sched.people.get(pid) if assigns.get(role) else None
        kw_parts: list[str] = []
        if p_rt is not None and p_rt.spec.display_name != pid:
            kw_parts.append(f"name={p_rt.spec.display_name!r}")
        if p_rt is not None and p_rt.spec.model_binding.get("provider"):
            prov = p_rt.spec.model_binding["provider"]
            mod = p_rt.spec.model_binding.get("model")
            kw_parts.append(f"model={f'{prov}/{mod}' if mod else prov!r}" if mod else f"provider={prov!r}")
        if pspec.context_contract.get("anonymize_sources"):
            kw_parts.append("blind=True")
        if pspec.tools.get("mode") in ("workspace_write", "sandbox_exec"):
            kw_parts.append("write=True")
        skills = sorted(set(pspec.skills) | (set(p_rt.spec.skills) if p_rt else set()))
        if skills:
            kw_parts.append(f"skills={skills!r}")
        if pspec.denied_skills:
            kw_parts.append(f"denied_skills={list(pspec.denied_skills)!r}")
        if pspec.decision_contract.get("validators"):
            kw_parts.append(f"validators={list(pspec.decision_contract['validators'])!r}")
        if pspec.model_policy.get("distinct_family_from"):
            kw_parts.append(f"distinct_from={list(pspec.model_policy['distinct_family_from'])!r}")
        kw_s = (", " + ", ".join(kw_parts)) if kw_parts else ""
        lines.append(f"{vname} = Person.use({pid!r}, Persona.{role}{kw_s})")

    lines.append("")
    pub_slots = sched.team.blackboard.get("public_slots") or {}
    slot_vars: dict[str, str] = {}
    blind_roles = [r for r in sched.team.roster if sched.personas[r].context_contract.get("anonymize_sources")]
    if isinstance(pub_slots, dict):
        for sname, sdef in pub_slots.items():
            if sname == "decisions" or not isinstance(sdef, dict) or not sdef.get("path"):
                continue
            sv = f"slot_{re.sub(r'[^a-z0-9_]', '_', sname)}"
            slot_vars[sname] = sv
            readers = [var_by_role[r] for r in sched.team.roster if sname in sched.personas[r].context_contract["reads_public"]]
            writers = [var_by_role[r] for r in sched.team.roster if sched.personas[r].tools["mode"] != "read_only" and sname in sched.personas[r].context_contract["reads_public"]]
            is_hidden = bool(sdef.get("blind_hidden")) or (
                bool(blind_roles)
                and not sdef.get("accepts_handoff")
                and all(sname not in sched.personas[r].context_contract["reads_public"] for r in blind_roles)
            )
            extra = []
            if writers:
                extra.append(f"write=[{', '.join(writers)}]")
            if readers:
                extra.append(f"read=[{', '.join(readers)}]")
            if is_hidden:
                extra.append("blind_hidden=True")
            if sdef.get("accepts_handoff"):
                extra.append(f"accepts_handoff={list(sdef['accepts_handoff'])!r}")
            extra_s = (", " + ", ".join(extra)) if extra else ""
            lines.append(f"{sv} = Slot({sname!r}, {sdef['path']!r}{extra_s})")

    gate_vars: dict[str, str] = {}
    if getattr(sched.team, "gates", None):
        lines.append("")
        for gname, gspec in sched.team.gates.items():
            clean_g = re.sub(r"[^a-z0-9_]", "_", gname)
            gv = clean_g if (clean_g.startswith("gate_") or clean_g.endswith("_gate")) else f"gate_{clean_g}"
            gate_vars[gname] = gv
            gkw: list[str] = []
            if gspec.get("cmd"):
                gkw.append(f"cmd={gspec['cmd']!r}")
            if gspec.get("cwd") and gspec["cwd"] != ".":
                gkw.append(f"cwd={gspec['cwd']!r}")
            if gspec.get("require_non_empty_diff"):
                gkw.append("require_non_empty_diff=True")
            if gspec.get("require_diff_changed_slot"):
                ds = gspec["require_diff_changed_slot"]
                gkw.append(f"require_diff_changed_slot={slot_vars.get(ds, repr(ds))}")
            if gspec.get("output_slot"):
                oslot = gspec["output_slot"]
                gkw.append(f"output_slot={slot_vars.get(oslot, repr(oslot))}")
            if gspec.get("audit_file"):
                gkw.append(f"audit_file={gspec['audit_file']!r}")
            if gspec.get("timeout_sec") and gspec["timeout_sec"] != 180:
                gkw.append(f"timeout_sec={int(gspec['timeout_sec'])}")
            if gspec.get("advisory"):
                gkw.append("advisory=True")
            if gspec.get("cmd"):
                lines.append(f"{gv} = Gate({gname!r}, {', '.join(gkw)})")
            else:
                kw_tail = (", " + ", ".join(gkw)) if gkw else ""
                lines.append(f"{gv} = Gate(name={gname!r}{kw_tail})")

    route = pick_primary_route(sched)
    steps = sched.team.task_routes[route]["steps"]
    gates = list(sched.team.human_gates.get("advisor_verdicts_requiring_confirm") or [])
    watched = list(sched.team.protocols.get("rebuttal_requires_changed_slots") or [])

    def _fmt_step(st: dict[str, Any]) -> str:
        if st.get("protocol") == "GATE" or st.get("gate"):
            gv = gate_vars.get(st["gate"], f"gate_{st['gate']}")
            return f"{gv}.check()"
        v = var_by_role[st["persona"]]
        meth = {v2: k2 for k2, v2 in _METHOD_TO_PROTOCOL.items()}.get(st["protocol"], "handoff")
        extra_st: list[str] = []
        if st["protocol"] == "EVIDENCE_REBUTTAL":
            if st.get("parallel_group"):
                role_obj = sched.personas[st["persona"]]
                role_reads = set(role_obj.context_contract.get("reads_public") or ())
                mm = [slot_vars[w] for w in watched if w in slot_vars and w in role_reads]
            else:
                mm = [slot_vars[w] for w in watched if w in slot_vars]
            if mm:
                extra_st.append(f"must_modify=[{', '.join(mm)}]")
        if st.get("skills"):
            extra_st.append(f"skills={st['skills']!r}")
        return f"{v}.{meth}({', '.join(extra_st)})"

    lines.append("")
    lines.append(f"workflow = Loop(name={route!r}, max_rounds=3, human_gate={gates!r}, steps=[")
    idx = 0
    while idx < len(steps):
        pg = steps[idx].get("parallel_group")
        if pg:
            grp = [steps[idx]]
            j = idx + 1
            while j < len(steps) and steps[j].get("parallel_group") == pg:
                grp.append(steps[j])
                j += 1
            if len(grp) >= 2:
                lines.append("    Parallel(")
                for gst in grp:
                    lines.append(f"        {_fmt_step(gst)},")
                lines.append("    ),")
                idx = j
                continue
        lines.append(f"    {_fmt_step(steps[idx])},")
        idx += 1
    lines.append("])")
    return "\n".join(lines) + "\n"
