"""Cross-host Skill discovery, Progressive Disclosure routing, and Person-to-Skill graduation engine."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import time
from typing import Any

import yaml

from .spec import PersonaSpec, check_answer_guard

_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_.-]{2,}|[\u4e00-\u9fff]{2,}")


@dataclass(frozen=True)
class SkillDoc:
    name: str
    description: str
    body: str
    source_host: str  # project | org | antigravity | claude-code | codex | custom
    path: Path


def default_org_skills_dir() -> Path:
    base = os.environ.get("PERSONA_ORG_HOME")
    if base:
        return Path(base).expanduser().resolve() / "skills"
    return (Path.home() / ".persona-org" / "skills").expanduser().resolve()


def _find_parent_repo_skills(workspace_root: Path) -> Path | None:
    """Walk upward from workspace_root up to the nearest .git root to find a parent repo's skills/ directory."""
    cur = workspace_root.resolve()
    for parent in cur.parents:
        cand = parent / "skills"
        if cand.is_dir():
            return cand
        if (parent / ".git").exists():
            break
    return None


def skill_search_roots(
    workspace_root: Path | None = None,
    *,
    home_dir: Path | None = None,
    extra_dirs: list[Path] | None = None,
) -> list[tuple[str, Path]]:
    """Return ordered (host_label, skills_dir) pairs from highest to lowest precedence."""
    roots: list[tuple[str, Path]] = []
    if workspace_root is not None:
        ws = Path(workspace_root).resolve()
        roots.append(("project", ws / "skills"))
        parent_sk = _find_parent_repo_skills(ws)
        if parent_sk is not None and parent_sk != (ws / "skills"):
            roots.append(("parent-repo", parent_sk))
    roots.append(("org", default_org_skills_dir()))

    env_dirs = os.environ.get("PERSONA_ORG_SKILL_DIRS")
    if env_dirs:
        for idx, raw in enumerate(env_dirs.split(os.pathsep)):
            if raw.strip():
                roots.append((f"env-{idx}", Path(raw.strip()).expanduser().resolve()))

    for idx, d in enumerate(extra_dirs or ()):
        roots.append((f"custom-{idx}", Path(d).expanduser().resolve()))

    if not env_dirs:
        home = (home_dir or Path.home()).expanduser().resolve()
        roots.append(("antigravity", home / ".agents" / "skills"))
        roots.append(("claude-code", home / ".claude" / "skills"))
        roots.append(("codex", home / ".codex" / "skills"))
    return roots


def parse_skill_markdown(path: Path, *, source_host: str) -> SkillDoc:
    raw = path.read_text(encoding="utf-8", errors="replace")
    name = path.parent.name
    desc = ""
    body = raw.strip()
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.S)
    if m:
        try:
            fm = yaml.safe_load(m.group(1))
            if isinstance(fm, dict):
                if fm.get("name"):
                    name = str(fm["name"]).strip()
                if fm.get("description"):
                    desc = str(fm["description"]).strip()
        except Exception:
            pass
        body = m.group(2).strip()
    if not desc:
        first_line = next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()), name)
        desc = first_line[:160]
    return SkillDoc(
        name=name,
        description=desc,
        body=body,
        source_host=source_host,
        path=path.resolve(),
    )


def discover_skills(
    workspace_root: Path | None = None,
    *,
    home_dir: Path | None = None,
    extra_dirs: list[Path] | None = None,
    exclude_hosts: set[str] | frozenset[str] = frozenset(),
) -> dict[str, SkillDoc]:
    """Discover SKILL.md files across project, parent-repo, org, Antigravity, Claude Code, and Codex (symlinks rejected)."""
    found: dict[str, SkillDoc] = {}
    for host_label, root in skill_search_roots(workspace_root, home_dir=home_dir, extra_dirs=extra_dirs):
        if host_label in exclude_hosts:
            continue
        if root.is_symlink() or not root.is_dir():
            continue
        root_res = root.resolve()
        for sk_file in sorted(root.glob("*/SKILL.md")):
            if sk_file.is_symlink() or sk_file.parent.is_symlink() or not sk_file.is_file():
                continue
            sk_res = sk_file.resolve()
            if root_res not in sk_res.parents:
                continue
            doc = parse_skill_markdown(sk_file, source_host=host_label)
            key = doc.name
            dir_key = sk_file.parent.name
            if key not in found:
                found[key] = doc
            if dir_key != key and dir_key not in found:
                found[dir_key] = doc
    return found


def resolve_effective_skills(
    persona: PersonaSpec,
    *,
    person_skills: tuple[str, ...] | list[str] = (),
    step_skills: tuple[str, ...] | list[str] = (),
) -> tuple[list[str], list[str]]:
    """Compute (effective_skills, forced_skills) = (Persona ∪ Person ∪ Step) \\ Persona.denied_skills."""
    denied = {s.strip() for s in (persona.denied_skills or ()) if s.strip()}
    ordered: list[str] = []
    seen: set[str] = set()
    for src in (persona.skills, person_skills, step_skills):
        for s in src:
            sn = str(s).strip()
            if not sn or sn in denied or sn in seen:
                continue
            seen.add(sn)
            ordered.append(sn)
    forced = [str(s).strip() for s in step_skills if str(s).strip() and str(s).strip() not in denied]
    return ordered, forced


def _is_under_any(path: Path, roots: tuple[Path, ...]) -> bool:
    p_res = path.resolve()
    for r in roots:
        if p_res == r or r in p_res.parents:
            return True
    return False


def select_skills_progressive(
    effective_skill_names: list[str],
    query: str,
    *,
    workspace_root: Path | None = None,
    forced_skills: list[str] | None = None,
    max_expanded: int = 2,
    max_chars_per_skill: int = 2800,
    disallow_under: Path | tuple[Path, ...] | list[Path] | None = None,
    anonymize: bool = False,
    home_dir: Path | None = None,
    extra_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    """Progressive Disclosure: lightweight 1-line catalog for all equipped skills; expand only Top-K relevant bodies."""
    if not effective_skill_names:
        return {"catalog": [], "expanded": [], "missing": [], "blocked": []}

    if isinstance(disallow_under, Path):
        disallow_roots = (disallow_under.resolve(),)
    elif disallow_under:
        disallow_roots = tuple(Path(p).resolve() for p in disallow_under)
    else:
        disallow_roots = ()

    exclude_hosts = frozenset({"project", "parent-repo"}) if anonymize else frozenset()
    available = discover_skills(
        workspace_root,
        home_dir=home_dir,
        extra_dirs=extra_dirs,
        exclude_hosts=exclude_hosts,
    )
    forced_set = set(forced_skills or ())
    q_tokens = {t.lower() for t in _TOKEN_RE.findall(query or "")}

    catalog: list[dict[str, str]] = []
    scored: list[tuple[float, SkillDoc]] = []
    missing: list[str] = []
    blocked: list[str] = []

    for sname in effective_skill_names:
        doc = available.get(sname)
        if doc is None:
            if anonymize:
                all_avail = discover_skills(workspace_root, home_dir=home_dir, extra_dirs=extra_dirs)
                if sname in all_avail:
                    blocked.append(sname)
                    continue
            missing.append(sname)
            continue
        if disallow_roots and _is_under_any(doc.path, disallow_roots):
            blocked.append(sname)
            continue
        if anonymize and check_answer_guard(f"{doc.description}\n{doc.body}"):
            blocked.append(sname)
            continue
        catalog.append(
            {
                "name": doc.name,
                "description": doc.description[:180],
                "source_host": doc.source_host,
                "path": str(doc.path),
            }
        )
        blob = f"{doc.name} {doc.description} {doc.body[:1200]}".lower()
        name_hits = sum(1 for t in q_tokens if t in doc.name.lower() or t in doc.description.lower())
        body_hits = sum(1 for t in q_tokens if t in blob)
        score = name_hits * 3.0 + body_hits * 1.0 + (100.0 if sname in forced_set or doc.name in forced_set else 0.0)
        scored.append((score, doc))

    scored.sort(key=lambda pair: (-pair[0], pair[1].name))
    expanded: list[dict[str, Any]] = []
    limit = max(max_expanded, len(forced_set))
    for sc, doc in scored[:limit]:
        # Expand forced skills always; otherwise expand only if relevant (sc > 0) or only 1 skill total
        if sc <= 0 and len(scored) > 1 and doc.name not in forced_set:
            continue
        body_excerpt = doc.body
        if len(body_excerpt) > max_chars_per_skill:
            body_excerpt = body_excerpt[:max_chars_per_skill].rstrip() + "\n... [truncated]"
        expanded.append(
            {
                "name": doc.name,
                "source_host": doc.source_host,
                "path": str(doc.path),
                "score": round(sc, 2),
                "body": body_excerpt,
            }
        )

    return {
        "catalog": catalog,
        "expanded": expanded,
        "missing": missing,
        "blocked": blocked,
    }


def graduate_cards_to_skill(
    *,
    person_id: str,
    persona_name: str,
    cards: list[Any],
    skill_name: str,
    description: str | None = None,
    dest_root: Path | None = None,
    force: bool = False,
    verified_by: str | None = None,
    require_independent_verifier: bool = False,
) -> dict[str, Any]:
    """Promote Answer-Guard-clean learned Person cards into a reusable organization SKILL.md.

    Prevents self-certification: when `require_independent_verifier=True` (or `verified_by`
    is supplied), `verified_by` must be non-empty and strictly distinct from `person_id`.
    """
    sname = skill_name.strip().lower()
    if not _SKILL_NAME_RE.fullmatch(sname):
        raise ValueError(f"Invalid skill_name {skill_name!r} (expected lowercase slug)")
    if not cards:
        raise ValueError("No eligible cards provided to graduate into a skill")
    verifier = str(verified_by or "").strip()
    if require_independent_verifier and not verifier:
        raise ValueError(
            f"Graduating skill {sname!r} requires an independent `verified_by` distinct from author {person_id!r}"
        )
    if verifier and verifier.lower() == str(person_id or "").strip().lower():
        raise ValueError(
            f"Anti-self-certification violation: author {person_id!r} cannot self-verify skill {sname!r}"
        )

    # Enforce general==True, status=='active', and Answer-Guard across every graduated card
    for c in cards:
        if getattr(c, "status", "active") != "active":
            raise ValueError(f"Card {c.id!r} is not active (status={c.status!r}) and cannot graduate to a shared Skill")
        if not bool(getattr(c, "general", False)):
            raise ValueError(
                f"Card {c.id!r} has general=False (project-specific) and cannot graduate to a shared Skill; "
                "distill into a general card first."
            )
        ag = check_answer_guard(f"{c.title}\n{c.body}")
        if ag:
            raise ValueError(
                f"Card {c.id!r} failed Answer-Guard and cannot graduate to a shared Skill: {ag}"
            )

    root = (dest_root or default_org_skills_dir()).expanduser().resolve()
    target = root / sname / "SKILL.md"
    if target.exists() and not force:
        raise FileExistsError(f"Skill {sname!r} already exists at {target}; pass --force to overwrite")

    all_tags = sorted({t for c in cards for t in (c.tags or ())})
    desc = (description or "").strip() or (
        f"Distilled operational skill graduated from {person_id} ({persona_name}) covering "
        + ", ".join(c.title for c in cards[:3])
    )
    fm = {
        "name": sname,
        "description": desc,
        "graduated_from": person_id,
        "source_persona": persona_name,
        "source_cards": [c.id for c in cards],
        "tags": all_tags,
        "graduated_epoch": int(time.time()),
        **({"verified_by": verifier} if verifier else {}),
    }
    body_lines = [
        f"# Skill: `{sname}`",
        "",
        f"> Graduated from `{person_id}` (`{persona_name}`) based on {len(cards)} verified practice card(s).",
        "",
        "## Core Operational Rules",
        "",
    ]
    for idx, c in enumerate(cards, 1):
        body_lines.append(f"### {idx}. {c.title} (`{c.id}` | +{c.helpful}/-{c.unhelpful})")
        body_lines.append(c.body.strip())
        if getattr(c, "invalidated_if", ""):
            body_lines.append(f"- *Invalidated if:* {c.invalidated_if}")
        body_lines.append("")

    content = (
        "---\n"
        + yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
        + "\n---\n\n"
        + "\n".join(body_lines).strip()
        + "\n"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {
        "status": "graduated",
        "skill_name": sname,
        "skill_path": str(target),
        "graduated_from": person_id,
        "source_cards": [c.id for c in cards],
    }
