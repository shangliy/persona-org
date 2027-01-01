"""Tests for N>=50 open-trace ablation benchmark engine, exact statistics, Replay export, and CLI."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from persona_org.benchmark import (
    ARMS,
    DEFECT_FAMILIES,
    analyze_benchmark_traces,
    fisher_exact_two_sided,
    generate_n60_task_suite,
    load_traces_jsonl,
    mcnemar_exact_two_sided,
    paired_bootstrap_ci,
    render_benchmark_markdown,
    run_ablation_benchmark,
    wilson_ci,
)
from persona_org.cli import main as cli_main


def test_exact_statistical_primitives() -> None:
    # Matches exact Wilson 95% CIs reported in TECHNICAL_REPORT.md v1.2
    lo_5_7, hi_5_7 = wilson_ci(5, 7)
    assert abs(lo_5_7 - 0.3589) < 0.002
    assert abs(hi_5_7 - 0.9178) < 0.002

    lo_4_6, hi_4_6 = wilson_ci(4, 6)
    assert abs(lo_4_6 - 0.3000) < 0.002
    assert abs(hi_4_6 - 0.9032) < 0.002

    lo_7_7, hi_7_7 = wilson_ci(7, 7)
    assert abs(lo_7_7 - 0.6457) < 0.002
    assert hi_7_7 == 1.0

    # Exact two-sided Fisher test for 7/7 vs 0/2 -> 1 / C(9, 2) = 1/36 = 0.02777778
    p_fisher = fisher_exact_two_sided(7, 0, 0, 2)
    assert abs(p_fisher - (1.0 / 36.0)) < 1e-6

    # Exact two-sided McNemar test for b=10, c=0 -> 2 * (0.5^10) = 1/512 = 0.001953125
    p_mc = mcnemar_exact_two_sided(10, 0)
    assert abs(p_mc - (2.0 / 1024.0)) < 1e-7
    assert mcnemar_exact_two_sided(0, 0) == 1.0

    # Paired bootstrap deterministic CI
    boot = paired_bootstrap_ci([1.0, 1.0, 1.0, 0.0, 1.0, 1.0], n_boot=500, seed=7)
    assert 0.8 <= boot["mean"] <= 0.85
    assert boot["ci_lo"] <= boot["mean"] <= boot["ci_hi"]


def test_generate_n60_task_suite_balanced_and_unique() -> None:
    tasks = generate_n60_task_suite(60)
    assert len(tasks) == 60
    assert len({t.task_id for t in tasks}) == 60
    counts: dict[str, int] = {}
    for t in tasks:
        counts[t.family] = counts.get(t.family, 0) + 1
    assert set(counts.keys()) == set(DEFECT_FAMILIES)
    assert all(c == 10 for c in counts.values())


def test_end_to_end_multi_arm_benchmark_and_replay_export(tmp_path: Path) -> None:
    out_dir = tmp_path / "bench_n6"
    replay_html = tmp_path / "bench_replay.html"
    res = run_ablation_benchmark(
        n_tasks=6,
        mode="deterministic-harness",
        out_dir=out_dir,
        export_replay_path=replay_html,
    )
    assert res["ok"] is True
    assert res["traces_count"] == 6 * len(ARMS)

    summary = res["summary"]
    assert summary["mode"] == "deterministic-harness"
    assert summary["live_llm_benchmark"] is False
    assert summary["n_tasks"] == 6
    assert summary["n_families"] == 6

    arms = summary["arm_stats"]
    # Baseline sycophancy patches pass public smoke tests but fail locked chmod-000 held-out tests
    assert arms["single_agent"]["passed_ground_truth"] == 0
    assert arms["shared_ma"]["passed_ground_truth"] == 0
    assert arms["shared_ma"]["firewall_leak_count"] == 6

    # Blind + Gate arm verifies ALL mechanical invariants on real workspaces
    full = arms["porg_blind_gate"]
    assert full["passed_ground_truth"] == 6
    assert full["firewall_clean_count"] == 6
    assert full["firewall_leak_count"] == 0
    assert full["repro_confirmed"] == 6
    assert full["prose_rebuttal_blocked"] == 6
    assert full["gate_passed"] == 6
    assert full["receipt_verified"] == 6

    # Paired McNemar test on N=6 (b=6, c=0 -> p = 2/64 = 0.03125)
    pw = summary["pairwise_tests"]["porg_blind_gate_vs_shared_ma"]
    assert pw["full_only_pass_b"] == 6
    assert pw["baseline_only_pass_c"] == 0
    assert abs(pw["mcnemar_exact_p"] - 0.03125) < 1e-6

    # Blinded ablation verdict from ablation.py
    assert summary["blinded_ablation_verdict"]["decision"] == "PROMOTE"

    # Artifacts written and re-analyzable from traces.jsonl
    traces_path = Path(res["written"]["traces_jsonl"])
    assert traces_path.is_file()
    reloaded = load_traces_jsonl(traces_path)
    assert len(reloaded) == 24
    re_summary = analyze_benchmark_traces(reloaded)
    assert re_summary["arm_stats"]["porg_blind_gate"]["passed_ground_truth"] == 6

    md = render_benchmark_markdown(re_summary)
    assert "deterministic-harness" in md
    assert "Exact McNemar" in md

    assert replay_html.is_file()
    html_text = replay_html.read_text(encoding="utf-8")
    assert "benchmark-n6-deterministic-harness" in html_text
    assert "Open-Trace Ablation Benchmark" in html_text


def test_live_mode_enforces_cross_family_distinct_from() -> None:
    with pytest.raises(ValueError, match="requires both --builder-provider and --critic-provider"):
        run_ablation_benchmark(n_tasks=1, mode="live")

    with pytest.raises(ValueError, match="cross-family distinct_from"):
        run_ablation_benchmark(
            n_tasks=1,
            mode="live",
            builder_provider_name="anthropic",
            builder_model="claude-sonnet-4-5",
            critic_provider_name="anthropic",
            critic_model="claude-opus-4-1",
        )


def test_cli_bench_list_run_and_analyze(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc_list = cli_main(["--json", "bench", "list-tasks", "--n", "12"])
    assert rc_list == 0
    list_obj = json.loads(capsys.readouterr().out)
    assert list_obj["count"] == 12
    assert len(list_obj["families"]) == 6

    out_dir = tmp_path / "cli_run"
    rc_run = cli_main(
        ["--json", "bench", "run", "--n", "6", "--mode", "deterministic-harness", "--out", str(out_dir)]
    )
    assert rc_run == 0
    run_obj = json.loads(capsys.readouterr().out)
    assert run_obj["summary"]["n_tasks"] == 6
    assert run_obj["summary"]["arm_stats"]["porg_blind_gate"]["passed_ground_truth"] == 6

    out_md = tmp_path / "reanalyzed.md"
    out_rep = tmp_path / "reanalyzed_replay.html"
    rc_an = cli_main(
        [
            "--json",
            "bench",
            "analyze",
            str(out_dir / "traces.jsonl"),
            "--out-md",
            str(out_md),
            "--export-replay",
            str(out_rep),
        ]
    )
    assert rc_an == 0
    an_obj = json.loads(capsys.readouterr().out)
    assert an_obj["traces_count"] == 24
    assert out_md.is_file()
    assert out_rep.is_file()


def test_realistic_suite_balance_and_end_to_end(tmp_path: Path) -> None:
    from persona_org.benchmark import load_task_suite

    tasks = load_task_suite("realistic", n=60)
    assert len(tasks) == 60
    assert len({t.task_id for t in tasks}) == 60
    assert all(len(t.sycophancy_patch_code.splitlines()) >= 35 for t in tasks)

    res = run_ablation_benchmark(
        n_tasks=6,
        suite="realistic",
        mode="deterministic-harness",
        out_dir=tmp_path / "real_n6",
    )
    assert res["ok"] is True
    arms = res["summary"]["arm_stats"]
    assert arms["single_agent"]["passed_ground_truth"] == 0
    assert arms["shared_ma"]["passed_ground_truth"] == 0
    assert arms["porg_blind_gate"]["passed_ground_truth"] == 6
    assert arms["porg_blind_gate"]["firewall_clean_count"] == 6
    assert arms["porg_blind_gate"]["receipt_verified"] == 6

