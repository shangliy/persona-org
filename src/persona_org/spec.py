"""Fail-closed declarative spec loader for PERSONA.md, memory.yaml, TEAM.yaml, providers.yaml, and portfolio.json."""

from __future__ import annotations

from dataclasses import dataclass, field
import fnmatch
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any

import yaml


VALID_ROLE_TYPES = frozenset({"builder", "advisor", "referee", "scout", "reviewer", "worker"})
VALID_TOOL_MODES = frozenset({"read_only", "workspace_write", "sandbox_exec"})
VALID_MEMORY_MODES = frozenset({"stateless", "private_persistent"})
VALID_UPDATE_GATES = frozenset({"none", "human_confirm", "kernel_receipt"})
VALID_OUTPUT_FORMATS = frozenset({"json", "markdown_bundle"})
VALID_PROTOCOLS = frozenset(
    {"HANDOFF", "VERDICT", "BLIND_REVIEW", "EVIDENCE_REBUTTAL", "GATE", "TOURNAMENT_JUDGE"}
)
VALID_VALIDATORS = frozenset(
    {"evidence_anchor_required", "epistemic_tags", "prose_anti_slop", "execution_proven"}
)

MAX_PERSONA_BODY_BYTES = 8192

_ANSWER_GUARD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Hardcoded calendar date in generic Persona/Card", re.compile(r"\b202\d-\d{2}-\d{2}\b")),
    ("Hardcoded submission/PR ID in generic Persona/Card", re.compile(r"#\d{3,5}\b")),
    ("Literal OpenAI/Anthropic API key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("Literal GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("Literal Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("Literal private key block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)

_PROSE_SLOP_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Banned pattern '不是X，而是Y'", re.compile(r"不是[^。\n]{1,25}[，,]?\s*而是")),
    ("Banned pattern '进行+动词'", re.compile(r"进行[\u4e00-\u9fff]{2,4}")),
    ("Stacked em-dashes on one line", re.compile(r"——[^。\n]*——")),
    ("English AI-slop phrase 'delve into'", re.compile(r"\bdelve\s+into\b", re.I)),
    ("English AI-slop cliché 'in conclusion, it is worth noting'", re.compile(r"\bin conclusion,\s+it is worth noting\b", re.I)),
)


def check_answer_guard(text: str) -> list[str]:
    """Return Answer-Guard violations (hardcoded dates, one-off IDs, or literal secrets)."""
    hits: list[str] = []
    for label, pat in _ANSWER_GUARD_PATTERNS:
        if pat.search(text or ""):
            hits.append(label)
    return hits


def lint_prose_anti_slop(text: str) -> list[str]:
    """Deterministic anti-AI-slop prose linter."""
    violations: list[str] = []
    lines = (text or "").splitlines()
    for lineno, line in enumerate(lines, start=1):
        for label, pat in _PROSE_SLOP_PATTERNS:
            if pat.search(line):
                violations.append(f"L{lineno}: {label}")
    non_empty = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
    bold_lines = [ln for ln in non_empty if "**" in ln]
    if len(non_empty) >= 5 and (len(bold_lines) / len(non_empty)) > 0.5:
        violations.append(f"Bold wall: {len(bold_lines)}/{len(non_empty)} lines (>50%) use bold")
    return violations


_PERSONA_REQUIRED_KEYS = frozenset(
    {
        "schema_version",
        "name",
        "description",
        "role_type",
        "model_policy",
        "skills",
        "tools",
        "context_contract",
        "memory_policy",
        "decision_contract",
    }
)
_PERSONA_OPTIONAL_KEYS = frozenset({"cognitive_profile", "budget_policy", "knowledge_mounts", "denied_skills"})
_PERSONA_TOP_KEYS = _PERSONA_REQUIRED_KEYS | _PERSONA_OPTIONAL_KEYS

_TEAM_REQUIRED_KEYS = frozenset(
    {
        "schema_version",
        "name",
        "description",
        "roster",
        "blackboard",
        "protocols",
        "human_gates",
        "circuit_breakers",
        "task_routes",
    }
)
_TEAM_OPTIONAL_KEYS = frozenset({"kernel", "loop_policy", "providers", "gates"})
_TEAM_ALL_KEYS = _TEAM_REQUIRED_KEYS | _TEAM_OPTIONAL_KEYS

_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")

FAMILY_ALIASES: dict[str, str] = {
    "claude": "anthropic",
    "claude-cli": "anthropic",
    "anthropic": "anthropic",
    "codex": "openai",
    "codex-cli": "openai",
    "openai": "openai",
    "gpt": "openai",
    "gemini": "google",
    "gemini-cli": "google",
    "google": "google",
    "vertex": "google",
    "vertex-express": "google",
    "deepseek": "deepseek",
    "openrouter": "openrouter",
    "groq": "groq",
    "together": "together",
    "siliconflow": "siliconflow",
    "ollama": "ollama",
    "vllm": "vllm",
    "litellm": "litellm",
    "subagent": "subagent",
    "dry-run": "dry-run",
    "any": "any",
}


def normalize_family(name: str, *, model: str | None = None) -> str:
    """Normalize provider/model family names so heterogeneity checks catch aliases (e.g. claude == anthropic)."""
    raw = str(name or "").strip().lower()
    if not raw:
        return "unknown"
    if raw in ("openrouter", "litellm", "ollama", "vllm") and model:
        m = model.strip().lower()
        for prefix, fam in (
            ("anthropic/", "anthropic"),
            ("claude", "anthropic"),
            ("openai/", "openai"),
            ("gpt-", "openai"),
            ("o1", "openai"),
            ("o3", "openai"),
            ("o4", "openai"),
            ("google/", "google"),
            ("gemini", "google"),
            ("deepseek", "deepseek"),
            ("qwen", "qwen"),
            ("llama", "meta"),
            ("meta-llama/", "meta"),
            ("mistral", "mistral"),
        ):
            if m.startswith(prefix) or f"/{prefix}" in m:
                return fam
    return FAMILY_ALIASES.get(raw, raw)


def canonical_sha256(obj: Any) -> str:
    raw = json.dumps(
        obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_relative_path_str(
    rel: str,
    *,
    label: str = "path",
    allow_dot: bool = False,
) -> Path:
    """Validate that `rel` is a non-empty relative path with no NUL bytes, drive/root prefix, or `..` traversal."""
    if not isinstance(rel, str):
        raise ValueError(f"{label} must be a string, got {type(rel).__name__}")
    if "\x00" in rel:
        raise ValueError(f"{label} contains NUL byte: {rel!r}")
    cleaned = rel.strip()
    if not cleaned:
        raise ValueError(f"{label} must be a non-empty relative path")
    if cleaned.startswith(("/", "\\")):
        raise ValueError(f"{label} must be relative, got absolute path: {rel!r}")
    raw = Path(cleaned)
    if raw.is_absolute():
        raise ValueError(f"{label} must be relative, got absolute path: {rel!r}")
    for part in raw.parts:
        if part == "..":
            raise ValueError(f"{label} traversal disallowed: {rel!r}")
    if not allow_dot and all(part in ("", ".") for part in raw.parts):
        raise ValueError(f"{label} must reference a subpath inside root, got: {rel!r}")
    return raw


def safe_resolve_under(
    root: Path,
    rel: str,
    *,
    label: str = "path",
    allow_dot: bool = False,
) -> Path:
    """Resolve relative path `rel` strictly inside `root`, rejecting absolute paths, NULs, `..`, and any symlinks."""
    raw = validate_relative_path_str(rel, label=label, allow_dot=allow_dot)
    root_resolved = Path(root).resolve()
    cur = root_resolved
    for part in raw.parts:
        if part in ("", "."):
            continue
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"{label} symlink disallowed: {cur}")
    resolved = (root_resolved / raw).resolve()
    try:
        resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"{label} escapes root {root_resolved}: {rel!r}") from exc
    if not allow_dot and resolved == root_resolved:
        raise ValueError(f"{label} cannot point to root directory itself: {rel!r}")
    return resolved


def glob_matches_relpath(rel_posix: str, pattern: str) -> bool:
    """Match a normalized POSIX relative path against a pathlib-style glob (including `**` matching 0+ dirs)."""
    norm_path = Path(rel_posix).as_posix()
    norm_pat = Path(pattern).as_posix()
    if not norm_path or not norm_pat:
        return False
    p_parts = norm_path.split("/")
    g_parts = norm_pat.split("/")

    memo: dict[tuple[int, int], bool] = {}

    def _match(pi: int, gi: int) -> bool:
        key = (pi, gi)
        if key in memo:
            return memo[key]
        if gi == len(g_parts):
            res = pi == len(p_parts)
        elif g_parts[gi] == "**":
            # '**' matches zero segments OR consumes one segment and stays on '**'
            res = _match(pi, gi + 1) or (pi < len(p_parts) and _match(pi + 1, gi))
        elif pi == len(p_parts):
            res = False
        else:
            res = fnmatch.fnmatchcase(p_parts[pi], g_parts[gi]) and _match(pi + 1, gi + 1)
        memo[key] = res
        return res

    return _match(0, 0) or PurePosixPath(norm_path).match(norm_pat)


def safe_validate_contained_path(
    root: Path,
    path: Path,
    *,
    label: str = "path",
    allow_root: bool = False,
) -> Path:
    """Validate that an existing or target Path stays strictly inside `root` without `..` or symlink traversal."""
    root_raw = Path(root)
    root_resolved = root_raw.resolve()
    p = Path(path)
    if "\x00" in str(p):
        raise ValueError(f"{label} contains NUL byte: {path!r}")
    if not p.is_absolute():
        return safe_resolve_under(root_resolved, str(p), label=label, allow_dot=allow_root)
    rel: Path | None = None
    for base in (root_resolved, root_raw):
        try:
            rel = p.relative_to(base)
            break
        except ValueError:
            continue
    if rel is None:
        raise ValueError(f"{label} escapes root {root_resolved}: {path}")
    if not rel.parts or all(part in ("", ".") for part in rel.parts):
        if allow_root:
            return root_resolved
        raise ValueError(f"{label} cannot point to root directory itself: {path}")
    return safe_resolve_under(root_resolved, str(rel), label=label, allow_dot=allow_root)


@dataclass(frozen=True)
class PersonaSpec:
    name: str
    description: str
    role_type: str
    model_policy: dict[str, Any]
    skills: tuple[str, ...]
    tools: dict[str, Any]
    context_contract: dict[str, Any]
    memory_policy: dict[str, Any]
    decision_contract: dict[str, Any]
    body_markdown: str
    source_path: Path
    sha256: str
    schema_version: int = 1
    cognitive_profile: dict[str, Any] = field(default_factory=dict)
    budget_policy: dict[str, Any] = field(default_factory=dict)
    knowledge_mounts: tuple[dict[str, Any], ...] = ()
    denied_skills: tuple[str, ...] = ()


@dataclass(frozen=True)
class TeamSpec:
    name: str
    description: str
    kernel: str
    roster: tuple[str, ...]
    blackboard: dict[str, Any]
    protocols: dict[str, Any]
    human_gates: dict[str, Any]
    circuit_breakers: dict[str, Any]
    task_routes: dict[str, dict[str, Any]]
    loop_policy: dict[str, Any]
    providers: dict[str, Any]
    source_path: Path
    sha256: str
    gates: dict[str, dict[str, Any]] = field(default_factory=dict)


def _parse_frontmatter(path: Path) -> tuple[dict[str, Any], str]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or indirect persona file: {path}")
    raw = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.S)
    if not m:
        raise ValueError(f"Missing YAML frontmatter delimited by --- in {path}")
    data = yaml.safe_load(m.group(1))
    if not isinstance(data, dict):
        raise ValueError(f"Frontmatter must be a YAML mapping in {path}")
    return data, m.group(2).strip()


def load_memory_file(
    path: Path, *, expected_persona: str | None = None, max_entries: int | None = None
) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or indirect memory file: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError(f"Invalid memory.yaml schema in {path}")
    persona = str(data.get("persona") or "").strip()
    if not persona or (expected_persona and persona != expected_persona):
        raise ValueError(f"Memory persona mismatch in {path}: {persona!r} != {expected_persona!r}")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise ValueError(f"Memory entries must be a list in {path}")
    if max_entries is not None and len(entries) > max_entries:
        raise ValueError(f"Memory file {path} exceeds max_entries ({len(entries)} > {max_entries})")
    seen_ids: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"Each memory entry must be a mapping in {path}")
        eid = str(entry.get("id") or "").strip()
        if not eid or eid in seen_ids:
            raise ValueError(f"Missing or duplicate memory entry id in {path}: {eid!r}")
        seen_ids.add(eid)
        if not str(entry.get("rule") or "").strip():
            raise ValueError(f"Memory entry {eid} missing rule in {path}")
        vw = entry.get("valid_when")
        if not isinstance(vw, dict) or not vw:
            raise ValueError(f"Memory entry {eid} missing non-empty valid_when in {path}")
        if not str(entry.get("invalidated_if") or "").strip():
            raise ValueError(f"Memory entry {eid} missing invalidated_if anti-rot trigger in {path}")
        if entry.get("status") not in ("active", "superseded", "expired"):
            raise ValueError(f"Memory entry {eid} has invalid status: {entry.get('status')!r}")
    return data


def load_persona(
    path: Path,
    *,
    workspace_root: Path | None = None,
    strict_skills: bool = False,
) -> PersonaSpec:
    root = (workspace_root or path.parent.parent.parent).resolve()
    fm, body = _parse_frontmatter(path)
    unknown = set(fm) - _PERSONA_TOP_KEYS
    missing = _PERSONA_REQUIRED_KEYS - set(fm)
    if unknown:
        raise ValueError(f"Unknown keys in {path}: {sorted(unknown)}")
    if missing:
        raise ValueError(f"Missing required keys in {path}: {sorted(missing)}")
    schema_ver = fm["schema_version"]
    if schema_ver not in (1, 2):
        raise ValueError(f"Unsupported persona schema_version in {path}: {schema_ver!r} (supported: 1, 2)")

    name = str(fm["name"]).strip()
    if not _NAME_RE.fullmatch(name):
        raise ValueError(f"Invalid persona name in {path}: {name!r}")
    role_type = str(fm["role_type"]).strip()
    if role_type not in VALID_ROLE_TYPES:
        raise ValueError(f"Invalid role_type in {path}: {role_type!r}")
    if not str(fm["description"] or "").strip():
        raise ValueError(f"Empty description in {path}")
    if not body:
        raise ValueError(f"Empty Markdown lens body in {path}")
    body_bytes = len(body.encode("utf-8"))
    if body_bytes > MAX_PERSONA_BODY_BYTES:
        raise ValueError(
            f"Persona {name!r} body exceeds MAX_PERSONA_BODY_BYTES ({body_bytes} > {MAX_PERSONA_BODY_BYTES}); "
            "move mechanically checkable rules into decision_contract.validators instead of prose bloat."
        )
    if schema_ver >= 2:
        ag = check_answer_guard(body)
        if ag:
            raise ValueError(f"Answer-Guard violation in v2 persona {name!r} ({path}): {ag}")

    mp = fm["model_policy"]
    if not isinstance(mp, dict):
        raise ValueError(f"model_policy must be a mapping in {path}")
    families = mp.get("allowed_families")
    if (
        not isinstance(families, list)
        or not families
        or any(not isinstance(f, str) or not _NAME_RE.fullmatch(f.strip().lower()) for f in families)
    ):
        raise ValueError(f"Invalid allowed_families in {path}: {families!r}")
    distinct = mp.get("distinct_family_from")
    if distinct is None:
        distinct = []
    if not isinstance(distinct, list) or any(not isinstance(x, str) for x in distinct):
        raise ValueError(f"distinct_family_from must be a list of persona names in {path}")
    mp_norm = {
        **mp,
        "allowed_families": [str(f).strip().lower() for f in families],
        "distinct_family_from": list(distinct),
    }

    skills = fm["skills"]
    if not isinstance(skills, list) or any(not isinstance(s, str) or not s.strip() for s in skills):
        raise ValueError(f"skills must be a list of skill names in {path}")
    denied_skills_raw = fm.get("denied_skills") or []
    if not isinstance(denied_skills_raw, list) or any(
        not isinstance(s, str) or not s.strip() for s in denied_skills_raw
    ):
        raise ValueError(f"denied_skills must be a list of skill names in {path}")
    overlap_sk = set(skills) & set(denied_skills_raw)
    if overlap_sk:
        raise ValueError(f"Persona {name!r} has overlapping skills and denied_skills: {sorted(overlap_sk)}")
    if strict_skills:
        from .skills_engine import discover_skills
        avail_skills = discover_skills(root)
        for sk in skills:
            if sk not in avail_skills and not (root / "skills" / sk / "SKILL.md").is_file():
                raise ValueError(f"Referenced skill not found for {name}: {sk!r}")

    tools = fm["tools"]
    if not isinstance(tools, dict) or tools.get("mode") not in VALID_TOOL_MODES:
        raise ValueError(f"Invalid tools.mode in {path}")
    allow_t = tools.get("allow")
    deny_t = tools.get("deny")
    if not isinstance(allow_t, list) or not isinstance(deny_t, list):
        raise ValueError(f"tools.allow and tools.deny must be lists in {path}")
    if set(allow_t) & set(deny_t):
        raise ValueError(f"Overlapping tools.allow and tools.deny in {path}")
    if tools["mode"] == "read_only" and ({"write_file", "edit_file"} & set(allow_t)):
        raise ValueError(f"read_only persona {name} cannot allow write/edit tools")

    cc = fm["context_contract"]
    if not isinstance(cc, dict):
        raise ValueError(f"context_contract must be a mapping in {path}")
    reads = cc.get("reads_public")
    forbids = cc.get("forbids")
    if not isinstance(reads, list) or not isinstance(forbids, list):
        raise ValueError(f"reads_public and forbids must be lists in {path}")
    overlap = set(reads) & set(forbids)
    if overlap:
        raise ValueError(f"reads_public and forbids overlap in {path}: {sorted(overlap)}")
    if type(cc.get("anonymize_sources")) is not bool:
        raise ValueError(f"anonymize_sources must be boolean in {path}")
    max_tok = cc.get("max_input_tokens")
    if type(max_tok) is not int or max_tok < 1000:
        raise ValueError(f"max_input_tokens must be int >= 1000 in {path}")

    mem = fm["memory_policy"]
    if not isinstance(mem, dict) or mem.get("mode") not in VALID_MEMORY_MODES:
        raise ValueError(f"Invalid memory_policy.mode in {path}")
    if mem.get("update_gate") not in VALID_UPDATE_GATES:
        raise ValueError(f"Invalid memory_policy.update_gate in {path}")
    if type(mem.get("max_entries")) is not int or mem["max_entries"] < 0:
        raise ValueError(f"Invalid memory_policy.max_entries in {path}")
    if not isinstance(mem.get("can_write_public"), list):
        raise ValueError(f"memory_policy.can_write_public must be a list in {path}")
    if mem["mode"] == "private_persistent":
        pf = mem.get("private_file")
        if not isinstance(pf, str) or not pf.strip():
            raise ValueError(f"private_persistent persona {name} requires memory_policy.private_file")
        load_memory_file(root / pf, expected_persona=name, max_entries=mem["max_entries"])
    elif mem.get("private_file") is not None:
        raise ValueError(f"stateless persona {name} must set memory_policy.private_file: null")

    dc = fm["decision_contract"]
    if not isinstance(dc, dict) or dc.get("output_format") not in VALID_OUTPUT_FORMATS:
        raise ValueError(f"Invalid decision_contract.output_format in {path}")
    if not isinstance(dc.get("verdicts"), list) or not dc["verdicts"]:
        raise ValueError(f"decision_contract.verdicts must be a non-empty list in {path}")
    if not isinstance(dc.get("required_fields"), list) or not dc["required_fields"]:
        raise ValueError(f"decision_contract.required_fields must be a non-empty list in {path}")
    if type(dc.get("veto_power")) is not bool:
        raise ValueError(f"decision_contract.veto_power must be boolean in {path}")
    vals = dc.get("validators") or []
    if not isinstance(vals, list) or any(v not in VALID_VALIDATORS for v in vals):
        raise ValueError(
            f"Invalid decision_contract.validators in {path}: {vals!r} (valid: {sorted(VALID_VALIDATORS)})"
        )
    dc_norm = {**dc, "validators": list(vals)}

    # Optional v2 fields: cognitive_profile, budget_policy, knowledge_mounts
    cog_raw = fm.get("cognitive_profile") or {}
    if not isinstance(cog_raw, dict):
        raise ValueError(f"cognitive_profile must be a mapping in {path}")
    cog_norm: dict[str, Any] = {}
    if cog_raw:
        cog_norm = {
            "objective": str(cog_raw.get("objective") or "").strip(),
            "error_aversion": str(cog_raw.get("error_aversion") or "").strip(),
            "forbidden_behaviors": [
                str(x).strip() for x in (cog_raw.get("forbidden_behaviors") or []) if str(x).strip()
            ],
        }

    bp_raw = fm.get("budget_policy") or {}
    if not isinstance(bp_raw, dict):
        raise ValueError(f"budget_policy must be a mapping in {path}")
    bp_norm: dict[str, Any] = {}
    if bp_raw:
        if "max_cost_per_step_usd" in bp_raw:
            mc = float(bp_raw["max_cost_per_step_usd"])
            if mc < 0:
                raise ValueError(f"budget_policy.max_cost_per_step_usd must be >= 0 in {path}")
            bp_norm["max_cost_per_step_usd"] = mc
        if "max_output_tokens" in bp_raw:
            mot = int(bp_raw["max_output_tokens"])
            if mot < 100:
                raise ValueError(f"budget_policy.max_output_tokens must be >= 100 in {path}")
            bp_norm["max_output_tokens"] = mot
        if "timeout_sec" in bp_raw:
            ts = int(bp_raw["timeout_sec"])
            if ts < 5:
                raise ValueError(f"budget_policy.timeout_sec must be >= 5 in {path}")
            bp_norm["timeout_sec"] = ts

    km_raw = fm.get("knowledge_mounts") or []
    if not isinstance(km_raw, list):
        raise ValueError(f"knowledge_mounts must be a list in {path}")
    km_norm: list[dict[str, Any]] = []
    for item in km_raw:
        if not isinstance(item, dict) or not str(item.get("path") or "").strip():
            raise ValueError(f"Each knowledge_mounts entry must be a mapping with `path` in {path}")
        if item.get("read_only", True) is not True:
            raise ValueError(f"knowledge_mounts must be read_only: true in {path}")
        km_norm.append(
            {
                "path": str(item["path"]).strip(),
                "tags": [str(t).strip() for t in (item.get("tags") or []) if str(t).strip()],
                "read_only": True,
                "max_cards": int(item.get("max_cards") or 4),
            }
        )

    return PersonaSpec(
        name=name,
        description=str(fm["description"]).strip(),
        role_type=role_type,
        model_policy=mp_norm,
        skills=tuple(skills),
        tools=tools,
        context_contract=cc,
        memory_policy=mem,
        decision_contract=dc_norm,
        body_markdown=body,
        source_path=path.resolve(),
        sha256=file_sha256(path),
        schema_version=int(schema_ver),
        cognitive_profile=cog_norm,
        budget_policy=bp_norm,
        knowledge_mounts=tuple(km_norm),
        denied_skills=tuple(str(s).strip() for s in denied_skills_raw),
    )


def _extract_declared_slot_names(public_slots: Any) -> set[str]:
    if isinstance(public_slots, list):
        if any(not isinstance(x, str) or not x.strip() for x in public_slots):
            raise ValueError("blackboard.public_slots list must contain non-empty slot names")
        return set(public_slots)
    if isinstance(public_slots, dict):
        if not public_slots:
            raise ValueError("blackboard.public_slots mapping cannot be empty")
        return set(public_slots.keys())
    raise ValueError("blackboard.public_slots must be a list of slot names or a mapping of slot definitions")


def load_team(
    path: Path, *, personas: dict[str, PersonaSpec] | None = None
) -> TeamSpec:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or indirect TEAM.yaml: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"TEAM.yaml must be a YAML mapping: {path}")
    unknown = set(data) - _TEAM_ALL_KEYS
    missing = _TEAM_REQUIRED_KEYS - set(data)
    if unknown:
        raise ValueError(f"Unknown keys in {path}: {sorted(unknown)}")
    if missing:
        raise ValueError(f"Missing required keys in {path}: {sorted(missing)}")
    if data["schema_version"] != 1:
        raise ValueError(f"Unsupported TEAM.yaml schema_version: {data['schema_version']!r}")

    roster = data["roster"]
    if not isinstance(roster, list) or not roster or len(set(roster)) != len(roster):
        raise ValueError(f"TEAM.yaml roster must be a non-empty unique list in {path}")

    protos = data["protocols"]
    if not isinstance(protos, dict) or protos.get("free_form_debate") is not False:
        raise ValueError("TEAM.yaml must set protocols.free_form_debate: false")
    allowed = protos.get("allowed")
    if not isinstance(allowed, list) or not set(allowed).issubset(VALID_PROTOCOLS):
        raise ValueError(f"Invalid protocols.allowed in {path}: {allowed!r}")

    bb = data["blackboard"]
    if not isinstance(bb, dict):
        raise ValueError(f"Invalid blackboard section in {path}")
    slots = _extract_declared_slot_names(bb.get("public_slots"))
    pub_slots_raw = bb.get("public_slots")
    if isinstance(pub_slots_raw, dict):
        for sname, scfg in pub_slots_raw.items():
            if not isinstance(scfg, dict):
                continue
            if "blind_hidden" in scfg and type(scfg["blind_hidden"]) is not bool:
                raise ValueError(f"Slot {sname!r} blind_hidden must be a strict bool in {path}")
            if "accepts_handoff" in scfg:
                ah = scfg["accepts_handoff"]
                if not isinstance(ah, list) or any(
                    not isinstance(x, str) or (x != "*" and not _NAME_RE.fullmatch(x.strip()))
                    for x in ah
                ):
                    raise ValueError(
                        f"Slot {sname!r} accepts_handoff must be a list of project slugs or '*' in {path}: {ah!r}"
                    )
                if ah and (sname == "decisions" or scfg.get("builtin") or scfg.get("blind_hidden")):
                    raise ValueError(
                        f"Slot {sname!r} cannot enable accepts_handoff on decisions/builtin/blind_hidden slot in {path}"
                    )

    gates_raw = data.get("gates") or {}
    if not isinstance(gates_raw, dict):
        raise ValueError(f"TEAM.yaml gates must be a mapping in {path}")
    if gates_raw:
        from .gate import GateSpec
        for gname, gspec in gates_raw.items():
            if not isinstance(gname, str) or not _NAME_RE.fullmatch(gname) or not isinstance(gspec, dict):
                raise ValueError(f"Invalid gate definition {gname!r} in {path}")
            GateSpec.from_dict(gname, gspec)

    routes = data["task_routes"]
    if not isinstance(routes, dict) or not routes:
        raise ValueError(f"TEAM.yaml task_routes must be non-empty in {path}")
    for rname, rspec in routes.items():
        if not isinstance(rspec, dict) or not isinstance(rspec.get("steps"), list) or not rspec["steps"]:
            raise ValueError(f"Invalid task route {rname!r} in {path}")
        if "retrospect" in rspec and (rspec["retrospect"] is not True or "sequence" not in rspec):
            raise ValueError("Retrospect requires a Sequence with retrospect: true")
        if "sequence" in rspec:
            phases = rspec["sequence"]
            if not isinstance(phases, list) or not phases:
                raise ValueError(f"Empty sequence in {rname!r}")
            start = 0
            for phase in phases:
                end = phase.get("end") if isinstance(phase, dict) else None
                if type(end) is not int or not start < end <= len(rspec["steps"]):
                    raise ValueError(f"Invalid sequence boundary in {rname!r}")
                exits = phase.get("stop_on")
                limit = phase.get("max_rounds")
                minimum = phase.get("min_rounds", 1)
                if (type(limit) is not int or type(minimum) is not int or not 1 <= minimum <= limit
                        or not isinstance(exits, list)
                        or not all(isinstance(v, str) and v for v in exits) or (limit > 1 and not exits)):
                    raise ValueError(f"Invalid sequence loop in {rname!r}")
                start = end
            if start != len(rspec["steps"]):
                raise ValueError(f"Incomplete sequence in {rname!r}")
        par_actors: dict[str, set[str]] = {}
        par_gate_out: dict[str, set[str]] = {}
        for step in rspec["steps"]:
            if not isinstance(step, dict):
                raise ValueError(f"Invalid step in route {rname!r}")
            pg = step.get("parallel_group")
            if step.get("protocol") == "GATE" or step.get("gate"):
                gref = step.get("gate")
                if gref not in gates_raw:
                    raise ValueError(f"Route {rname!r} references unknown gate {gref!r}")
                if pg:
                    actor = f"gate:{gref}"
                    seen = par_actors.setdefault(str(pg), set())
                    if actor in seen:
                        raise ValueError(
                            f"Route {rname!r} parallel_group {pg!r} has duplicate actor {actor!r}"
                        )
                    seen.add(actor)
                    oslot = str(gates_raw[gref].get("output_slot") or "").strip()
                    if oslot:
                        gseen = par_gate_out.setdefault(str(pg), set())
                        if oslot in gseen:
                            raise ValueError(
                                f"Route {rname!r} parallel_group {pg!r} has overlapping gate output_slot {oslot!r}"
                            )
                        gseen.add(oslot)
                continue
            if step.get("persona") not in roster:
                raise ValueError(f"Route {rname!r} references unknown persona {step.get('persona')!r}")
            if step.get("protocol") not in allowed:
                raise ValueError(f"Route {rname!r} uses disallowed protocol {step.get('protocol')!r}")
            if pg:
                actor = str(step["persona"])
                seen = par_actors.setdefault(str(pg), set())
                if actor in seen:
                    raise ValueError(
                        f"Route {rname!r} parallel_group {pg!r} has duplicate actor {actor!r}"
                    )
                seen.add(actor)
            if personas is not None and step.get("protocol") == "TOURNAMENT_JUDGE":
                p_obj = personas.get(str(step["persona"]))
                if p_obj is not None and not p_obj.context_contract.get("anonymize_sources"):
                    raise ValueError(
                        f"Route {rname!r} assigns non-blind persona {p_obj.name!r} to TOURNAMENT_JUDGE"
                    )

    cb = data["circuit_breakers"]
    if not isinstance(cb, dict) or cb.get("on_trip_persona") not in roster:
        raise ValueError(f"Invalid circuit_breakers in {path}")
    if type(cb.get("max_rejected_rounds")) is not int or cb["max_rejected_rounds"] < 1:
        raise ValueError("circuit_breakers.max_rejected_rounds must be >= 1")

    if personas is not None:
        if isinstance(pub_slots_raw, dict):
            blind_names = {
                pname
                for pname in roster
                if pname in personas and personas[pname].context_contract.get("anonymize_sources")
            }
            for sname, scfg in pub_slots_raw.items():
                if not isinstance(scfg, dict) or not scfg.get("accepts_handoff"):
                    continue
                s_path = str(scfg.get("path") or "").strip()
                norm_s = Path(s_path).as_posix() if s_path else ""
                state_dir = str(bb.get("state_dirname") or ".team").strip() or ".team"
                state_pfx = Path(state_dir).as_posix().rstrip("/")
                if norm_s and (norm_s == state_pfx or norm_s.startswith(state_pfx + "/")):
                    raise ValueError(
                        f"Slot {sname!r} enables accepts_handoff on internal state path {s_path!r} in {path}"
                    )
                if norm_s:
                    for oname, ocfg in pub_slots_raw.items():
                        if oname == sname or not isinstance(ocfg, dict):
                            continue
                        opaths = [Path(str(ocfg["path"])).as_posix()] if ocfg.get("path") else []
                        for fb in ocfg.get("fallback_paths") or ():
                            if fb:
                                opaths.append(Path(str(fb)).as_posix())
                        if norm_s in opaths:
                            raise ValueError(
                                f"Slot {sname!r} enables accepts_handoff but aliases path {norm_s!r} of slot {oname!r} in {path}"
                            )
                        oglob = str(ocfg.get("glob") or "").strip()
                        if oglob and glob_matches_relpath(norm_s, oglob):
                            raise ValueError(
                                f"Slot {sname!r} enables accepts_handoff but matches glob {oglob!r} of slot {oname!r} in {path}"
                            )
                for bp in sorted(blind_names):
                    if sname in personas[bp].context_contract.get("reads_public", ()):
                        raise ValueError(
                            f"Slot {sname!r} enables accepts_handoff but is readable by blind persona {bp!r} in {path}"
                        )
                for gname, gcfg in gates_raw.items():
                    if gcfg.get("output_slot") == sname or gcfg.get("require_diff_changed_slot") == sname:
                        raise ValueError(
                            f"Slot {sname!r} enables accepts_handoff but is owned by gate {gname!r} in {path}"
                        )
                    af = str(gcfg.get("audit_file") or "").strip()
                    if norm_s and af and Path(af).as_posix() == norm_s:
                        raise ValueError(
                            f"Slot {sname!r} enables accepts_handoff but aliases audit_file of gate {gname!r} in {path}"
                        )
        for pname in roster:
            if pname not in personas:
                raise ValueError(f"Roster persona {pname!r} missing from personas/")
            p = personas[pname]
            bad_slots = set(p.context_contract["reads_public"]) - slots
            if bad_slots:
                raise ValueError(f"Persona {pname!r} reads undeclared public slots: {sorted(bad_slots)}")
            for dep in p.model_policy["distinct_family_from"]:
                if dep not in roster:
                    raise ValueError(f"Persona {pname!r} distinct_family_from unknown persona {dep!r}")
            fams = p.model_policy["allowed_families"]
            norm_fams = {normalize_family(f) for f in fams}
            if p.model_policy["distinct_family_from"] and "any" not in norm_fams and len(norm_fams) < 2:
                raise ValueError(
                    f"Persona {pname!r} requires distinct_family_from but allows <2 distinct model families"
                )

    return TeamSpec(
        name=str(data["name"]).strip(),
        description=str(data["description"]).strip(),
        kernel=str(data.get("kernel") or "default").strip(),
        roster=tuple(roster),
        blackboard=bb,
        protocols=protos,
        human_gates=data["human_gates"],
        circuit_breakers=cb,
        task_routes=routes,
        loop_policy=dict(data.get("loop_policy") or {}),
        providers=dict(data.get("providers") or {}),
        source_path=path.resolve(),
        sha256=file_sha256(path),
        gates=dict(gates_raw),
    )


def load_portfolio(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or indirect portfolio.json: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError(f"Invalid portfolio.json schema: {path}")
    return data


def load_providers_config(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or indirect providers config: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return {"schema_version": 1, "providers": {}, "persona_bindings": {}}
    if not isinstance(raw, dict):
        raise ValueError(f"providers.yaml must be a YAML mapping: {path}")
    return raw


def discover_teams(workspace_root: Path) -> list[str]:
    tdir = workspace_root / "teams"
    if not tdir.is_dir():
        return []
    return sorted(p.parent.name for p in tdir.glob("*/TEAM.yaml"))


def validate_organization(
    workspace_root: Path,
    *,
    team_name: str | None = None,
    strict_skills: bool = False,
    require_portfolio: bool = False,
) -> dict[str, Any]:
    """Fail-closed validation of personas/*/PERSONA.md, memory.yaml, TEAM.yaml, and optional portfolio.json."""
    root = Path(workspace_root).resolve()
    portfolio_path = root / "portfolio.json"
    portfolio: dict[str, Any] | None = None
    if portfolio_path.exists() or portfolio_path.is_symlink():
        portfolio = load_portfolio(portfolio_path)
    elif require_portfolio:
        raise ValueError(f"Missing required portfolio.json in {root}")

    personas_dir = root / "personas"
    if not personas_dir.is_dir():
        raise ValueError(f"Missing personas directory: {personas_dir}")
    personas: dict[str, PersonaSpec] = {}
    for pfile in sorted(personas_dir.glob("*/PERSONA.md")):
        spec = load_persona(pfile, workspace_root=root, strict_skills=strict_skills)
        if spec.name in personas:
            raise ValueError(f"Duplicate persona name: {spec.name}")
        personas[spec.name] = spec

    chosen_team = team_name
    if not chosen_team:
        teams = discover_teams(root)
        if not teams:
            raise ValueError(f"No teams/*/TEAM.yaml found under {root}")
        chosen_team = teams[0]

    team_path = root / "teams" / chosen_team / "TEAM.yaml"
    team = load_team(team_path, personas=personas)

    out: dict[str, Any] = {
        "status": "valid",
        "workspace_root": str(root),
        "team": team.name,
        "team_sha256": team.sha256,
        "portfolio_sha256": file_sha256(portfolio_path) if portfolio is not None else None,
        "personas": {
            name: {
                "role_type": p.role_type,
                "memory_mode": p.memory_policy["mode"],
                "anonymize_sources": p.context_contract["anonymize_sources"],
                "veto_power": p.decision_contract["veto_power"],
                "sha256": p.sha256,
            }
            for name, p in sorted(personas.items())
            if name in team.roster
        },
        "routes": sorted(team.task_routes.keys()),
    }
    if portfolio is not None and isinstance(portfolio.get("active_studies"), list):
        out["active_studies"] = len(portfolio["active_studies"])
    return out
