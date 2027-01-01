"""Tests for Global Background Growth Director (`GrowthDirector`, `GrowthDaemon`, and `porg up` integration)."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import urllib.error
import urllib.request

import pytest

from persona_org import (
    GrowthDaemon,
    GrowthDirector,
    MissionRunner,
    PeopleRegistry,
    prepare_mission,
    record_outcome,
    serve_mission_studio,
)
from persona_org.cli import main as cli_main


def _http_json(url: str, *, method: str = "GET", payload: dict | None = None, csrf: str | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if csrf is not None:
        headers["X-Porg-CSRF"] = csrf
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _run_gtm_mission(
    tmp_path: Path,
    home_dir: Path,
    name: str = "mission_1",
    goal: str = "Polish launch post without buzzwords",
) -> Path:
    proj_dir = tmp_path / name
    prepare_mission(
        goal,
        dest=proj_dir,
        domain="gtm-brand",
        gate_cmd="",
        has_dry_run=True,
    )
    runner = MissionRunner(
        dry_run_fixtures={
            "skeptical_buyer": {
                "verdict": "APPROVE",
                "severity": "none",
                "findings": ["Copy looks solid."],
                "required_fixes": [],
            },
            "brand_strategist": {
                "verdict": "READY_TO_PUBLISH",
                "verified_defects": [],
                "action_plan": ["Ship post."],
                "rationale": "All checks clear.",
            },
            "gtm_operator": {
                "verdict": "REVISION_READY",
                "changes_made": ["Updated draft.md"],
                "verification_summary": "Done.",
            },
        }
    )
    runner.run_sync(proj_dir, rounds=1)
    return proj_dir


def test_growth_director_skips_ungrounded_ai_self_play(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home_dir = tmp_path / "home"
    (home_dir / "people").mkdir(parents=True)
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))

    proj_dir = _run_gtm_mission(tmp_path, home_dir)
    gd = GrowthDirector()
    res = gd.reflect(proj_dir, force=True)
    assert res["status"] == "SKIPPED_NO_OBJECTIVE_SIGNAL"
    assert res["new_proposals"] == []


def test_prediction_vs_reality_prune_before_promote_and_skill_graduation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home_dir = tmp_path / "home"
    (home_dir / "people").mkdir(parents=True)
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))

    # Pre-create a critic with 2 cards (at cap=2) so Prune-before-Promote is exercised!
    reg = PeopleRegistry(global_dir=home_dir / "people")
    critic_rt = reg.create(
        "buyer_cold",
        persona="skeptical_buyer",
        display_name="Cold ICP Buyer",
        traits=["Demand verifiable proof points."],
        scope="global",
    )
    critic_rt.add_card(
        card_id="old-low-utility",
        title="Generic tone reminder",
        body="Check tone lightly.",
        kind="lesson",
        general=True,
    )
    critic_rt.add_card(
        card_id="strong-proof-card",
        title="Verify latency benchmarks against raw logs",
        body="Always cross-check every claimed speedup against raw logs.",
        kind="lesson",
        general=True,
    )
    critic_rt.record_card_use("strong-proof-card", helpful=True)
    critic_rt.record_card_use("strong-proof-card", helpful=True)

    proj_dir = _run_gtm_mission(tmp_path, home_dir)

    # Real-world outcome disconfirms critic's APPROVE!
    record_outcome(
        proj_dir,
        result="fail",
        source="hn-launch",
        summary="Readers spotted unverified pricing comparison claim",
        missed_issues=["Unverified competitor pricing table without primary link"],
        tags=["pricing", "fact-check"],
    )

    gd = GrowthDirector(max_active_cards=2)
    ref = gd.reflect(proj_dir, force=True)
    assert ref["status"] == "REFLECTED"
    assert len(ref["disconfirmed_predictions"]) == 1
    card_props = [p for p in ref["new_proposals"] if p["kind"] == "person_card" and p["target_id"] == "buyer_cold"]
    assert len(card_props) == 1
    prop = card_props[0]
    # Must nominate the lowest-utility card (`old-low-utility`) for eviction!
    assert prop["payload"]["evict_card_id"] == "old-low-utility"

    # Apply the growth proposal -> evicts old card, inserts new anti-pattern, reindexes FTS5!
    applied = gd.apply_proposal(prop["proposal_id"])
    assert applied["status"] == "applied"
    assert applied["detail"]["evicted_card_id"] == "old-low-utility"

    # Run 2: verify the critic Person now retrieves the newly learned lesson via FTS5!
    reloaded = reg.require("buyer_cold")
    active_ids = {c.id for c in reloaded.list_cards(include_inactive=False)}
    assert "old-low-utility" not in active_ids
    assert prop["payload"]["card_id"] in active_ids
    assert len(active_ids) == 2
    hits = reloaded.search_cards("competitor pricing primary link", top_k=3)
    assert any(h["id"] == prop["payload"]["card_id"] for h in hits)

    # Now simulate a verified win on the new card -> triggers Skill Graduation proposal (>=2 verified general cards)
    reloaded.record_card_use(prop["payload"]["card_id"], helpful=True)
    record_outcome(
        proj_dir,
        result="pass",
        source="hn-launch-v2",
        summary="Updated post hit front page with zero fact-check complaints",
    )
    ref2 = gd.reflect(proj_dir, force=True)
    grad_props = [p for p in ref2["new_proposals"] if p["kind"] == "skill_graduate" and p["payload"]["person_id"] == "buyer_cold"]
    assert len(grad_props) == 1
    grad_applied = gd.apply_proposal(grad_props[0]["proposal_id"])
    assert grad_applied["status"] == "applied"
    grad_skill_name = grad_props[0]["target_id"]
    assert (home_dir / "skills" / grad_skill_name / "SKILL.md").is_file()
    assert grad_skill_name in reg.require("buyer_cold").spec.skills

    # Proof-of-Growth report summarizes all applied upgrades and disconfirmed predictions
    rep = gd.growth_report()
    assert rep["approved_count"] >= 2
    assert rep["disconfirmed_predictions_count"] >= 1
    assert "Proof-of-Growth Report" in rep["markdown"]


def test_growth_daemon_watch_and_mission_studio_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home_dir = tmp_path / "home_daemon"
    (home_dir / "people").mkdir(parents=True)
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))

    proj_dir = _run_gtm_mission(tmp_path, home_dir, name="watched_mission")
    record_outcome(
        proj_dir,
        result="fail",
        source="ci-audit",
        summary="Missed broken link in hero CTA",
        missed_issues=["Dead URL in hero CTA button"],
    )

    # 1. GrowthDaemon sweeps parent directory and discovers watched_mission automatically
    daemon = GrowthDaemon([tmp_path], interval_sec=1.0)
    first_sweep = daemon.sweep_once()
    assert len(first_sweep) == 1
    assert first_sweep[0]["status"] == "REFLECTED"
    assert len(first_sweep[0]["new_proposals"]) >= 1

    # Idempotent second sweep: trace digest unchanged -> UNCHANGED
    second_sweep = daemon.sweep_once()
    assert second_sweep[0]["status"] == "UNCHANGED"

    # 2. CLI `porg evolve growth --report` and `porg evolve watch --once`
    assert cli_main(["evolve", "growth", "--report", "--json"]) == 0
    rep_json = json.loads(capsys.readouterr().out)
    assert rep_json["pending_count"] >= 1

    assert cli_main(["evolve", "watch", "--roots", str(tmp_path), "--once", "--json"]) == 0
    watch_json = json.loads(capsys.readouterr().out)
    assert watch_json["status"] == "swept"

    # 3. Mission Studio live HTTP endpoints (/api/outcome + /api/growth/resolve)
    srv = serve_mission_studio(project_dir=proj_dir, host="127.0.0.1", port=0)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    csrf = srv.csrf_token  # type: ignore[attr-defined]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        code, st = _http_json(f"{base}/api/state")
        assert code == 200
        assert st["growth"]["pending_count"] >= 1

        code, out_res = _http_json(
            f"{base}/api/outcome",
            method="POST",
            csrf=csrf,
            payload={
                "result": "fail",
                "source": "live-user",
                "summary": "Mobile header overlapped CTA button",
                "missed_issues": ["Mobile viewport overlap on hero CTA"],
            },
        )
        assert code == 200
        assert out_res["reflection"]["status"] == "REFLECTED"

        code, resolved = _http_json(
            f"{base}/api/growth/resolve",
            method="POST",
            csrf=csrf,
            payload={"approve_all": True, "action": "approve"},
        )
        assert code == 200
        assert resolved["applied_count"] >= 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_auto_trigger_outcome_safe_tier_and_install_hooks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from persona_org import SAFE_AUTO_APPLY_KINDS, install_evolution_hooks

    assert SAFE_AUTO_APPLY_KINDS == frozenset({"person_card"})
    home_dir = tmp_path / "home_auto"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))
    proj_dir = _run_gtm_mission(tmp_path, home_dir, name="auto_trigger_proj")

    # 1. `porg evolve outcome --no-reflect` writes outcome without reflecting
    assert (
        cli_main(
            [
                "--workspace",
                str(proj_dir),
                "evolve",
                "outcome",
                "--result",
                "partial",
                "--summary",
                "Initial smoke check",
                "--no-reflect",
                "--json",
            ]
        )
        == 0
    )
    out_no_ref = json.loads(capsys.readouterr().out)
    assert "growth_reflection" not in out_no_ref

    # 2. `porg evolve outcome` (default) auto-triggers reflect() AND --auto-apply-safe applies person_card only
    # First seed a synthetic high-risk org_mutation proposal for this project to verify safe-tier leaves it pending for HITL!
    from persona_org import load_project

    real_pid = load_project(proj_dir / "PROJECT.yaml").project_id
    gd = GrowthDirector()
    proposals = gd._load_proposals()
    proposals.append(
        {
            "proposal_id": "prop-hitl-org-1",
            "status": "pending",
            "kind": "org_mutation",
            "project_id": real_pid,
            "target_id": real_pid,
            "evidence": "Synthetic high-risk org mutation requiring HITL",
            "payload": {"workspace_dir": str(proj_dir), "gate_cmd": "pytest -q"},
            "created_at": "2026-12-29T00:00:00+00:00",
        }
    )
    gd._save_proposals(proposals)

    assert (
        cli_main(
            [
                "--workspace",
                str(proj_dir),
                "evolve",
                "outcome",
                "--result",
                "fail",
                "--source",
                "ci",
                "--summary",
                "Missed auth boundary edge case in production",
                "--missed",
                "Missing tenant isolation check on webhook endpoint",
                "--auto-apply-safe",
                "--json",
            ]
        )
        == 0
    )
    out_auto = json.loads(capsys.readouterr().out)
    assert out_auto["growth_reflection"]["status"] == "REFLECTED"
    assert out_auto["auto_applied_safe"]["applied_count"] >= 1
    assert out_auto["auto_applied_safe"]["skipped_hitl_count"] >= 1
    assert "prop-hitl-org-1" in out_auto["auto_applied_safe"]["skipped_hitl_ids"]

    # Confirm high-risk org_mutation is STILL pending for human sign-off!
    still_pending = {p["proposal_id"] for p in gd.list_proposals(status="pending")}
    assert "prop-hitl-org-1" in still_pending

    # 3. `porg evolve install-hooks` installs idempotent git post-merge (preserving existing content) + GitHub workflow
    fake_repo = tmp_path / "fake_repo"
    (fake_repo / ".git" / "hooks").mkdir(parents=True)
    existing_hook = fake_repo / ".git" / "hooks" / "post-merge"
    existing_hook.write_text("#!/bin/sh\necho existing-hook\n", encoding="utf-8")

    assert cli_main(["evolve", "install-hooks", "--dir", str(fake_repo), "--target", "all", "--json"]) == 0
    hres1 = json.loads(capsys.readouterr().out)
    assert hres1["status"] == "installed"
    assert sorted(hres1["installed"]) == ["git", "github-ci"]
    hook_txt = existing_hook.read_text(encoding="utf-8")
    assert "echo existing-hook" in hook_txt
    assert "porg evolve watch" in hook_txt
    assert (fake_repo / ".github" / "workflows" / "persona-org-evolve.yml").is_file()

    # Re-running without --force is idempotent (skips both)
    hres2 = install_evolution_hooks(fake_repo)
    assert hres2["status"] == "up_to_date"
    assert sorted(hres2["skipped"]) == ["git", "github-ci"]

    # Symlinked hook fails closed
    sym_repo = tmp_path / "sym_repo"
    (sym_repo / ".git" / "hooks").mkdir(parents=True)
    target_outside = tmp_path / "outside.sh"
    target_outside.write_text("hi", encoding="utf-8")
    (sym_repo / ".git" / "hooks" / "post-merge").symlink_to(target_outside)
    with pytest.raises(ValueError, match="symlinked git hook"):
        install_evolution_hooks(sym_repo, targets=("git",))


def test_run_loop_auto_reflect_and_safe_scope_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from persona_org import load_project

    home_dir = tmp_path / "home_loop"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))

    # Prepare two isolated projects (Project A and Project B) with distinct project_ids
    proj_a = _run_gtm_mission(tmp_path, home_dir, name="proj_a", goal="Polish launch post without buzzwords")
    proj_b = _run_gtm_mission(tmp_path, home_dir, name="proj_b", goal="Audit pricing page conversion copy")
    pid_a = load_project(proj_a / "PROJECT.yaml").project_id
    pid_b = load_project(proj_b / "PROJECT.yaml").project_id
    assert pid_a != pid_b

    # 1. `porg run` rejects --no-reflect / --auto-approve-safe when --loop is omitted (exit 2)
    assert cli_main(["--workspace", str(proj_a), "run", "--no-reflect"]) == 2
    assert "--loop" in capsys.readouterr().err
    assert cli_main(["--workspace", str(proj_a), "run", "--auto-approve-safe"]) == 2
    assert "--loop" in capsys.readouterr().err

    # 2. `porg run --loop --no-reflect` skips GrowthDirector reflection
    dry_path = tmp_path / "dry.json"
    dry_path.write_text(
        json.dumps(
            {
                "skeptical_buyer": {
                    "verdict": "APPROVE",
                    "severity": "none",
                    "findings": ["Copy looks solid."],
                    "required_fixes": [],
                },
                "brand_strategist": {
                    "verdict": "READY_TO_PUBLISH",
                    "verified_defects": [],
                    "action_plan": ["Ship post."],
                    "rationale": "All checks clear.",
                },
            }
        ),
        encoding="utf-8",
    )
    assert (
        cli_main(
            [
                "--workspace",
                str(proj_a),
                "run",
                "--loop",
                "--rounds",
                "1",
                "--dry-run-json",
                str(dry_path),
                "--no-reflect",
            ]
        )
        == 0
    )
    no_ref_loop = json.loads(capsys.readouterr().out)
    assert "growth_reflection" not in no_ref_loop

    # 3. `porg run --loop` (default) triggers GrowthDirector reflection automatically
    assert (
        cli_main(
            [
                "--workspace",
                str(proj_a),
                "run",
                "--loop",
                "--rounds",
                "1",
                "--dry-run-json",
                str(dry_path),
            ]
        )
        == 0
    )
    auto_loop = json.loads(capsys.readouterr().out)
    assert "growth_reflection" in auto_loop
    assert auto_loop["growth_reflection"]["project_id"] == pid_a

    # 4. Cross-workspace scope isolation on UNCHANGED reflection (rev_code P0 #1)
    # Generate a real pending person_card proposal for Project B first
    record_outcome(
        proj_b,
        result="fail",
        source="ci",
        summary="Project B missed broken pricing link",
        missed_issues=["Broken pricing link on landing page"],
    )
    gd = GrowthDirector()
    ref_b = gd.reflect(proj_b, force=True)
    proj_b_card_ids = [p["proposal_id"] for p in ref_b["new_proposals"] if p["kind"] == "person_card"]
    assert len(proj_b_card_ids) >= 1

    # Seed high-risk skill_graduate and org_mutation proposals on Project A
    rows = gd._load_proposals()
    rows.extend(
        [
            {
                "proposal_id": "prop-skill-a-1",
                "status": "pending",
                "kind": "skill_graduate",
                "project_id": pid_a,
                "target_id": "audit-skill",
                "evidence": "Synthetic skill graduation requiring HITL",
                "payload": {"person_id": "rev_code", "skill_name": "audit-skill"},
                "created_at": "2026-12-29T00:00:00+00:00",
            },
            {
                "proposal_id": "prop-org-a-1",
                "status": "pending",
                "kind": "org_mutation",
                "project_id": pid_a,
                "target_id": pid_a,
                "evidence": "Synthetic org mutation requiring HITL",
                "payload": {"workspace_dir": str(proj_a), "gate_cmd": "pytest -q"},
                "created_at": "2026-12-29T00:00:00+00:00",
            },
        ]
    )
    gd._save_proposals(rows)

    # Empty workspace_project_id fails closed
    with pytest.raises(ValueError, match="non-empty"):
        gd.approve_safe_pending(workspace_project_id="")

    # Reflecting Project A when UNCHANGED with --auto-approve-safe must NOT touch Project B's pending card
    assert cli_main(["--workspace", str(proj_a), "evolve", "reflect", "--auto-approve-safe", "--json"]) == 0
    ref_a_unchanged = json.loads(capsys.readouterr().out)
    assert ref_a_unchanged["status"] == "UNCHANGED"
    assert ref_a_unchanged["project_id"] == pid_a
    assert ref_a_unchanged["auto_applied_safe"]["applied_count"] == 0
    assert sorted(ref_a_unchanged["auto_applied_safe"]["skipped_hitl_ids"]) == ["prop-org-a-1", "prop-skill-a-1"]

    pending_ids = {p["proposal_id"] for p in gd.list_proposals(status="pending")}
    for bid in proj_b_card_ids:
        assert bid in pending_ids, "Project B pending card must NOT be auto-applied by Project A reflection!"

    # 5. `porg evolve growth --approve-safe` applies Project B's person_card only, leaving skill_graduate & org_mutation pending
    assert cli_main(["evolve", "growth", "--approve-safe", "--json"]) == 0
    gr_safe = json.loads(capsys.readouterr().out)
    assert gr_safe["applied_count"] == len(proj_b_card_ids)
    assert sorted(gr_safe["skipped_hitl_ids"]) == ["prop-org-a-1", "prop-skill-a-1"]
    pending_after = {p["proposal_id"] for p in gd.list_proposals(status="pending")}
    assert pending_after == {"prop-org-a-1", "prop-skill-a-1"}

    # 6. Default human pretty output of `porg evolve outcome` displays GrowthDirector & safe-apply summary
    assert (
        cli_main(
            [
                "--workspace",
                str(proj_a),
                "evolve",
                "outcome",
                "--result",
                "fail",
                "--summary",
                "Missed dead anchor link",
                "--missed",
                "Dead anchor link in footer",
                "--auto-approve-safe",
            ]
        )
        == 0
    )
    pretty_out = capsys.readouterr().out
    assert "GrowthDirector:" in pretty_out
    assert "Safe auto-approved:" in pretty_out


def test_growth_daemon_safe_tier_and_flag_conflicts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from persona_org import load_project

    home_dir = tmp_path / "home_daemon_safe"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home_dir))

    # 1. GrowthDaemon rejects conflicting auto_approve + auto_apply_safe
    with pytest.raises(ValueError, match="Cannot set both auto_approve and auto_apply_safe"):
        GrowthDaemon([tmp_path], auto_approve=True, auto_apply_safe=True)

    # 2. Argparse mutually exclusive flag conflicts exit with code 2
    conflict_cmds = [
        ["evolve", "reflect", "--auto-approve", "--auto-approve-safe"],
        ["evolve", "watch", "--auto-approve", "--auto-apply-safe"],
        ["evolve", "outcome", "--result", "pass", "--summary", "ok", "--no-reflect", "--auto-approve-safe"],
        ["evolve", "growth", "--approve-all", "--approve-safe"],
        ["run", "--loop", "--no-reflect", "--auto-approve-safe"],
    ]
    for argv in conflict_cmds:
        with pytest.raises(SystemExit) as excinfo:
            cli_main(argv)
        assert excinfo.value.code == 2
        capsys.readouterr()

    # 3. `porg evolve watch --root <path,with,comma> --once --auto-approve-safe` handles comma paths & keeps HITL pending
    comma_parent = tmp_path / "repos,comma,dir"
    comma_parent.mkdir(parents=True)
    proj_dir = _run_gtm_mission(comma_parent, home_dir, name="comma_mission")
    pid = load_project(proj_dir / "PROJECT.yaml").project_id
    record_outcome(
        proj_dir,
        result="fail",
        source="ci",
        summary="Missed CSRF header check",
        missed_issues=["Missing CSRF header on POST endpoint"],
    )

    gd = GrowthDirector()
    rows = gd._load_proposals()
    rows.append(
        {
            "proposal_id": "prop-daemon-hitl-1",
            "status": "pending",
            "kind": "skill_graduate",
            "project_id": pid,
            "target_id": "csrf-audit",
            "evidence": "Synthetic skill upgrade for HITL check",
            "payload": {"person_id": "rev_code", "skill_name": "csrf-audit"},
            "created_at": "2026-12-29T00:00:00+00:00",
        }
    )
    gd._save_proposals(rows)

    assert (
        cli_main(
            [
                "evolve",
                "watch",
                "--root",
                str(comma_parent),
                "--once",
                "--auto-approve-safe",
                "--json",
            ]
        )
        == 0
    )
    w_out = json.loads(capsys.readouterr().out)
    assert w_out["count"] == 1
    ws_res = w_out["workspaces"][0]
    assert ws_res["status"] == "REFLECTED"
    assert ws_res["auto_applied_safe"]["applied_count"] >= 1
    assert "prop-daemon-hitl-1" in ws_res["auto_applied_safe"]["skipped_hitl_ids"]
    assert "prop-daemon-hitl-1" in {p["proposal_id"] for p in gd.list_proposals(status="pending")}


def test_install_evolution_hooks_security_and_shell_execution(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import stat
    import subprocess
    from persona_org import install_evolution_hooks

    # 1. Fresh install creates executable 0755 post-merge + hardened least-privilege GitHub workflow
    fresh_repo = tmp_path / "fresh_repo"
    (fresh_repo / ".git" / "hooks").mkdir(parents=True)
    res = install_evolution_hooks(fresh_repo)
    assert res["status"] == "installed"
    hook = fresh_repo / ".git" / "hooks" / "post-merge"
    wf = fresh_repo / ".github" / "workflows" / "persona-org-evolve.yml"
    assert stat.S_IMODE(hook.stat().st_mode) == 0o755
    wf_txt = wf.read_text(encoding="utf-8")
    assert "permissions:\n  contents: read" in wf_txt
    assert "GITHUB_STEP_SUMMARY" in wf_txt
    assert "actions/upload-artifact@v4" in wf_txt
    assert "--auto-apply-safe" not in wf_txt
    assert "run: pip install persona-org\n" not in wf_txt

    # 2. Subshell isolation + actual /bin/sh execution preserves caller's readonly REPO_ROOT
    caller_repo = tmp_path / "caller_repo"
    (caller_repo / ".git" / "hooks").mkdir(parents=True)
    caller_hook = caller_repo / ".git" / "hooks" / "post-merge"
    caller_hook.write_text("#!/bin/sh\nset -eu\nreadonly REPO_ROOT=keep_me\n", encoding="utf-8")
    caller_hook.chmod(0o600)
    install_evolution_hooks(caller_repo, targets=("git",))
    # Preserves private permission scope (0600 -> 0700, no g+x / o+x escalation!)
    assert stat.S_IMODE(caller_hook.stat().st_mode) == 0o700
    # Append echo after block and run under /bin/sh with empty PATH so porg is skipped safely
    caller_hook.write_text(
        caller_hook.read_text(encoding="utf-8") + '\necho "AFTER=$REPO_ROOT"\n',
        encoding="utf-8",
    )
    proc = subprocess.run(
        ["/bin/sh", str(caller_hook)],
        cwd=str(caller_repo),
        capture_output=True,
        text=True,
        check=True,
    )
    assert "AFTER=keep_me" in proc.stdout

    # 3. force=True cleanly replaces marker block preserving pre and post content
    res_force = install_evolution_hooks(caller_repo, targets=("git",), force=True)
    assert res_force["installed"] == ["git"]
    updated_txt = caller_hook.read_text(encoding="utf-8")
    assert "readonly REPO_ROOT=keep_me" in updated_txt
    assert 'echo "AFTER=$REPO_ROOT"' in updated_txt
    assert updated_txt.count("# >>> persona-org-auto-evolve >>>") == 1

    # 4. Existing hook without shebang gets #!/bin/sh prepended and runs cleanly
    noshebang_repo = tmp_path / "noshebang_repo"
    (noshebang_repo / ".git" / "hooks").mkdir(parents=True)
    ns_hook = noshebang_repo / ".git" / "hooks" / "post-merge"
    ns_hook.write_text("echo from-noshebang\n", encoding="utf-8")
    install_evolution_hooks(noshebang_repo, targets=("git",))
    assert ns_hook.read_text(encoding="utf-8").startswith("#!/bin/sh\n")
    proc_ns = subprocess.run(["/bin/sh", str(ns_hook)], capture_output=True, text=True, check=True)
    assert "from-noshebang" in proc_ns.stdout

    # 5. Non-shell existing hook (e.g. python3) is rejected without modifying file
    py_repo = tmp_path / "py_repo"
    (py_repo / ".git" / "hooks").mkdir(parents=True)
    py_hook = py_repo / ".git" / "hooks" / "post-merge"
    py_hook.write_text("#!/usr/bin/env python3\nprint('hello')\n", encoding="utf-8")
    with pytest.raises(ValueError, match="non-shell git hook"):
        install_evolution_hooks(py_repo, targets=("git",))
    assert py_hook.read_text(encoding="utf-8") == "#!/usr/bin/env python3\nprint('hello')\n"

    # 6. Hook ending with top-level exit/exec is rejected
    exit_repo = tmp_path / "exit_repo"
    (exit_repo / ".git" / "hooks").mkdir(parents=True)
    (exit_repo / ".git" / "hooks" / "post-merge").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unreachable"):
        install_evolution_hooks(exit_repo, targets=("git",))

    # 7. Malformed / inverted markers are rejected
    bad_marker_repo = tmp_path / "bad_marker_repo"
    (bad_marker_repo / ".git" / "hooks").mkdir(parents=True)
    (bad_marker_repo / ".git" / "hooks" / "post-merge").write_text(
        "#!/bin/sh\n# <<< persona-org-auto-evolve <<<\n# >>> persona-org-auto-evolve >>>\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Malformed persona-org hook markers"):
        install_evolution_hooks(bad_marker_repo, targets=("git",), force=True)

    # 8. Subdirectory discovery & git worktree (.git file + commondir) support
    sub_dir = fresh_repo / "nested" / "sub"
    sub_dir.mkdir(parents=True)
    sub_res = install_evolution_hooks(sub_dir, targets=("git",))
    assert sub_res["status"] == "up_to_date"
    assert Path(sub_res["repo_root"]) == fresh_repo.resolve()

    wt_common = tmp_path / "wt_common"
    (wt_common / "hooks").mkdir(parents=True)
    wt_gitdir = wt_common / "worktrees" / "wt1"
    wt_gitdir.mkdir(parents=True)
    (wt_gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    wt_checkout = tmp_path / "wt_checkout"
    wt_checkout.mkdir()
    (wt_checkout / ".git").write_text(f"gitdir: {wt_gitdir}\n", encoding="utf-8")
    wt_res = install_evolution_hooks(wt_checkout, targets=("git",))
    assert wt_res["installed"] == ["git"]
    assert Path(wt_res["paths"]["git"]) == (wt_common / "hooks" / "post-merge").resolve()

    # 9. Non-git dir fails with remediation hints and writes CLI error to stderr
    non_git = tmp_path / "not_a_repo"
    non_git.mkdir()
    assert cli_main(["evolve", "install-hooks", "--dir", str(non_git), "--target", "git"]) == 1
    err_txt = capsys.readouterr().err
    assert "--target github-ci" in err_txt and "git init" in err_txt

    # 10. Symlinked .github / workflow file / non-regular post-merge directory all fail closed
    dir_hook_repo = tmp_path / "dir_hook_repo"
    (dir_hook_repo / ".git" / "hooks" / "post-merge").mkdir(parents=True)
    with pytest.raises(ValueError, match="non-regular git hook"):
        install_evolution_hooks(dir_hook_repo, targets=("git",))

    sym_wf_repo = tmp_path / "sym_wf_repo"
    (sym_wf_repo / ".github" / "workflows").mkdir(parents=True)
    outside_wf = tmp_path / "outside.yml"
    outside_wf.write_text("x: 1\n", encoding="utf-8")
    (sym_wf_repo / ".github" / "workflows" / "persona-org-evolve.yml").symlink_to(outside_wf)
    with pytest.raises(ValueError, match="symlinked workflow file"):
        install_evolution_hooks(sym_wf_repo, targets=("github-ci",), force=True)




def test_topic_corrections_require_review_and_match_on_reuse(tmp_path, monkeypatch):
    monkeypatch.setenv("PERSONA_ORG_HOME", str(tmp_path / "home"))
    people = PeopleRegistry(global_dir=tmp_path / "home/people")
    people.create("buyer_cold", persona="skeptical_buyer", display_name="Buyer", scope="global")
    project = _run_gtm_mission(tmp_path, tmp_path / "home")
    director = GrowthDirector()

    def propose(summary, topic):
        record_outcome(project, result="fail", summary=summary, tags=["a", "b", "c", "d", topic])
        rows = director.reflect(project, force=True)["new_proposals"]
        return next(row for row in rows if row["target_id"] == "buyer_cold")

    rejected = propose("没有说明目标用户", "topic:readme")
    director.reject_proposal(rejected["proposal_id"])
    proposal = propose("没有说明产品价值", "topic:readme")
    assert not people.require("buyer_cold").search_cards("README")
    director.apply_proposal(proposal["proposal_id"])
    person = people.require("buyer_cold")
    card_id = proposal["payload"]["card_id"]
    assert [c.id for c in person.list_cards()] == [card_id]
    assert [r["id"] for r in person.search_cards("优化README.md")] == [card_id]
    assert not person.search_cards("database")
    assert not person.search_cards("verify database evidence")
    assert not person.search_cards("readme2")
    assert not person.search_cards("README", general_only=True, exclude_project=proposal["project_id"])

    second = propose("缺少可运行示例", "topic:教程")
    director.apply_proposal(second["proposal_id"])
    assert [r["id"] for r in person.search_cards("优化教程")] == [second["payload"]["card_id"]]
    assert [r["id"] for r in person.search_cards("README")] == [card_id]
    person.evict_card(card_id)
    assert not people.require("buyer_cold").search_cards("README")
    person.add_card(card_id="legacy", title="Old", body="Existing advice")
    assert [r["id"] for r in person.search_cards("unrelated")] == ["legacy"]


def test_untagged_chinese_corrections_do_not_overwrite_each_other(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("PERSONA_ORG_HOME", str(home))
    person = PeopleRegistry(global_dir=home / "people").create(
        "buyer_cold", persona="skeptical_buyer", display_name="Buyer", scope="global"
    )
    project = _run_gtm_mission(tmp_path, home)
    director = GrowthDirector()
    for suffix in ("甲", "乙", "甲"):
        correction = "请核对产品介绍中的目标用户和使用场景并确认所有示例均可运行" + suffix
        record_outcome(project, result="fail", summary=correction, false_positives=[correction])
        rows = director.reflect(project, force=True)["new_proposals"]
        for row in rows:
            if row["target_id"] == "buyer_cold":
                director.apply_proposal(row["proposal_id"])
    cards = person.list_cards()
    assert len(cards) == 4
    for suffix in ("甲", "乙"):
        assert {c.kind for c in cards if suffix in c.body} == {"anti_pattern", "lesson"}
    assert not director.reflect(project, force=True)["new_proposals"]
