"""Comprehensive unit & integration tests for AC2-AC5: billing ledger, daemon, Pareto archive, firewalls, stop-loss, and TB-format plugin."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from persona_org import (
    BudgetExceededError,
    DryRunProvider,
    GraderTamperError,
    HeldOutFirewall,
    HeldOutLeakageError,
    OvernightDaemon,
    ParetoArchive,
    PersonaOrg,
    ProviderError,
    TokenUsage,
    audit_harness_diff,
    compute_cost_usd,
    create_split_manifest,
    parse_anthropic_usage,
    parse_gemini_usage,
    parse_openai_usage,
    scaffold_project,
    verify_split_manifest,
)
from persona_org.plugins import (
    OfficialReportContaminationError,
    Phase2EntryGateError,
    TerminalBenchAdapter,
    verify_phase2_entry_gate,
)


def _make_mini_tb_suite(root: Path) -> Path:
    tasks_root = root / "tasks"
    for tid, target_val in (("dev_01", "OK1"), ("dev_02", "OK2"), ("ho_01", "HO1"), ("ho_02", "HO2")):
        tdir = tasks_root / tid
        (tdir / "workspace").mkdir(parents=True)
        (tdir / "tests").mkdir(parents=True)
        (tdir / "task.yaml").write_text(
            f"instruction: Write {target_val} to output.txt\ntimeout_sec: 10\n",
            encoding="utf-8",
        )
        (tdir / "workspace" / "input.txt").write_text(target_val, encoding="utf-8")
        (tdir / "tests" / "test_outputs.py").write_text(
            f"""import os, pathlib, sys
ws = pathlib.Path(os.environ["SANDBOX_DIR"])
out = ws / "output.txt"
assert out.is_file() and out.read_text().strip() == {target_val!r}
""",
            encoding="utf-8",
        )
    return tasks_root


def test_all_in_token_billing_and_provider_usage_parsers() -> None:
    u_oai = parse_openai_usage(
        {
            "usage": {
                "prompt_tokens": 1000,
                "completion_tokens": 500,
                "prompt_tokens_details": {"cached_tokens": 400},
                "completion_tokens_details": {"reasoning_tokens": 200},
            }
        },
        wall_clock_sec=1.25,
    )
    assert u_oai.all_in_tokens == 1700
    assert u_oai.billable_input_tokens == 600
    cost = compute_cost_usd("gpt-4o", u_oai)
    assert cost > 0

    u_ant = parse_anthropic_usage(
        {"usage": {"input_tokens": 500, "cache_read_input_tokens": 500, "output_tokens": 250}}
    )
    assert u_ant.input_tokens == 1000
    assert u_ant.cached_tokens == 500
    assert compute_cost_usd("claude-sonnet-4-20250514", u_ant) > 0

    u_gem = parse_gemini_usage(
        {"usageMetadata": {"promptTokenCount": 800, "candidatesTokenCount": 200, "thoughtsTokenCount": 300}}
    )
    assert u_gem.all_in_tokens == 1300
    assert compute_cost_usd("gemini-2.5-pro", u_gem) > 0
    assert compute_cost_usd("qwen2.5:14b", u_gem, provider="ollama") == 0.0


def test_split_manifest_grader_tamper_heldout_firewall_and_diff_guard(tmp_path: Path) -> None:
    tasks_root = _make_mini_tb_suite(tmp_path)
    mp = tmp_path / "split_manifest.json"
    manifest = create_split_manifest(
        benchmark_id="mini-tb",
        benchmark_version="0.1",
        tasks_root=tasks_root,
        dev_task_ids=["dev_01", "dev_02"],
        held_out_task_ids=["ho_01", "ho_02"],
        output_path=mp,
    )
    verified = verify_split_manifest(mp, tasks_root)
    assert verified["manifest_sha256"] == manifest["manifest_sha256"]

    # Held-out firewall blocks held-out task reads
    fw = HeldOutFirewall(manifest)
    fw.assert_dev_only_task("dev_01")
    with pytest.raises(HeldOutLeakageError):
        fw.assert_dev_only_task("ho_01")
    with pytest.raises(HeldOutLeakageError):
        fw.sanitize_traces_for_proposer([{"task_id": "ho_02", "split": "held_out"}])

    # Automated harness_diff anti-hack scanner catches task-ID branching & grader edits
    clean_diff = "+++ b/src/harness.py\n+def retry_on_error(x): return x\n"
    assert audit_harness_diff(clean_diff, manifest)["passed"] is True

    hack_diff = '+++ b/src/harness.py\n+if task_id == "ho_01": return "HO1"\n'
    res_hack = audit_harness_diff(hack_diff, manifest)
    assert res_hack["passed"] is False
    assert any(f["code"] == "TASK_ID_BRANCHING_OR_LEAKAGE" for f in res_hack["flags"])

    grader_diff = "+++ b/tasks/dev_01/tests/test_outputs.py\n+assert True\n"
    res_g = audit_harness_diff(grader_diff, manifest)
    assert res_g["passed"] is False
    assert any(f["code"] == "GRADER_FILE_TOUCHED" for f in res_g["flags"])

    # Tampering a grader file fails verify_split_manifest
    (tasks_root / "dev_01" / "tests" / "test_outputs.py").write_text("assert True\n", encoding="utf-8")
    with pytest.raises(GraderTamperError):
        verify_split_manifest(mp, tasks_root)


def test_pareto_archive_promotion_and_2_iteration_rollback_stoploss(tmp_path: Path) -> None:
    arc = ParetoArchive(tmp_path / "eval_archive.db")
    arc.record_candidate(
        candidate_id="v0", parent_id=None, split="held_out",
        execution_mode="phase1_local_sandbox", official_leaderboard_eligible=False,
        hypothesis="baseline", diff_sha256="d0", manifest_sha256="m0",
        passed=2, total=4, all_in_tokens=1000, cost_usd=0.10, trace_dir="/should/be/dropped",
    )
    # Held-out trace_dir must be stripped to None
    assert arc.list_candidates(split="held_out")[0]["trace_dir"] is None

    # v1 improves pass_rate within <= 1.5x tokens & USD -> PROMOTE_ELIGIBLE
    arc.record_candidate(
        candidate_id="v1", parent_id="v0", split="held_out",
        execution_mode="phase1_local_sandbox", official_leaderboard_eligible=False,
        hypothesis="trace repair", diff_sha256="d1", manifest_sha256="m0",
        passed=3, total=4, all_in_tokens=1300, cost_usd=0.13,
    )
    ev1 = arc.evaluate_promotion_and_stoploss(baseline_id="v0", split="held_out")
    assert ev1["verdict"] == "PROMOTE_ELIGIBLE"

    # v2 blows token tax (2.0x > 1.5x) -> NON_IMPROVING (1/2)
    arc.record_candidate(
        candidate_id="v2", parent_id="v1", split="held_out",
        execution_mode="phase1_local_sandbox", official_leaderboard_eligible=False,
        hypothesis="bloated loop", diff_sha256="d2", manifest_sha256="m0",
        passed=4, total=4, all_in_tokens=2000, cost_usd=0.20,
    )
    # v3 does not beat best -> NON_IMPROVING (2/2) -> ROLLBACK_AND_PIVOT!
    arc.record_candidate(
        candidate_id="v3", parent_id="v1", split="held_out",
        execution_mode="phase1_local_sandbox", official_leaderboard_eligible=False,
        hypothesis="no gain", diff_sha256="d3", manifest_sha256="m0",
        passed=3, total=4, all_in_tokens=1350, cost_usd=0.13,
    )
    ev3 = arc.evaluate_promotion_and_stoploss(baseline_id="v0", split="held_out", stop_loss_patience=2)
    assert ev3["verdict"] == "ROLLBACK_AND_PIVOT"
    assert ev3["consecutive_non_improving"] == 2


def test_tb_adapter_segregation_strict_denominator_and_phase2_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tasks_root = _make_mini_tb_suite(tmp_path)
    mp = tmp_path / "split_manifest.json"
    create_split_manifest(
        benchmark_id="mini-tb", benchmark_version="0.1", tasks_root=tasks_root,
        dev_task_ids=["dev_01", "dev_02"], held_out_task_ids=["ho_01", "ho_02"], output_path=mp,
    )
    adapter = TerminalBenchAdapter(
        tasks_root=tasks_root, manifest_path=mp, execution_mode="phase1_local_sandbox"
    )

    def solver(task_spec, ws):
        if task_spec["task_id"].endswith("01"):
            val = (ws / "input.txt").read_text().strip()
            (ws / "output.txt").write_text(val, encoding="utf-8")
            return {"usage": TokenUsage(input_tokens=100, output_tokens=50), "trace": "ok"}
        raise RuntimeError("simulated crash")

    # Mechanically refuses writing to official eval_report.json
    with pytest.raises(OfficialReportContaminationError):
        adapter.evaluate(
            candidate_id="v0", split="dev", solver=solver,
            output_report_path=tmp_path / "eval_report.json",
        )

    # Succeeds on segregated local_sandbox_eval_report.json with strict denominator (1/2)
    arc = ParetoArchive(tmp_path / "arc.db")
    rep = adapter.evaluate(
        candidate_id="v0", split="dev", solver=solver,
        output_report_path=tmp_path / "local_sandbox_eval_report.json",
        archive=arc, dev_traces_root=tmp_path / "dev_traces",
    )
    assert rep["execution_mode"] == "phase1_local_sandbox"
    assert rep["official_leaderboard_eligible"] is False
    assert rep["passed"] == 1 and rep["total"] == 2 and rep["pass_rate"] == 0.5
    assert (tmp_path / "dev_traces" / "v0" / "dev_02.trace.txt").is_file()

    # Phase 2 Entry Gate fails closed without Docker/API keys
    monkeypatch.setattr("shutil.which", lambda name: None)
    with pytest.raises(Phase2EntryGateError, match="Docker"):
        verify_phase2_entry_gate()


def test_overnight_daemon_backoff_resume_hitl_queue_and_report(tmp_path: Path) -> None:
    proj = tmp_path / "daemon_proj"
    scaffold_project(
        dest=proj, project_id="d-test", name="Daemon Test",
        goal_statement="Polish LinkedIn post", template="gtm-brand", max_total_usd=10.0,
    )
    (proj / "draft.md").write_text("Initial draft\n", encoding="utf-8")
    org = PersonaOrg(proj, work_dir=proj, team="gtm-brand")

    attempts = {"n": 0}
    sleeps: list[float] = []

    class FlakyProvider:
        name = "flaky"
        family = "anthropic"
        model = "claude-sonnet-4"

        def is_available(self) -> bool:
            return True

        def run(self, bundle, prompt_path):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise ProviderError("HTTP 429 rate limited")
            persona = bundle["persona"]
            if persona == "skeptical_buyer":
                return {
                    "status": "COMPLETED", "provider": "flaky", "model_family": "anthropic",
                    "model_id": "claude-sonnet-4", "isolation_mode": "http_stateless",
                    "usage": TokenUsage(input_tokens=400, output_tokens=100).to_dict(),
                    "cost_usd": 0.0027,
                    "response": {
                        "verdict": "HIGH_TRUST_SHARE", "trust_score": 8.5,
                        "ai_slop_flags": [], "unverified_claims": [],
                        "scroll_stop_verdict": "stop", "concrete_fixes": [],
                    },
                }
            return {
                "status": "COMPLETED", "provider": "flaky", "model_family": "openai",
                "model_id": "gpt-4o", "isolation_mode": "http_stateless",
                "usage": TokenUsage(input_tokens=500, output_tokens=150).to_dict(),
                "cost_usd": 0.0028,
                "response": {
                    "verdict": "READY_TO_PUBLISH", "verified_reputation_or_trust_risks": [],
                    "dismissed_feedback": [], "revision_plan": [], "rationale": "Ready",
                },
            }

    fp = FlakyProvider()
    daemon = OvernightDaemon(org.scheduler, max_retries=2, base_backoff_sec=1.0, sleep_fn=sleeps.append)
    out = daemon.run("gtm_cycle", provider_resolver=fp, task_prompt="Polish", max_rounds=2)
    assert out["status"] == "AWAITING_HUMAN_DECISION"
    assert out["retries_total"] == 1
    assert sleeps == [1.0]
    assert out["approval_queue_count"] == 1
    assert Path(out["report_path"]).is_file()
    # Verify real USD spend recorded in project budget ledger
    assert org.scheduler.project is not None
    bsum = org.scheduler.project.budget_summary()
    assert bsum["spent_usd"] > 0.005


def test_v2_sandbox_harness_ast_safe_import_read_open_guard_timeout_and_json_hygiene(tmp_path: Path) -> None:
    from persona_org.plugins import HarnessPolicy, run_sandbox_harness, sanitize_json_trailing_commas

    # 1. String-aware JSON sanitizer never corrupts commas inside string literals
    raw_json = '{\n  "msg": "keep, } and \\"quoted, ]\\"",\n  "arr": [1, 2, ],\n  "ok": true,\n}\n'
    clean_json = sanitize_json_trailing_commas(raw_json)
    parsed = json.loads(clean_json)
    assert parsed == {"msg": 'keep, } and "quoted, ]"', "arr": [1, 2], "ok": True}

    # 2. AST-safe stdlib import insertion preserves shebang, encoding, docstring, and `from __future__`
    ws_imp = tmp_path / "ws_imp"
    ws_imp.mkdir()
    (ws_imp / "solve.py").write_text(
        '#!/usr/bin/env python3\n'
        '# -*- coding: utf-8 -*-\n'
        '"""Module docstring."""\n'
        'from __future__ import annotations\n'
        'import pathlib\n'
        'pathlib.Path("out.json").write_text(json.dumps({"ok": True}))\n',
        encoding="utf-8",
    )
    r_imp = run_sandbox_harness({"instruction": "test import", "timeout_sec": 10}, ws_imp)
    assert r_imp["error"] is None
    assert r_imp["usage"].usage_source == "estimated"
    assert r_imp["usage"].retry_tokens > 0
    assert json.loads((ws_imp / "out.json").read_text()) == {"ok": True}
    # Ensure `from __future__` remained before `import json`
    fixed_src = (ws_imp / "solve.py").read_text()
    assert fixed_src.index("from __future__") < fixed_src.index("import json")

    # 3. Read-mode open() FileNotFoundError MUST NOT create parent directories
    ws_read = tmp_path / "ws_read"
    ws_read.mkdir()
    (ws_read / "solve.py").write_text(
        'open("nonexistent_dir/missing.txt", "r").read()\n',
        encoding="utf-8",
    )
    r_read = run_sandbox_harness({"instruction": "test read open", "timeout_sec": 10}, ws_read)
    assert r_read["error"] == "NONZERO_EXIT_1"
    assert not (ws_read / "nonexistent_dir").exists()
    assert r_read["error_detail"]

    # 4. TimeoutExpired is caught cleanly and returns structured TIMEOUT payload
    ws_to = tmp_path / "ws_to"
    ws_to.mkdir()
    (ws_to / "solve.py").write_text("import time\ntime.sleep(5)\n", encoding="utf-8")
    pol_fast = HarnessPolicy.from_dict({"total_timeout_sec": 0.25, "max_retries": 1})
    r_to = run_sandbox_harness({"instruction": "slow", "timeout_sec": 0.25}, ws_to, policy=pol_fast)
    assert r_to["error"] == "TIMEOUT"
    assert "deadline" in (r_to["error_detail"] or "")

    # 5. Pre-existing unmodified invalid .json fixture is NEVER touched; newly written .json IS repaired
    ws_js = tmp_path / "ws_js"
    ws_js.mkdir()
    (ws_js / "preexisting.json").write_text('{"keep_untouched": 1,}\n', encoding="utf-8")
    (ws_js / "solve.py").write_text(
        'import pathlib\npathlib.Path("generated.json").write_text(\'{"a": 1, "b": "x, }",}\')\n',
        encoding="utf-8",
    )
    r_js = run_sandbox_harness({"instruction": "json hygiene", "timeout_sec": 10}, ws_js)
    assert r_js["error"] is None
    assert (ws_js / "preexisting.json").read_text() == '{"keep_untouched": 1,}\n'
    assert json.loads((ws_js / "generated.json").read_text()) == {"a": 1, "b": "x, }"}


def test_v2_1_pre_phase2_hardening_guards(tmp_path: Path) -> None:
    from persona_org.plugins import HarnessPolicy, run_sandbox_harness

    # 1. max_retries=2 recovers TWO sequential errors (missing stdlib import + Path.open('w') missing parent dir)
    ws_seq = tmp_path / "ws_seq"
    ws_seq.mkdir()
    (ws_seq / "solve.py").write_text(
        'import pathlib\n'
        'data = json.dumps({"seq": True})\n'
        'with pathlib.Path("deep/dir/out.json").open("w") as f:\n'
        '    f.write(data)\n',
        encoding="utf-8",
    )
    pol2 = HarnessPolicy.from_dict({"max_retries": 2, "total_timeout_sec": 10.0})
    r_seq = run_sandbox_harness({"instruction": "sequential", "timeout_sec": 10}, ws_seq, policy=pol2)
    assert r_seq["error"] is None
    assert json.loads((ws_seq / "deep/dir/out.json").read_text()) == {"seq": True}

    # 2. 'r+' mode MUST NOT create missing parent directories
    ws_rp = tmp_path / "ws_rp"
    ws_rp.mkdir()
    (ws_rp / "solve.py").write_text('open("nope_rplus/f.txt", "r+")\n', encoding="utf-8")
    r_rp = run_sandbox_harness({"instruction": "rplus", "timeout_sec": 10}, ws_rp)
    assert r_rp["error"] == "NONZERO_EXIT_1"
    assert not (ws_rp / "nope_rplus").exists()

    # 3. Non-UTF-8 .json output does NOT crash verifier; logs invalid_utf8 cleanly
    ws_bin = tmp_path / "ws_bin"
    ws_bin.mkdir()
    (ws_bin / "solve.py").write_text(
        'import pathlib\npathlib.Path("bad.json").write_bytes(b"\\xff\\xfe\\x00")\n',
        encoding="utf-8",
    )
    r_bin = run_sandbox_harness({"instruction": "binary json", "timeout_sec": 10}, ws_bin)
    assert r_bin["error"] is None
    assert "invalid_utf8" in r_bin["trace"]

    # 4. Strict HarnessPolicy.from_dict validation rejects bare strings, typos, unknown keys, <=0 timeout
    with pytest.raises(TypeError):
        HarnessPolicy.from_dict({"entry_cmd": "bash run.sh"})
    with pytest.raises(TypeError):
        HarnessPolicy.from_dict({"enabled_repairs": "stdlib_import"})
    with pytest.raises(ValueError, match="Unknown enabled_repairs"):
        HarnessPolicy.from_dict({"enabled_repairs": ["nonexistent_repair"]})
    with pytest.raises(ValueError, match="Unknown HarnessPolicy keys"):
        HarnessPolicy.from_dict({"typo_key": 123})
    with pytest.raises(ValueError, match="total_timeout_sec"):
        HarnessPolicy.from_dict({"total_timeout_sec": 0})

    # 5. HarnessPolicy.minimal + unexecutable binary returns structured ENTRY_CMD_UNEXECUTABLE
    ws_min = tmp_path / "ws_min"
    ws_min.mkdir()
    pol_min = HarnessPolicy.minimal(entry_cmd=["/nonexistent_binary_xyz_123"])
    assert pol_min.enabled_repairs == ()
    r_min = run_sandbox_harness({"instruction": "minimal"}, ws_min, policy=pol_min)
    assert r_min["error"] == "ENTRY_CMD_UNEXECUTABLE"

    # 6. official_mode forbids per-task metadata.harness_policy override
    with pytest.raises(PermissionError, match="official evaluation mode"):
        run_sandbox_harness(
            {"instruction": "x", "metadata": {"harness_policy": {"max_retries": 5}}},
            ws_min,
            official_mode=True,
        )


