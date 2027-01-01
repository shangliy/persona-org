"""Host-led README discovery, concept comparison and evidence checks."""

from pathlib import Path
import re
from typing import Any
from urllib.parse import urlsplit

import yaml

from .spec import canonical_sha256, file_sha256

WEIGHTS = dict(
    value=20,
    visual=20,
    demo=20,
    differentiation=15,
    comprehension=10,
    evidence=10,
    mobile=5,
)
MIN_SCORE = 90
CONCEPTS = ("A", "B", "C")
BENCHMARKS = ("product", "visual")
REVIEWS = {
    "principal_architect": (
        "Lead product discovery and challenge the existing positioning.",
        "product-audit-and-dx-dogfooding",
    ),
    "research_scientist": (
        "Find direct and adjacent alternatives from the user's job and cite primary sources.",
        "literature-review",
    ),
    "founder_twin": ("Separate documented founder intent from hypotheses.", ""),
    "storyteller": (
        "Build a narrative around a real user outcome.",
        "evidence-storytelling",
    ),
    "gtm_operator": (
        "Verify the developer's first action and path to adoption.",
        "devrel-gtm-launch-playbook",
    ),
    "geo_semantic_eng": (
        "Check discoverability and precise terminology.",
        "geo-ai-search-ops",
    ),
    "skeptical_buyer": (
        "Challenge claims and explain why a developer would switch.",
        "devrel-gtm-launch-playbook",
    ),
}
STAGES = (
    (
        "DISCOVERY",
        "Infer audience, problem, first success and differentiator from source before reading the README.",
        ["discovery.md"],
    ),
    (
        "RESEARCH",
        "Search beyond direct competitors for product and visual benchmarks. "
        "Lead visual research on rendered examples. Map each observation to a design decision and test.",
        ["comparisons.md", "visual-reference.png"],
    ),
    (
        "POSITIONING",
        "Compare independent value propositions, then audit the current README. "
        "Set creative direction and art direction. Choose a product-specific motif, the demo and opening_links for real user actions. For team products test who hands what to whom.",
        ["positioning.md"],
    ),
    (
        "CONCEPTS",
        "Create three isolated designs, each with a narrative, real demo evidence and desktop and mobile renders.",
        [
            f"{c}/{file}"
            for c in CONCEPTS
            for file in ("story.md", "demo.md", "desktop.png", "mobile.png")
        ],
    ),
    (
        "BLIND_COMPARISON",
        "Rank all three anonymously with the same rubric. Challenge the strongest against "
        "both external criteria and reject all if none clears both.",
        ["comparison.md"],
    ),
    (
        "IMPLEMENT",
        "Compare before and after at phone width. Record an iteration, verify opening links, run the demo and render light and dark.",
        [
            "final/README.md",
            "final/verification.md",
            *[
                f"final/{theme}-{width}.png"
                for theme in ("light", "dark")
                for width in (390, 1440)
            ],
        ],
    ),
    (
        "REVIEW",
        "Collect independent visual, five-second recall, skeptical developer and evidence reviews. Reject any result below either external benchmark, regardless of score.",
        [
            "final/visual.md",
            "final/recall.md",
            "final/skeptic.md",
            "final/evidence.md",
            "final/scorecard.yaml",
        ],
    ),
)


# Responsibilities in the proposal, separate from evidence used to resume a run.
STAGE_ROLES = {
    "DISCOVERY": ["principal_architect", "founder_twin", "architect"],
    "RESEARCH": ["research_scientist", "gtm_operator", "fe_art_director"],
    "POSITIONING": [
        "brand_strategist",
        "storyteller",
        "geo_semantic_eng",
        "fe_art_director",
    ],
    "CONCEPTS": ["fe_art_director", "fe_ui_engineer", "fe_motion_engineer"],
    "BLIND_COMPARISON": ["fe_taste_critic", "reader_critic"],
    "IMPLEMENT": ["engineer", "qa_scout", "fe_ui_engineer", "fe_motion_engineer"],
    "REVIEW": [
        "fe_taste_critic",
        "dx_product_critic",
        "skeptical_buyer",
        "blind_reviewer",
    ],
}


def team_table(goal: str, team: dict[str, Any], *, title: str = "Team") -> str:
    lines = [
        f"## {title} — {goal}",
        "Proposed team and plan. Confirm scope, staffing and spend before dispatch. Publication requires separate approval.",
        "",
        "| Role | Person | Skills | Responsibility | Selection reason | Review route |",
        "|---|---|---|---|---|---|",
    ]
    for m in team["members"]:
        cells = (
            f"{m['duty']} ({m['role']})" if m.get("duty") else m["role"],
            m["person_id"],
            ", ".join(m["skills"]) or "none equipped",
            m["responsibility"],
            m["reason"],
            m["review_route"] or "—",
        )
        lines.append(
            "| "
            + " | ".join(c.replace("|", r"\|").replace("\n", " ") for c in cells)
            + " |"
        )
    if team["gaps"]:
        lines.append("")
    for gap in team["gaps"]:
        lines.append(
            f"- Gap: {gap['role']} ({gap['reason']}) — {gap['responsibility']}"
        )

    if title == "Team":
        budget = team["budget"]
        lines.append(f"Budget caps (USD): total {budget['max_total_usd']}, per run {budget['max_per_run_usd']}.")
    return "\n".join(lines)


def first_response(goal: str, team: dict[str, Any]) -> str:
    """Render the same proposal for the chat host and the human-facing CLI."""
    studio = team["readme_studio"]
    people = {m["role"]: m["person_id"] for m in team["members"]}
    lines = [team_table(goal, team, title="README Studio")]
    for index, stage in enumerate(studio["stages"], 1):
        owners = ", ".join(people.get(r, f"unfilled ({r})") for r in stage["roles"])
        lines.extend(
            [
                f"\n### {index}. {stage['name']} — {owners}",
                stage["task"],
                " ".join(f"`{path}`" for path in stage["files"]),
            ]
        )

    weights = ", ".join(f"{key} {value}" for key, value in studio["weights"].items())
    budget = team["budget"]
    lines.extend(
        [
            f"\n**Minimum {studio['minimum_score']}/100** ({weights}).",
            "Require recall of purpose and differentiation, label human or simulated evidence, "
            "and resolve all blockers. Revise and repeat review if any check fails.",
            f"Budget caps (USD): total {budget['max_total_usd']}, per run {budget['max_per_run_usd']}.",
        ]
    )
    return "\n".join(lines)


def is_redesign(goal: str) -> bool:
    text = goal.casefold()
    if not re.search(r"(?<![a-z0-9])readme(?![a-z0-9])|项目主页", text):
        return False
    if re.search(
        r"只改|只修|仅修|仅改|拼写|错别字|修复链接|翻译|\b(only|typos?|spelling|translate|broken links?)\b",
        text,
    ):
        return False
    return bool(
        re.search(
            r"优化|重写|改进|重新设计|改版|美化|提升|重做|重构|\b(improve|optimi[sz]e|redesign|revamp|overhaul|rewrite|polish|refresh)\b",
            text,
        )
    )


def plan(*, with_roles: bool = True) -> dict[str, Any]:
    stages = [
        {"name": key, "task": task, "files": files} for key, task, files in STAGES
    ]
    if with_roles:
        for stage in stages:
            stage["roles"] = STAGE_ROLES[stage["name"]].copy()
    return {
        "workflow": "readme_studio",
        "execution": "host",
        "weights": WEIGHTS,
        "minimum_score": MIN_SCORE,
        "stages": stages,
    }


def _valid_file(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    if path.suffix == ".png":
        with path.open("rb") as f:
            header = f.read(24)
            if (
                not header.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
                or len(header) != 24
            ):
                return False
            width, height = (
                int.from_bytes(header[16:20], "big"),
                int.from_bytes(header[20:24], "big"),
            )
            expected = {"desktop": "1440", "mobile": "390"}.get(
                path.stem, path.stem.rsplit("-", 1)[-1]
            )
            return (
                height > 0
                and width > 0
                and (not expected.isdigit() or width == int(expected))
            )
    return bool(path.read_text(encoding="utf-8", errors="replace").strip())


def _front_matter(path: Path) -> dict:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines or lines[0] != "---":
        return {}
    try:
        end = lines.index("---", 1)
        data = yaml.safe_load("\n".join(lines[1:end]))
    except (ValueError, yaml.YAMLError):
        return {}
    return data if isinstance(data, dict) else {}


def _has_text(record: dict, key: str) -> bool:
    value = record.get(key)
    return isinstance(value, str) and bool(value.strip())


def _research_issue(path: Path) -> str:
    notes = _front_matter(path)
    if not _has_text(notes, "search"):
        return "Document the search and selected benchmarks in comparisons.md YAML front matter."
    sources = set()
    for kind in BENCHMARKS:
        ref = notes.get(kind)
        if not isinstance(ref, dict) or not all(
            _has_text(ref, key)
            for key in ("url", "observation", "decision", "criterion")
        ):
            return f"Supply the {kind} benchmark URL, observation, decision and testable criterion."
        try:
            url = urlsplit(ref["url"].strip())
            if url.scheme not in ("http", "https") or not url.hostname:
                raise ValueError
        except ValueError:
            return f"Invalid {kind} benchmark URL."
        sources.add((url.hostname, url.path.rstrip("/")))
    if len(sources) < len(BENCHMARKS):
        return "Choose distinct product and visual references."
    return ""


def _comparison_issue(record: dict, digest: str) -> str:
    if record.get("comparison_digest") != digest:
        return "Repeat blind comparison against the current benchmarks and designs. Record comparison_digest."
    if record.get("winner") not in (*CONCEPTS, "reject_all"):
        return "Record A, B, C or reject_all as winner in comparison.md."
    for kind in BENCHMARKS:
        check = record.get(kind)
        if (
            not isinstance(check, dict)
            or not isinstance(check.get("passed"), bool)
            or not _has_text(check, "evidence")
        ):
            return f"Record {kind}.passed and {kind}.evidence against the benchmark criterion."
    return ""


def _opening_issue(root: Path, *, verify: bool = False) -> str:
    links = _front_matter(root / "positioning.md").get("opening_links")
    if (
        not isinstance(links, list)
        or not links
        or not all(isinstance(link, str) and link.strip() for link in links)
    ):
        return "List the chosen opening_links in positioning.md, including the first action."
    if not verify:
        return ""
    # A source check for conventional README openings. The browser review
    # decides visibility, affordance and whether each destination works.
    readme = (root / "final/README.md").read_text(encoding="utf-8")
    readme = re.sub(r"(?ms)^ {0,3}(```|~~~).*?^ {0,3}\1[^\n]*|<!--.*?-->", "", readme)
    opening = re.split(r"(?im)^ {0,3}(?:##[ \t]|<h2\b)", readme, maxsplit=1)[0]
    # Replace inline images with labels so linked badges keep their outer link.
    opening = re.sub(r"!\[[^\]\n]*\]\([^)\n]*\)", "image", opening)
    targets = set(re.findall(r"\[[^\]\n]+\]\(([^\s)]+)(?:\s+[^)]*)?\)", opening))
    targets.update(
        re.findall(r"""(?i)<a\s+[^>]*?\bhref\s*=\s*["']([^"']+)["']""", opening)
    )
    missing = [link for link in links if link not in targets]
    return "Missing opening links: " + ", ".join(missing) if missing else ""


def _implementation_issue(root: Path, winner: str) -> str:
    issue = _opening_issue(root, verify=True)
    if issue:
        return issue
    notes = _front_matter(root / "final/verification.md")
    if not _has_text(notes, "iteration"):
        return "Record the before/after observation and design decision in verification.md as iteration."
    if all(
        file_sha256(root / winner / name)
        == file_sha256(root / f"final/light-{width}.png")
        for name, width in (("mobile.png", 390), ("desktop.png", 1440))
    ):
        return "Both renders repeat the selected concept. Show the visual iteration."
    return ""


def _external_issue(path: Path, digest: str) -> str:
    report = _front_matter(path)
    if report.get("review_digest") != digest:
        return "Repeat independent visual review on the current renders with review_digest."
    for kind in BENCHMARKS:
        check = report.get(kind)
        if not isinstance(check, dict) or not _has_text(check, "evidence"):
            return f"Report the final {kind} benchmark evidence in final/visual.md."
        if check.get("rating") == "below":
            return f"Final {kind} result below benchmark: {check['evidence']}"
        if check.get("rating") not in ("meets", "exceeds"):
            return f"Rate the final {kind} result below, meets or exceeds."
    return ""


def _score(path: Path, digest: str, winner: str) -> tuple[int, str]:
    try:
        record = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeError):
        record = None
    scores = record.get("scores") if isinstance(record, dict) else None
    if (
        not isinstance(scores, dict)
        or set(scores) != set(WEIGHTS)
        or any(
            type(scores[k]) is not int or not 0 <= scores[k] <= cap
            for k, cap in WEIGHTS.items()
        )
    ):
        return 0, "Missing or invalid rubric scores."
    total = sum(scores.values())
    if record.get("review_digest") != digest:
        return (
            total,
            "Evidence changed. Repeat independent review on the current version.",
        )
    if record.get("winner") != winner or record.get("blocking_findings") != []:
        return total, "Match the blind comparison winner and resolve blocking findings."
    if (
        record.get("recall_source") not in ("simulated", "human")
        or record.get("recall_pass") is not True
    ):
        return (
            total,
            "Independent recall must cover both purpose and differentiation. Label simulated and human evidence.",
        )
    issue = _external_issue(path.with_name("visual.md"), digest)
    if issue:
        return total, issue
    if total < MIN_SCORE:
        return total, "Revise and repeat independent review."
    return total, ""


def next_stage(project) -> dict[str, Any]:
    """Evidence inventory only. A host still has to authenticate and assess the work."""
    stamp = (project.team_dir / "staffing.sha256").read_text().strip()
    version = canonical_sha256(
        [
            stamp,
            project.spec.goal["statement"],
            project.spec.goal["acceptance_criteria"],
            # Presentation changes do not invalidate saved evidence.
            plan(with_roles=False),
        ]
    )
    root = project.project_dir / "readme-studio" / version[:16]
    base = {"workflow": "readme_studio", "evidence_dir": str(root)}
    evidence = {}
    for key, task, files in STAGES:
        if key == "BLIND_COMPARISON":
            base["comparison_digest"] = canonical_sha256(evidence)
        if key == "REVIEW":
            base["review_digest"] = canonical_sha256(evidence)
            base["weights"] = WEIGHTS
            base["minimum_score"] = MIN_SCORE
        missing = [name for name in files if not _valid_file(root / name)]
        if missing:
            return {
                **base,
                "action": "README_" + key,
                "reason": task,
                "missing": missing,
            }
        if key == "RESEARCH":
            issue = _research_issue(root / "comparisons.md")
            if issue:
                return {**base, "action": "README_RESEARCH", "reason": issue}
        if key == "POSITIONING":
            issue = _opening_issue(root)
            if issue:
                return {**base, "action": "README_POSITIONING", "reason": issue}
        if key == "IMPLEMENT":
            issue = _implementation_issue(root, base["winner"])
            if issue:
                return {**base, "action": "README_IMPLEMENT", "reason": issue}
        if key != "REVIEW":
            evidence.update({name: file_sha256(root / name) for name in files})
        if key == "CONCEPTS":
            stories = {evidence[f"{c}/story.md"] for c in CONCEPTS}
            renders = {
                evidence[f"{c}/{view}.png"]
                for c in CONCEPTS
                for view in ("desktop", "mobile")
            }
            if (
                len(stories) != len(CONCEPTS)
                or len(renders) != 2 * len(CONCEPTS)
                or evidence["visual-reference.png"] in renders
            ):
                return {
                    **base,
                    "action": "README_CONCEPTS",
                    "reason": "Supply three distinct concepts with original renders separate from the visual reference.",
                }
        if key == "BLIND_COMPARISON":
            record = _front_matter(root / "comparison.md")
            issue = _comparison_issue(record, base["comparison_digest"])
            if issue:
                return {**base, "action": "README_BLIND_COMPARISON", "reason": issue}
            failed = [kind for kind in BENCHMARKS if not record[kind]["passed"]]
            if record["winner"] == "reject_all" or failed:
                return {
                    **base,
                    "action": "README_CONCEPTS",
                    "reason": "No winner. Address comparison.md findings and repeat blind comparison.",
                    "failed_criteria": failed,
                }
            base["winner"] = record["winner"]
    total, issue = _score(
        root / "final/scorecard.yaml", base["review_digest"], base["winner"]
    )
    return {
        **base,
        "action": "README_REVISE" if issue else "README_READY_FOR_REVIEW",
        "reason": issue
        or "Check the evidence against the actual repository before delivery. No automatic publication.",
        "score": total,
        "minimum_score": MIN_SCORE,
        "weights": WEIGHTS,
    }
