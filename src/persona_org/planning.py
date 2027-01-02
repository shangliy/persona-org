"""Build a reviewable proposal from a real project, its people and executable routes."""
from __future__ import annotations

import re

from .scheduler import TaskScheduler

# Preferences for matching, never a claim that a skill has been evaluated.
SKILLS = {
    "software-dev": {
        "architect": ("spec-and-architecture-design",),
        "engineer": ("verified-engineering-loop", "test-driven-development"),
        "blind_reviewer": ("code-and-security-audit", "code-review-and-quality"),
    },
    "paper-iteration": {
        "professor": ("scientific-eval-forensics", "paper-craft"),
        "phd_student": ("latex-paper-en", "paper-craft", "citation-management"),
        "reviewer": ("peer-anchored-paper-compiler", "pre-submit-review"),
    },
    "auto-research": {
        "research_scientist": ("scientific-critical-thinking",),
        "phd_student": ("scientific-eval-forensics", "local-vram-and-microswarm-budgeter"),
        "pareto_judge": ("scientific-eval-forensics", "algo-discovery-bench"),
    },
    "gtm-brand": {
        "brand_strategist": ("devrel-gtm-launch-playbook",),
        "gtm_operator": ("devrel-gtm-launch-playbook",),
    },
}


# Project duties clarify the difference between a reusable pool role and its assignment.
DUTIES = {
    "paper-iteration": {
        "phd_student": ("论文主笔", "Manuscript author"),
        "professor": ("研究负责人", "Research lead"),
        "reviewer": ("论文盲审", "Manuscript referee"),
    },
    "auto-research": {
        "research_scientist": ("实验设计负责人", "Experiment lead"),
        "phd_student": ("实验执行者", "Experiment operator"),
        "pareto_judge": ("独立复验评审", "Replication judge"),
    },
}


def _strategy(team, goal, studio, zh):
    """Return a default, a condition for changing course and a verifiable outcome."""
    if studio:
        return (
            "用一次真实交接展示产品价值，制作三个独立方向。" if zh else
            "Show a real handoff in three independent concepts.",
            "若首次阅读者说不清用途，改以用户问题开场，匿名比较同一内容。" if zh else
            "If readers miss the purpose, lead with their problem and compare anonymous variants.",
            "交付桌面和移动端渲染、独立盲评和首次阅读复述。两项外部对照均达标，评分至少 90/100。" if zh else
            "Provide desktop and mobile renders, independent reviews and recall evidence. Pass both benchmarks and score at least 90/100.",
        )
    if team == "paper-iteration":
        return (
            "先核对最关键的主张和原始实验记录，再修改对应段落。" if zh else
            "Check the central claim against raw experiment records before revising it.",
            "若现有证据不足，先收窄结论。补实验前列出能改变判断的最小对照和成本。" if zh else
            "If evidence is weak, narrow the claim or cost the smallest decisive control.",
            "交付修订稿、主张与证据对照表。由独立评审复核原阻塞项。" if zh else
            "Deliver the revised manuscript and claim-to-evidence table. Independently recheck the original blockers.",
        )
    if team == "auto-research":
        return (
            "先冻结假设、指标和预算，用最小等预算对照尝试推翻假设。" if zh else
            "Fix the hypothesis, metric and budget. Try to falsify it with a matched control.",
            "若差异无法复现，优先换种子复验或单因素消融，保留负结果。" if zh else
            "If the effect fails to replicate, vary one factor or seed. Keep negative results.",
            "交付 PROTOCOL.md 和 results.json。独立复核对照、成本与留出集结果。" if zh else
            "Deliver PROTOCOL.md and results.json. Check controls, costs and held-out outcomes independently.",
        )
    if team == "gtm-brand":
        return (
            "先核对受众、主张与证据，交付可验证的触达草稿。" if zh else
            "Check audience, claims and evidence before drafting outreach.",
            "若目标用户无法复述价值，换一种定位，只改变一个变量。" if zh else
            "If readers miss the value, change one positioning variable.",
            "预先定义目标行为和观察期。没有获准采集的真实行为时，标记为待验证，禁止自动发布。" if zh else
            "Define the behavior and observation window. Mark results unverified without authorized user data. No automatic publication.",
        )
    if team == "software-dev" and re.search(r"(?<![a-z])(?:porg|persona-org)(?![a-z])", goal, re.I):
        return (
            "先回放一次失败任务，找出重复交接或错误决策发生的位置。" if zh else
            "Replay one failed task and locate the first redundant handoff or wrong decision.",
            "若修补单步仍复现，保留原流程作对照，比较一条更短的路线。" if zh else
            "If a local fix fails, compare a shorter route against the existing baseline.",
            "原失败用例修复，独立复核未参与修改的留出任务，报告新增退步。" if zh else
            "Fix the failure and independently check held-out tasks for regressions.",
        )
    return (
        "按现有路线做最小可检查的改动。" if zh else "Make a small verifiable change on the existing route.",
        "若检查失败，保留基线并隔离首次失败的步骤。" if zh else "If checks fail, isolate the first failure against the baseline.",
        "交付改动和可复现的验证记录，逐项核对项目验收条件。" if zh else "Deliver the change and reproducible checks against the project criteria.",
    )


def outcome_check(team, studio, zh):
    checks = {
        "readme": ("请陌生读者用仓库支持的原命令完成首次操作，保留实际输出。真人理解与偏好未测时列为未知。",
                   "Use the exact supported command and its first observable result. Report untested reader comprehension and taste separately."),
        "software-dev": ("保留原失败输入、修复后的输出和不应改变的对照行为。交给未参与实现的人复验。",
                         "Show the original failing input, the corrected behavior and an unaffected control. Leave a replay for an independent reviewer."),
        "paper-iteration": ("把每个结果和样本量连回原始记录。没有统计检验时只报告观察到的差异。",
                            "Map every result and sample size to its original record. Without a test report only observed differences."),
        "auto-research": ("在观察之前固定等成本对照、随机种子、留出集与停止条件，保留负结果。",
                          "Freeze equal-cost comparisons, seeds, held-out data and a stopping condition before observation. Preserve negative results."),
        "gtm-brand": ("写清受众、渠道、观测窗口与转化分母。把获准执行与草案、实际结果分开记录。",
                      "Identify audience, channel, observation window and conversion denominator. Separate the draft, authority to send and measured outcomes."),
    }
    return checks.get("readme" if studio else team, ("", ""))[0 if zh else 1]


def propose(sched: TaskScheduler, team: dict, route: str, rounds: int) -> dict:
    goal = sched.project.spec.goal
    zh = bool(re.search(r"[一-鿿]", goal["statement"]))
    studio = team.get("readme_studio")
    assigned = {m["role"]: m["person_id"] for m in team["members"]}
    slots = SKILLS.get(sched.team.name, {})
    capabilities = []
    for member in team["members"]:
        role = member["role"]
        duty = DUTIES.get(sched.team.name, {}).get(role)
        if duty:
            member["duty"] = duty[0 if zh else 1]
        from .staffing import review_skills
        preferred = slots.get(role, ()) or review_skills(role)
        if preferred:
            matches = sorted(set(preferred).intersection(member["skills"]))
            if matches:
                member["reason"] += " · " + ", ".join(matches)
            capabilities.append({"role": role, "preferred": list(preferred), "matched": matches})

    if studio:
        stages = studio["stages"]
        reviews = stages[-1]["roles"]
        route = studio["workflow"]
    else:
        steps = sched.team.task_routes[route]["steps"]
        stages = [{"name": step["protocol"], "roles": [step["persona"]] if "persona" in step else [],
                   "task": sched.personas[step["persona"]].description if "persona" in step else step["gate"],
                   "parallel_group": step.get("parallel_group")} for step in steps]
        reviews = [step["persona"] for step in steps if step["protocol"] == "BLIND_REVIEW"]
        # Intake reviews address the old draft. Bind the delivered version separately.
        writers = [i for i, step in enumerate(steps) if step.get("persona") and
                   sched.personas[step["persona"]].tools["mode"] == "workspace_write"]
        if route in {"dev_cycle", "paper_iteration", "gtm_cycle"} and writers and reviews and not any(
            step["protocol"] == "BLIND_REVIEW" for step in steps[writers[-1] + 1:]
        ):
            stages.append(dict(name="BLIND_REVIEW", roles=[reviews[0]], final_review=True,
                               task="Independently review the final version against the acceptance criteria."))
        from .staffing import needs_trace
        if route == "dev_cycle" and needs_trace(sched):
            reviews.extend(["dx_product_critic", "scout"])
    stages = [{**s, "owners": {r: assigned.get(r) for r in s["roles"]}} for s in stages]
    creators = {assigned[r] for s in stages for r in s["roles"] if r in assigned and
                sched.personas[r].tools["mode"] == "workspace_write"}
    reviewers = []
    for role in reviews:
        persona = sched.personas.get(role)
        if (role in assigned and assigned[role] not in creators and persona
                and persona.tools["mode"] == "read_only" and persona.context_contract["anonymize_sources"]):
            reviewers.append({"role": role, "person_id": assigned[role]})
    from .coverage import requirements
    from .durable import _plan
    primary, alternative, evidence = _strategy(sched.team.name, goal["statement"], studio, zh)
    check = outcome_check(sched.team.name, studio, zh)
    if check:
        evidence += " " + check
    return {
        "language": "zh" if zh else "en",
        "binding": _plan(sched, route), "requirements": requirements(sched, route, stages),
        "execution": "host" if studio else "scheduler",
        "route": route, "stages": stages, "capabilities": capabilities,
        "independent_reviewers": reviewers,
        "recommended": primary, "alternative": alternative, "evidence": evidence,
        "acceptance_criteria": list(goal["acceptance_criteria"]),
        "round_limit": None if studio else rounds,
        "stop_verdicts": [] if studio else list(sched.team.loop_policy.get("stop_verdicts") or []),
        "on_stall": "连续出现相同阻塞且没有新证据时，先做一次独立反证。仍无进展就保留最佳版本，请负责人决定。" if zh else
        "If the same blocker recurs without new evidence, try one independent challenge and escalate with the best version.",
        "resume": "由宿主按工作区状态执行 porg status --next。等待回执或授权时暂停。" if zh else
        "Use porg status --next in the project. Wait for outstanding receipts or approvals.",
    }


def render(team: dict) -> str:
    plan = team["workflow"]
    zh = plan["language"] == "zh"
    lines = ["### 推荐方案" if zh else "### Recommendation", plan["recommended"], plan["alternative"]]
    if plan["execution"] == "scheduler":
        lines.append(("### 执行顺序" if zh else "### Execution order") + " · " + plan["route"])
        for i, stage in enumerate(plan["stages"], 1):
            owner = ", ".join(f"{r} ({pid or 'unfilled'})" for r, pid in stage["owners"].items())
            group = stage.get("parallel_group")
            label = f" · parallel {group}" if group else ""
            lines.append(f"{i}. {owner or stage['name']}{label} — {stage['task']}")
        limit = plan["round_limit"]
        lines.append(f"本次最多 {limit} 轮，轮数耗尽时保留未通过项。" if zh else
                     f"Up to {limit} rounds. Carry unresolved findings forward.")
    lines.extend(["### 验收与交接" if zh else "### Acceptance and handoff", plan["evidence"]])
    lines.extend(f"- {criterion}" for criterion in plan["acceptance_criteria"])
    reviewers = ", ".join(r["person_id"] for r in plan["independent_reviewers"])
    if reviewers:
        lines.append(("已配独立盲评人" if zh else "Assigned blind reviewers") + " · " + reviewers)
    else:
        lines.append("缺少已配员的独立盲评，验收待验证。" if zh else "No independent blind reviewer assigned. Acceptance is unverified.")
    for cap in plan["capabilities"]:
        if not cap["matched"]:
            skills = " / ".join(cap["preferred"])
            lines.append(f"- {cap['role']} 未声明 {skills}，可用同题小样核实。" if zh else
                         f"- {cap['role']} has no declared match for {skills}. Verify with a work sample.")
    lines.extend([plan["on_stall"], plan["resume"]])
    return "\n".join(lines)
