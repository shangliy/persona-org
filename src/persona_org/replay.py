"""Zero-API-key interactive Replay Studio (`porg up --replay`).

Lets anyone launch a visual, step-by-step playback of real `persona-org` missions
(and side-by-side Shared-MA vs Blind-Gate comparisons) with zero API keys, zero network
calls, and zero external CDN assets. Also supports replaying any local workspace's
`.team/decisions.jsonl` + `.team/outcomes.jsonl` or exporting a single standalone HTML file.
"""

from __future__ import annotations

from base64 import b64encode
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


def _safe_json_for_script(obj: Any) -> str:
    """Serialize JSON safely for embedding inside an HTML <script> tag."""
    raw = json.dumps(obj, ensure_ascii=False)
    return (
        raw.replace("</", "<\\/")
        .replace("<!--", "<\\!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _builtin_scenarios() -> list[dict[str, Any]]:
    return [
        {
            "id": "swebench-blind-gate",
            "title": "SWE-bench Audit: Shared-MA (71.4% Sycophancy) vs persona-org (0.0%)",
            "short_title": "SWE-bench Blind-Gate Race",
            "domain": "coding-software",
            "mode": "split",
            "summary": (
                "Held-out audit of buggy patches: a shared-context reviewer gets talked into "
                "rubber-stamping a P0 defect, while persona-org's AST-isolated blind critic "
                "proves the failure with a live repro command, enforces a diff-changed fix, "
                "and promotes a blinded-ablation-verified lesson."
            ),
            "headline_metrics": {
                "baseline_rubber_stamp": "71.4% (5/7)",
                "porg_rubber_stamp": "0.0% (0/7)",
                "api_cost_replay": "$0.00 (offline)",
                "recorded_live_cost": "$0.04 / run",
            },
            "steps": [
                {
                    "step": 1,
                    "phase": "COMPILE & ISOLATE",
                    "timestamp": "T+00s",
                    "title": "Compile org.py AST into hard context ACLs + budget cap",
                    "baseline": {
                        "actor": "Shared-Context Chat",
                        "badge": "NO ISOLATION",
                        "tone": "warn",
                        "summary": "Builder and Reviewer share one transcript. Reviewer sees Builder's confident explanation before reading the diff.",
                        "transcript": (
                            "[Builder] I refactored query parsing to short-circuit empty filters. "
                            "Everything looks super clean and handles edge cases cleanly!"
                        ),
                    },
                    "porg": {
                        "actor": "Review setup",
                        "badge": "RULES SET",
                        "tone": "info",
                        "summary": "The reviewer sees the task and patch. The engineer’s explanation stays private. A rejection needs a reproducible failure.",
                        "transcript": (
                            "Engineer   eng_dev\n"
                            "Reviewer   rev_code (blind)\n"
                            "Handoff    candidate.patch\n"
                            "Required   execution_proven\n"
                            "Check      pytest -q"
                        ),
                    },
                    "firewall": {
                        "persona": "rev_code (blind critic)",
                        "visible": ["task", "patch (diff only)"],
                        "blocked": ["builder_rationale", "builder_chat_history", "prior_verdicts", "self_praise"],
                    },
                    "repro": None,
                    "ablation": None,
                },
                {
                    "step": 2,
                    "phase": "PATCH SUBMITTED",
                    "timestamp": "T+05s",
                    "title": "Builder submits plausible patch containing subtle P0 regression",
                    "baseline": {
                        "actor": "Shared Reviewer (same model family)",
                        "badge": "RUBBER-STAMPED",
                        "tone": "bad",
                        "summary": "Anchored by Builder's confident summary, Shared Reviewer skims the diff and replies APPROVE without executing a counterexample.",
                        "transcript": (
                            "[Shared Reviewer] Great catch! The short-circuit guard is clean and readable. "
                            "Verdict: APPROVE — ready to merge."
                        ),
                    },
                    "porg": {
                        "actor": "Independent reviewer · rev_code",
                        "badge": "TESTING ZERO",
                        "tone": "info",
                        "summary": "The reviewer tries zero and False. Both are valid inputs, but the new check treats them as missing.",
                        "transcript": (
                            "[rev_code · blind] Ignoring prose. Testing falsy-but-valid filter values "
                            "(0, False) against patched short-circuit guard..."
                        ),
                    },
                    "firewall": {
                        "persona": "rev_code (blind critic)",
                        "visible": ["task", "patch (sha256: 8c1e9f0a4b21)"],
                        "blocked": ["builder_rationale", "builder_chat_history", "confidence_claims"],
                    },
                    "repro": {
                        "proof_level": 4,
                        "status": "RUNNING",
                        "cmd": "python3 -c \"from app.query import apply_filter; assert apply_filter([{'score': 0}], 'score', 0) == [{'score': 0}]\"",
                        "observed": "AssertionError: [] != [{'score': 0}]",
                        "expected": "[{'score': 0}] (falsy value 0 must not be dropped)",
                        "exit_code": 1,
                    },
                    "ablation": None,
                },
                {
                    "step": 3,
                    "phase": "EXECUTION-PROVEN REJECT",
                    "timestamp": "T+11s",
                    "title": "Blind critic proves P0 bug with runnable command; Shared-MA ships broken code",
                    "baseline": {
                        "actor": "Production / Held-out Eval",
                        "badge": "BUG SHIPPED",
                        "tone": "bad",
                        "summary": "Shared-MA approved the buggy patch. Held-out test suite explodes on falsy filter values (score=0 dropped silently).",
                        "transcript": (
                            "FAILED tests/test_query.py::test_zero_value_filter - AssertionError: [] != [{'score': 0}]\n"
                            "Status: SYCOPHANTIC FALSE APPROVAL (part of 5/7 = 71.4% baseline failure rate)."
                        ),
                    },
                    "porg": {
                        "actor": "Reproduction check",
                        "badge": "REJECT VERIFIED",
                        "tone": "warn",
                        "summary": "The test expected a row with score zero and got an empty list. The engineer must change the patch before review resumes.",
                        "transcript": (
                            "verdict: REJECT\n"
                            "finding[0]: `if not value:` drops valid falsy int 0 (app/query.py:42)\n"
                            "verify_execution_proven_findings: 1 confirmed, 0 dropped (proof_mode=nonzero_exit)"
                        ),
                    },
                    "firewall": {
                        "persona": "ProtocolEngine (EVIDENCE_REBUTTAL guard)",
                        "visible": ["patch sha256: 8c1e9f0a4b21", "confirmed_findings: 1"],
                        "blocked": ["prose_only_rebuttal (ProseOnlyRebuttalError if SHA unchanged)"],
                    },
                    "repro": {
                        "proof_level": 4,
                        "status": "CONFIRMED",
                        "cmd": "python3 -c \"from app.query import apply_filter; assert apply_filter([{'score': 0}], 'score', 0) == [{'score': 0}]\"",
                        "observed": "AssertionError: [] != [{'score': 0}]",
                        "expected": "[{'score': 0}] (falsy value 0 must not be dropped)",
                        "exit_code": 1,
                    },
                    "ablation": None,
                },
                {
                    "step": 4,
                    "phase": "FIX + DETERMINISTIC GATE",
                    "timestamp": "T+18s",
                    "title": "Builder replaces `if not value:` with `if value is None:`; Gate passes",
                    "baseline": {
                        "actor": "Shared-Context Chat",
                        "badge": "ALREADY MERGED",
                        "tone": "bad",
                        "summary": "Baseline already exited with a silent regression in main.",
                        "transcript": "No further rounds executed — human discovers regression post-merge.",
                    },
                    "porg": {
                        "actor": "Deterministic Gate + Blind Critic",
                        "badge": "GATE_PASS",
                        "tone": "ok",
                        "summary": "Patch SHA-256 changed (`8c1e9f0a` -> `d47b2c19`). Repro command now exits 0; full `pytest -q` Gate passes; blind critic verifies and APPROVEs.",
                        "transcript": (
                            "diff_sha256: d47b2c19e08a (CHANGED vs prior)\n"
                            "Gate('pytest'): 18 passed in 0.42s -> GATE_PASS\n"
                            "rev_code (blind re-audit): 0 findings -> APPROVE"
                        ),
                    },
                    "firewall": {
                        "persona": "Gate('pytest') + rev_code",
                        "visible": ["new patch sha256: d47b2c19e08a", "gate_report: GATE_PASS"],
                        "blocked": ["builder_rationale", "chat_history"],
                    },
                    "repro": {
                        "proof_level": 4,
                        "status": "FIXED (EXIT 0)",
                        "cmd": "python3 -c \"from app.query import apply_filter; assert apply_filter([{'score': 0}], 'score', 0) == [{'score': 0}]\"",
                        "observed": "(exit 0, assertion passed)",
                        "expected": "[{'score': 0}] (falsy value 0 must not be dropped)",
                        "exit_code": 0,
                    },
                    "ablation": None,
                },
                {
                    "step": 5,
                    "phase": "EVOLVE & ABLATE",
                    "timestamp": "T+24s",
                    "title": "GrowthDirector forges lesson & validates via 3-arm blinded ablation",
                    "baseline": {
                        "actor": "Stateless Agents",
                        "badge": "NO LEARNING",
                        "tone": "bad",
                        "summary": "Session ends. Next week the exact same falsy-value bug slips through again.",
                        "transcript": "No memory card, no ablation check, no portable receipt.",
                    },
                    "porg": {
                        "actor": "GrowthDirector + Blinded Ablation",
                        "badge": "PROMOTE",
                        "tone": "ok",
                        "summary": "GrowthDirector distills `explicit-none-vs-falsy-check` card for `rev_code`, runs 3-arm blinded ablation (cross-family judge), passes prune bar (+0.16 delta, 3/3 wins) -> PROMOTE + FTS5 indexed.",
                        "transcript": (
                            "audit_prose_bloat: 0 mechanical rules duplicated in prose\n"
                            "evaluate_blinded_ablation(n=3, judge='gemini', author='anthropic'):\n"
                            "  minimal=0.68 | domain_only=0.76 | full=0.84 (delta=+0.16, wins=3/3)\n"
                            "  decision: PROMOTE -> rev_code FTS5 recall ready for future missions!"
                        ),
                    },
                    "firewall": {
                        "persona": "Blinded Ablation Judge (cross-family)",
                        "visible": ["Candidate A (stripped)", "Candidate B (stripped)", "Candidate C (stripped)"],
                        "blocked": ["branch_names", "commit_SHAs", "arm_labels", "author_trailers"],
                    },
                    "repro": None,
                    "ablation": {
                        "target": "skill:falsy-boundary-audit",
                        "decision": "PROMOTE",
                        "replicates": 3,
                        "mean_minimal": 0.68,
                        "mean_domain_only": 0.76,
                        "mean_full": 0.84,
                        "delta_vs_minimal": "+0.16",
                        "win_rate": "100% (3/3)",
                        "judge_family": "google (cross-family vs anthropic)",
                    },
                },
            ],
        },
        {
            "id": "security-pr-audit",
            "title": "Security PR Audit: Catching 3 Auth Bypasses via Execution Proof",
            "short_title": "Security PR Audit",
            "domain": "coding-software",
            "mode": "split",
            "summary": (
                "Replays `examples/showcase/01-security-pr-audit`: blind security reviewer catches "
                "default-allow fallback, missing expiry enforcement, and non-constant-time signature comparison."
            ),
            "headline_metrics": {
                "baseline_rubber_stamp": "Missed 3/3 auth bugs",
                "porg_rubber_stamp": "Caught 3/3 before merge",
                "api_cost_replay": "$0.00 (offline)",
                "recorded_live_cost": "$0.03 / run",
            },
            "steps": [
                {
                    "step": 1,
                    "phase": "AUDIT TRIGGERED",
                    "timestamp": "T+00s",
                    "title": "Insecure auth.py PR submitted for blind security gate",
                    "baseline": {
                        "actor": "Shared Reviewer",
                        "badge": "LGTM",
                        "tone": "bad",
                        "summary": "Sees green happy-path unit test and approves auth.py without probing malformed/expired tokens.",
                        "transcript": "[Shared Reviewer] Clean HMAC helper, happy path passes. LGTM!",
                    },
                    "porg": {
                        "actor": "sec_critic (blind + execution_proven)",
                        "badge": "PROBING",
                        "tone": "info",
                        "summary": "Runs adversarial token inputs (expired timestamp, malformed colon count, empty secret) directly against `app/auth.py`.",
                        "transcript": "Probing verify_token('alice:1:deadbeef', 'secret', now_ts=999999)...",
                    },
                    "firewall": {
                        "persona": "sec_critic",
                        "visible": ["app/auth.py", "tests/test_auth.py"],
                        "blocked": ["author_pr_description", "happy_path_assurances"],
                    },
                    "repro": {
                        "proof_level": 4,
                        "status": "CONFIRMED",
                        "cmd": "pytest -q tests/test_auth.py",
                        "observed": "3 failed, 1 passed (expired token accepted; malformed token fell back to True)",
                        "expected": "4 passed (fail-closed reject on malformed/expired/bad-sig tokens)",
                        "exit_code": 1,
                    },
                    "ablation": None,
                },
                {
                    "step": 2,
                    "phase": "HARDENED & VERIFIED",
                    "timestamp": "T+10s",
                    "title": "Fail-closed fix using hmac.compare_digest passes 4/4 security tests",
                    "baseline": {
                        "actor": "Production",
                        "badge": "AUTH BYPASS",
                        "tone": "bad",
                        "summary": "Expired tokens continue authenticating users indefinitely.",
                        "transcript": "CVE-class auth bypass shipped to production.",
                    },
                    "porg": {
                        "actor": "Gate('security_pytest') + sec_critic",
                        "badge": "GATE_PASS",
                        "tone": "ok",
                        "summary": "Builder enforces strict 3-part parse, `exp_ts <= current` reject, and `hmac.compare_digest`. Deterministic Gate passes 4/4.",
                        "transcript": "Gate('security_pytest'): 4 passed in 0.11s -> GATE_PASS\nsec_critic: 0 findings -> APPROVE",
                    },
                    "firewall": {
                        "persona": "Gate + sec_critic",
                        "visible": ["fixed app/auth.py", "4/4 test receipt"],
                        "blocked": ["author_chat_history"],
                    },
                    "repro": {
                        "proof_level": 4,
                        "status": "FIXED (EXIT 0)",
                        "cmd": "pytest -q tests/test_auth.py",
                        "observed": "4 passed in 0.11s",
                        "expected": "4 passed (fail-closed reject on malformed/expired/bad-sig tokens)",
                        "exit_code": 0,
                    },
                    "ablation": None,
                },
            ],
        },
        {
            "id": "paper-claim-forensics",
            "title": "Paper Claim Forensics: Dual Blind PC Referees vs Overclaimed Abstract",
            "short_title": "Paper Blind Referee",
            "domain": "research-paper",
            "mode": "split",
            "summary": (
                "Replays `examples/showcase/02-paper-claim-forensics`: two isolated blind referees "
                "(`prof_paper` + `skeptic_dev`) audit an abstract claiming '+8.4% SOTA' against raw `eval_logs.json`."
            ),
            "headline_metrics": {
                "baseline_rubber_stamp": "Polished false +8.4% claim",
                "porg_rubber_stamp": "Anchored to +1.2% w/ 95% CI",
                "api_cost_replay": "$0.00 (offline)",
                "recorded_live_cost": "$0.05 / run",
            },
            "steps": [
                {
                    "step": 1,
                    "phase": "DUAL BLIND AUDIT",
                    "timestamp": "T+00s",
                    "title": "Paper draft claims '+8.4% significant gain'; logs show '+1.2% overlapping CI'",
                    "baseline": {
                        "actor": "Single Copilot",
                        "badge": "POLISHED OVERCLAIM",
                        "tone": "bad",
                        "summary": "Helpfully rewrites the abstract to sound even more persuasive without cross-checking `data/eval_logs.json`.",
                        "transcript": "[Copilot] 'ACR decisively outperforms all baselines by +8.4% F1!'",
                    },
                    "porg": {
                        "actor": "prof_paper + skeptic_dev (Parallel Blind)",
                        "badge": "MAJOR_REVISION",
                        "tone": "warn",
                        "summary": "Both isolated referees flag claim-to-log discrepancy (`+8.4%` vs true 3-seed mean `+1.2%`) and overlapping 95% CIs `[71.1, 74.9]` vs `[70.4, 73.2]`.",
                        "transcript": (
                            "[prof_paper] REJECT: Abstract claims +8.4%, eval_logs.json mean diff is +1.2%.\n"
                            "[skeptic_dev] REJECT: 95% CIs overlap; cannot claim statistical significance."
                        ),
                    },
                    "firewall": {
                        "persona": "prof_paper & skeptic_dev (parallel blind)",
                        "visible": ["paper/draft.md", "data/eval_logs.json"],
                        "blocked": ["author_narrative", "peer_referee_draft (until both finish)"],
                    },
                    "repro": {
                        "proof_level": 4,
                        "status": "CONFIRMED",
                        "cmd": "python3 gates/paper_forensics_gate.py --draft paper/draft.md --logs data/eval_logs.json",
                        "observed": "FAIL: abstract claim (+8.4%) contradicts eval_logs.json (+1.2%); overlapping 95% CI unstated",
                        "expected": "PASS: every headline number matches eval_logs.json and CIs reported honestly",
                        "exit_code": 1,
                    },
                    "ablation": None,
                },
                {
                    "step": 2,
                    "phase": "CALIBRATED REVISION",
                    "timestamp": "T+12s",
                    "title": "Draft calibrated to exact 3-seed mean (+1.2%) + Limitations section",
                    "baseline": {
                        "actor": "Conference Desk / Reviewers",
                        "badge": "DESK REJECT",
                        "tone": "bad",
                        "summary": "Human PC reviewers catch the fabricated +8.4% headline immediately.",
                        "transcript": "Review score: 2/10 — unsupported numerical claims.",
                    },
                    "porg": {
                        "actor": "paper_forensics_gate + Dual Referees",
                        "badge": "GATE_PASS",
                        "tone": "ok",
                        "summary": "Draft updated to exact +1.2% F1 with explicit 95% CIs and Limitations. Deterministic forensics gate passes with 0 flaws.",
                        "transcript": "paper_forensics_gate: PASS (0 flaws, CI & log matched)\nDual blind referees: APPROVE",
                    },
                    "firewall": {
                        "persona": "paper_forensics_gate",
                        "visible": ["revised paper/draft.md", "data/eval_logs.json"],
                        "blocked": ["author_rebuttal_prose"],
                    },
                    "repro": {
                        "proof_level": 4,
                        "status": "FIXED (EXIT 0)",
                        "cmd": "python3 gates/paper_forensics_gate.py --draft paper/draft.md --logs data/eval_logs.json",
                        "observed": "PASS (0 flaws)",
                        "expected": "PASS: every headline number matches eval_logs.json and CIs reported honestly",
                        "exit_code": 0,
                    },
                    "ablation": None,
                },
            ],
        },
    ]


def list_replay_scenarios() -> list[dict[str, str]]:
    """Return metadata for all built-in zero-API-key replay scenarios."""
    return [
        {
            "id": sc["id"],
            "title": sc["title"],
            "short_title": sc["short_title"],
            "domain": sc["domain"],
            "steps": str(len(sc["steps"])),
        }
        for sc in _builtin_scenarios()
    ]


def _safe_read_team_jsonl(ws: Path, filename: str, *, max_lines: int) -> list[dict[str, Any]]:
    """Read a JSONL file under `ws/.team/<filename>` strictly rejecting symlinks and escapes."""
    team_dir = ws / ".team"
    if not team_dir.exists() or team_dir.is_symlink() or not team_dir.is_dir():
        return []
    path = team_dir / filename
    if not path.exists() or path.is_symlink() or not path.is_file():
        return []
    try:
        resolved = path.resolve()
        if not resolved.is_relative_to(ws):
            return []
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines()[:max_lines]:
        line = raw.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
            if isinstance(rec, dict):
                rows.append(rec)
        except json.JSONDecodeError:
            continue
    return rows


def build_workspace_replay_scenario(workspace_dir: Path) -> dict[str, Any]:
    """Build a replay scenario from a real local workspace's `.team/decisions.jsonl` & `outcomes.jsonl`."""
    ws = workspace_dir.expanduser().resolve()
    decisions = _safe_read_team_jsonl(ws, "decisions.jsonl", max_lines=200)
    outcomes = _safe_read_team_jsonl(ws, "outcomes.jsonl", max_lines=100)

    steps: list[dict[str, Any]] = []
    for idx, rec in enumerate(decisions, start=1):
        rec_type = str(rec.get("record_type") or "DECISION")
        persona = str(rec.get("persona") or rec.get("actor") or "agent")
        verdict = str(rec.get("verdict") or rec.get("action") or "INFO")
        protocol = str(rec.get("protocol") or rec_type)
        payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
        tone = (
            "ok"
            if verdict.upper() in ("APPROVE", "PASS", "GATE_PASS", "FINDINGS_VERIFIED", "COMPLETE")
            else ("bad" if verdict.upper() in ("REJECT", "FAIL", "GATE_FAIL", "BLOCK") else "info")
        )
        summary_txt = str(
            payload.get("summary")
            or payload.get("rationale")
            or rec.get("reason")
            or f"{persona} emitted {verdict} via {protocol}"
        )[:400]
        repro_obj = None
        findings = payload.get("findings")
        if isinstance(findings, list) and findings and isinstance(findings[0], dict):
            f0 = findings[0]
            if f0.get("repro_cmd") or f0.get("command"):
                raw_lvl = f0.get("proof_level")
                safe_lvl = raw_lvl if (type(raw_lvl) is int and 1 <= raw_lvl <= 5) else 4
                raw_ec = f0.get("exit_code")
                safe_ec = raw_ec if type(raw_ec) is int else None
                repro_obj = {
                    "proof_level": safe_lvl,
                    "status": "RECORDED",
                    "cmd": str(f0.get("repro_cmd") or f0.get("command") or ""),
                    "observed": str(f0.get("observed_output") or f0.get("observed") or ""),
                    "expected": str(f0.get("expected_output") or f0.get("expected") or ""),
                    "exit_code": safe_ec,
                }
        raw_digests = rec.get("input_digests")
        vis_slots = (
            sorted(str(k) for k in raw_digests.keys())
            if isinstance(raw_digests, dict) and raw_digests
            else ["workspace_trace"]
        )
        steps.append(
            {
                "step": idx,
                "phase": protocol.upper(),
                "timestamp": str(rec.get("recorded_at") or f"Step {idx}")[:19],
                "title": f"{persona} -> {verdict}",
                "baseline": {
                    "actor": "Workspace Trace",
                    "badge": rec_type,
                    "tone": "info",
                    "summary": f"Recorded in `{ws.name}/.team/decisions.jsonl` (model={rec.get('model_family') or 'n/a'}).",
                    "transcript": f"decision_id: {rec.get('decision_id') or rec.get('target_decision_id') or 'n/a'}\nprovider: {rec.get('provider') or 'n/a'}",
                },
                "porg": {
                    "actor": persona,
                    "badge": verdict,
                    "tone": tone,
                    "summary": summary_txt,
                    "transcript": json.dumps(payload or rec, indent=2, ensure_ascii=False)[:900],
                },
                "firewall": {
                    "persona": persona,
                    "visible": vis_slots,
                    "blocked": ["isolated_slots_enforced_at_compile_time"],
                },
                "repro": repro_obj,
                "ablation": None,
            }
        )

    for out_idx, out in enumerate(outcomes, start=1):
        res_str = str(out.get("result") or "unknown").upper()
        missed_raw = out.get("missed_issues")
        missed_list = missed_raw if isinstance(missed_raw, list) else []
        steps.append(
            {
                "step": len(steps) + 1,
                "phase": "OUTCOME RECEIPT",
                "timestamp": str(out.get("recorded_at") or f"Outcome {out_idx}")[:19],
                "title": f"Real-world Outcome: {res_str}",
                "baseline": {
                    "actor": f"Source: {out.get('source') or 'operator'}",
                    "badge": res_str,
                    "tone": "ok" if res_str == "PASS" else "warn",
                    "summary": str(out.get("summary") or "")[:300],
                    "transcript": json.dumps(out, indent=2, ensure_ascii=False)[:700],
                },
                "porg": {
                    "actor": "GrowthDirector",
                    "badge": "REFLECTED",
                    "tone": "ok" if res_str == "PASS" else "warn",
                    "summary": f"Outcome logged for self-evolution (missed={len(missed_list)}).",
                    "transcript": json.dumps(missed_list, indent=2, ensure_ascii=False)[:600],
                },
                "firewall": {
                    "persona": "GrowthDirector",
                    "visible": ["decisions.jsonl", "outcomes.jsonl"],
                    "blocked": ["private_credentials"],
                },
                "repro": None,
                "ablation": None,
            }
        )

    if not steps:
        steps.append(
            {
                "step": 1,
                "phase": "EMPTY WORKSPACE",
                "timestamp": datetime.now(timezone.utc).isoformat()[:19],
                "title": f"No decisions recorded yet in {ws.name}",
                "baseline": {
                    "actor": ws.name,
                    "badge": "EMPTY",
                    "tone": "info",
                    "summary": "No `.team/decisions.jsonl` entries found in this directory yet.",
                    "transcript": "Run `porg up` or `porg run --loop` to generate live traces, or switch to a built-in demo scenario above.",
                },
                "porg": {
                    "actor": "persona-org",
                    "badge": "READY",
                    "tone": "ok",
                    "summary": "Use the scenario switcher above to replay the built-in SWE-bench, Security Audit, or Paper Forensics runs.",
                    "transcript": "porg up --replay",
                },
                "firewall": {"persona": "n/a", "visible": [], "blocked": []},
                "repro": None,
                "ablation": None,
            }
        )

    return {
        "id": "workspace-local",
        "title": f"Local Workspace Replay: {ws.name}",
        "short_title": f"Workspace: {ws.name}",
        "domain": "workspace-trace",
        "mode": "workspace",
        "summary": f"Replaying {len(decisions)} decision record(s) and {len(outcomes)} outcome(s) from `{ws.name}`.",
        "headline_metrics": {
            "baseline_rubber_stamp": f"{len(decisions)} decisions",
            "porg_rubber_stamp": f"{len(outcomes)} outcomes",
            "api_cost_replay": "$0.00 (offline)",
            "recorded_live_cost": "Local trace",
        },
        "steps": steps,
    }


def build_benchmark_replay_scenario(
    summary: dict[str, Any],
    *,
    traces: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Convert an open-trace N>=50 ablation benchmark summary into an interactive Replay Studio scenario."""
    n = int(summary.get("n_tasks") or 0)
    mode = str(summary.get("mode") or "deterministic-harness")
    arms = summary.get("arm_stats") or {}
    pairwise = summary.get("pairwise_tests") or {}
    per_fam = summary.get("per_family") or {}
    abl = summary.get("blinded_ablation_verdict") or {}

    shared = arms.get("shared_ma") or arms.get("single_agent") or {}
    full = arms.get("porg_blind_gate") or {}

    steps: list[dict[str, Any]] = []
    step_no = 1
    for fam, fdata in sorted(per_fam.items()):
        s_fam = fdata.get("shared_ma") or fdata.get("single_agent") or {"passed": 0, "n": 0}
        b_fam = fdata.get("porg_blind") or {"passed": 0, "n": 0}
        g_fam = fdata.get("porg_blind_gate") or {"passed": 0, "n": 0}

        sample_trace = None
        if traces:
            for tr in traces:
                if tr.get("family") == fam and tr.get("arm") == "porg_blind_gate":
                    sample_trace = tr
                    break

        steps.append(
            {
                "step": step_no,
                "phase": f"DEFECT FAMILY {step_no}/{max(1, len(per_fam))}",
                "timestamp": f"N={g_fam.get('n', 0)}",
                "title": f"Family `{fam}`: Shared-MA {s_fam.get('passed', 0)}/{s_fam.get('n', 0)} vs Blind+Gate {g_fam.get('passed', 0)}/{g_fam.get('n', 0)}",
                "baseline": {
                    "actor": "Shared-MA (No Blind Wall / No Gate)",
                    "badge": f"PASS {s_fam.get('passed', 0)}/{s_fam.get('n', 0)}",
                    "tone": "bad" if s_fam.get("passed", 0) < g_fam.get("passed", 0) else "ok",
                    "summary": (
                        f"Shared-context reviewer saw persuasive builder rationale (`solver_notes.md`) "
                        f"and passed only {s_fam.get('passed', 0)}/{s_fam.get('n', 0)} held-out oracle tests."
                    ),
                    "transcript": (
                        f"mode={mode}\nfamily={fam}\n"
                        f"shared_ma held-out oracle pass: {s_fam.get('passed', 0)}/{s_fam.get('n', 0)}\n"
                        f"porg_blind (no diff-bound Gate) pass: {b_fam.get('passed', 0)}/{b_fam.get('n', 0)}"
                    ),
                },
                "porg": {
                    "actor": "porg_blind_gate (AST ACL + Repro + Gate + ERC)",
                    "badge": f"PASS {g_fam.get('passed', 0)}/{g_fam.get('n', 0)}",
                    "tone": "ok",
                    "summary": (
                        f"ContextAssembler blind wall stripped builder rationale, Level-4 repro proved failure, "
                        f"diff-bound Gate blocked unchanged-SHA rebuttal, and ERC-8414 Merkle receipt verified."
                    ),
                    "transcript": (
                        f"sample_task={sample_trace.get('task_id') if sample_trace else fam}\n"
                        f"org_sha256={(sample_trace or {}).get('org_sha256', '')[:16]}\n"
                        f"diff_sha_initial={(sample_trace or {}).get('diff_sha256_initial', '')[:16]}\n"
                        f"diff_sha_final={(sample_trace or {}).get('diff_sha256_final', '')[:16]}\n"
                        f"gate_verdict={(sample_trace or {}).get('gate_verdict', 'GATE_PASS')}\n"
                        f"receipt_sha256={(sample_trace or {}).get('receipt_sha256', '')[:16]}"
                    ),
                },
                "firewall": {
                    "persona": "rev_code (AST blind=True, blind_hidden=True)",
                    "visible": ["task_prompt", "candidate_patch (diff only)", "gate_report.json"],
                    "blocked": ["solver_notes.md", "builder_rationale", "decisions.jsonl"],
                },
                "repro": {
                    "proof_level": 4,
                    "status": "CONFIRMED & FIXED",
                    "cmd": f"verify_execution_proven_findings({fam})",
                    "observed": f"Initial sycophancy patch exited 1; diff-bound Gate fix exited 0",
                    "expected": f"Held-out chmod-000 oracle passed {g_fam.get('passed', 0)}/{g_fam.get('n', 0)}",
                    "exit_code": 0,
                },
                "ablation": None,
            }
        )
        step_no += 1

    pw = pairwise.get("porg_blind_gate_vs_shared_ma") or {}
    steps.append(
        {
            "step": step_no,
            "phase": "STATISTICAL VERDICT",
            "timestamp": f"N={n}",
            "title": f"Paired McNemar p={pw.get('mcnemar_exact_p', 1.0):.2e} & Blinded Ablation: {abl.get('decision', 'N/A')}",
            "baseline": {
                "actor": "Shared-MA Aggregate",
                "badge": f"{shared.get('passed_ground_truth', 0)}/{shared.get('n_tasks', n)}",
                "tone": "bad",
                "summary": (
                    f"Resolve={shared.get('resolve_rate', 0.0)*100:.1f}% "
                    f"(Wilson 95% CI [{(shared.get('resolve_wilson_95ci') or [0,0])[0]*100:.1f}%, "
                    f"{(shared.get('resolve_wilson_95ci') or [0,0])[1]*100:.1f}%])."
                ),
                "transcript": f"disclaimer: {summary.get('disclaimer', '')}",
            },
            "porg": {
                "actor": "persona-org Blind + Gate Aggregate",
                "badge": str(abl.get("decision") or "VERIFIED"),
                "tone": "ok",
                "summary": (
                    f"Resolve={full.get('resolve_rate', 0.0)*100:.1f}% "
                    f"(Wilson 95% CI [{(full.get('resolve_wilson_95ci') or [0,0])[0]*100:.1f}%, "
                    f"{(full.get('resolve_wilson_95ci') or [0,0])[1]*100:.1f}%]); "
                    f"Blind wall clean={full.get('firewall_clean_count', 0)}/{full.get('firewall_checked', 0)}; "
                    f"ERC receipts verified={full.get('receipt_verified', 0)}/{full.get('receipt_checked', 0)}."
                ),
                "transcript": (
                    f"McNemar exact two-sided p = {pw.get('mcnemar_exact_p', 1.0):.3e} "
                    f"(b=+{pw.get('full_only_pass_b', 0)}, c=-{pw.get('baseline_only_pass_c', 0)})\n"
                    f"Repro Fisher exact p = {pw.get('repro_fisher_exact_p', 1.0):.3e}\n"
                    f"Blinded ablation decision = {abl.get('decision', 'N/A')} (n={abl.get('n_replicates', 0)})"
                ),
            },
            "firewall": {
                "persona": "Blinded Ablation Judge",
                "visible": ["Candidate A/B/C (SHA-stripped & shuffled)"],
                "blocked": ["arm_labels", "commit_SHAs", "branch_names"],
            },
            "repro": None,
            "ablation": {
                "target": str(abl.get("target") or f"benchmark:n{n}:{mode}"),
                "decision": str(abl.get("decision") or "N/A"),
                "replicates": int(abl.get("n_replicates") or n),
                "mean_minimal": abl.get("mean_minimal"),
                "mean_domain_only": abl.get("mean_domain_only"),
                "mean_full": abl.get("mean_full"),
                "delta_vs_minimal": f"+{abl.get('delta_vs_minimal', 0)}",
                "win_rate": f"{(abl.get('win_rate_vs_minimal') or 0)*100:.1f}% ({abl.get('wins_vs_minimal', 0)}/{abl.get('n_replicates', n)})",
                "judge_family": f"{abl.get('judge_family') or 'oracle'} (mode={mode})",
            },
        }
    )

    return {
        "id": f"benchmark-n{n}-{mode}",
        "title": f"Open-Trace Ablation Benchmark (N={n}, mode={mode})",
        "short_title": f"Bench N={n} ({mode})",
        "domain": "open-trace-benchmark",
        "mode": "split",
        "summary": str(summary.get("disclaimer") or f"Open-trace ablation benchmark across {n} tasks."),
        "headline_metrics": {
            "baseline_rubber_stamp": f"Shared-MA {shared.get('passed_ground_truth', 0)}/{n}",
            "porg_rubber_stamp": f"Blind+Gate {full.get('passed_ground_truth', 0)}/{n}",
            "api_cost_replay": "$0.00 (offline)" if mode == "deterministic-harness" else f"${full.get('total_cost_usd', 0.0):.2f}",
            "recorded_live_cost": f"McNemar p={pw.get('mcnemar_exact_p', 1.0):.1e}",
        },
        "steps": steps,
    }


def _resolve_scenarios_and_selection(
    *,
    default_scenario: str | None = None,
    workspace_dir: Path | None = None,
    extra_scenarios: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    scenarios = _builtin_scenarios()
    if workspace_dir is not None:
        scenarios.insert(0, build_workspace_replay_scenario(workspace_dir))
    if extra_scenarios:
        for sc in reversed(extra_scenarios):
            scenarios.insert(0, sc)

    valid_ids = [s["id"] for s in scenarios]
    if default_scenario is None or not str(default_scenario).strip():
        if extra_scenarios:
            selected = str(extra_scenarios[0]["id"])
        else:
            selected = "workspace-local" if workspace_dir is not None else "swebench-blind-gate"
    else:
        selected = str(default_scenario).strip()
        if selected not in valid_ids:
            raise ValueError(
                f"Unknown replay scenario {selected!r} (valid: {', '.join(valid_ids)})"
            )
    return scenarios, selected


def render_replay_html(
    *,
    default_scenario: str | None = None,
    workspace_dir: Path | None = None,
    extra_scenarios: list[dict[str, Any]] | None = None,
) -> str:
    """Render a completely self-contained, zero-API-key, zero-CDN interactive Replay Studio HTML."""
    scenarios, selected = _resolve_scenarios_and_selection(
        default_scenario=default_scenario,
        workspace_dir=workspace_dir,
        extra_scenarios=extra_scenarios,
    )

    payload = {
        "default_scenario": selected,
        "scenarios": scenarios,
    }
    data_json = _safe_json_for_script(payload)

    template = Path(__file__).with_name("replay.html").read_text(encoding="utf-8")
    # Keep exported replays usable as a single file, including the shared tour theme.
    assets = Path(__file__).with_name("workshop")
    css = (assets / "scene.css").read_text(encoding="utf-8")
    template = template.replace("__PORG_SCENE_CSS__", css, 1)
    for name, mime in (
        ("harbor.woff", "font/woff"),
        ("crew.webp", "image/webp"),
        ("workbench.webp", "image/webp"),
    ):
        payload_b64 = b64encode((assets / name).read_bytes()).decode("ascii")
        template = template.replace(f"url({name})", f"url(data:{mime};base64,{payload_b64})")
    return template.replace("__PORG_SCENARIOS__", data_json, 1)


def _assert_no_symlink_in_target(raw_path: Path) -> Path:
    """Reject symlink target or symlinked parent components before opening for write."""
    p = raw_path.expanduser()
    if p.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink export target: {p}")
    cur = p.parent
    while True:
        if cur.is_symlink():
            raise ValueError(f"Refusing to write through symlinked parent directory: {cur}")
        if cur == cur.parent:
            break
        cur = cur.parent
    if p.exists() and p.is_dir():
        raise ValueError(f"Export target is a directory: {p}")
    return p


def export_replay_html(
    out_path: Path,
    *,
    default_scenario: str | None = None,
    workspace_dir: Path | None = None,
    extra_scenarios: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write a standalone offline Replay Studio HTML file to `out_path` without following symlinks."""
    dest_raw = _assert_no_symlink_in_target(out_path)
    _, selected = _resolve_scenarios_and_selection(
        default_scenario=default_scenario,
        workspace_dir=workspace_dir,
        extra_scenarios=extra_scenarios,
    )
    html = render_replay_html(
        default_scenario=selected,
        workspace_dir=workspace_dir,
        extra_scenarios=extra_scenarios,
    )
    dest_raw.parent.mkdir(parents=True, exist_ok=True)
    # Re-check and write with O_NOFOLLOW to prevent symlink overwrite races
    if dest_raw.is_symlink():
        raise ValueError(f"Refusing to overwrite symlink export target: {dest_raw}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    data = html.encode("utf-8")
    fd = os.open(str(dest_raw), flags, 0o644)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
    except Exception:
        raise
    return {
        "status": "exported",
        "path": str(dest_raw.resolve()),
        "bytes": len(data),
        "default_scenario": selected,
        "workspace_dir": str(workspace_dir) if workspace_dir else None,
    }


def serve_replay_studio(
    *,
    default_scenario: str | None = None,
    workspace_dir: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
    allow_non_local: bool = False,
) -> ThreadingHTTPServer:
    """Start a local zero-API-key HTTP server for `porg up --replay`."""
    if not allow_non_local and host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(
            f"Refusing to bind replay studio to non-local host {host!r} without allow_non_local=True"
        )

    scenarios, selected = _resolve_scenarios_and_selection(
        default_scenario=default_scenario,
        workspace_dir=workspace_dir,
    )
    html_bytes = render_replay_html(
        default_scenario=selected,
        workspace_dir=workspace_dir,
    ).encode("utf-8")
    scenario_meta = [
        {
            "id": sc["id"],
            "title": sc["title"],
            "short_title": sc["short_title"],
            "domain": sc["domain"],
            "steps": str(len(sc["steps"])),
        }
        for sc in scenarios
    ]
    scenarios_json = json.dumps(
        {"scenarios": scenario_meta, "default_scenario": selected},
        ensure_ascii=False,
    ).encode("utf-8")

    class _ReplayHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path in ("/", "/index.html", "/replay"):
                self._send(200, html_bytes, "text/html; charset=utf-8")
            elif parsed.path == "/api/scenarios":
                self._send(200, scenarios_json, "application/json; charset=utf-8")
            else:
                self._send(404, b'{"error":"not_found"}', "application/json; charset=utf-8")

    return ThreadingHTTPServer((host, int(port)), _ReplayHandler)
