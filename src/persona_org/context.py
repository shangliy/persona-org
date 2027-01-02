"""Deterministic Context Compiler enforcing ACL isolation, T2 memory filtering, anonymization, and token budgets."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
import uuid

from .blackboard import BlackboardStore
from .people import PersonRuntime, search_markdown_kb
from .skills_engine import resolve_effective_skills, select_skills_progressive
from .spec import (
    PersonaSpec,
    TeamSpec,
    canonical_sha256,
    load_memory_file,
    normalize_family,
)


class ContextBudgetExceeded(ValueError):
    """Raised when compiled context exceeds persona.context_contract.max_input_tokens."""


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def _filter_private_memory(
    persona: PersonaSpec,
    *,
    workspace_root: Path,
    domain: str,
    compute_tier: str,
    context_tags: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    mp = persona.memory_policy
    if mp["mode"] != "private_persistent" or not mp.get("private_file"):
        return []
    mem_path = workspace_root / mp["private_file"]
    mem = load_memory_file(
        mem_path, expected_persona=persona.name, max_entries=mp["max_entries"]
    )
    tags: dict[str, str] = {
        "domain": domain.strip().casefold(),
        "domains": domain.strip().casefold(),
        "compute_tier": compute_tier.strip().casefold(),
    }
    for k, v in (context_tags or {}).items():
        kl = str(k).strip().casefold()
        vl = str(v).strip().casefold()
        tags[kl] = vl
        if not kl.endswith("s"):
            tags[f"{kl}s"] = vl
        else:
            tags[kl[:-1]] = vl

    selected: list[dict[str, Any]] = []
    for entry in mem["entries"]:
        if entry.get("status") != "active":
            continue
        vw = entry.get("valid_when") or {}
        matched = True
        for cond_key, cond_vals in vw.items():
            ck = str(cond_key).strip().casefold()
            vals = (
                [str(x).strip().casefold() for x in cond_vals]
                if isinstance(cond_vals, list)
                else [str(cond_vals).strip().casefold()]
            )
            if not vals or "any" in vals:
                continue
            actual = tags.get(ck)
            # Only enforce non-'any' condition if the caller supplied that dimension
            # OR if it's the always-present 'domains'/'compute_tier' key.
            if actual is not None and actual not in vals:
                matched = False
                break
            if actual is None and ck not in ("compute_tier",):
                matched = False
                break
        if matched:
            selected.append(entry)
    return selected


def _anonymize_text(
    text: str, *, work_dir: Path, workspace_root: Path
) -> tuple[str, dict[str, str]]:
    """Deterministically strip workspace paths, project folder names, and author lines."""
    redactions: dict[str, str] = {}
    out = text
    replacements = [
        (str(work_dir.resolve()), "[WORK_DIR]"),
        (str(workspace_root.resolve()), "[WORKSPACE_ROOT]"),
        (work_dir.name, "[WORK_ID]"),
    ]
    for src, dst in replacements:
        if src and len(src) >= 3 and src in out:
            out = out.replace(src, dst)
            redactions[dst] = src
    author_re = re.compile(r"(?im)^(?:authors?|byline)\s*:\s*[^\n]+$")
    if author_re.search(out):
        out = author_re.sub("Authors: [REDACTED]", out)
        redactions["Authors: [REDACTED]"] = "author_lines"
    return out, redactions


class ContextAssembler:
    """Compiles an isolated, auditable, SHA-256-sealed context_bundle for a single persona call."""

    def __init__(self, team: TeamSpec, blackboard: BlackboardStore) -> None:
        self.team = team
        self.bb = blackboard

    def compile(
        self,
        persona: PersonaSpec,
        *,
        task_route: str,
        task_prompt: str,
        domain: str = "general",
        context_tags: dict[str, str] | None = None,
        requested_slots: list[str] | None = None,
        disallowed_families: list[str] | None = None,
        extra_forbidden_check: dict[str, Any] | None = None,
        person: PersonRuntime | None = None,
        project_id: str | None = None,
        step_skills: list[str] | None = None,
        team_leader: bool = False,
    ) -> dict[str, Any]:
        if persona.name not in self.team.roster:
            raise ValueError(f"Persona {persona.name!r} is not in team {self.team.name!r}")

        forbidden = set(persona.context_contract["forbids"])
        if extra_forbidden_check:
            leaked = forbidden & set(extra_forbidden_check.keys())
            if leaked:
                raise PermissionError(
                    f"Attempted to inject forbidden context into {persona.name!r}: {sorted(leaked)}"
                )

        public_items = self.bb.read_public_for_persona(
            persona, requested_slots=requested_slots
        )

        compute_tier = "default"
        if "portfolio" in self.bb.slot_defs or (self.bb.workspace_root / "portfolio.json").is_file():
            try:
                pf_item = self.bb.read_verified_slot("portfolio")
                if pf_item and isinstance(pf_item["data"], dict):
                    compute_tier = str(
                        (pf_item["data"].get("compute_budget") or {}).get("api_budget_tier")
                        or "default"
                    )
            except Exception:
                compute_tier = "default"

        mem_entries = _filter_private_memory(
            persona,
            workspace_root=self.bb.workspace_root,
            domain=domain,
            compute_tier=compute_tier,
            context_tags=context_tags,
        )

        anonymize = bool(persona.context_contract["anonymize_sources"])
        redaction_map: dict[str, str] = {}

        sections: list[str] = [
            f"# Persona Contract: {persona.name} ({persona.role_type})",
            persona.body_markdown,
        ]

        if persona.cognitive_profile:
            cp = persona.cognitive_profile
            cp_lines = ["", "## Cognitive Profile & Role Boundaries"]
            if cp.get("objective"):
                cp_lines.append(f"- Objective: `{cp['objective']}`")
            if cp.get("error_aversion"):
                cp_lines.append(f"- Error Aversion: `{cp['error_aversion']}`")
            if cp.get("forbidden_behaviors"):
                cp_lines.append("- Forbidden Behaviors: " + "; ".join(cp["forbidden_behaviors"]))
            sections.extend(cp_lines)

        included_person_cards: list[str] = []
        if person is not None:
            sections.append("")
            sections.append(
                f"## Assigned Individual: {person.spec.display_name} "
                f"(`{person.spec.person_id}`, scope=`{person.spec.scope}`)"
            )
            if person.spec.traits:
                for tr in person.spec.traits:
                    sections.append(f"- Trait: {tr}")
            pcards = person.search_cards(
                task_prompt,
                top_k=5,
                general_only=anonymize,
                exclude_project=(project_id if anonymize else None),
            )
            if pcards:
                sections.append("### Individual Learned Memory (Utility-Ranked FTS5)")
                for pc in pcards:
                    included_person_cards.append(pc["id"])
                    sections.append(
                        f"- [{pc['id']}] ({pc['kind']}, +{pc['helpful']}/-{pc['unhelpful']}) "
                        f"{pc['title']}: {pc['body'][:360]}"
                    )

        # Progressive Disclosure Skill Loading:
        # EffectiveSkills = (Persona.skills U Person.skills U Step.skills) \ Persona.denied_skills
        eff_skills, forced_skills = resolve_effective_skills(
            persona,
            person_skills=(person.spec.skills if person is not None else ()),
            step_skills=list(step_skills or ()),
        )
        disallow_roots = (self.bb.work_dir.resolve(), self.bb.workspace_root.resolve()) if anonymize else ()
        skill_sel = select_skills_progressive(
            eff_skills,
            query=f"{task_route} {task_prompt}",
            workspace_root=self.bb.workspace_root,
            forced_skills=forced_skills,
            max_expanded=2,
            disallow_under=disallow_roots,
            anonymize=anonymize,
        )
        if skill_sel["catalog"]:
            sections.append("")
            sections.append("## Available Skills Catalog (Progressive Disclosure)")
            for item in skill_sel["catalog"]:
                sections.append(
                    f"- `{item['name']}` [{item['source_host']}]: {item['description']}"
                )
        if skill_sel["expanded"]:
            sections.append("")
            sections.append("## Active Expanded Skills (Relevant to Current Step)")
            for item in skill_sel["expanded"]:
                sections.append(f"### Skill: `{item['name']}` ({item['source_host']})")
                sections.append(item["body"])

        # Read-only Knowledge Mounts (Persona + Person), strictly blocking project-internal mounts for blind critics
        all_mounts = list(persona.knowledge_mounts) + (
            list(person.spec.knowledge_mounts) if person is not None else []
        )
        included_mount_cards: list[str] = []
        if all_mounts:
            mount_lines: list[str] = []
            wd_res = self.bb.work_dir.resolve()
            ws_res = self.bb.workspace_root.resolve()
            for m in all_mounts:
                mpath = Path(m["path"]).expanduser()
                if not mpath.is_absolute():
                    mpath = (self.bb.workspace_root / mpath).resolve()
                else:
                    mpath = mpath.resolve()
                if anonymize and (
                    mpath == wd_res
                    or wd_res in mpath.parents
                    or mpath == ws_res
                    or ws_res in mpath.parents
                ):
                    raise PermissionError(
                        f"Blind anonymized persona {persona.name!r} cannot mount project-internal path {mpath}"
                    )
                hits = search_markdown_kb(
                    mpath,
                    query=task_prompt,
                    tags=m.get("tags"),
                    max_cards=int(m.get("max_cards") or 4),
                    anonymize=anonymize,
                    disallow_under=disallow_roots,
                )
                for h in hits:
                    included_mount_cards.append(h["id"])
                    mount_lines.append(
                        f"- [{h['id']}] (+{h['helpful']}/-{h['unhelpful']}) {h['title']}: {h['body'][:320]}"
                    )
            if mount_lines:
                sections.append("")
                sections.append("## Read-Only Knowledge Mounts")
                sections.extend(mount_lines)

        from .leader_review import instructions
        rules = instructions(self.team, persona, team_leader)
        # An explicit empty allowlist denotes an inline proposal, not a missing artifact.
        inline = bool(rules and requested_slots == [] and task_prompt.strip())
        if inline:
            rules.append("For this inline proposal cite the task text with slot $task.")
        sections.extend(
            [
                "",
                "## Decision & Output Contract (MUST RETURN VALID JSON ONLY)",
                json.dumps(persona.decision_contract, indent=2, ensure_ascii=False),
                *rules,
                "",
                f"## Task Route: `{task_route}`",
                task_prompt.strip(),
            ]
        )

        if mem_entries:
            sections.append("")
            sections.append("## Persona Private Memory (Filtered by valid_when)")
            for e in mem_entries:
                sections.append(
                    f"- [{e['id']}] {e['rule']} (invalidated_if: {e['invalidated_if']})"
                )

        sections.append("")
        sections.append("## Public Blackboard Artifacts (Verified Read-Only Snapshot)")
        input_digests: dict[str, str] = {}
        if not public_items:
            sections.append("(No public artifacts present for allowed slots.)")
        for slot, item in public_items.items():
            input_digests[slot] = item["sha256"]
            body = item["text"]
            if anonymize:
                body, rmap = _anonymize_text(
                    body, work_dir=self.bb.work_dir, workspace_root=self.bb.workspace_root
                )
                redaction_map.update(rmap)
            sections.append(f"### Slot: `{slot}` (sha256: `{item['sha256'][:12]}`)")
            sections.append(body)

        prompt_text = "\n\n".join(sections).strip() + "\n"
        if anonymize:
            prompt_text, rmap2 = _anonymize_text(
                prompt_text, work_dir=self.bb.work_dir, workspace_root=self.bb.workspace_root
            )
            redaction_map.update(rmap2)

        est_tokens = estimate_tokens(prompt_text)
        cap = int(persona.context_contract["max_input_tokens"])
        if est_tokens > cap:
            raise ContextBudgetExceeded(
                f"Compiled prompt for {persona.name!r} is ~{est_tokens} tokens > max_input_tokens={cap}. "
                "Compress inputs or increase context_contract.max_input_tokens."
            )

        self.bb.ensure_dirs(self.team.roster)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        run_id = f"{ts}-{persona.name}-{uuid.uuid4().hex[:6]}"
        bdir = self.bb.bundles_dir / run_id
        bdir.mkdir(parents=True, exist_ok=False)

        prompt_path = bdir / "prompt.md"
        prompt_path.write_text(prompt_text, encoding="utf-8")

        if anonymize:
            (bdir / "redaction_map.json").write_text(
                json.dumps(redaction_map, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

        disallowed_norm = sorted({normalize_family(f) for f in (disallowed_families or ())})
        raw_allowed = [str(f).strip().lower() for f in persona.model_policy["allowed_families"]]
        if "any" in raw_allowed:
            eligible_fams = ["any"]
        else:
            eligible_fams = [
                f for f in raw_allowed if normalize_family(f) not in disallowed_norm
            ]
            if not eligible_fams:
                raise ValueError(
                    f"No eligible model family remains for {persona.name!r} after excluding {disallowed_norm}"
                )

        core = {
            "schema_version": 1,
            "run_id": run_id,
            "team": self.team.name,
            "persona": persona.name,
            "persona_sha256": persona.sha256,
            "person_id": person.spec.person_id if person is not None else None,
            "person_display_name": person.spec.display_name if person is not None else None,
            "person_scope": person.spec.scope if person is not None else None,
            "role_type": persona.role_type,
            "tools_mode": persona.tools["mode"],
            "work_dir": str(self.bb.work_dir),
            "workspace_root": str(self.bb.workspace_root),
            "task_route": task_route,
            "domain": domain,
            "context_tags": dict(context_tags or {}),
            "model_policy": {
                **persona.model_policy,
                "disallowed_families": disallowed_norm,
                "eligible_families": eligible_fams,
            },
            "budget_policy": dict(persona.budget_policy or {}),
            "team_leader": team_leader,
            "included_slots": sorted(public_items.keys()),
            "input_digests": input_digests,
            "included_memory_ids": [e["id"] for e in mem_entries],
            "included_person_card_ids": included_person_cards,
            "included_mount_card_ids": included_mount_cards,
            "available_skills": [s["name"] for s in skill_sel["catalog"]],
            "expanded_skills": [s["name"] for s in skill_sel["expanded"]],
            "missing_skills": list(skill_sel["missing"]),
            "blocked_skills": list(skill_sel["blocked"]),
            "anonymized": anonymize,
            "estimated_tokens": est_tokens,
            "prompt_path": str(prompt_path),
            "prompt_sha256": canonical_sha256(prompt_text),
        }
        if inline:
            task = task_prompt.strip()
            if anonymize:
                task, _ = _anonymize_text(task, work_dir=self.bb.work_dir, workspace_root=self.bb.workspace_root)
            # Seal only the task's range. Other prompt sections may contain private memory.
            marker = f"## Task Route: `{task_route}`\n\n"
            if anonymize:
                marker, _ = _anonymize_text(marker, work_dir=self.bb.work_dir, workspace_root=self.bb.workspace_root)
            start = prompt_text.index(marker + task) + len(marker)
            core["inline_task_span"] = [start, start + len(task)]
        bundle = {
            **core,
            "bundle_sha256": canonical_sha256(core),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        (bdir / "context_bundle.json").write_text(
            json.dumps(bundle, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        return bundle
