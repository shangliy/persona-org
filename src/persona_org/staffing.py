"""Goal-specific, read-only review routes for the standard software team."""

import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import yaml

from . import readme_studio
from .project import development_trace, organization_research
from .scheduler import TaskScheduler, _group_route_steps
from .spec import canonical_sha256
from .templates import TEMPLATES_ROOT

# Only deterministic, supported capabilities. Each match has a review contract.
_REVIEWS = {
    **readme_studio.REVIEWS,
    "scout": ("Reconcile the delivery history against primary records.", "veriloop-evidence"),
    "art_director": (
        "Design original illustration and check silhouette and contrast at actual size.",
        "game-art-bible-and-playtest",
    ),
    "creative_director": (
        "Direct depth, lighting and camera movement with a legible still frame.",
        "linear-3d-motion-and-reactive-sound",
    ),
    "video_producer": (
        "Edit a traceable product demonstration with captions and a truthful poster.",
        "adal-launch-video-craft",
    ),
    "fe_art_director": (
        "Compare distinct compositions with real copy and one shared visual identity.",
        "frontend-taste-and-shaders",
    ),
    "fe_ui_engineer": (
        "Test optical alignment, accessible controls and real states on phone and desktop.",
        "frontend-taste-and-shaders",
    ),
    "fe_taste_critic": (
        "Blindly compare rendered alternatives, identify a concrete loss and reject all if needed.",
        "frontend-taste-and-shaders",
    ),
    "fe_motion_engineer": (
        "Show the initiating action and visible result, including touch and reduced motion.",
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


def _linked_design_review(text: str) -> bool:
    return "://" in text and bool(re.search(
        r"审美|美感|好看|漂亮|太丑|好丑|颜值|视觉|aesthetics?|visual review|design critique|look good",
        text,
    ))


def visual_surface(text: str) -> bool:
    if _linked_design_review(text.casefold()):
        return True
    return bool(re.search(
        r"(?<![a-z0-9])(?:ui|ux|frontend|front-end|web design|home ?page|landing page|website|dashboard|interactive demo|interactive replay|replay studio)(?![a-z0-9])"
        r"|前端|界面设计|落地页|视觉设计|网页|官网|首页|仪表盘|介绍页|交互式?演示",
        text.casefold(),
    ))


def review_candidates(role: str, people: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # The audio specialist also instantiates art_director. Only filter illustration reviews.
    if role == "art_director":
        return [p for p in people if "pub-figures" in p["skills"] or "illustration" in p["skills"]]
    return people


def review_needs(goal: str) -> dict[str, str]:
    text = goal.casefold()
    if re.search(r"只改错别字|仅修错别字|仅修复链接|只修复链接|\b(?:typos?|broken links?) only\b", text):
        return {}
    needs = {}
    readme = re.search(r"(?<![a-z0-9])readme(?![a-z0-9])|项目主页", text)
    surface = visual_surface(text)
    if _linked_design_review(text):
        needs["brand_strategist"] = "Check product identity, navigation and continuity across entry points"
        needs["reader_critic"] = "Identify the next action from each page without a tour"
        needs["dx_product_critic"] = "Try the primary path and locate the result at phone width"
    elif readme or re.search(r"landing page|developer positioning|home ?page|website|落地页|产品定位|官网|首页|介绍页", text):
        needs["brand_strategist"] = "Developer-facing introduction"
        needs["reader_critic"] = "First-screen readability"
    elif re.search(r"visual hierarchy|diagram design|视觉层级|图示设计", text):
        needs["reader_critic"] = "Visual communication"
    if re.search(
        r"onboarding|first[- ]run|auto[- ]?staff|staffing|developer experience|新手|上手|组队|配员",
        text,
    ):
        needs["dx_product_critic"] = "Developer onboarding or team setup"
    if readme or surface:
        needs["fe_art_director"] = "Art direction"
        needs["fe_ui_engineer"] = "Responsive design"
        needs["fe_taste_critic"] = "Independent visual review"
        if re.search(r"pixel art|mascot|illustration|吉祥物|像素画|像素风|插画", text):
            needs["art_director"] = "Illustration and art assets"
        if re.search(r"(?<![a-z0-9])3d(?![a-z0-9])|webgl|camera move|三维|运镜", text):
            needs["creative_director"] = "Spatial composition and camera"
        if re.search(r"demo video|video demo|launch video|screencast|演示视频|视频演示|录屏|宣传片", text):
            needs["video_producer"] = "Product footage and edit"
        if re.search(r"interactive demo|interactive replay|replay studio|交互演示|交互式演示|回放|播放控件", text):
            needs["storyteller"] = "Connect the action to a real outcome"
            needs["dx_product_critic"] = "Try the demo and find the changed result without guidance"
            needs["fe_motion_engineer"] = "Interaction and feedback visibility"
    if re.search(r"motion design|micro.?interaction|animation|动效|微交互|动画", text):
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


# A separate requirements list survives deletion of a corresponding route step.
TRACE_DELIVERY = {
    "principal_architect": ("HANDOFF", "Organizer prepares the plan and discloses gaps"),
    "research_scientist": ("HANDOFF", "Compare alternatives and find counterexamples"),
    "architect": ("VERDICT", "Team Leader accepts or returns the plan and owns execution"),
    "engineer": ("EVIDENCE_REBUTTAL", "Implement and preserve the change record"),
    "qa_scout": ("HANDOFF", "Check test results and unresolved failures"),
    "blind_reviewer": ("BLIND_REVIEW", "Review the code independently"),
    "dx_product_critic": ("HANDOFF", "Test the product against the original user goal"),
    "scout": ("HANDOFF", "Reconcile the development trace independently"),
}


# The final three reviewers inspect different deliverables. A shared spec is insufficient.
TRACE_INPUTS = {"qa_scout": "test_report", "blind_reviewer": "diff",
                "dx_product_critic": "diff", "scout": "development_trace"}


def needs_trace(sched):
    goal = sched.project.spec.goal
    return sched.team.name == "software-dev" and development_trace(
        " ".join([goal["statement"], *goal.get("acceptance_criteria", [])])
    )


def needs_organization_research(sched: TaskScheduler) -> bool:
    return sched.team.name == "software-dev" and (needs_trace(sched) or organization_research(sched.project.spec.goal["statement"]))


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

        if role == "research_scientist" and needs_organization_research(sched):
            steps = team["task_routes"]["dev_cycle"]["steps"]
            if needs_trace(sched):
                team["blackboard"]["public_slots"]["development_trace"] = {
                    "path": "development-trace.md", "format": "markdown"}
                team["protocols"]["rebuttal_requires_changed_slots"].append("development_trace")
                steps[:] = [{"persona": r, "protocol": item[0]} for r, item in TRACE_DELIVERY.items()]
                return
            steps.insert(0, {"persona": role, "protocol": "HANDOFF"})
            steps.append({"persona": "qa_scout", "protocol": "HANDOFF"})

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
            if role == "research_scientist" and needs_organization_research(sched):
                description = "Compare organization alternatives against historical failures and cite a counterexample."
            if needs_trace(sched) and role in TRACE_DELIVERY:
                description = TRACE_DELIVERY[role][1]
            contract = yaml.safe_load(scout.split("---", 2)[1])
            contract.update(name=role, description=description)
            contract["context_contract"]["reads_public"] = ["spec", "diff"]
            contract["decision_contract"].update(
                verdicts=["PASS", "REVISE"], required_fields=["verdict", "findings"]
            )
            if needs_trace(sched) and role in TRACE_DELIVERY:
                if role == "scout":
                    contract["context_contract"]["reads_public"] = ["spec", "development_trace"]
                contract["context_contract"]["anonymize_sources"] = True
                contract["context_contract"]["forbids"] += ["decisions", "test_report"]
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
        if role not in sched.team.roster and (
            (role == "research_scientist" and needs_organization_research(sched))
            or (needs_trace(sched) and role in TRACE_DELIVERY)
            or any(p["persona"] == role for p in review_candidates(role, pool))
        )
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
    missing = {}
    if needs_organization_research(sched):
        mandatory = {
            "research_scientist": ("HANDOFF", None), "blind_reviewer": ("BLIND_REVIEW", None),
            "architect": ("VERDICT", "research_scientist"), "engineer": ("EVIDENCE_REBUTTAL", "architect"),
            "qa_scout": ("HANDOFF", "engineer"),
        }
        if needs_trace(sched):
            mandatory = {}
            previous = None
            for role, (protocol, _) in TRACE_DELIVERY.items():
                mandatory[role] = (protocol, previous)
                previous = role
        required.update(mandatory)
        # Compare execution batches. Parallel siblings cannot consume each other's output.
        batches = _group_route_steps(sched.team.task_routes[primary_route]["steps"])
        positions = {}
        for role, (protocol, predecessor) in mandatory.items():
            earliest = positions.get(predecessor, -1) + 1
            for index in range(earliest, len(batches)):
                if any(step.get("persona") == role and step.get("protocol") == protocol
                       and not step.get("optional_if_present") for step in batches[index]):
                    positions[role] = index
                    break
            else:
                missing[role] = f"Missing required {protocol} step in {primary_route}"
                if predecessor in positions:
                    missing[role] += f" after {predecessor}"
        inputs = TRACE_INPUTS if needs_trace(sched) else {"qa_scout": "test_report"}
        for role, slot in {"architect": "decisions", **inputs}.items():
            if role in positions and slot not in sched.personas[role].context_contract["reads_public"]:
                missing[role] = f"Missing required input {slot} for {role}"
    pool = sched.people.list_all(include_inactive=False) if needs else []
    for role in dict.fromkeys([*sched.team.roster, *needs, *spec.assignments, *missing]):
        person_id = spec.assignments.get(role)
        person = sched.people.get(person_id) if person_id else None
        task = (
            sched.personas[role].description
            if role in sched.personas
            else _REVIEWS.get(role, (role, ""))[0]
        )
        if role in missing:
            gaps.append({"role": role, "responsibility": task, "person_id": person_id,
                         "advisory": False, "reason": missing[role]})
            continue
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
                        if role not in sched.team.roster
                        and any(p["persona"] == role for p in review_candidates(role, pool))
                        else "No active assignment"
                    ),
                }
            )
            continue
        reason = (
            "Existing assignment" if role in existing else "Ranked for template role"
        )
        route = role + "_review"
        if route not in sched.team.task_routes:
            route = next((name for name, spec in sched.team.task_routes.items()
                          if len(spec["steps"]) == 1 and spec["steps"][0].get("persona") == role
                          and spec["steps"][0].get("protocol") == "BLIND_REVIEW"), None)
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
    snapshot = {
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
        **({"workflow": plan["workflow"]} if "workflow" in plan else {}),
        "budget": plan["budget"],
    }
    workflow_path = project.team_dir / "workflow-proposal.json"
    workflow = plan.get("workflow")
    signature = canonical_sha256(snapshot)
    previous = stamp.read_text(encoding="utf-8") if stamp.is_file() else None
    if previous == signature and (not workflow or workflow_path.exists()):
        return False
    changed = previous is not None or bool(goal.get("confirmed_by"))
    if workflow and workflow_path.is_file() and workflow["round_limit"] is not None:
        old_limit = json.loads(workflow_path.read_text(encoding="utf-8")).get("round_limit")
        if isinstance(old_limit, int) and workflow["round_limit"] < old_limit:
            # A smaller invocation can reuse approval only if every other input matches.
            prior = {**workflow, "round_limit": old_limit}
            if previous == canonical_sha256({**snapshot, "workflow": prior}):
                changed = False
    if changed and goal.get("status") in ("proposed", "confirmed", "active"):
        raw = yaml.safe_load(project.project_path.read_text(encoding="utf-8"))
        raw["goal"].update(status="proposed", confirmed_by=[])
        project.project_path.write_text(
            yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8"
        )
        project.reload()
    project.team_dir.mkdir(exist_ok=True)

    if workflow:
        with NamedTemporaryFile(mode="w", dir=project.team_dir, encoding="utf-8", delete=False) as tmp:
            json.dump(workflow, tmp, indent=2, ensure_ascii=False)
        Path(tmp.name).replace(workflow_path)
        archive = project.team_dir / "plans"
        archive.mkdir(exist_ok=True)
        frozen = archive / (canonical_sha256(workflow) + ".json")
        if not frozen.exists():
            frozen.write_bytes(workflow_path.read_bytes())
    with NamedTemporaryFile(mode="w", dir=project.team_dir, delete=False) as tmp:
        tmp.write(signature)
    Path(tmp.name).replace(stamp)
    return changed
