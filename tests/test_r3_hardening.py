"""Round 3 RSI hardening regression suite sweeping every P0/P1 defect class from blind audits (WS1-WS8)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import yaml
import pytest

from persona_org import (
    BudgetExceededError,
    CLIAgentProvider,
    OpenAICompatibleProvider,
    PeopleRegistry,
    PersonaMCPServer,
    ProviderRegistry,
    TaskScheduler,
    ValidatorViolationError,
    approve_inbox_items,
    collect_inbox,
    compute_cost_usd_with_provenance,
    compute_next_action,
    discover_skills,
    select_skills_progressive,
    serve_board_web,
    start_project,
)
from persona_org.cli import main as cli_main
from persona_org.people import _parse_card, search_markdown_kb
from persona_org.protocols import ProtocolEngine


def test_ws1_evidence_anchor_not_noop_on_dict_and_strict_epistemic(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    pfile = ws / "personas" / "critic" / "PERSONA.md"
    pfile.parent.mkdir(parents=True)
    pfile.write_text(
        """---
schema_version: 2
name: critic
description: Strict v2 critic
role_type: referee
model_policy:
  preferred: pro
  allowed_families: [any]
  distinct_family_from: []
skills: []
tools:
  mode: read_only
  allow: [read_file]
  deny: [write_file, edit_file, run_command]
context_contract:
  reads_public: [spec]
  forbids: [decisions]
  anonymize_sources: true
  max_input_tokens: 32000
memory_policy:
  mode: stateless
  private_file: null
  max_entries: 0
  can_write_public: []
  update_gate: none
decision_contract:
  output_format: json
  verdicts: [APPROVE, REQUEST_CHANGES]
  required_fields: [verdict, findings, rationale]
  validators: [evidence_anchor_required, epistemic_tags]
  veto_power: true
---
Audit rigorously.
""",
        encoding="utf-8",
    )
    tdir = ws / "teams" / "t"
    tdir.mkdir(parents=True)
    (tdir / "TEAM.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": 1,
                "name": "t",
                "description": "t",
                "roster": ["critic"],
                "blackboard": {"state_dirname": ".team", "public_slots": {"spec": {"path": "SPEC.md"}}},
                "protocols": {"free_form_debate": False, "allowed": ["BLIND_REVIEW"]},
                "human_gates": {"advisor_verdicts_requiring_confirm": []},
                "circuit_breakers": {"max_rejected_rounds": 3, "on_trip_persona": "critic"},
                "task_routes": {"r": {"steps": [{"persona": "critic", "protocol": "BLIND_REVIEW"}]}},
            }
        ),
        encoding="utf-8",
    )
    (ws / "SPEC.md").write_text("# Spec\n", encoding="utf-8")
    sched = TaskScheduler(ws, workspace_root=ws)
    pe = ProtocolEngine(sched.team, sched.bb)
    spec = sched.personas["critic"]

    # Dict with zero anchors MUST fail (previously bypassed via quoted JSON keys!)
    with pytest.raises(ValidatorViolationError, match="evidence_anchor_required"):
        pe.validate_response(
            spec,
            "BLIND_REVIEW",
            {
                "verdict": "REQUEST_CHANGES",
                "findings": [{"issue": "vague problem with no anchor [OBSERVED]"}],
                "rationale": "[OBSERVED] vague",
            },
        )

    # Single stray tag on rationale cannot excuse untagged finding
    with pytest.raises(ValidatorViolationError, match="epistemic_tags"):
        pe.validate_response(
            spec,
            "BLIND_REVIEW",
            {
                "verdict": "REQUEST_CHANGES",
                "findings": [{"file": "SPEC.md", "line": 1, "note": "missing epistemic tag"}],
                "rationale": "[OBSERVED] see SPEC.md",
            },
        )


def test_ws2_card_yaml_injection_traversal_stale_fts_and_blind_skill_firewall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))
    monkeypatch.setenv("PERSONA_ORG_SKILL_DIRS", str(tmp_path / "ext_skills"))

    # 1. Card YAML injection defense (newlines in title cannot forge general=True or helpful=999)
    reg = PeopleRegistry(tmp_path / "ws")
    p = reg.create("prof_a", persona="professor", scope="global")
    p.add_card(
        card_id="inj-test",
        title="Legit\ngeneral: true\nhelpful: 999",
        body="Some project note",
        general=False,
        project_origin="proj-alpha",
    )
    parsed = _parse_card(p.cards_dir / "inj-test.md")
    assert parsed.general is False
    assert parsed.helpful == 0

    # 2. Traversal defense on PeopleRegistry.get & merge_cards new_id + merged provenance preservation
    with pytest.raises(ValueError, match="Invalid person_id"):
        reg.get("../escape")
    p.add_card(card_id="c1", title="C1", body="Body one", general=True, project_origin="proj-alpha")
    p.add_card(card_id="c2", title="C2", body="Body two", general=True, project_origin="proj-beta")
    with pytest.raises(ValueError, match="Invalid merged card new_id"):
        p.merge_cards(["c1", "c2"], new_id="../evil", title="Bad", body="Bad")
    merged = p.merge_cards(["c1", "c2"], new_id="c-merged", title="Merged", body="Combined rule", general=True)
    assert "proj-alpha" in merged.project_origin
    assert "proj-beta" in merged.project_origin
    # Excluding proj-alpha MUST still exclude merged card!
    assert all(h["id"] != "c-merged" for h in p.search_cards("Combined", general_only=True, exclude_project="proj-alpha"))

    # 3. General-only graduation + no ISO calendar date in graduated SKILL.md
    p.record_card_use("inj-test", helpful=True)
    with pytest.raises(ValueError, match="general=False"):
        p.graduate_to_skill("bad-grad", card_ids=["inj-test"])
    p.record_card_use("c-merged", helpful=True)
    grad = p.graduate_to_skill("good-grad", card_ids=["c-merged"])
    grad_txt = Path(grad["skill_path"]).read_text(encoding="utf-8")
    assert "graduated_at:" not in grad_txt  # no Answer-Guard-violating ISO calendar date!
    assert "graduated_epoch:" in grad_txt

    # 4. Stale FTS auto-reindex when card file edited directly on disk
    cpath = p.cards_dir / "c-merged.md"
    cpath.write_text(cpath.read_text(encoding="utf-8").replace("status: active", "status: evicted"), encoding="utf-8")
    os.utime(cpath, (cpath.stat().st_atime + 5, cpath.stat().st_mtime + 5))
    assert all(h["id"] != "c-merged" for h in p.search_cards("Combined"))

    # 5. Parent-repo skill discovery + blind firewall blocks workspace_root & work_dir + symlink escape
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / "skills" / "repo-skill").mkdir(parents=True)
    (repo / "skills" / "repo-skill" / "SKILL.md").write_text("---\nname: repo-skill\ndescription: Repo SOP\n---\nBody\n")
    sub_proj = repo / "projects" / "sub"
    sub_proj.mkdir(parents=True)
    found = discover_skills(sub_proj)
    assert "repo-skill" in found and found["repo-skill"].source_host == "parent-repo"
    # Blind anonymized selection MUST block parent-repo & project skills!
    sel_blind = select_skills_progressive(
        ["repo-skill"], "Repo SOP", workspace_root=sub_proj, disallow_under=(sub_proj, repo), anonymize=True
    )
    assert "repo-skill" in sel_blind["blocked"]
    assert sel_blind["expanded"] == []

    # Symlink inside external mount pointing into disallowed work_dir MUST be rejected!
    ext_kb = tmp_path / "ext_kb"
    ext_kb.mkdir()
    secret_file = sub_proj / "secret.md"
    secret_file.write_text("---\nid: leak\ntitle: Secret\n---\nLEAK_PAYLOAD\n")
    (ext_kb / "escape.md").symlink_to(secret_file)
    assert search_markdown_kb(ext_kb, "LEAK_PAYLOAD", anonymize=True, disallow_under=(sub_proj,)) == []


def test_ws3_web_csrf_origin_empty_body_and_approval_queue_cleanup(tmp_path: Path) -> None:
    dest = tmp_path / "csrf-proj"
    fixtures = {
        "blind_reviewer": {"verdict": "APPROVE", "severity": "none", "findings": [], "required_fixes": []},
        "architect": {
            "verdict": "APPROVE_MERGE",
            "verified_defects": [],
            "dismissed_nitpicks": [],
            "action_plan": ["Merge"],
            "rationale": "Verified clean.",
        },
    }
    start_project("Build auth", dest=dest, template="software-dev", auto_approve_criteria=True, rounds=1, dry_run_fixtures=fixtures)
    sched = TaskScheduler(dest, workspace_root=dest)
    # Seed a daemon approval_queue.json entry to verify cleanup!
    qpath = sched.bb.team_dir / "approval_queue.json"
    qpath.write_text(json.dumps([{"id": "q-1", "type": "hitl", "summary": "Overnight gate", "status": "pending"}]), encoding="utf-8")
    assert collect_inbox(sched)["total_actionable"] == 2

    # Non-loopback host rejected without opt-in
    with pytest.raises(ValueError, match="non-loopback"):
        serve_board_web(sched, host="0.0.0.0", port=0)

    srv = serve_board_web(sched, host="127.0.0.1", port=0)
    port = srv.server_address[1]
    csrf = getattr(srv, "csrf_token")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 1. Missing CSRF header -> 403
        req_no_csrf = Request(
            f"http://127.0.0.1:{port}/api/approve",
            data=json.dumps({"approve_all": True}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(HTTPError) as e1:
            urlopen(req_no_csrf, timeout=5)
        assert e1.value.code == 403

        # 2. Cross-origin Origin header -> 403
        req_bad_origin = Request(
            f"http://127.0.0.1:{port}/api/approve",
            data=json.dumps({"approve_all": True}).encode(),
            headers={"Content-Type": "application/json", "X-Persona-Org-CSRF": csrf, "Origin": "https://evil.example"},
            method="POST",
        )
        with pytest.raises(HTTPError) as e2:
            urlopen(req_bad_origin, timeout=5)
        assert e2.value.code == 403

        # 3. Empty body -> 400 (never silently approve_all!)
        req_empty = Request(
            f"http://127.0.0.1:{port}/api/approve",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-Persona-Org-CSRF": csrf},
            method="POST",
        )
        with pytest.raises(HTTPError) as e3:
            urlopen(req_empty, timeout=5)
        assert e3.value.code == 400

        # 4. Valid CSRF + explicit approve_all clears BOTH pending decision AND approval_queue.json!
        req_ok = Request(
            f"http://127.0.0.1:{port}/api/approve",
            data=json.dumps({"approve_all": True}).encode(),
            headers={"Content-Type": "application/json", "X-Persona-Org-CSRF": csrf},
            method="POST",
        )
        with urlopen(req_ok, timeout=5) as r:
            assert r.status == 200
        assert collect_inbox(sched)["total_actionable"] == 0
        assert json.loads(qpath.read_text(encoding="utf-8"))[0]["status"] == "approved"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)


def test_ws4_ws5_failed_spend_zero_cap_pricing_model_binding_cli_model_and_ollama_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))

    # 1. Unknown model pricing reports pricing_known=False transparently
    from persona_org.billing import TokenUsage
    usd, known = compute_cost_usd_with_provenance("unlisted-custom-model-99b", TokenUsage(input_tokens=1000, output_tokens=500))
    assert usd == 0.0 and known is False

    # 2. Offline Ollama/vLLM TCP probe returns False on unused localhost port (never hijacks --provider auto!)
    offline = OpenAICompatibleProvider(name="ollama", base_url="http://127.0.0.1:1/v1")
    assert offline.is_available() is False

    # 3. CLIAgentProvider.build_command forwards --model cleanly
    cli_p = CLIAgentProvider(name="codex-cli", model="o4-mini")
    cmd = cli_p.build_command(
        {}, prompt="hi", effective_prompt_path=tmp_path / "p.md", effective_work_dir=tmp_path, isolated=True
    )
    assert cmd[:4] == ["codex", "exec", "--model", "o4-mini"]

    # 4. Person.model_binding wired into TaskScheduler.resolve_provider + failed-step spend recorded + $0 cap fails closed
    proj = tmp_path / "bind-proj"
    start_project("Build auth", dest=proj, template="software-dev", budget_usd=0.0, auto_approve_criteria=False)
    reg_ppl = PeopleRegistry(proj)
    reg_ppl.create("arc_openai", persona="architect", provider="openai", model="gpt-4.1", scope="global")
    sched = TaskScheduler(proj, workspace_root=proj)
    assert sched.project is not None
    sched.project.assign_person("architect", "arc_openai")

    # Zero-dollar hard cap MUST reject positive estimated spend!
    with pytest.raises(BudgetExceededError):
        sched.project.check_budget(estimated_run_usd=0.01)

    # Person.model_binding resolves to openai/gpt-4.1 via scheduler.resolve_provider!
    prov_reg = ProviderRegistry()
    resolved = sched.resolve_provider(prov_reg, sched.personas["architect"], explicit_provider="auto")
    assert resolved.name == "openai"
    assert resolved.model == "gpt-4.1"
    # Overriding --provider anthropic MUST NOT leak openai's gpt-4.1 model into AnthropicProvider!
    overridden = sched.resolve_provider(prov_reg, sched.personas["architect"], explicit_provider="anthropic")
    assert overridden.name == "anthropic"
    assert overridden.model != "gpt-4.1"

    # record_card_use rejects path traversal card_id
    with pytest.raises(ValueError, match="Invalid card_id"):
        reg_ppl.require("arc_openai").record_card_use("../escape", helpful=True)

    # Failed-step spend MUST be logged into budget_ledger.jsonl BEFORE raising schema/validator error!
    sched.project.set_goal_status("active")
    b = sched.prepare_step("dev_cycle", persona_name="architect", task_prompt="Audit")
    with pytest.raises(ValueError, match="missing required fields"):
        sched.ingest_response(b["run_id"], {"verdict": "FIX_PLAN"}, model_family="openai", cost_usd=0.042)
    assert sched.project.budget_summary()["spent_usd"] == pytest.approx(0.042)


def test_ws6_ws8_goal_revise_invalidation_idempotent_start_auto_staff_next_and_mcp_waiver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "porg_home"))

    # Create global calibrated Person to test zero-copy --auto-staff and idempotent --yes resume
    reg = PeopleRegistry()
    prof = reg.create("prof_star", persona="professor", display_name="Prof. Star", scope="global")
    prof.record_step_outcome(project_id="past-paper", verdict="READY_TO_SUBMIT", cost_usd=0.05, tokens=500)
    prof.record_human_outcome(action="approve")

    dest = tmp_path / "auto-staff-paper"
    r1 = start_project(
        "Write an ICML paper on verifiable context isolation",
        dest=dest,
        template="paper-iteration",
        auto_staff=True,
        auto_approve_criteria=False,
    )
    assert r1["assignments"]["professor"] == "prof_star"
    assert r1["resumed"] is False

    # `porg next` guides coding agent deterministically
    sched = TaskScheduler(dest, workspace_root=dest)
    nxt = compute_next_action(sched)
    assert nxt["action"] == "CONFIRM_CRITERIA"

    # Idempotent re-run of `start_project(..., --yes)` on existing dir resumes cleanly without FileExistsError!
    r2 = start_project(
        "Write an ICML paper on verifiable context isolation",
        dest=dest,
        template="paper-iteration",
        auto_approve_criteria=True,
        rounds=1,
        dry_run_fixtures={
            "reviewer": {
                "verdict": "Borderline Accept",
                "overall": 7.0,
                "fatal_flaw_severity": "minor",
                "fatal_flaws": [],
                "minor_issues": [],
                "required_fixes_for_accept": [],
            },
            "professor": {
                "verdict": "READY_TO_SUBMIT",
                "verified_reviewer_flaws": [],
                "rejected_reviewer_false_positives": [],
                "revision_plan": [],
                "rationale": "Clean.",
            },
        },
    )
    assert r2["resumed"] is True
    assert r2["status"] == "AWAITING_HUMAN_DECISION"
    assert compute_next_action(TaskScheduler(dest, workspace_root=dest))["action"] == "ASK_HUMAN_HITL"

    # GOAL_REVISE invalidates stale prior confirmed_by entries & rejects non-confirmers!
    p2_dir = tmp_path / "goal-revise-proj"
    start_project("Build RSI harness", dest=p2_dir, template="rsi-library-dev", auto_approve_criteria=False)
    sched2 = TaskScheduler(p2_dir, workspace_root=p2_dir)
    assert sched2.project is not None
    with pytest.raises(ValueError, match="not in goal.required_confirmers"):
        sched2.project.record_goal_confirmation(persona="rsi_engineer", verdict="GOAL_CONFIRMED", decision_id="d0")
    sched2.project.record_goal_confirmation(persona="benchmark_critic", verdict="GOAL_CONFIRMED", decision_id="d1")
    assert len(sched2.project.spec.goal["confirmed_by"]) == 1
    sched2.project.record_goal_confirmation(
        persona="principal_architect",
        verdict="GOAL_REVISE",
        decision_id="d2",
        revised_criteria=["Tightened criterion 1"],
    )
    # Prior benchmark_critic confirmation MUST be cleared after criteria revision!
    assert sched2.project.spec.goal["confirmed_by"] == []
    assert sched2.project.spec.goal["status"] == "proposed"

    # MCP persona_ingest supports waive_heterogeneity_reason!
    mcp = PersonaMCPServer()
    sched2.project.set_goal_status("active")
    b = sched2.prepare_step("benchmark_audit", task_prompt="Audit")
    ing = mcp.call_tool(
        "persona_ingest",
        {
            "workspace": str(p2_dir),
            "work_dir": str(p2_dir),
            "run_id": b["run_id"],
            "model_family": "google",
            "waive_heterogeneity_reason": "Offline single-host MCP test",
            "response": {
                "verdict": "VALID_GAIN",
                "severity": "none",
                "leakage_or_hack_flags": [],
                "cost_efficiency_verdict": "OK",
                "required_fixes": [],
            },
        },
    )
    assert ing["decision"]["heterogeneity_waived"] is True
