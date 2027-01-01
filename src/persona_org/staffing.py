"""Goal-specific, read-only review routes for the standard software team."""

import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import yaml

from . import readme_studio
from .scheduler import TaskScheduler
from .spec import canonical_sha256
from .templates import TEMPLATES_ROOT

# Only deterministic, supported capabilities. Each match has a review contract.
_REVIEWS = {
    **readme_studio.REVIEWS,
    "fe_art_director": (
        "Direct typography, color and visual hierarchy.",
        "frontend-taste-and-shaders",
    ),
    "fe_ui_engineer": (
        "Review responsive implementation and accessibility.",
        "frontend-taste-and-shaders",
    ),
    "fe_taste_critic": (
        "Independently audit rendered desktop and mobile screenshots.",
        "frontend-taste-and-shaders",
    ),
    "fe_motion_engineer": (
        "Review interaction timing and reduced motion.",
        "frontend-motion-and-microinteractions",
    ),
    "brand_strategist": (
        "Explain the product, audience and first action.",
        "devrel-gtm-launch-playbook",
    ),
    "reader_critic": (
        "Check visual hierarchy, diagrams and readability.",
        "pub-figures",
    ),
    "dx_product_critic": (
        "Test first-run clarity, onboarding and confirmation flow.",
        "product-audit-and-dx-dogfooding",
    ),
}


def review_skills(role: str) -> tuple[str, ...]:
    return (_REVIEWS[role][1],) if role in _REVIEWS and _REVIEWS[role][1] else ()


def review_needs(goal: str) -> dict[str, str]:
    text = goal.casefold()
    needs = {}
    readme = re.search(r"(?<![a-z0-9])readme(?![a-z0-9])|项目主页", text)
    if readme or re.search(r"landing page|developer positioning|落地页|产品定位", text):
        needs["brand_strategist"] = "Developer-facing introduction"
        needs["reader_critic"] = "First-screen readability"
    elif re.search(r"visual hierarchy|diagram design|视觉层级|图示设计", text):
        needs["reader_critic"] = "Visual communication"
    if re.search(
        r"onboarding|first[- ]run|auto[- ]?staff|staffing|developer experience|新手|上手|组队|配员",
        text,
    ):
        needs["dx_product_critic"] = "Developer onboarding or team setup"
    if readme or re.search(
        r"\b(?:ui|frontend|front-end)\b|landing page|前端|界面设计|落地页|视觉设计",
        text,
    ):
        needs["fe_art_director"] = "Art direction"
        needs["fe_ui_engineer"] = "Responsive design"
        needs["fe_taste_critic"] = "Independent visual review"
    if re.search(r"motion design|micro.?interaction|animation|动效|微交互", text):
        needs["fe_motion_engineer"] = "Motion design"
    if readme_studio.is_redesign(goal):
        needs.update({role: task for role, (task, _) in readme_studio.REVIEWS.items()})
        needs["dx_product_critic"] = "Five-second cold comprehension test"
        needs["research_scientist"] = "Visual research and product comparison with testable decisions"
        needs["fe_art_director"] = "Creative direction, identity and visual hierarchy"
        needs["fe_ui_engineer"] = "Prioritize real user paths and compare responsive variants"
        needs["fe_motion_engineer"] = "Storyboard a real product demonstration and a static fallback"
        needs["fe_taste_critic"] = "Blind external comparison with authority to reject all"
    return needs


def _extend_team(sched: TaskScheduler, roles: list[str]) -> TaskScheduler:
    """Only modify a generated software team. Never overwrite custom contracts."""
    if not roles or sched.team.name != "software-dev":
        return sched
    root = sched.workspace_root
    template = TEMPLATES_ROOT / "software-dev"
    team_path = sched.team.source_path
    if (
        team_path != root / "teams/software-dev/TEAM.yaml"
        or (root / "personas").is_symlink()
    ):
        return sched
    original = (template / "teams/software-dev/TEAM.yaml").read_text(encoding="utf-8")
    current = team_path.read_text(encoding="utf-8")
    team = yaml.safe_load(original)

    # Reconstruct our previous additions so a customized team is left intact.
    def add_route(role: str) -> None:
        team["roster"].append(role)
        team["task_routes"][role + "_review"] = {
            "description": _REVIEWS[role][0],
            "steps": [
                {
                    "persona": role,
                    "protocol": (
                        "BLIND_REVIEW" if role == "fe_taste_critic" else "HANDOFF"
                    ),
                }
            ],
        }

    for role in sched.team.roster:
        if role in _REVIEWS:
            add_route(role)
    if current != original and current != yaml.safe_dump(team, sort_keys=False):
        return sched
    scout = (template / "personas/qa_scout/PERSONA.md").read_text(encoding="utf-8")
    added = []
    try:
        for role in roles:
            directory = root / "personas" / role
            if directory.exists() or directory.is_symlink():
                continue
            description, _ = _REVIEWS[role]
            contract = yaml.safe_load(scout.split("---", 2)[1])
            contract.update(name=role, description=description)
            contract["context_contract"]["reads_public"] = ["spec", "diff"]
            contract["decision_contract"].update(
                verdicts=["PASS", "REVISE"], required_fields=["verdict", "findings"]
            )
            if role == "fe_taste_critic":
                contract["role_type"] = "referee"
                contract["context_contract"]["anonymize_sources"] = True
                contract["context_contract"]["forbids"] += ["decisions", "test_report"]
            directory.mkdir()
            path = directory / "PERSONA.md"
            added.append(path)
            path.write_text(
                "---\n"
                + yaml.safe_dump(contract, sort_keys=False)
                + "---\n\n"
                + description
                + " Return a verdict and findings as JSON.\n",
                encoding="utf-8",
            )
            add_route(role)
        if not added:
            return sched
        team_path.write_text(yaml.safe_dump(team, sort_keys=False), encoding="utf-8")
        return TaskScheduler(root, workspace_root=root)
    except Exception:
        team_path.write_text(current, encoding="utf-8")
        for path in added:
            path.unlink(missing_ok=True)
            path.parent.rmdir()
        raise


def prepare_reviews(sched: TaskScheduler, needs: dict[str, str]) -> TaskScheduler:
    if not needs:
        return sched
    pool = sched.people.list_all(include_inactive=False)
    roles = [
        role
        for role in needs
        if role not in sched.team.roster and any(p["persona"] == role for p in pool)
    ]
    return _extend_team(sched, roles)


def team_summary(
    sched: TaskScheduler,
    needs: dict[str, str],
    existing: dict[str, str],
    primary_route: str,
) -> dict[str, Any]:
    spec = sched.project.spec
    members, gaps = [], []
    required = {
        step.get("persona") for step in sched.team.task_routes[primary_route]["steps"]
    }
    required.update(spec.goal.get("required_confirmers", []))
    active_roles = (
        {p["persona"] for p in sched.people.list_all(include_inactive=False)}
        if needs
        else set()
    )
    for role in dict.fromkeys([*sched.team.roster, *needs, *spec.assignments]):
        person_id = spec.assignments.get(role)
        person = sched.people.get(person_id) if person_id else None
        task = (
            sched.personas[role].description
            if role in sched.personas
            else _REVIEWS.get(role, (role, ""))[0]
        )
        if (
            role not in sched.team.roster
            or not person
            or person.spec.status != "active"
            or person.spec.persona != role
        ):
            gaps.append(
                {
                    "role": role,
                    "responsibility": task,
                    "advisory": role not in required
                    and (
                        role not in sched.team.roster
                        and role in needs
                        or role + "_review" in sched.team.task_routes
                    ),
                    "person_id": person_id,
                    "reason": (
                        "No compatible route"
                        if role not in sched.team.roster and role in active_roles
                        else "No active assignment"
                    ),
                }
            )
            continue
        reason = (
            "Existing assignment" if role in existing else "Ranked for template role"
        )
        route = role + "_review"
        members.append(
            {
                "role": role,
                "person_id": person_id,
                "name": person.spec.display_name,
                "skills": list(person.spec.skills),
                "responsibility": task,
                "reason": needs.get(role, reason),
                "review_route": route if route in sched.team.task_routes else None,
            }
        )
    return {"members": members, "gaps": gaps, "budget": spec.budget}


def refresh_proposal(sched: TaskScheduler, plan: dict[str, Any]) -> bool:
    """Keep a resume from launching a different proposal on old approval."""
    project = sched.project
    stamp = project.team_dir / "staffing.sha256"
    goal = project.spec.goal
    signature = canonical_sha256(
        {
            "goal": goal["statement"],
            "criteria": goal["acceptance_criteria"],
            "confirmers": goal.get("required_confirmers"),
            "team": sched.team.sha256,
            "assignments": project.spec.assignments,
            "contracts": {
                role: sched.personas[role].sha256 for role in sched.team.roster
            },
            "people": [
                (m["role"], m["person_id"], m["name"], m["skills"], m["responsibility"])
                for m in plan["members"]
            ],
            "gaps": plan["gaps"],
            "budget": plan["budget"],
        }
    )
    previous = stamp.read_text(encoding="utf-8") if stamp.is_file() else None
    if previous == signature:
        return False
    changed = previous is not None or bool(goal.get("confirmed_by"))
    if changed and goal.get("status") in ("proposed", "confirmed", "active"):
        raw = yaml.safe_load(project.project_path.read_text(encoding="utf-8"))
        raw["goal"].update(status="proposed", confirmed_by=[])
        project.project_path.write_text(
            yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
        project.reload()
    project.team_dir.mkdir(exist_ok=True)

    with NamedTemporaryFile(mode="w", dir=project.team_dir, delete=False) as tmp:
        tmp.write(signature)
    Path(tmp.name).replace(stamp)
    return changed
