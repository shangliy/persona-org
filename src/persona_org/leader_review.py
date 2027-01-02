"""One rejection contract for dispatch, receipt validation and the human inbox."""

DEFAULT_NEGATIVE_VERDICTS = frozenset(
    {
        "KILL",
        "Clear Reject",
        "Borderline Reject",
        "REJECT",
        "REJECT_BOTH",
        "REQUEST_CHANGES",
        "REJECT_DESIGN",
        "KILL_ANGLE",
        "SCRAP_CONCEPT",
        "PASS_NO_TRUST",
        "DROP_OFF_HIGH",
        "NEEDS_REWRITE",
    }
)


def negative_verdicts(team):
    return DEFAULT_NEGATIVE_VERDICTS.union(
        team.circuit_breakers.get("negative_verdicts") or (),
        {"GOAL_REJECTED", "ROLLBACK_AND_PIVOT", "REVISE", "NOISE_OR_TAX_REGRESSION", "REWARD_HACK_DETECTED"},
    )


def can_veto(persona, team_leader=False):
    return persona.role_type == "advisor" or team_leader or persona.decision_contract.get("veto_power", False)


def veto_verdicts(team, persona, team_leader=False):
    if not can_veto(persona, team_leader):
        return set()
    return negative_verdicts(team).intersection(persona.decision_contract["verdicts"])


def fields(persona):
    required = persona.decision_contract["required_fields"]
    reason = "summary" if "summary" in required and "rationale" not in required else "rationale"
    choices = ("action_plan", "revision_plan", "next_actions", "killer_control_required",
               "required_fixes", "required_fixes_for_accept", "concrete_fixes")
    # execution_proven reserves required_fixes for structured reproduction records.
    if "execution_proven" in (persona.decision_contract.get("validators") or ()):
        choices = tuple(k for k in choices if k != "required_fixes")
    return reason, next((k for k in choices if k in required), "suggestions")


def instructions(team, persona, team_leader):
    negative = sorted(veto_verdicts(team, persona, team_leader))
    if not negative:
        return []
    reason, actions = fields(persona)
    return [f"For {', '.join(negative)}, explain the unmet requirement and impact in {reason}. "
            f"Supply {actions} as a nonempty list of concrete corrective steps including how to verify the fix.",
            "Include a nonempty verified_defects list. Each entry must give requirement, counterexample, "
            "slot and quote as strings. Cite a literal excerpt from a supplied artifact, excluding decisions "
            "and portfolio. Use the visible anonymized text. If evidence is missing, request it before voting."]


def substantive(value):
    return (isinstance(value, str) and any(c.isalnum() for c in value)
            and value.strip().casefold().strip(".") not in {
                "n/a", "na", "none", "null", "tbd", "todo", "unknown", "reject", "fix", "fix it",
                "无", "暂无", "待定", "不适用", "不符合要求",
            })


def suggestions(payload, name):
    steps = payload.get(name)
    if name == "killer_control_required" and isinstance(steps, str):
        steps = [steps]
    return steps if isinstance(steps, list) else []


def explanation(value):
    """A single machine label is not an explanation. Allow languages without spaces."""
    return substantive(value) and not (value.strip().isascii() and value.strip().isidentifier())


def feedback_errors(payload, reason, actions):
    why = payload.get(reason)
    errors = [] if explanation(why) else [f"{reason}: explain which requirement fails and why"]
    steps = suggestions(payload, actions)
    if not steps or any(not explanation(step) or step.strip().casefold() == str(why).strip().casefold()
                        for step in steps):
        errors.append(f"{actions}: supply at least one distinct corrective step")
    return errors


def rejection_errors(persona, payload, bundle, bb):
    reason, actions = fields(persona)
    errors = feedback_errors(payload, reason, actions)
    findings = payload.get("verified_defects")
    if not isinstance(findings, list) or not findings:
        return errors + ["verified_defects: cite at least one defect"]
    inputs = (bundle or {}).get("input_digests", {})
    for item in findings:
        if (not isinstance(item, dict)
                or not all(explanation(item.get(k)) for k in ("requirement", "counterexample"))
                or not all(substantive(item.get(k)) for k in ("slot", "quote"))):
            errors.append("verified_defects: provide requirement, counterexample, slot and quote")
            continue
        slot = item["slot"]
        if slot in ("decisions", "portfolio"):
            errors.append("verified_defects: cite a public work artifact")
            continue
        if bundle is None:
            # Schema validation only. Recording a decision always supplies a packet.
            continue
        if slot == "$task" and not inputs and bundle.get("inline_task_span"):
            from .spec import canonical_sha256
            prompt = bb.bundles_dir / bundle["run_id"] / "prompt.md"
            text = prompt.read_text(encoding="utf-8") if prompt.is_file() else ""
            start, end = bundle["inline_task_span"]
            if canonical_sha256(text) != bundle["prompt_sha256"] or item["quote"] not in text[start:end]:
                errors.append("verified_defects: cite the original inline proposal")
            continue
        if slot not in inputs:
            errors.append("verified_defects: cite an artifact supplied to this run")
            continue
        current = bb.read_verified_slot(slot)
        if not current or current["sha256"] != inputs[slot]:
            errors.append(f"verified_defects: {slot} changed since dispatch, request fresh review")
            continue
        visible = current["text"]
        if bundle.get("anonymized"):
            from .context import _anonymize_text
            visible, _ = _anonymize_text(visible, work_dir=bb.work_dir, workspace_root=bb.workspace_root)
        if item["quote"] not in visible:
            errors.append(f"verified_defects: quote missing from {slot}")
    return errors


def record_return(project, packet, detail, charge):
    """Retain failed attempts separately from decisions, without model text."""
    import json
    import os
    import stat
    from .spec import canonical_sha256

    event = {
        "run_id": packet["run_id"], "bundle_sha256": packet["bundle_sha256"],
        "person_id": packet.get("person_id"), "persona": packet["persona"],
        "revision": packet.get("plan_revision"), "reason": detail["reason"],
        "response_sha256": detail["response_sha256"],
        "charge_at": charge["recorded_at"], "charge_sha256": charge["entry_sha256"],
    }
    event["event_sha256"] = canonical_sha256(event)
    directory = project.team_dir
    if directory.resolve() != directory:
        raise ValueError("Review history must stay in the project")
    fd = os.open(directory / "review_returns.jsonl",
                 os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as log:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o077:
            raise ValueError("Review history requires a private regular file")
        log.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")
