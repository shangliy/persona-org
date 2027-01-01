"""Automated Team Builder: role/skill gap analysis, external web skill discovery + supply-chain audit, local memory mining, and org.py materialization."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any, Iterable

import yaml

from .org_dsl import compile_org_source
from .people import PeopleRegistry, default_global_people_dir
from .project import delivery_template, infer_template_for_goal, organization_research
from .skills_engine import default_org_skills_dir, discover_skills
from .spec import canonical_sha256, check_answer_guard

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_SKILLS_FIND_LINE_RE = re.compile(
    r"^\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@([a-z0-9][a-z0-9_-]*)\s+([0-9.,]+[KMBkmb]?)\s+installs?\s*$"
)
_SUSPICIOUS_SKILL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("remote_shell_curl", re.compile(r"\bcurl\s+[^\n]*\|\s*(?:sh|bash|zsh)", re.I)),
    ("remote_shell_wget", re.compile(r"\bwget\s+[^\n]*\|\s*(?:sh|bash|zsh)", re.I)),
    ("base64_exec", re.compile(r"base64\s+-d[^\n]*\|\s*(?:sh|bash|python)", re.I)),
    ("eval_call", re.compile(r"\beval\s*\(", re.I)),
    ("chmod_exec", re.compile(r"\bchmod\s+\+x\b", re.I)),
    ("ssh_key_access", re.compile(r"~/\.ssh|/\.ssh/id_", re.I)),
    ("prompt_injection", re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.I)),
    ("destructive_rm", re.compile(r"\brm\s+-rf\s+/\s", re.I)),
)
_ALLOWED_SKILL_EXTENSIONS = frozenset({".md", ".txt"})

# Offline discovery hints. Installation requires explicit consent and a separate file check.
EXTERNAL_SKILL_CATALOG: tuple[dict[str, str], ...] = (
    {
        "skill_name": "doc-coauthoring",
        "repo": "anthropics/skills",
        "install_spec": "anthropics/skills@doc-coauthoring",
        "url": "https://skills.sh/anthropics/skills/doc-coauthoring",
        "tags": "storytelling documentation executive summary briefing clarity writing",
    },
    {
        "skill_name": "data-storytelling",
        "repo": "wshobson/agents",
        "install_spec": "wshobson/agents@data-storytelling",
        "url": "https://skills.sh/wshobson/agents/data-storytelling",
        "tags": "storytelling data narrative metrics report experiment explain",
    },
    {
        "skill_name": "technical-writing",
        "repo": "riekelt/technical-writer",
        "install_spec": "riekelt/technical-writer@technical-writing",
        "url": "https://skills.sh/riekelt/technical-writer/technical-writing",
        "tags": "storytelling technical writing postmortem design doc readme explainer",
    },
    {
        "skill_name": "documentation-and-adrs",
        "repo": "addyosmani/agent-skills",
        "install_spec": "addyosmani/agent-skills@documentation-and-adrs",
        "url": "https://skills.sh/addyosmani/agent-skills/documentation-and-adrs",
        "tags": "documentation adr architecture decision record writing explain",
    },
    {
        "skill_name": "systematic-debugging",
        "repo": "obra/superpowers",
        "install_spec": "obra/superpowers@systematic-debugging",
        "url": "https://github.com/obra/superpowers",
        "tags": "debugging root-cause bugfix coding engineering rsi",
    },
    {
        "skill_name": "test-driven-development",
        "repo": "obra/superpowers",
        "install_spec": "obra/superpowers@test-driven-development",
        "url": "https://github.com/obra/superpowers",
        "tags": "tdd testing coding verification engineering",
    },
    {
        "skill_name": "verification-before-completion",
        "repo": "obra/superpowers",
        "install_spec": "obra/superpowers@verification-before-completion",
        "url": "https://github.com/obra/superpowers",
        "tags": "verification gate testing evidence engineering rsi",
    },
    {
        "skill_name": "code-review-and-quality",
        "repo": "addyosmani/agent-skills",
        "install_spec": "addyosmani/agent-skills@code-review-and-quality",
        "url": "https://github.com/addyosmani/agent-skills",
        "tags": "review blind audit code quality security",
    },
    {
        "skill_name": "security-and-hardening",
        "repo": "addyosmani/agent-skills",
        "install_spec": "addyosmani/agent-skills@security-and-hardening",
        "url": "https://github.com/addyosmani/agent-skills",
        "tags": "security hardening audit isolation sandbox",
    },
    {
        "skill_name": "spec-driven-development",
        "repo": "addyosmani/agent-skills",
        "install_spec": "addyosmani/agent-skills@spec-driven-development",
        "url": "https://github.com/addyosmani/agent-skills",
        "tags": "architecture spec planning design software",
    },
)


class SkillSecurityError(ValueError):
    """Raised when a candidate external skill fails supply-chain or Answer-Guard security auditing."""


@dataclass(frozen=True)
class RoleRequirement:
    role_id: str
    person_id: str
    display_name: str
    persona_type: str
    write: bool = False
    blind: bool = False
    distinct_from: tuple[str, ...] = ()
    required_skills: tuple[str, ...] = ()
    skill_search_queries: tuple[str, ...] = ()
    memory_queries: tuple[str, ...] = ()
    traits: tuple[str, ...] = ()
    model: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ExternalSkillCandidate:
    skill_name: str
    repo: str
    install_spec: str
    installs_label: str
    url: str
    source: str  # skills.sh | offline_catalog

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MinedMemoryInsight:
    card_id: str
    title: str
    body: str
    kind: str  # lesson | anti_pattern
    tags: tuple[str, ...]
    sources: tuple[str, ...]
    project_origin: str
    score: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TeamBlueprint:
    goal: str
    domain: str
    roles: list[RoleRequirement]
    reused_people: dict[str, str]
    existing_skills: dict[str, list[str]]
    missing_skills: dict[str, list[str]]
    external_candidates: dict[str, list[ExternalSkillCandidate]] = field(default_factory=dict)
    mined_memories: dict[str, list[MinedMemoryInsight]] = field(default_factory=dict)
    org_py: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "domain": self.domain,
            "roles": [r.to_dict() for r in self.roles],
            "reused_people": dict(self.reused_people),
            "existing_skills": dict(self.existing_skills),
            "missing_skills": dict(self.missing_skills),
            "external_candidates": {
                k: [c.to_dict() for c in v] for k, v in self.external_candidates.items()
            },
            "mined_memories": {
                k: [m.to_dict() for m in v] for k, v in self.mined_memories.items()
            },
            "org_py": self.org_py,
        }


def _slugify(text: str, fallback: str = "item") -> str:
    s = _SLUG_RE.sub("-", (text or "").strip().lower()).strip("-")
    return s[:48] or fallback


def _tokenize(text: str) -> set[str]:
    return {tok.lower() for tok in _TOKEN_RE.findall(text or "")}


def _storyteller_role_requirement() -> RoleRequirement:
    return RoleRequirement(
        role_id="storyteller",
        person_id="story_teller",
        display_name="Clarity Storyteller & Executive Briefer",
        persona_type="storyteller",
        write=True,
        blind=False,
        required_skills=("data-storytelling", "doc-coauthoring", "technical-writing"),
        skill_search_queries=("storytelling", "technical writing", "data storytelling"),
        memory_queries=("overnight report", "summary", "explain", "findings", "audit", "tradeoff"),
        traits=(
            "Leads with the honest 3-sentence bottom line before any tables or metrics",
            "Translates dense logs, diffs, and statistical tests into plain causal narratives",
            "Never hides gaps, confounders, or failures behind top-line averages",
            "Grounds every claim in exact file/receipt anchors and ends with 2-3 clear decisions",
        ),
    )


def _infer_domain_roles(
    goal: str,
    *,
    domain: str | None = None,
    include_storyteller: bool = True,
    parallel_builders: bool = False,
) -> tuple[str, list[RoleRequirement]]:
    tmpl, inferred_domain = infer_template_for_goal(goal, domain_hint=domain)
    low = (goal or "").lower()
    if domain:
        resolved_domain = "auto-research" if domain == "autoresearch" else domain
    elif tmpl in {"auto-research", "paper-iteration", "gtm-brand"} or delivery_template(low) or "readme" in low or organization_research(goal):
        resolved_domain = inferred_domain
    elif any(k in low for k in ("rsi", "self-improv", "harness", "swe-bench", "benchmark", "loop", "evolution")):
        resolved_domain = "rsi-benchmark"
    elif tmpl == "research-team" or any(k in low for k in ("paper", "sigir", "icml", "neurips", "acl", "arxiv", "latex")):
        resolved_domain = "research-paper"
    elif tmpl == "gtm-brand" or any(k in low for k in ("gtm", "launch", "marketing", "brand", "positioning")):
        resolved_domain = "gtm-brand"
    elif tmpl == "content-creator" or any(k in low for k in ("video", "youtube", "newsletter", "podcast", "blog", "story")):
        resolved_domain = "content-creator"
    else:
        resolved_domain = inferred_domain or "software-dev"

    roles: list[RoleRequirement] = []
    if resolved_domain == "rsi-benchmark":
        roles.extend(
            [
                RoleRequirement(
                    role_id="scout",
                    person_id="rsi_scout",
                    display_name="Failure-Cluster Discovery Scout",
                    persona_type="scout",
                    required_skills=("systematic-debugging", "verification-before-completion"),
                    skill_search_queries=("debugging", "failure analysis", "benchmark"),
                    memory_queries=("failure", "regression", "timeout", "gate", "blind spot", "negative"),
                    traits=("Diagnoses failure clusters strictly from Dev traces", "Separates confounders from real gains"),
                ),
                RoleRequirement(
                    role_id="architect",
                    person_id="arch_dev",
                    display_name="Principal RSI Systems Architect",
                    persona_type="architect",
                    required_skills=("spec-driven-development", "writing-plans", "api-and-interface-design"),
                    skill_search_queries=("architecture", "spec driven", "design docs"),
                    memory_queries=("architecture", "pivot", "stop-loss", "gate", "contract"),
                    traits=("Enforces fail-closed invariants and stop-loss pivot rules", "Prevents multi-agent bloat"),
                ),
                RoleRequirement(
                    role_id="engineer",
                    person_id="eng_dev",
                    display_name="Systems & Harness Builder",
                    persona_type="engineer",
                    write=True,
                    required_skills=(
                        "systematic-debugging",
                        "test-driven-development",
                        "verification-before-completion",
                        "swe-verified-patching",
                    ),
                    skill_search_queries=("test driven development", "debugging", "verification"),
                    memory_queries=("patch", "pytest", "gate", "timeout", "symlink", "unicode"),
                    traits=("Writes surgical diffs backed by deterministic verification gates",),
                ),
                RoleRequirement(
                    role_id="blind_reviewer",
                    person_id="rev_code",
                    display_name="Cold-Audit Blind Code Reviewer",
                    persona_type="blind_reviewer",
                    blind=True,
                    distinct_from=("engineer",),
                    required_skills=("code-review-and-quality", "security-and-hardening"),
                    skill_search_queries=("code review", "security audit"),
                    memory_queries=("audit", "counterexample", "leakage", "tamper", "bypass"),
                    traits=("Cold-start blind referee requiring runnable counterexamples and file:line anchors",),
                ),
            ]
        )
    elif resolved_domain == "auto-research":
        roles.extend([
            RoleRequirement("research_scientist", "research_scientist", "Experiment lead",
                            "research_scientist", required_skills=("scientific-critical-thinking",)),
            RoleRequirement("phd_student", "auto_researcher", "Experiment operator",
                            "phd_student", write=True, required_skills=("scientific-eval-forensics",)),
            RoleRequirement("pareto_judge", "ml_pareto_judge", "Independent replication judge",
                            "pareto_judge", blind=True, distinct_from=("phd_student",),
                            required_skills=("scientific-eval-forensics",)),
        ])
    elif resolved_domain == "research-paper":
        roles.extend(
            [
                RoleRequirement(
                    role_id="professor",
                    person_id="prof_paper",
                    display_name="Research Advisor & Paper Architect",
                    persona_type="professor",
                    required_skills=("paper-craft", "scientific-critical-thinking"),
                    skill_search_queries=("academic writing", "research methodology"),
                    memory_queries=("paper", "theorem", "baseline", "negative", "claim"),
                    traits=("Guards scientific rigor, novelty, and killer-control baselines",),
                ),
                RoleRequirement(
                    role_id="phd_student",
                    person_id="stu_paper",
                    display_name="Lead Research Builder & Writer",
                    persona_type="phd_student",
                    write=True,
                    required_skills=("paper-craft", "de-ai-polish", "pub-figures", "latex-paper-en"),
                    skill_search_queries=("latex", "scientific writing", "figures"),
                    memory_queries=("experiment", "ablation", "figure", "table", "latex"),
                    traits=("Executes evidence-locked experiments and clean academic prose",),
                ),
                RoleRequirement(
                    role_id="reviewer",
                    person_id="rev_sigir",
                    display_name="Cold Blind Conference Reviewer",
                    persona_type="reviewer",
                    blind=True,
                    distinct_from=("phd_student",),
                    required_skills=("pre-submit-review", "peer-review"),
                    skill_search_queries=("peer review", "paper review"),
                    memory_queries=("reviewer", "scoop", "weakness", "overclaim"),
                    traits=("Adversarial cold-start referee rejecting unsupported claims",),
                ),
            ]
        )
    elif resolved_domain == "gtm-brand":
        roles.extend(
            [
                RoleRequirement(
                    role_id="brand_strategist",
                    person_id="brand_lead",
                    display_name="GTM & Positioning Strategist",
                    persona_type="brand_strategist",
                    required_skills=("doc-coauthoring", "data-storytelling"),
                    skill_search_queries=("positioning", "gtm strategy", "messaging"),
                    memory_queries=("positioning", "launch", "messaging", "audience"),
                    traits=("Sharpens differentiated positioning and measurable launch criteria",),
                ),
                RoleRequirement(
                    role_id="gtm_operator",
                    person_id="gtm_builder",
                    display_name="GTM Content & Launch Operator",
                    persona_type="gtm_operator",
                    write=True,
                    required_skills=("technical-writing", "data-storytelling"),
                    skill_search_queries=("copywriting", "technical writing", "changelog"),
                    memory_queries=("readme", "launch", "demo", "benchmark"),
                    traits=("Turns real verified results into clear launch assets",),
                ),
                RoleRequirement(
                    role_id="skeptical_buyer",
                    person_id="cold_buyer",
                    display_name="Cold Skeptical Technical Buyer",
                    persona_type="skeptical_buyer",
                    blind=True,
                    distinct_from=("gtm_operator",),
                    required_skills=("code-review-and-quality",),
                    skill_search_queries=("critique", "audit"),
                    memory_queries=("hype", "unverified", "claim", "skeptic"),
                    traits=("Challenges vague claims and demands reproducible proof",),
                ),
            ]
        )
    elif resolved_domain == "content-creator":
        roles.extend(
            [
                RoleRequirement(
                    role_id="creative_director",
                    person_id="creative_lead",
                    display_name="Narrative & Editorial Director",
                    persona_type="creative_director",
                    required_skills=("data-storytelling", "doc-coauthoring"),
                    skill_search_queries=("storytelling", "editorial"),
                    memory_queries=("narrative", "audience", "hook", "clarity"),
                    traits=("Shapes crisp story arcs and eliminates filler",),
                ),
                RoleRequirement(
                    role_id="creator_writer",
                    person_id="content_writer",
                    display_name="Technical Content Creator",
                    persona_type="creator_writer",
                    write=True,
                    required_skills=("technical-writing", "data-storytelling"),
                    skill_search_queries=("technical writing", "storytelling"),
                    memory_queries=("explainer", "story", "example", "concise"),
                    traits=("Writes vivid, concrete, human-first explanations",),
                ),
                RoleRequirement(
                    role_id="cold_audience",
                    person_id="rev_reader",
                    display_name="Cold First-Time Reader Critic",
                    persona_type="cold_audience",
                    blind=True,
                    distinct_from=("creator_writer",),
                    required_skills=("technical-writing",),
                    skill_search_queries=("writing review", "editing"),
                    memory_queries=("confusing", "jargon", "boring", "long"),
                    traits=("Flags jargon walls, buried ledes, and unclear jumps",),
                ),
            ]
        )
    else:
        roles.extend(
            [
                RoleRequirement(
                    role_id="architect",
                    person_id="arch_dev",
                    display_name="Principal Software Architect",
                    persona_type="architect",
                    required_skills=("spec-driven-development", "writing-plans", "api-and-interface-design"),
                    skill_search_queries=("architecture", "spec driven", "design docs"),
                    memory_queries=("architecture", "spec", "contract", "interface"),
                    traits=("Designs clean boundaries, contracts, and acceptance tests",),
                ),
                RoleRequirement(
                    role_id="engineer",
                    person_id="eng_dev",
                    display_name="Senior Systems Engineer",
                    persona_type="engineer",
                    write=True,
                    required_skills=(
                        "systematic-debugging",
                        "test-driven-development",
                        "verification-before-completion",
                    ),
                    skill_search_queries=("debugging", "test driven development", "verification"),
                    memory_queries=("bug", "regression", "pytest", "edge case", "refactor"),
                    traits=("Delivers minimal, tested, verified implementations",),
                ),
                RoleRequirement(
                    role_id="blind_reviewer",
                    person_id="rev_code",
                    display_name="Cold-Audit Blind Code Reviewer",
                    persona_type="blind_reviewer",
                    blind=True,
                    distinct_from=("engineer",),
                    required_skills=("code-review-and-quality", "security-and-hardening"),
                    skill_search_queries=("code review", "security"),
                    memory_queries=("security", "audit", "bypass", "crash", "edge case"),
                    traits=("Cold-start blind referee demanding runnable counterexamples",),
                ),
            ]
        )

    if resolved_domain in {"coding-software", "software-dev", "software", "coding"} and organization_research(goal):
        roles.insert(0, RoleRequirement("research_scientist", "research_scientist", "Organization research",
                                        "research_scientist", required_skills=("literature-review",)))
        roles.append(RoleRequirement("qa_scout", "pa_dogfooder", "Independent reproduction",
                                     "qa_scout", required_skills=("verified-engineering-loop",)))

    if parallel_builders:
        primary_builder = next((r for r in roles if r.write and not r.blind), None)
        if primary_builder is not None:
            roles.append(
                RoleRequirement(
                    role_id=f"{primary_builder.role_id}_alt",
                    person_id=f"{primary_builder.person_id}_alt",
                    display_name=f"{primary_builder.display_name} (Cross-Family Peer)",
                    persona_type=primary_builder.persona_type,
                    write=True,
                    blind=False,
                    required_skills=primary_builder.required_skills,
                    skill_search_queries=primary_builder.skill_search_queries,
                    memory_queries=primary_builder.memory_queries,
                    traits=primary_builder.traits + ("Independent cross-family parallel candidate",),
                )
            )

    if include_storyteller and not any(r.role_id == "storyteller" for r in roles):
        roles.append(_storyteller_role_requirement())

    return resolved_domain, roles


def search_external_skills(
    query: str,
    *,
    live_web: bool = False,
    timeout_sec: int = 20,
    max_results: int = 8,
) -> list[ExternalSkillCandidate]:
    """Search external Agent Skills (`skills.sh` via `skills find`) and merge offline catalog matches."""
    found: list[ExternalSkillCandidate] = []
    seen: set[str] = set()

    if live_web and shutil.which("skills"):
        try:
            proc = subprocess.run(
                ["skills", "find", query],
                capture_output=True,
                text=True,
                timeout=timeout_sec,
            )
            cleaned = _ANSI_RE.sub("", (proc.stdout or "") + "\n" + (proc.stderr or ""))
            lines = cleaned.splitlines()
            for idx, line in enumerate(lines):
                m = _SKILLS_FIND_LINE_RE.match(line)
                if not m:
                    continue
                repo, sname, installs = m.group(1), m.group(2), m.group(3)
                url = f"https://skills.sh/{repo}/{sname}"
                if idx + 1 < len(lines) and "https://" in lines[idx + 1]:
                    m_url = re.search(r"(https://\S+)", lines[idx + 1])
                    if m_url:
                        url = m_url.group(1)
                spec = f"{repo}@{sname}"
                if spec not in seen:
                    seen.add(spec)
                    found.append(
                        ExternalSkillCandidate(
                            skill_name=sname,
                            repo=repo,
                            install_spec=spec,
                            installs_label=installs,
                            url=url,
                            source="skills.sh",
                        )
                    )
        except Exception:
            pass

    q_toks = _tokenize(query)
    scored_cat: list[tuple[int, dict[str, str]]] = []
    for entry in EXTERNAL_SKILL_CATALOG:
        hay = _tokenize(f"{entry['skill_name']} {entry['repo']} {entry['tags']}")
        overlap = len(q_toks & hay)
        if overlap > 0 or not q_toks:
            scored_cat.append((overlap, entry))
    scored_cat.sort(key=lambda kv: (-kv[0], kv[1]["skill_name"]))
    for _, entry in scored_cat:
        if entry["install_spec"] in seen:
            continue
        seen.add(entry["install_spec"])
        found.append(
            ExternalSkillCandidate(
                skill_name=entry["skill_name"],
                repo=entry["repo"],
                install_spec=entry["install_spec"],
                installs_label="",
                url=entry["url"],
                source="offline_catalog",
            )
        )

    return found[:max_results]


def audit_skill_directory(skill_dir: Path) -> dict[str, Any]:
    """Fail-closed supply-chain security audit for a candidate skill folder before installation."""
    root = Path(skill_dir)
    if root.is_symlink() or not root.is_dir():
        raise SkillSecurityError(f"Candidate skill path is missing or a symlink: {root}")
    skill_md = root / "SKILL.md"
    if skill_md.is_symlink() or not skill_md.is_file():
        raise SkillSecurityError(f"Candidate skill missing SKILL.md: {root}")

    findings: list[str] = []
    md_files: list[Path] = []
    for fp in sorted(root.rglob("*")):
        if fp.is_symlink():
            findings.append(f"Symlink disallowed inside skill: {fp.relative_to(root)}")
            continue
        if fp.is_dir():
            continue
        rel = str(fp.relative_to(root))
        if fp.suffix.lower() not in _ALLOWED_SKILL_EXTENSIONS:
            findings.append(f"Non-Markdown executable/asset disallowed: {rel}")
            continue
        txt = fp.read_text(encoding="utf-8", errors="replace")
        for label, pat in _SUSPICIOUS_SKILL_PATTERNS:
            m = pat.search(txt)
            if m:
                findings.append(f"Suspicious pattern {label} in {rel}: {m.group(0)!r}")
        md_files.append(fp)

    raw_skill = skill_md.read_text(encoding="utf-8", errors="replace")
    m_fm = re.match(r"^---\n(.*?)\n---\n(.*)$", raw_skill, re.S)
    fm_name = ""
    fm_desc = ""
    if not m_fm:
        findings.append("SKILL.md missing YAML frontmatter (--- ... ---)")
    else:
        try:
            fm = yaml.safe_load(m_fm.group(1))
            if not isinstance(fm, dict):
                findings.append("SKILL.md YAML frontmatter must be a mapping")
            else:
                fm_name = str(fm.get("name") or "").strip()
                fm_desc = str(fm.get("description") or "").strip()
                if not fm_name:
                    findings.append("SKILL.md frontmatter missing non-empty `name`")
                if not fm_desc:
                    findings.append("SKILL.md frontmatter missing non-empty `description`")
        except Exception as exc:
            findings.append(f"SKILL.md invalid YAML frontmatter: {exc}")

    if findings:
        raise SkillSecurityError("Skill security audit failed:\n- " + "\n- ".join(findings))

    return {
        "passed": True,
        "name": fm_name,
        "description": fm_desc,
        "files": [str(f.relative_to(root)) for f in md_files],
    }


def install_audited_skill_from_dir(
    src_dir: Path,
    *,
    skill_name: str | None = None,
    repo_url: str,
    commit_sha: str,
    dest_root: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Audit a local/cloned skill directory and install ONLY pure Markdown files + PROVENANCE.txt."""
    audit = audit_skill_directory(src_dir)
    target_name = _slugify(skill_name or audit["name"])
    root = (dest_root or default_org_skills_dir()).expanduser().resolve()
    dest = root / target_name
    if dest.is_symlink():
        raise SkillSecurityError(f"Refusing symlinked skill destination: {dest}")
    if dest.exists():
        if not force:
            return {
                "status": "already_installed",
                "skill_name": target_name,
                "path": str(dest),
                "audit": audit,
            }
        shutil.rmtree(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for rel in audit["files"]:
        src_fp = Path(src_dir) / rel
        dst_fp = dest / rel
        dst_fp.parent.mkdir(parents=True, exist_ok=True)
        dst_fp.write_text(src_fp.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
    prov = (
        f"skill: {target_name}\n"
        f"repo: {repo_url}\n"
        f"commit: {commit_sha}\n"
        f"audited_at: {datetime.now(timezone.utc).isoformat()}\n"
        f"audit_status: PASSED (pure Markdown only, 0 suspicious patterns)\n"
        f"files: {', '.join(audit['files'])}\n"
    )
    (dest / "PROVENANCE.txt").write_text(prov, encoding="utf-8")
    return {
        "status": "installed",
        "skill_name": target_name,
        "path": str(dest),
        "audit": audit,
    }


def install_audited_skill_from_repo(
    repo_slug: str,
    skill_name: str,
    *,
    dest_root: Path | None = None,
    force: bool = False,
    timeout_sec: int = 60,
) -> dict[str, Any]:
    """Shallow-clone a GitHub skill repo into a scratch dir, locate `<skill_name>/SKILL.md`, audit, and install."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo_slug):
        raise SkillSecurityError(f"Invalid GitHub repo slug: {repo_slug!r}")
    repo_url = f"https://github.com/{repo_slug}.git"
    with tempfile.TemporaryDirectory(prefix="porg_skill_audit_") as td:
        clone_dir = Path(td) / "repo"
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", repo_url, str(clone_dir)],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
        if proc.returncode != 0:
            raise SkillSecurityError(f"Failed to clone {repo_url}: {(proc.stderr or proc.stdout)[-400:]}")
        rev = subprocess.run(
            ["git", "-C", str(clone_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        ).stdout.strip()

        matched_dir: Path | None = None
        for sk_md in sorted(clone_dir.rglob("SKILL.md")):
            if sk_md.parent.name == skill_name:
                matched_dir = sk_md.parent
                break
        if matched_dir is None:
            for sk_md in sorted(clone_dir.rglob("SKILL.md")):
                if sk_md.is_symlink() or not sk_md.is_file():
                    continue
                head = sk_md.read_text(encoding="utf-8", errors="replace")[:400]
                if f"name: {skill_name}" in head or f'name: "{skill_name}"' in head:
                    matched_dir = sk_md.parent
                    break
        if matched_dir is None:
            raise SkillSecurityError(f"Skill {skill_name!r} not found inside {repo_slug}")

        return install_audited_skill_from_dir(
            matched_dir,
            skill_name=skill_name,
            repo_url=f"https://github.com/{repo_slug}",
            commit_sha=rev,
            dest_root=dest_root,
            force=force,
        )


def _iter_memory_documents(
    *,
    memory_roots: Iterable[Path] = (),
    workspace_root: Path | None = None,
    include_global_people: bool = False,
) -> list[tuple[str, str, str, str]]:
    """Collect `(source_label, project_origin, title, body)` tuples from local memory, post-mortems, KB, and git logs."""
    docs: list[tuple[str, str, str, str]] = []
    seen_paths: set[Path] = set()

    def _add_md_file(fp: Path, origin: str) -> None:
        try:
            res = fp.resolve()
        except OSError:
            return
        if res in seen_paths or fp.is_symlink() or not fp.is_file() or res != fp.absolute():
            return
        if fp.stat().st_size > 200_000:
            return
        seen_paths.add(res)
        txt = fp.read_text(encoding="utf-8", errors="replace").strip()
        if not txt:
            return
        # Strip YAML frontmatter if present
        title = fp.stem.replace("-", " ").replace("_", " ").strip()
        body = txt
        m_fm = re.match(r"^---\n(.*?)\n---\n(.*)$", txt, re.S)
        if m_fm:
            try:
                fm = yaml.safe_load(m_fm.group(1))
                if isinstance(fm, dict) and fm.get("title"):
                    title = str(fm["title"]).strip()
            except Exception:
                pass
            body = m_fm.group(2).strip()
        # Split long reports into section chunks for sharper retrieval
        sections = re.split(r"\n(?=#{1,3}\s+)", body)
        if len(sections) <= 1:
            docs.append((fp.name, origin, title, body[:1200]))
        else:
            for idx, sec in enumerate(sections[:12]):
                lines = sec.strip().splitlines()
                if not lines:
                    continue
                sec_title = lines[0].lstrip("#").strip() or f"{title} ({idx + 1})"
                sec_body = "\n".join(lines[1:]).strip() or sec.strip()
                if len(sec_body) >= 40:
                    docs.append((f"{fp.name}#s{idx + 1}", origin, sec_title, sec_body[:900]))

    if include_global_people:
        gdir = default_global_people_dir()
        if gdir.is_dir():
            for card_md in sorted(gdir.glob("*/cards/*.md")):
                _add_md_file(card_md, f"global-person:{card_md.parent.parent.name}")

    candidate_roots: list[Path] = [Path(r).expanduser() for r in memory_roots]
    if workspace_root is not None:
        candidate_roots.append(Path(workspace_root).expanduser())

    report_names = (
        "OVERNIGHT_REPORT.md",
        "PROOF_REPORT.md",
        "PHASE1_PILOT_REPORT.md",
        "GEMINI.md",
        "STORY_BRIEF.md",
    )
    for root in candidate_roots:
        if root.is_symlink() or not root.exists():
            continue
        if root.is_file():
            if root.suffix.lower() == ".md":
                _add_md_file(root, root.parent.name)
            continue
        for rname in report_names:
            direct = root / rname
            if direct.is_file():
                _add_md_file(direct, root.name)
            for sub_r in sorted(root.glob(f"projects/*/{rname}"))[:8]:
                _add_md_file(sub_r, sub_r.parent.name)
        for card_fp in sorted(root.glob("*.md"))[:40]:
            _add_md_file(card_fp, root.name)
        for neg in sorted(root.glob("**/negative_registry.jsonl"))[:2]:
            if neg.is_file() and not neg.is_symlink():
                for idx, line in enumerate(neg.read_text(encoding="utf-8", errors="replace").splitlines()[:25]):
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    title = str(rec.get("mechanism") or rec.get("id") or f"negative-{idx}")
                    body = str(rec.get("failure_mode") or rec.get("lesson") or rec.get("summary") or "")
                    if body:
                        docs.append((f"negative_registry:{idx + 1}", root.name, title, body[:800]))

        # Include relevant commit subjects only from explicitly selected roots.
        if (root / ".git").exists():
            try:
                proc = subprocess.run(
                    ["git", "-C", str(root), "log", "--oneline", "-n", "20"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    fix_lines = [
                        ln.strip()
                        for ln in proc.stdout.splitlines()
                        if any(k in ln.lower() for k in ("fix", "hard", "guard", "audit", "bug", "seal", "gate"))
                    ]
                    if fix_lines:
                        docs.append(
                            (
                                "git-log",
                                root.name,
                                f"Recent verified fixes in {root.name}",
                                "; ".join(fix_lines[:8])[:800],
                            )
                        )
            except Exception:
                pass

    return docs


def _sanitize_memory_for_answer_guard(text: str) -> str:
    """Redact date literals or issue/PR numbers before Answer-Guard check while preserving general engineering lessons."""
    s = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "<date>", text or "")
    s = re.sub(r"#\d{3,}", "<ref>", s)
    s = re.sub(r"\b[a-z0-9][a-z0-9_-]*__[a-z0-9][a-z0-9_-]*-\d+\b", "<task>", s, flags=re.I)
    return s.strip()


def mine_local_memory(
    queries: Iterable[str],
    *,
    memory_roots: Iterable[Path] = (),
    workspace_root: Path | None = None,
    include_global_people: bool = False,
    max_cards: int = 5,
) -> list[MinedMemoryInsight]:
    """Mine relevant, Answer-Guard-clean lessons & anti-patterns from global People cards, post-mortems, KB, and git history."""
    q_tokens: set[str] = set()
    for q in queries:
        q_tokens |= _tokenize(q)

    docs = _iter_memory_documents(
        memory_roots=memory_roots,
        workspace_root=workspace_root,
        include_global_people=include_global_people,
    )
    ranked: list[tuple[float, str, str, str, str]] = []
    for src, origin, title, body in docs:
        doc_tokens = _tokenize(f"{title} {body}")
        if not doc_tokens:
            continue
        overlap = len(q_tokens & doc_tokens) if q_tokens else 1
        if overlap == 0:
            continue
        score = overlap / (1.0 + 0.05 * len(doc_tokens))
        ranked.append((score, src, origin, title, body))

    ranked.sort(key=lambda t: (-t[0], t[3]))
    insights: list[MinedMemoryInsight] = []
    seen_titles: set[str] = set()
    for score, src, origin, title, body in ranked:
        clean_title = _sanitize_memory_for_answer_guard(title)[:100]
        clean_body = _sanitize_memory_for_answer_guard(body)[:800]
        if not clean_title or not clean_body:
            continue
        if check_answer_guard(clean_title) or check_answer_guard(clean_body):
            continue
        norm_t = clean_title.lower()
        if norm_t in seen_titles:
            continue
        seen_titles.add(norm_t)
        kind = (
            "anti_pattern"
            if any(w in (clean_title + " " + clean_body).lower() for w in ("never", "avoid", "fail", "bug", "anti", "leak", "block"))
            else "lesson"
        )
        cid = f"mined-{_slugify(clean_title)[:28]}-{canonical_sha256(clean_title + clean_body)[:6]}"
        tags = tuple(sorted((q_tokens & _tokenize(clean_title + " " + clean_body)))[:5]) or ("mined",)
        insights.append(
            MinedMemoryInsight(
                card_id=cid,
                title=clean_title,
                body=clean_body,
                kind=kind,
                tags=tags,
                sources=(src,),
                project_origin=origin,
                score=round(score, 4),
            )
        )
        if len(insights) >= max_cards:
            break
    return insights


def synthesize_skill_from_memory(
    skill_name: str,
    description: str,
    insights: Iterable[MinedMemoryInsight],
    *,
    dest_root: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Build a reusable, Answer-Guard-clean SKILL.md directly from mined local memory insights."""
    slug = _slugify(skill_name, fallback="mined-skill")
    items = list(insights)
    clean_desc = _sanitize_memory_for_answer_guard(description)
    if check_answer_guard(clean_desc):
        raise SkillSecurityError(f"Skill description failed Answer-Guard: {clean_desc!r}")

    bullets = []
    for it in items:
        prefix = "ANTI-PATTERN" if it.kind == "anti_pattern" else "LESSON"
        bullets.append(f"### [{prefix}] {it.title}\n{it.body}\n*(source: {', '.join(it.sources)})*")
    if not bullets:
        bullets.append("### Core Practice\nVerify assumptions against primary evidence before concluding.")

    content = (
        "---\n"
        f"name: {slug}\n"
        f"description: {json.dumps(clean_desc, ensure_ascii=False)}\n"
        "---\n\n"
        f"# {slug}\n\n"
        f"{clean_desc}\n\n"
        "## Distilled Practices from Previous Memory\n\n"
        + "\n\n".join(bullets)
        + "\n"
    )
    if check_answer_guard(content):
        raise SkillSecurityError(f"Synthesized skill {slug!r} failed Answer-Guard")

    root = (dest_root or default_org_skills_dir()).expanduser().resolve()
    dest = root / slug
    if dest.is_symlink() or any((dest / n).is_symlink() for n in ("SKILL.md", "PROVENANCE.txt")):
        raise SkillSecurityError(f"Refusing symlinked skill destination: {dest}")
    if dest.exists() and not force:
        return {"status": "already_exists", "skill_name": slug, "path": str(dest)}
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "SKILL.md").write_text(content, encoding="utf-8")
    (dest / "PROVENANCE.txt").write_text(
        f"skill: {slug}\n"
        f"source: local_memory_mining\n"
        f"synthesized_at: {datetime.now(timezone.utc).isoformat()}\n"
        f"cards_used: {len(items)}\n",
        encoding="utf-8",
    )
    audit = audit_skill_directory(dest)
    return {"status": "synthesized", "skill_name": slug, "path": str(dest), "audit": audit}


def _render_blueprint_org_py(
    goal: str,
    domain: str,
    roles: list[RoleRequirement],
    reused_people: dict[str, str],
    *,
    budget_usd: float = 25.0,
) -> str:
    proj_id = _slugify(goal, fallback="forged-team")[:36]
    lines = [
        "# Generated by porg people build-team",
        "",
        "project = Project(",
        f"    {goal!r},",
        f"    project_id={proj_id!r},",
        f"    domain={domain!r},",
        f"    budget_usd={float(budget_usd)!r},",
        ")",
        "",
    ]

    org_research = domain in {"coding-software", "software-dev", "software", "coding"} and organization_research(goal)
    var_by_role: dict[str, str] = {}
    for r in roles:
        var = f"p_{_slugify(r.role_id).replace('-', '_')}"
        var_by_role[r.role_id] = var
        kw: list[str] = []
        if org_research and r.role_id == "research_scientist":
            kw.append("role_type='scout'")
        if r.write:
            kw.append("write=True")
        if r.blind:
            kw.append("blind=True")
        if r.distinct_from:
            refs = [var_by_role[d] for d in r.distinct_from if d in var_by_role]
            if refs:
                kw.append(f"distinct_from=[{', '.join(refs)}]")
        if r.blind:
            kw.append("validators=['evidence_anchor_required']")
        if r.required_skills and r.role_id not in reused_people:
            kw.append(f"skills={list(r.required_skills)!r}")
        if r.model:
            kw.append(f"model={r.model!r}")
        kw_s = (", " + ", ".join(kw)) if kw else ""
        if r.role_id in reused_people:
            lines.append(f"{var} = Person.use({reused_people[r.role_id]!r}, Persona.{r.role_id}{kw_s})")
        else:
            lines.append(f"{var} = Person({r.person_id!r}, Persona.{r.role_id}, name={r.display_name!r}{kw_s})")

    lines.append("")
    builders = [r for r in roles if r.write and not r.blind and r.role_id != "storyteller"]
    reviewers = [r for r in roles if r.blind]
    storytellers = [r for r in roles if r.role_id == "storyteller"]
    scouts = [r for r in roles if r.role_id == "scout" or (org_research and r.role_id == "research_scientist")]
    advisors = [r for r in roles if not r.write and not r.blind and r not in scouts and r.role_id != "qa_scout"]

    all_vars = [var_by_role[r.role_id] for r in roles]
    non_blind_vars = [var_by_role[r.role_id] for r in roles if not r.blind]

    lines.append(f"spec_slot = Slot('spec', 'SPEC.md', write=[{', '.join(var_by_role[r.role_id] for r in (advisors or roles[:1]))}], read=[{', '.join(all_vars)}])")
    artifact_slots: list[str] = []
    for idx, b in enumerate(builders):
        bv = var_by_role[b.role_id]
        sname = "artifact_draft" if idx == 0 else f"artifact_draft_{idx + 1}"
        fname = "ARTIFACT.md" if idx == 0 else f"ARTIFACT_{idx + 1}.md"
        lines.append(f"{sname}_slot = Slot({sname!r}, {fname!r}, write=[{bv}], read=[{', '.join(all_vars)}])")
        artifact_slots.append(f"{sname}_slot")
    lines.append(f"notes_slot = Slot('working_notes', 'working_notes.md', write=[{', '.join(non_blind_vars)}], read=[{', '.join(non_blind_vars)}], blind_hidden=True)")
    if storytellers:
        sv = var_by_role[storytellers[0].role_id]
        lines.append(f"story_slot = Slot('story_brief', 'STORY_BRIEF.md', write=[{sv}], read=[{', '.join(non_blind_vars)}], blind_hidden=True)")

    lines.append("")
    steps: list[str] = []
    if scouts:
        scv = var_by_role[scouts[0].role_id]
        steps.append(f"        {scv}.handoff(reads=[spec_slot, 'decisions']),")
    if advisors:
        adv = var_by_role[advisors[0].role_id]
        steps.append(f"        {adv}.verdict(reads=[spec_slot, {', '.join(artifact_slots) + ', ' if artifact_slots else ''}notes_slot, 'decisions']),")
    if len(builders) >= 2:
        par_calls = [
            f"{var_by_role[b.role_id]}.evidence_rebuttal(reads=[spec_slot, notes_slot, 'decisions'], must_modify=[{artifact_slots[i]}])"
            for i, b in enumerate(builders)
        ]
        steps.append("        Parallel(\n            " + ",\n            ".join(par_calls) + ",\n        ),")
    elif len(builders) == 1:
        bv = var_by_role[builders[0].role_id]
        steps.append(f"        {bv}.evidence_rebuttal(reads=[spec_slot, {artifact_slots[0]}, notes_slot, 'decisions'], must_modify=[{artifact_slots[0]}]),")
    if "qa_scout" in var_by_role:
        qa_reads = ", ".join(["spec_slot", *artifact_slots])
        steps.append(f"        {var_by_role['qa_scout']}.handoff(reads=[{qa_reads}]),")
    for rev in reviewers:
        rv = var_by_role[rev.role_id]
        r_reads = ["spec_slot"] + artifact_slots
        steps.append(f"        {rv}.blind_review(reads=[{', '.join(r_reads)}]),")
    if storytellers:
        sv = var_by_role[storytellers[0].role_id]
        s_reads = ["spec_slot"] + artifact_slots + ["story_slot", "'decisions'"]
        steps.append(f"        {sv}.handoff(reads=[{', '.join(s_reads)}]),")

    lines.extend(
        [
            "workflow = Loop(",
            "    name='main_cycle',",
            "    max_rounds=3,",
            "    steps=[",
            *steps,
            "    ],",
            ")",
            "",
        ]
    )
    return "\n".join(lines)


def plan_team_blueprint(
    goal: str,
    *,
    domain: str | None = None,
    include_storyteller: bool = True,
    parallel_builders: bool = False,
    workspace_root: Path | None = None,
    memory_roots: Iterable[Path] = (),
    search_web: bool = False,
    mine_memory: bool = True,
    budget_usd: float = 25.0,
) -> TeamBlueprint:
    """Analyze a goal to determine required roles, skill gaps, external web skill candidates, and mined local memories."""
    if not goal.strip():
        raise ValueError("A team needs a nonempty goal")
    if not math.isfinite(budget_usd) or budget_usd < 0:
        raise ValueError("Team budget must be finite and nonnegative")
    memory_roots = tuple(memory_roots)
    resolved_domain, roles = _infer_domain_roles(
        goal,
        domain=domain,
        include_storyteller=include_storyteller,
        parallel_builders=parallel_builders,
    )
    installed_skills = discover_skills(workspace_root)
    reg = PeopleRegistry(workspace_root)
    existing_people = {p["person_id"]: p for p in reg.list_all()}

    reused_people: dict[str, str] = {}
    existing_by_role: dict[str, list[str]] = {}
    missing_by_role: dict[str, list[str]] = {}
    ext_by_role: dict[str, list[ExternalSkillCandidate]] = {}
    mem_by_role: dict[str, list[MinedMemoryInsight]] = {}

    # Deduplicate external skill search queries across all roles and run concurrently when live_web=True
    role_queries: dict[str, list[str]] = {}
    unique_queries: list[str] = []
    seen_q: set[str] = set()
    for r in roles:
        if r.person_id in existing_people and existing_people[r.person_id].get("status", "active") == "active":
            reused_people[r.role_id] = r.person_id
        else:
            # Reuse an existing global person matching the same persona role if available
            match = next(
                (p["person_id"] for p in existing_people.values() if p.get("persona") == r.persona_type and p.get("status", "active") == "active"),
                None,
            )
            if match:
                reused_people[r.role_id] = match

        have = [s for s in r.required_skills if s in installed_skills]
        miss = [s for s in r.required_skills if s not in installed_skills]
        existing_by_role[r.role_id] = have
        missing_by_role[r.role_id] = miss

        queries = (list(miss) + list(r.skill_search_queries))[:3]
        role_queries[r.role_id] = queries
        for q in queries:
            qn = q.strip()
            if qn and qn not in seen_q:
                seen_q.add(qn)
                unique_queries.append(qn)

    query_cache: dict[str, list[ExternalSkillCandidate]] = {}
    if search_web and len(unique_queries) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(unique_queries))) as pool:
            futs = {
                q: pool.submit(search_external_skills, q, live_web=True, max_results=5)
                for q in unique_queries
            }
            for q in unique_queries:
                try:
                    query_cache[q] = futs[q].result()
                except Exception:
                    query_cache[q] = []
    else:
        for q in unique_queries:
            try:
                query_cache[q] = search_external_skills(q, live_web=search_web, max_results=5)
            except Exception:
                query_cache[q] = []

    for r in roles:
        cands: list[ExternalSkillCandidate] = []
        seen_c: set[str] = set()
        for q in role_queries[r.role_id]:
            for cand in query_cache.get(q.strip(), ()):
                if cand.install_spec not in seen_c:
                    seen_c.add(cand.install_spec)
                    cands.append(cand)
        ext_by_role[r.role_id] = cands[:6]

        if mine_memory and memory_roots:
            mem_queries = list(r.memory_queries) + list(r.required_skills) + [goal]
            mem_by_role[r.role_id] = mine_local_memory(
                mem_queries,
                memory_roots=memory_roots,
                max_cards=4,
            )
        else:
            mem_by_role[r.role_id] = []

    org_py = _render_blueprint_org_py(
        goal,
        resolved_domain,
        roles,
        reused_people,
        budget_usd=budget_usd,
    )
    return TeamBlueprint(
        goal=goal,
        domain=resolved_domain,
        roles=roles,
        reused_people=reused_people,
        existing_skills=existing_by_role,
        missing_skills=missing_by_role,
        external_candidates=ext_by_role,
        mined_memories=mem_by_role,
        org_py=org_py,
    )


def build_team(
    goal: str,
    *,
    dest: Path | None = None,
    domain: str | None = None,
    include_storyteller: bool = True,
    parallel_builders: bool = False,
    search_web: bool = False,
    install_external: bool = False,
    mine_memory: bool = True,
    synthesize_missing_skills: bool = True,
    memory_roots: Iterable[Path] = (),
    workspace_root: Path | None = None,
    budget_usd: float = 25.0,
    people_scope: str = "global",
    skills_dest_root: Path | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """End-to-end Team Builder: infer roles & skill gaps, search web & mine local memory, forge skills & People, and compile org.py."""
    if people_scope not in ("local", "global"):
        raise ValueError("Invalid people scope")
    if dest is not None:
        dest = Path(dest)
        if dest.is_symlink() or (dest / "TEAM_BLUEPRINT.json").is_symlink():
            raise ValueError("Refusing a symlinked team destination")
        if dest.exists() and not force and any((dest / n).exists() for n in ("PROJECT.yaml", "org.py", "TEAM_BLUEPRINT.json")):
            raise FileExistsError(f"Team already exists in {dest}")
    bp = plan_team_blueprint(
        goal,
        domain=domain,
        include_storyteller=include_storyteller,
        parallel_builders=parallel_builders,
        workspace_root=workspace_root,
        memory_roots=memory_roots,
        search_web=search_web,
        mine_memory=mine_memory,
        budget_usd=budget_usd,
    )

    if people_scope == "local":
        if dest is None:
            raise ValueError("Local builds need --dest for the project and its skills")
        skills_dest_root = skills_dest_root or (Path(dest) / "skills")
    skills_root = (skills_dest_root or default_org_skills_dir()).expanduser().resolve()
    installed_actions: list[dict[str, Any]] = []
    synthesized_actions: list[dict[str, Any]] = []

    # Step 1: Close skill gaps via external install (if enabled) or local-memory skill synthesis
    all_missing: dict[str, RoleRequirement] = {}
    for r in bp.roles:
        for ms in bp.missing_skills.get(r.role_id, ()):
            all_missing.setdefault(ms, r)

    for skill_name, owner_role in all_missing.items():
        resolved = False
        if install_external:
            cands = bp.external_candidates.get(owner_role.role_id, [])
            exact = next((c for c in cands if c.skill_name == skill_name), None)
            if exact is not None:
                try:
                    act = install_audited_skill_from_repo(
                        exact.repo,
                        exact.skill_name,
                        dest_root=skills_root,
                        force=force,
                    )
                    installed_actions.append(act)
                    resolved = True
                except Exception as exc:
                    installed_actions.append(
                        {"status": "audit_or_install_failed", "skill_name": skill_name, "repo": exact.repo, "error": str(exc)}
                    )
        if not resolved and synthesize_missing_skills and bp.mined_memories.get(owner_role.role_id):
            insights = bp.mined_memories.get(owner_role.role_id, [])
            syn = synthesize_skill_from_memory(
                skill_name,
                f"Role-focused SOP for {owner_role.display_name}: {skill_name.replace('-', ' ')}",
                insights,
                dest_root=skills_root,
                force=force,
            )
            synthesized_actions.append(syn)

    # Step 2: Instantiate or upgrade every required Person and equip skills + mined battle-scar cards
    reg = PeopleRegistry(dest if people_scope == "local" else workspace_root)
    people_actions: list[dict[str, Any]] = []
    for r in bp.roles:
        pid = bp.reused_people.get(r.role_id, r.person_id)
        existing = reg.get(pid)
        if existing is None or (people_scope == "local" and existing.spec.scope != "local"):
            rt = reg.create(
                pid,
                persona=r.persona_type,
                display_name=r.display_name,
                traits=list(r.traits),
                skills=list(r.required_skills),
                scope=people_scope,
                force=force,
            )
            action_kind = "created"
        else:
            rt = existing
            for sk in r.required_skills:
                if sk not in rt.spec.skills:
                    rt.equip_skill(sk)
            action_kind = "reused_and_equipped"

        learned_ids: list[str] = []
        existing_card_ids = {c.id for c in rt.list_cards(include_inactive=True)}
        for ins in bp.mined_memories.get(r.role_id, []):
            if ins.card_id in existing_card_ids:
                continue
            try:
                card = rt.add_card(
                    card_id=ins.card_id,
                    title=ins.title,
                    body=ins.body,
                    kind=ins.kind,
                    general=True,
                    tags=list(ins.tags),
                    sources=list(ins.sources),
                    project_origin=ins.project_origin,
                )
                learned_ids.append(card.id)
                existing_card_ids.add(card.id)
            except Exception:
                continue
        bp.reused_people[r.role_id] = pid
        people_actions.append(
            {
                "role_id": r.role_id,
                "person_id": pid,
                "action": action_kind,
                "skills": list(rt.spec.skills),
                "mined_cards_added": learned_ids,
            }
        )

    # Refresh org.py with finalized Person bindings
    bp.org_py = _render_blueprint_org_py(
        bp.goal,
        bp.domain,
        bp.roles,
        bp.reused_people,
        budget_usd=budget_usd,
    )

    compiled: dict[str, Any] | None = None
    blueprint_path: str | None = None
    if dest is not None:
        dest_p = Path(dest).resolve()
        compiled = compile_org_source(
            bp.org_py,
            dest_p,
            people_scope=people_scope,
            force=force,
        )
        bp_file = dest_p / "TEAM_BLUEPRINT.json"
        bp_file.write_text(
            json.dumps(bp.to_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        blueprint_path = str(bp_file)

    return {
        "status": "built",
        "goal": bp.goal,
        "domain": bp.domain,
        "roles_count": len(bp.roles),
        "people": people_actions,
        "installed_external_skills": installed_actions,
        "synthesized_memory_skills": synthesized_actions,
        "blueprint": bp.to_dict(),
        "blueprint_path": blueprint_path,
        "compiled": compiled,
    }
