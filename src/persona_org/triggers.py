"""Cross-Host Trigger Compiler & Collision-Free Disambiguation (`persona_org.triggers`).

Solves the bare `@team` / `@person` trigger collision problem across 2026 coding-agent hosts
via a 5-layer architecture:
  Layer 1 — Canonical Logical Addressing (`porg:<team>`, `porg:@<person>`) compiled to
            host-native collision-free sigils:
              * Claude Code  : `/porg:<slug>`  (`.claude/commands/porg/<slug>.md`,
                               `disable-model-invocation: true`)
              * Codex CLI    : `$porg-<slug>`  (`.codex/skills/porg-<slug>/SKILL.md`)
              * Cursor       : `/porg-<slug>`  (`.cursor/commands/porg/<slug>.md`,
                               keeping `@` strictly for read-only context attachment)
              * Antigravity  : `/porg-<slug>`  (`.agents/workflows/porg-<slug>.md`)
              * Plain Chat   : `@@<slug>` or `@porg/<slug>`
  Layer 2 — Strict Position-Anchored Lexer (`parse_trigger_prompt`):
            Only triggers at start of prompt / non-code line; strictly ignores fenced code
            blocks, inline backticks, emails, Python decorators, and mid-sentence `@mentions`.
  Layer 3 — Fail-Closed Registry & Collision Linter (`lint_triggers`):
            Refuses silent shadowing when local & global scopes share a slug; warns (or fails
            under `--strict`) on host-reserved bare keywords.
  Layer 4 — Two-Phase Safe Activation:
            Explicit namespaced triggers dispatch deterministically; ambiguous bare `@<team>`
            enters `confirm_required` instead of silently spending USD or editing files.
  Layer 5 — Host Lifecycle Hooks metadata for zero-typing gate triggers.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import re
from typing import Any

import yaml


VALID_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# Reserved host keywords across Cursor (@files/@docs/@rules), Copilot (@workspace/@vscode),
# Claude Code (/help, /compact, /plan, /review), and Codex CLI ($skill, /prompts).
HOST_RESERVED_SLUGS: frozenset[str] = frozenset(
    {
        # Cursor @context surfaces
        "files",
        "file",
        "folders",
        "folder",
        "docs",
        "rules",
        "git",
        "web",
        "codebase",
        "notepads",
        "definitions",
        # VS Code / GitHub Copilot chat participants
        "workspace",
        "vscode",
        "terminal",
        "github",
        # Claude Code built-in slash commands
        "help",
        "compact",
        "plan",
        "clear",
        "init",
        "review",
        "model",
        "cost",
        "status",
        "exit",
        "btw",
        "fork",
        "rewind",
        "mcp",
        "agents",
        "hooks",
        "skills",
        "plugin",
        # Codex CLI built-in surfaces
        "prompts",
        "skill",
        "diff",
        "mention",
        "approvals",
        # Common programming decorator / doc collisions
        "dataclass",
        "property",
        "classmethod",
        "staticmethod",
        "override",
        "param",
        "returns",
        "deprecated",
    }
)

SUPPORTED_HOSTS: tuple[str, ...] = ("claude-code", "codex", "cursor", "antigravity")

# Explicit collision-free namespaced trigger prefixes (must appear at line start).
EXPLICIT_TRIGGER_RE = re.compile(
    r"^(?:@porg[:/]|@@|/porg:|/porg-|\$porg-)"
    r"(?P<target>(?:(?:local|pool):)?[a-zA-Z0-9][a-zA-Z0-9_-]{0,63})"
    r"(?:(?:\s+)(?P<rest>.*))?$",
    re.DOTALL,
)

# Bare @mention at line start (never auto-dispatches; guarded by Layer 4 confirm_required).
BARE_MENTION_RE = re.compile(
    r"^@(?P<slug>[a-zA-Z0-9][a-zA-Z0-9_-]{0,63})(?:(?:\s+)(?P<rest>.*))?$",
    re.DOTALL,
)

PYTHON_DECORATOR_NEXT_LINE_RE = re.compile(r"^\s*(?:@|\s*(?:async\s+)?(?:def|class)\b)")


@dataclass(frozen=True)
class TriggerEntry:
    slug: str
    kind: str  # "team" | "person"
    scope: str  # "local" | "pool"
    canonical_id: str  # "porg:<slug>" | "porg:@<slug>"
    qualified_id: str  # "local:<slug>" | "pool:<slug>"
    source_path: str
    description: str

    def host_bindings(self) -> dict[str, str]:
        return {
            "claude_code": f"/porg:{self.slug}",
            "codex": f"$porg-{self.slug}",
            "cursor": f"/porg-{self.slug}",
            "antigravity": f"/porg-{self.slug}",
            "chat_anchored": f"@@{self.slug}",
            "chat_namespaced": f"@porg/{self.slug}",
        }

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["host_bindings"] = self.host_bindings()
        return d


def _normalize_blueprint_slug(path: Path) -> str:
    name = path.name
    if name.endswith(".org.py"):
        name = name[: -len(".org.py")]
    elif name.endswith(".py"):
        name = name[: -len(".py")]
    return name.strip().lower()


def _extract_blueprint_description(path: Path) -> str:
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines()[:12]:
            line = raw.strip().strip('"').strip("'").strip()
            if line and not line.startswith("#"):
                return line[:160]
    except OSError:
        pass
    return f"persona-org blueprint ({path.name})"


def _extract_person_description(person_yaml: Path) -> tuple[str, str]:
    try:
        data = yaml.safe_load(person_yaml.read_text(encoding="utf-8", errors="replace")) or {}
        if isinstance(data, dict):
            pid = str(data.get("person_id") or person_yaml.parent.name).strip()
            name = str(data.get("display_name") or pid).strip()
            persona = str(data.get("persona") or "agent").strip()
            return pid, f"{name} [{persona}]"
    except Exception:
        pass
    return person_yaml.parent.name, f"persona-org Person ({person_yaml.parent.name})"


def resolve_default_pool_home() -> Path:
    env = os.environ.get("PERSONA_ORG_HOME")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".persona-org"


def discover_triggers(
    workspace: Path | None = None,
    pool_home: Path | None = None,
    *,
    include_people: bool = True,
) -> list[TriggerEntry]:
    """Discover all team blueprints and People across local workspace and global pool."""
    entries: list[TriggerEntry] = []
    ws = workspace.resolve() if workspace else None
    pool = (pool_home or resolve_default_pool_home()).expanduser().resolve()

    def _scan_blueprints(base: Path, scope: str) -> None:
        bp_dir = base / "orgs" / "blueprints"
        if bp_dir.is_dir():
            for p in sorted(bp_dir.glob("*.org.py")):
                slug = _normalize_blueprint_slug(p)
                entries.append(
                    TriggerEntry(
                        slug=slug,
                        kind="team",
                        scope=scope,
                        canonical_id=f"porg:{slug}",
                        qualified_id=f"{scope}:{slug}",
                        source_path=str(p),
                        description=_extract_blueprint_description(p),
                    )
                )
        if scope == "local" and (base / "org.py").is_file():
            p = base / "org.py"
            slug = re.sub(r"[^a-z0-9_-]+", "-", base.name.lower()).strip("-") or "workspace"
            entries.append(
                TriggerEntry(
                    slug=slug,
                    kind="team",
                    scope="local",
                    canonical_id=f"porg:{slug}",
                    qualified_id=f"local:{slug}",
                    source_path=str(p),
                    description=_extract_blueprint_description(p),
                )
            )

    def _scan_people(base: Path, scope: str) -> None:
        p_dir = base / "people"
        if not p_dir.is_dir():
            return
        for py in sorted(p_dir.glob("*/PERSON.yaml")):
            pid, desc = _extract_person_description(py)
            entries.append(
                TriggerEntry(
                    slug=pid,
                    kind="person",
                    scope=scope,
                    canonical_id=f"porg:@{pid}",
                    qualified_id=f"{scope}:{pid}",
                    source_path=str(py),
                    description=desc,
                )
            )

    if ws is not None:
        _scan_blueprints(ws, "local")
        if include_people:
            _scan_people(ws, "local")

    # Avoid double-scanning if workspace IS the pool root.
    if ws is None or pool != ws:
        _scan_blueprints(pool, "pool")
        if include_people:
            _scan_people(pool, "pool")

    return entries


def lint_triggers(entries: list[TriggerEntry], *, strict: bool = False) -> dict[str, Any]:
    """Audit discovered triggers for fail-closed collisions, reserved keywords, and bad slugs."""
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    by_slug: dict[str, list[TriggerEntry]] = {}

    for e in entries:
        by_slug.setdefault(e.slug, []).append(e)
        if not VALID_SLUG_RE.match(e.slug):
            errors.append(
                {
                    "code": "INVALID_SLUG",
                    "slug": e.slug,
                    "scope": e.scope,
                    "message": f"Slug '{e.slug}' must match {VALID_SLUG_RE.pattern} for safe cross-host compilation.",
                }
            )
        if e.slug in HOST_RESERVED_SLUGS:
            item = {
                "code": "HOST_RESERVED_COLLISION",
                "slug": e.slug,
                "scope": e.scope,
                "message": (
                    f"Bare '@{e.slug}' or '/{e.slug}' collides with reserved IDE/host surface. "
                    f"Always invoke via namespaced '/porg:{e.slug}', '$porg-{e.slug}', or '@@{e.slug}'."
                ),
            }
            if strict:
                errors.append(item)
            else:
                warnings.append(item)

    for slug, group in sorted(by_slug.items()):
        if len(group) > 1:
            quals = [g.qualified_id for g in group]
            errors.append(
                {
                    "code": "DUPLICATE_SLUG",
                    "slug": slug,
                    "candidates": [g.to_dict() for g in group],
                    "message": (
                        f"Fail-closed collision: slug '{slug}' is defined {len(group)} times "
                        f"({', '.join(quals)}). Rename one entry or qualify explicitly via "
                        f"'@@{quals[0]}' vs '@@{quals[1]}'."
                    ),
                }
            )

    return {
        "ok": len(errors) == 0,
        "strict": strict,
        "total_triggers": len(entries),
        "teams": sum(1 for e in entries if e.kind == "team"),
        "people": sum(1 for e in entries if e.kind == "person"),
        "errors": errors,
        "warnings": warnings,
    }


def parse_trigger_prompt(
    prompt: str,
    entries: list[TriggerEntry] | None = None,
) -> dict[str, Any]:
    """Layer 2 + Layer 3 + Layer 4 prompt trigger parser & fail-closed resolver.

    Returns a structured dict with `mode`:
      - `"explicit_dispatch"`: unambiguous anchored namespaced trigger matched (`ok=True`).
      - `"collision_blocked"`: ambiguous duplicate slug across scopes (`ok=False`, fail-closed).
      - `"unknown_trigger"`  : explicit namespaced trigger not found in registry (`ok=False`).
      - `"confirm_required"` : bare `@<known_slug>` at prompt start (`ok=False`, safe preview).
      - `"none"`             : normal text / code block / decorator / email (`ok=True`).
    """
    entries = list(entries or [])
    if not prompt or not prompt.strip():
        return {"ok": True, "mode": "none", "trigger": None, "task": ""}

    # Find the first non-empty line, ignoring prompts that begin with a fenced code block
    # or inline backtick span so pasted code never fires a trigger.
    lines = prompt.splitlines()
    first_idx = next((i for i, ln in enumerate(lines) if ln.strip()), None)
    if first_idx is None:
        return {"ok": True, "mode": "none", "trigger": None, "task": ""}

    first_line = lines[first_idx].lstrip()
    trailing_lines = "\n".join(lines[first_idx + 1 :])

    if first_line.startswith("```") or first_line.startswith("`"):
        return {"ok": True, "mode": "none", "trigger": None, "task": prompt.strip()}

    # 1. Explicit namespaced trigger: /porg:<slug>, $porg-<slug>, /porg-<slug>, @@<slug>, @porg/<slug>
    m_exp = EXPLICIT_TRIGGER_RE.match(first_line)
    if m_exp:
        raw_target = m_exp.group("target").lower()
        rest_first = (m_exp.group("rest") or "").strip()
        task_text = "\n".join(part for part in (rest_first, trailing_lines.strip()) if part).strip()

        req_scope: str | None = None
        slug = raw_target
        if ":" in raw_target:
            req_scope, slug = raw_target.split(":", 1)

        matches = [
            e
            for e in entries
            if e.slug == slug and (req_scope is None or e.scope == req_scope)
        ]
        if len(matches) == 1:
            return {
                "ok": True,
                "mode": "explicit_dispatch",
                "trigger": matches[0].to_dict(),
                "task": task_text,
            }
        if len(matches) > 1:
            return {
                "ok": False,
                "mode": "collision_blocked",
                "slug": slug,
                "candidates": [m.to_dict() for m in matches],
                "disambiguate_hints": [f"@@{m.qualified_id}" for m in matches],
                "task": task_text,
                "error": (
                    f"Ambiguous trigger '{raw_target}' matches {len(matches)} entries; "
                    f"qualify explicitly with {' or '.join(f'@@{m.qualified_id}' for m in matches)}."
                ),
            }
        return {
            "ok": False,
            "mode": "unknown_trigger",
            "slug": slug,
            "task": task_text,
            "error": f"No team or person registered for trigger '{raw_target}'.",
        }

    # 2. Bare @mention at start of prompt (Layer 4: NEVER auto-execute; check decorator/email first)
    m_bare = BARE_MENTION_RE.match(first_line)
    if m_bare:
        slug = m_bare.group("slug").lower()
        rest_first = (m_bare.group("rest") or "").strip()
        next_nonempty = next((ln for ln in lines[first_idx + 1 :] if ln.strip()), "")
        # Ignore Python decorators like `@dataclass\nclass Foo:` or `@app.route(...)`
        if not rest_first and next_nonempty and PYTHON_DECORATOR_NEXT_LINE_RE.match(next_nonempty):
            return {"ok": True, "mode": "none", "trigger": None, "task": prompt.strip()}
        if "(" in first_line.split()[0]:
            return {"ok": True, "mode": "none", "trigger": None, "task": prompt.strip()}

        matches = [e for e in entries if e.slug == slug]
        if matches:
            task_text = "\n".join(part for part in (rest_first, trailing_lines.strip()) if part).strip()
            return {
                "ok": False,
                "mode": "confirm_required",
                "requires_confirmation": True,
                "slug": slug,
                "candidates": [m.to_dict() for m in matches],
                "suggested_explicit": [f"@@{m.qualified_id if len(matches) > 1 else m.slug}" for m in matches],
                "task": task_text,
                "message": (
                    f"Bare '@{slug}' is not auto-dispatched to prevent IDE/code collisions. "
                    f"Confirm or re-run with explicit '@@{matches[0].qualified_id if len(matches) > 1 else slug}'."
                ),
            }

    return {"ok": True, "mode": "none", "trigger": None, "task": prompt.strip()}


def _render_host_file(entry: TriggerEntry, host: str) -> tuple[Path, str]:
    """Render a collision-free host-native trigger file (relative path + content)."""
    if entry.kind == "team":
        launch_cmd = (
            f"PERSONA_ORG_HOME=${{PERSONA_ORG_HOME:-$HOME/.persona-org}} "
            f"porg new --from {entry.source_path} --dest ./op-{entry.slug}"
        )
    else:
        launch_cmd = (
            f"PERSONA_ORG_HOME=${{PERSONA_ORG_HOME:-$HOME/.persona-org}} "
            f"porg people show {entry.slug}"
        )

    safe_desc = entry.description.replace('"', "'")
    if host == "claude-code":
        rel = Path(".claude") / "commands" / "porg" / f"{entry.slug}.md"
        content = (
            "---\n"
            f'name: "porg:{entry.slug}"\n'
            f'description: "{safe_desc}"\n'
            "disable-model-invocation: true\n"
            "---\n\n"
            f"# /porg:{entry.slug} ({entry.canonical_id})\n\n"
            f"Explicit human-invoked trigger compiled by `persona-org` (`disable-model-invocation: true` prevents accidental model self-firing).\n\n"
            "```bash\n"
            f"{launch_cmd}\n"
            "```\n"
        )
        return rel, content

    if host == "codex":
        rel = Path(".codex") / "skills" / f"porg-{entry.slug}" / "SKILL.md"
        content = (
            "---\n"
            f"name: porg-{entry.slug}\n"
            f'description: "Explicit persona-org trigger for {entry.canonical_id}: {safe_desc}. Invoke directly via $porg-{entry.slug}."\n'
            "---\n\n"
            f"# $porg-{entry.slug} ({entry.canonical_id})\n\n"
            f"Invoke explicitly in Codex CLI using `$porg-{entry.slug}` to bypass fuzzy description matching.\n\n"
            "```bash\n"
            f"{launch_cmd}\n"
            "```\n"
        )
        return rel, content

    if host == "cursor":
        rel = Path(".cursor") / "commands" / f"porg-{entry.slug}.md"
        content = (
            f"# /porg-{entry.slug} ({entry.canonical_id})\n\n"
            f"{entry.description}\n\n"
            "Compiled as a Cursor `/` action command so `@` remains collision-free for context attachment (`@files`, `@docs`, `@rules`).\n\n"
            "```bash\n"
            f"{launch_cmd}\n"
            "```\n"
        )
        return rel, content

    # antigravity
    rel = Path(".agents") / "workflows" / f"porg-{entry.slug}.md"
    content = (
        "---\n"
        f'description: "{safe_desc}"\n'
        "---\n\n"
        f"# /porg-{entry.slug} ({entry.canonical_id})\n\n"
        "```bash\n"
        f"{launch_cmd}\n"
        "```\n"
    )
    return rel, content


def compile_host_triggers(
    entries: list[TriggerEntry],
    *,
    host: str = "all",
    dest: Path,
    dry_run: bool = False,
    strict: bool = False,
) -> dict[str, Any]:
    """Compile collision-free host-native trigger artifacts after fail-closed lint."""
    lint_res = lint_triggers(entries, strict=strict)
    if not lint_res["ok"]:
        return {
            "ok": False,
            "dry_run": dry_run,
            "lint": lint_res,
            "compiled_files": [],
            "error": "Trigger compilation blocked by fail-closed collision lint.",
        }

    hosts = list(SUPPORTED_HOSTS) if host == "all" else [host]
    for h in hosts:
        if h not in SUPPORTED_HOSTS:
            raise ValueError(f"Unsupported host '{h}'. Choose from: all, {', '.join(SUPPORTED_HOSTS)}")

    compiled: list[dict[str, str]] = []
    dest_root = dest.expanduser().resolve()
    for h in hosts:
        for entry in entries:
            rel, content = _render_host_file(entry, h)
            target = dest_root / rel
            if not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            compiled.append(
                {
                    "host": h,
                    "canonical_id": entry.canonical_id,
                    "sigil": entry.host_bindings()[h.replace("-", "_")],
                    "path": str(target),
                }
            )

    return {
        "ok": True,
        "dry_run": dry_run,
        "hosts": hosts,
        "lint": lint_res,
        "compiled_count": len(compiled),
        "compiled_files": compiled,
    }
