"""Host-led README discovery, concept comparison and evidence checks."""

from pathlib import Path
import re
from typing import Any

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
REVIEWS = {
    "principal_architect": (
        "Lead product discovery and challenge the existing positioning.",
        "product-audit-and-dx-dogfooding",
    ),
    "research_scientist": (
        "Compare real alternatives and cite primary sources.",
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
        "Inspect real alternatives and record URLs, differences and evidence.",
        ["comparisons.md"],
    ),
    (
        "POSITIONING",
        "Compare independent value propositions, then audit the current README and plan the story.",
        ["positioning.md"],
    ),
    (
        "CONCEPTS",
        "Create three isolated designs, each with a narrative, real demo evidence and a rendered first screen.",
        [
            f"{c}/{file}"
            for c in CONCEPTS
            for file in ("story.md", "demo.md", "desktop.png")
        ],
    ),
    (
        "BLIND_COMPARISON",
        "Rank all three anonymously with the same rubric and document the choice.",
        ["comparison.md"],
    ),
    (
        "IMPLEMENT",
        "Build the selected README, verify commands, demo and links, render light and dark.",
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
        "Collect independent visual, five-second recall, skeptical developer and evidence reviews. Score the final version.",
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
    "RESEARCH": ["research_scientist", "gtm_operator"],
    "POSITIONING": ["brand_strategist", "storyteller", "geo_semantic_eng"],
    "CONCEPTS": ["fe_art_director", "fe_ui_engineer", "fe_motion_engineer"],
    "BLIND_COMPARISON": ["fe_taste_critic", "reader_critic"],
    "IMPLEMENT": ["engineer", "qa_scout"],
    "REVIEW": [
        "fe_taste_critic",
        "dx_product_critic",
        "skeptical_buyer",
        "blind_reviewer",
    ],
}


def first_response(goal: str, team: dict[str, Any]) -> str:
    """Render the same proposal for the chat host and the human-facing CLI."""
    studio = team["readme_studio"]
    people = {m["role"]: m["person_id"] for m in team["members"]}
    lines = [
        f"## README Studio — {goal}",
        "Proposed team and plan. Confirm scope, staffing and spend before dispatch. Publication requires separate approval.",
        "",
        "| Role | Person | Skills | Responsibility | Selection reason | Review route |",
        "|---|---|---|---|---|---|",
    ]
    for m in team["members"]:
        cells = (
            m["role"],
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
            width, height = int.from_bytes(header[16:20], "big"), int.from_bytes(
                header[20:24], "big"
            )
            expected = path.stem.rsplit("-", 1)[-1]
            return (
                height > 0
                and width > 0
                and (not expected.isdigit() or width == int(expected))
            )
    return bool(path.read_text(encoding="utf-8", errors="replace").strip())


def _score(path: Path, digest: str) -> tuple[int, str]:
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
    if record.get("winner") not in CONCEPTS or record.get("blocking_findings") != []:
        return total, "Specify a winner and resolve blocking findings."
    if (
        record.get("recall_source") not in ("simulated", "human")
        or record.get("recall_pass") is not True
    ):
        return (
            total,
            "Independent recall must cover both purpose and differentiation. Label simulated and human evidence.",
        )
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
            plan(with_roles=False),  # Presentation changes do not invalidate saved evidence.
        ]
    )
    root = project.project_dir / "readme-studio" / version[:16]
    base = {"workflow": "readme_studio", "evidence_dir": str(root)}
    for key, task, files in STAGES:
        if key == "REVIEW":
            base["review_digest"] = canonical_sha256(
                {
                    name: file_sha256(root / name)
                    for _, _, earlier in STAGES[:-1]
                    for name in earlier
                }
            )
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
            text = (root / "comparisons.md").read_text()
            if len(set(re.findall(r"https?://[^\s)]+", text))) < 2:
                return {
                    **base,
                    "action": "README_RESEARCH",
                    "reason": "Cite the alternatives you actually inspected.",
                }
        if key == "CONCEPTS":
            for name in ("story.md", "desktop.png"):
                if len({file_sha256(root / c / name) for c in CONCEPTS}) != 3:
                    return {
                        **base,
                        "action": "README_CONCEPTS",
                        "reason": "Duplicate concepts. Supply three independent alternatives.",
                    }
    total, issue = _score(root / "final/scorecard.yaml", base["review_digest"])
    return {
        **base,
        "action": "README_REVISE" if issue else "README_READY_FOR_REVIEW",
        "reason": issue
        or "Check the evidence against the actual repository before delivery. No automatic publication.",
        "score": total,
        "minimum_score": MIN_SCORE,
        "weights": WEIGHTS,
    }
