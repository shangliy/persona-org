"""Org Synthesizer, Global Org Pareto Archive (~/.persona-org/orgs), and Trace-Driven Org Evolution."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from .org_dsl import compile_org_source, decompile_project_to_org_py, parse_org_dsl
from .people import PeopleRegistry
from .project import infer_template_for_goal
from .providers import ProviderRegistry
from .scheduler import TaskScheduler
from .skills_engine import discover_skills
from .spec import canonical_sha256


def default_org_archive_dir() -> Path:
    base = os.environ.get("PERSONA_ORG_HOME")
    if base:
        return Path(base).expanduser().resolve() / "orgs"
    return (Path.home() / ".persona-org" / "orgs").expanduser().resolve()


class OrgArchive:
    """Global SQLite Pareto Archive of high-performing `org.py` blueprints with complexity-aware pruning."""

    def __init__(self, archive_dir: Path | None = None) -> None:
        self.archive_dir = (archive_dir or default_org_archive_dir()).expanduser().resolve()
        self.db_path = self.archive_dir / "org_archive.sqlite3"
        self.blueprints_dir = self.archive_dir / "blueprints"

    def _connect(self) -> sqlite3.Connection:
        self.archive_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS org_blueprints (
                org_id TEXT PRIMARY KEY,
                domain TEXT NOT NULL,
                goal TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                score REAL NOT NULL,
                cost_usd REAL NOT NULL,
                tokens INTEGER NOT NULL,
                role_count INTEGER NOT NULL,
                code_bytes INTEGER NOT NULL,
                pass_rate REAL NOT NULL,
                source_path TEXT NOT NULL,
                notes TEXT NOT NULL,
                recorded_at TEXT NOT NULL
            )
            """
        )
        conn.commit()
        return conn

    def record(
        self,
        *,
        org_id: str,
        org_py_source: str,
        score: float,
        cost_usd: float = 0.0,
        tokens: int = 0,
        pass_rate: float = 1.0,
        notes: str = "",
    ) -> dict[str, Any]:
        """Statically validate and archive an `org.py` blueprint with its empirical performance metrics."""
        ir = parse_org_dsl(org_py_source)
        self.blueprints_dir.mkdir(parents=True, exist_ok=True)
        bp_path = self.blueprints_dir / f"{org_id}.org.py"
        bp_path.write_text(org_py_source.strip() + "\n", encoding="utf-8")
        now = datetime.now(timezone.utc).isoformat()
        code_bytes = len(org_py_source.encode("utf-8"))
        sha = canonical_sha256(org_py_source)

        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO org_blueprints
                (org_id, domain, goal, sha256, score, cost_usd, tokens, role_count, code_bytes, pass_rate, source_path, notes, recorded_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    org_id,
                    ir.project.domain,
                    ir.project.goal,
                    sha,
                    float(score),
                    round(float(cost_usd), 6),
                    int(tokens),
                    len(ir.people),
                    code_bytes,
                    float(pass_rate),
                    str(bp_path),
                    notes.strip(),
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return {
            "org_id": org_id,
            "domain": ir.project.domain,
            "score": float(score),
            "cost_usd": round(float(cost_usd), 6),
            "role_count": len(ir.people),
            "code_bytes": code_bytes,
            "source_path": str(bp_path),
        }

    def list_all(self, *, domain: str | None = None) -> list[dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        conn = self._connect()
        try:
            if domain:
                rows = conn.execute(
                    "SELECT * FROM org_blueprints WHERE domain = ? ORDER BY score DESC, cost_usd ASC",
                    (domain,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM org_blueprints ORDER BY score DESC, cost_usd ASC"
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def pareto_frontier(self, *, domain: str | None = None) -> list[dict[str, Any]]:
        """Return non-dominated org blueprints maximizing score while minimizing cost_usd and role_count."""
        rows = self.list_all(domain=domain)
        front: list[dict[str, Any]] = []
        for a in rows:
            dominated = False
            for b in rows:
                if b["org_id"] == a["org_id"]:
                    continue
                better_or_eq = (
                    b["score"] >= a["score"]
                    and b["cost_usd"] <= a["cost_usd"]
                    and b["role_count"] <= a["role_count"]
                )
                strictly_better = (
                    b["score"] > a["score"]
                    or b["cost_usd"] < a["cost_usd"]
                    or b["role_count"] < a["role_count"]
                )
                if better_or_eq and strictly_better:
                    dominated = True
                    break
            if not dominated:
                front.append(a)
        front.sort(key=lambda r: (-r["score"], r["cost_usd"], r["role_count"]))
        return front

    @staticmethod
    def evaluate_admission(
        baseline: dict[str, Any],
        candidate: dict[str, Any],
        *,
        min_gain_if_more_complex: float = 0.05,
        max_cost_multiplier: float = 1.5,
    ) -> dict[str, Any]:
        """Complexity-aware CLS-RSI admission gate preventing Multi-Agent Theater (bloat without gain)."""
        score_delta = float(candidate["score"]) - float(baseline["score"])
        more_roles = int(candidate["role_count"]) > int(baseline["role_count"])
        larger_code = int(candidate.get("code_bytes", 0)) > int(baseline.get("code_bytes", 0)) * 1.2
        base_cost = float(baseline.get("cost_usd") or 0.0)
        cand_cost = float(candidate.get("cost_usd") or 0.0)
        cost_ratio = (cand_cost / base_cost) if base_cost > 0 else 1.0

        reasons: list[str] = []
        if score_delta < 0.0:
            reasons.append(f"Score regressed ({score_delta:+.4f} < 0)")
        if (more_roles or larger_code) and score_delta < min_gain_if_more_complex:
            reasons.append(
                f"Complexity prune rule failed: adding roles/code requires >= +{min_gain_if_more_complex:.2f} gain "
                f"(got {score_delta:+.4f}, roles {baseline['role_count']}->{candidate['role_count']})"
            )
        if base_cost > 0 and cost_ratio > max_cost_multiplier:
            reasons.append(f"Cost tax {cost_ratio:.2f}x exceeds cap {max_cost_multiplier:.2f}x")

        return {
            "admitted": len(reasons) == 0,
            "score_delta": round(score_delta, 4),
            "cost_ratio": round(cost_ratio, 3),
            "reasons": reasons,
        }


def diagnose_project_org(sched: TaskScheduler) -> dict[str, Any]:
    """Trace-driven fault attribution on a project's blackboard, gates & calibration recommending surgical `org.py` mutations."""
    all_records = sched.bb.read_decisions()
    decisions = [r for r in all_records if r.get("record_type") == "DECISION"]
    resolutions = [r for r in all_records if r.get("record_type") == "HUMAN_RESOLUTION"]
    state = sched.load_state()
    suggestions: list[dict[str, str]] = []

    req_changes = [d for d in decisions if d.get("verdict") in ("REQUEST_CHANGES", "REJECT", "REVISE_HYPOTHESIS")]
    gate_fails = [d for d in decisions if d.get("verdict") == "GATE_FAIL"]
    waived_het = [d for d in decisions if d.get("heterogeneity_waived")]
    declared_gates = getattr(sched.team, "gates", None) or {}
    has_parallel = any(
        bool(st.get("parallel_group"))
        for rspec in sched.team.task_routes.values()
        for st in (rspec.get("steps") or [])
    )

    # 1. Missing deterministic Gate when real rejections/gate-less coding failures occurred
    domain = sched.project.spec.domain if sched.project else "general"
    if not declared_gates and (len(req_changes) >= 1 or domain in ("software-dev", "coding-software", "rsi-benchmark")):
        suggestions.append(
            {
                "kind": "missing_deterministic_gate",
                "mutation": "Add a native `Gate('verify_gate', cmd='pytest -q', require_non_empty_diff=True, output_slot=slot_gate_report)` and append `gate_verify.check()` to `Loop(steps=[...])`.",
                "evidence": f"declared_gates=0, reject_or_request_changes={len(req_changes)}, domain={domain}",
            }
        )

    # 2. Gate failures trace analysis (empty diff, prose-only unchanged diff, or regressions)
    if gate_fails:
        failure_kinds: set[str] = set()
        for gf in gate_fails:
            for msg in (gf.get("payload") or {}).get("failures") or []:
                head = str(msg).split(":", 1)[0].strip()
                if head:
                    failure_kinds.add(head)
        suggestions.append(
            {
                "kind": "deterministic_gate_failures",
                "mutation": "Graduate recurring gate failure patterns into a builder `SKILL.md` (`porg people graduate`) and feed `gate_report` into the builder's `reads`.",
                "evidence": f"gate_fails={len(gate_fails)}, kinds={sorted(failure_kinds)}",
            }
        )

    # 3. Single-draft anchoring: repeated rejections on a serial single-builder topology
    rej_rounds = int(state.get("rejected_rounds") or 0)
    if (rej_rounds >= 2 or len(req_changes) >= 2) and not has_parallel:
        suggestions.append(
            {
                "kind": "single_draft_anchoring",
                "mutation": "Evolve single serial builder into `Parallel(builder_a.handoff(...), builder_b.handoff(...))` independent solution tournament before blind critique.",
                "evidence": f"reject_or_request_changes={len(req_changes)}, rejected_rounds={rej_rounds}, parallel_groups=0",
            }
        )

    # 4. Same-family blind-spot risk when heterogeneity was waived
    if waived_het:
        suggestions.append(
            {
                "kind": "same_family_blind_spot",
                "mutation": "Bind blind referee to a distinct model family via `distinct_from=[builder]` instead of waiving heterogeneity.",
                "evidence": f"heterogeneity_waived_decisions={len(waived_het)}/{len(decisions)}",
            }
        )

    # 5. Check Person calibration anomalies (validator failures, prose-only rebuttals, low human approval)
    for role in sched.team.roster:
        p_rt = sched.resolve_person_for_role(role)
        if p_rt is None:
            continue
        cal = p_rt.load_calibration()
        if int(cal.get("prose_only_rebuttals") or 0) > 0:
            suggestions.append(
                {
                    "kind": "builder_discipline",
                    "mutation": f"Add concrete verification skill or tighter `must_modify` slots for `{p_rt.spec.person_id}` ({role}).",
                    "evidence": f"prose_only_rebuttals={cal['prose_only_rebuttals']}",
                }
            )
        if int(cal.get("validator_failures") or 0) > 0:
            suggestions.append(
                {
                    "kind": "validator_friction",
                    "mutation": f"Add a learned FTS5 card explaining exact anchor/schema rules to `{p_rt.spec.person_id}` ({role}).",
                    "evidence": f"validator_failures={cal['validator_failures']}",
                }
            )
        overrides = int(cal.get("human_overrides") or 0)
        approvals = int(cal.get("human_approvals") or 0)
        if overrides > 0 and (approvals + overrides) >= 2 and (overrides / (approvals + overrides)) >= 0.4:
            suggestions.append(
                {
                    "kind": "advisor_miscalibration",
                    "mutation": f"Swap or pair `{p_rt.spec.person_id}` ({role}) with a heterogeneous peer (`Parallel(...)`) or tighten `validators`.",
                    "evidence": f"human_overrides={overrides}/{approvals + overrides}",
                }
            )

    # 6. Check blind critic validator coverage
    for role in sched.team.roster:
        pspec = sched.personas[role]
        if pspec.context_contract.get("anonymize_sources") and not pspec.decision_contract.get("validators"):
            suggestions.append(
                {
                    "kind": "weak_audit_gate",
                    "mutation": f"Add `validators=['evidence_anchor_required']` to blind role `{role}` in org.py.",
                    "evidence": f"blind role `{role}` currently has 0 code validators",
                }
            )

    # 7. Check budget concentration
    if sched.project is not None:
        b = sched.project.budget_summary()
        if b["max_total_usd"] > 0 and (b["spent_usd"] / b["max_total_usd"]) > 0.75:
            suggestions.append(
                {
                    "kind": "cost_pressure",
                    "mutation": "Add per-step `max_cost_per_step_usd` caps on scout/builder roles and route non-critical turns to a faster model.",
                    "evidence": f"spent=${b['spent_usd']:.2f}/${b['max_total_usd']:.2f} (>75%)",
                }
            )

    if not suggestions:
        suggestions.append(
            {
                "kind": "healthy_minimal_org",
                "mutation": "Current organization topology is healthy; record it into the global Org Pareto Archive (`porg evolve record`) once accepted.",
                "evidence": f"decisions={len(decisions)}, human_resolutions={len(resolutions)}, rejected_rounds={rej_rounds}",
            }
        )

    return {
        "workspace": str(sched.workspace_root),
        "team": sched.team.name,
        "decisions_count": len(decisions),
        "request_changes_count": len(req_changes),
        "gate_fails_count": len(gate_fails),
        "rejected_rounds": rej_rounds,
        "declared_gates": sorted(declared_gates.keys()),
        "suggestions": suggestions,
    }


def evolve_org_py(
    sched: TaskScheduler,
    *,
    gate_cmd: str = "pytest -q",
    apply: bool = False,
    out_path: Path | None = None,
) -> dict[str, Any]:
    """Trace-driven deterministic mutation of a project's `org.py` (statically verified via `parse_org_dsl`)."""
    diag = diagnose_project_org(sched)
    kinds = {s["kind"] for s in diag["suggestions"]}
    src = decompile_project_to_org_py(sched.workspace_root, team_name=sched.team.name)
    applied_mutations: list[str] = []

    # Mutation 1: Inject `evidence_anchor_required` onto blind roles missing validators
    if "weak_audit_gate" in kinds:
        new_lines: list[str] = []
        for ln in src.splitlines():
            if "blind=True" in ln and "validators=" not in ln and ln.rstrip().endswith(")"):
                ln = ln.rstrip()[:-1] + ", validators=['evidence_anchor_required'])"
                applied_mutations.append("added_blind_evidence_anchor_validator")
            new_lines.append(ln)
        src = "\n".join(new_lines) + "\n"

    # Mutation 2: Inject native deterministic `Gate(...)` + `slot_gate_report` + `gate_verify.check()`
    if "missing_deterministic_gate" in kinds and "Gate(" not in src:
        lines = src.splitlines()
        loop_idx = next((i for i, ln in enumerate(lines) if "Loop(" in ln), len(lines))
        insert_block: list[str] = []
        if "slot_gate_report" not in src:
            # Find reader vars (all Person vars)
            pvars = [
                ln.split("=", 1)[0].strip()
                for ln in lines
                if "= Person." in ln or "= Person(" in ln
            ]
            readers_s = f"[{', '.join(pvars)}]" if pvars else "[]"
            insert_block.append(
                f"slot_gate_report = Slot('gate_report', 'gate_report.json', read={readers_s}, format='json')"
            )
        insert_block.append(
            f"gate_verify = Gate('verify_gate', cmd={gate_cmd!r}, require_non_empty_diff=True, output_slot=slot_gate_report)"
        )
        insert_block.append("")
        lines = lines[:loop_idx] + insert_block + lines[loop_idx:]
        # Append gate_verify.check() right before closing `])` of Loop
        for i in range(len(lines) - 1, -1, -1):
            if lines[i].strip() == "])":
                lines.insert(i, "    gate_verify.check(),")
                break
        src = "\n".join(lines) + "\n"
        applied_mutations.append("injected_native_verify_gate")

    # Fail-closed static AST validation of evolved org.py
    ir = parse_org_dsl(src)
    target = (out_path or (sched.workspace_root / "org.evolved.py")).resolve()
    target.write_text(src, encoding="utf-8")

    result: dict[str, Any] = {
        "status": "evolved" if applied_mutations else "unchanged",
        "diagnosis": diag,
        "applied_mutations": applied_mutations,
        "evolved_path": str(target),
        "org_sha256": ir.source_sha256,
        "gates": [g.name for g in ir.gates],
    }
    if apply:
        compiled = compile_org_source(src, sched.workspace_root, force=True)
        result["compiled"] = compiled
    return result


def _pick_best_person(all_people: list[dict[str, Any]], role: str) -> dict[str, Any] | None:
    cands = [p for p in all_people if p["persona"] == role]
    if not cands:
        return None
    def _rank(p: dict[str, Any]) -> tuple[float, int, int, str]:
        cal = p["calibration"]
        vpass = float(cal.get("validator_pass_rate") or 1.0)
        happ = float(cal["human_approval_rate"]) if cal.get("human_approval_rate") is not None else 0.85
        return (round(vpass * happ, 4), int(cal.get("total_steps") or 0), int(cal.get("active_cards") or 0), p["person_id"])
    cands.sort(key=_rank, reverse=True)
    return cands[0]


def synthesize_org(
    idea: str,
    *,
    workspace_root: Path | None = None,
    domain: str | None = None,
    budget_usd: float = 25.0,
    archive: OrgArchive | None = None,
) -> dict[str, Any]:
    """Synthesize an optimal minimal, statically-verified `org.py` grounded in calibrated global People, Skills, Providers, and Org Pareto Archive."""
    tmpl, dom = infer_template_for_goal(idea, domain_hint=domain)
    reg_ppl = PeopleRegistry(workspace_root)
    all_people = reg_ppl.list_all(include_inactive=False)
    avail_skills = discover_skills(workspace_root)
    arc = archive or OrgArchive()
    pareto_refs = arc.pareto_frontier(domain=dom)[:2]

    # Pick available heterogeneous providers (best-effort)
    prov_reg = ProviderRegistry()
    ready_fams: list[tuple[str, str]] = []
    seen_fams: set[str] = set()
    for p in prov_reg.detect_available():
        if p["available"] and p["name"] != "subagent" and p["family"] not in seen_fams:
            ready_fams.append((p["name"], p["family"]))
            seen_fams.add(p["family"])
    p_builder_prov = ready_fams[0][0] if len(ready_fams) >= 1 else None
    p_critic_prov = ready_fams[1][0] if len(ready_fams) >= 2 else None

    # Domain-tailored minimal 3-role topology (Builder + Blind Referee + Advisor -> avoids Multi-Agent Theater!)
    presets: dict[str, dict[str, Any]] = {
        "research-paper": {
            "builder": ("phd_student", "student_writer", ["paper-craft", "pub-figures", "de-ai-polish"]),
            "referee": ("reviewer", "rev_strict", []),
            "advisor": ("professor", "prof_advisor", ["pre-submit-review", "verifiable-gate"]),
            "slots": [
                ("manuscript", "paper/main.tex", True, False),
                ("eval_logs", "out/eval_report.txt", False, True),
            ],
            "human_gate": ["READY_TO_SUBMIT"],
            "validators": ["evidence_anchor_required"],
        },
        "coding-software": {
            "builder": ("engineer", "eng_builder", ["pale-app-pre-submit-gate", "verifiable-gate"]),
            "referee": ("blind_reviewer", "rev_security", []),
            "advisor": ("architect", "arch_lead", ["verifiable-gate"]),
            "slots": [
                ("spec", "SPEC.md", True, False),
                ("diff", "changes.diff", True, False),
                ("test_report", "test_report.txt", False, True),
            ],
            "human_gate": ["APPROVE_MERGE"],
            "validators": ["evidence_anchor_required"],
        },
        "gtm-brand": {
            "builder": ("gtm_operator", "gtm_writer", ["de-ai-polish"]),
            "referee": ("skeptical_buyer", "buyer_cold", []),
            "advisor": ("brand_strategist", "brand_lead", []),
            "slots": [
                ("draft", "draft.md", True, False),
                ("brand_kit", "brand_kit.md", False, True),
            ],
            "human_gate": ["READY_TO_PUBLISH"],
            "validators": ["prose_anti_slop"],
        },
        "content-creator": {
            "builder": ("creator_writer", "script_writer", ["de-ai-polish"]),
            "referee": ("cold_audience", "viewer_cold", []),
            "advisor": ("creative_director", "director_lead", []),
            "slots": [
                ("script", "script.md", True, False),
                ("brief", "creative_brief.md", False, True),
            ],
            "human_gate": ["READY_TO_PRODUCE"],
            "validators": ["prose_anti_slop"],
        },
        "rsi-benchmark": {
            "builder": ("rsi_engineer", "eng_rsi", ["verifiable-gate", "research-loop"]),
            "referee": ("benchmark_critic", "critic_bench", []),
            "advisor": ("principal_architect", "arch_principal", ["verifiable-gate", "milestone-dual-audit"]),
            "slots": [
                ("harness_diff", "harness.diff", True, False),
                ("eval_report", "eval_report.json", True, False),
                ("frontier_landscape", "frontier_landscape.md", False, True),
            ],
            "human_gate": ["PROMOTE_HARNESS", "ROLLBACK_AND_PIVOT"],
            "validators": ["evidence_anchor_required"],
        },
    }
    cfg = presets.get(dom, presets["coding-software"])
    b_role, b_default_id, b_pref_sk = cfg["builder"]
    r_role, r_default_id, _ = cfg["referee"]
    a_role, a_default_id, a_pref_sk = cfg["advisor"]

    # Zero-copy recruitment of highest-calibrated existing People if available
    b_pick = _pick_best_person(all_people, b_role)
    r_pick = _pick_best_person(all_people, r_role)
    a_pick = _pick_best_person(all_people, a_role)

    b_id = b_pick["person_id"] if b_pick else b_default_id
    r_id = r_pick["person_id"] if r_pick else r_default_id
    a_id = a_pick["person_id"] if a_pick else a_default_id

    b_skills = [s for s in b_pref_sk if s in avail_skills]
    a_skills = [s for s in a_pref_sk if s in avail_skills]

    b_prov_arg = f", provider={p_builder_prov!r}" if p_builder_prov else ""
    r_prov_arg = f", provider={p_critic_prov!r}" if p_critic_prov else ""
    b_sk_arg = f", skills={b_skills!r}" if b_skills else ""
    a_sk_arg = f", skills={a_skills!r}" if a_skills else ""

    lines = [
        f'"""Synthesized minimal OrgDSL (`org.py`) for domain `{dom}`."""',
        "",
        f"project = Project({idea.strip()!r}, domain={dom!r}, budget_usd={float(budget_usd)})",
        "",
        "# 1. Zero-copy recruitment / instantiation of concrete People",
        f"builder = Person.use({b_id!r}, Persona.{b_role}, write=True{b_prov_arg}{b_sk_arg})",
        f"critic = Person.use({r_id!r}, Persona.{r_role}, blind=True, distinct_from=[builder], validators={cfg['validators']!r}{r_prov_arg})",
        f"advisor = Person.use({a_id!r}, Persona.{a_role}, distinct_from=[builder]{a_sk_arg})",
        "",
        "# 2. Isolated Blackboard Spaces (blind_hidden slots are statically blocked from blind critics)",
    ]
    blind_reads: list[str] = []
    all_reads: list[str] = []
    primary_slot = cfg["slots"][0][0]
    for sname, spath, blind_can_read, blind_hidden in cfg["slots"]:
        all_reads.append(sname)
        if blind_can_read:
            blind_reads.append(sname)
            lines.append(f"{sname} = Slot({sname!r}, {spath!r}, write=[builder], read=[advisor, critic])")
        else:
            lines.append(f"{sname} = Slot({sname!r}, {spath!r}, write=[builder], read=[advisor], blind_hidden=True)")

    use_gate = dom in ("coding-software", "software-dev", "rsi-benchmark")
    if use_gate:
        lines.extend(
            [
                "gate_report = Slot('gate_report', 'gate_report.json', read=[builder, advisor, critic], format='json')",
                "verify_gate = Gate('verify_gate', cmd='pytest -q', require_non_empty_diff=True, output_slot=gate_report)",
            ]
        )

    lines.extend(
        [
            "",
            "# 3. Anti-sycophancy execution loop with deterministic gate & HITL sign-off",
            f"workflow = Loop(name='main_cycle', max_rounds=3, human_gate={cfg['human_gate']!r}, steps=[",
            f"    critic.blind_review(reads=[{', '.join(blind_reads)}]),",
            f"    advisor.verdict(reads=[{', '.join(all_reads)}, 'decisions']),",
            f"    builder.evidence_rebuttal(reads=[{', '.join(all_reads)}, 'decisions'], must_modify=[{primary_slot}]),",
        ]
    )
    if use_gate:
        lines.append("    verify_gate.check(),")
    lines.append("])")
    org_source = "\n".join(lines) + "\n"

    # Statically verify synthesized org.py before returning (guaranteed 100% compilable!)
    ir = parse_org_dsl(org_source)
    return {
        "status": "synthesized",
        "domain": dom,
        "template_hint": tmpl,
        "org_py": org_source,
        "org_sha256": ir.source_sha256,
        "recruited_existing_people": [
            x["person_id"] for x in (b_pick, r_pick, a_pick) if x is not None
        ],
        "matched_skills": {"builder": b_skills, "advisor": a_skills},
        "pareto_references": [
            {"org_id": r["org_id"], "score": r["score"], "cost_usd": r["cost_usd"], "role_count": r["role_count"]}
            for r in pareto_refs
        ],
    }
