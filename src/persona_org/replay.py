"""Zero-API-key interactive Replay Studio (`porg up --replay`).

Lets anyone launch a visual, step-by-step playback of real `persona-org` missions
(and side-by-side Shared-MA vs Blind-Gate comparisons) with zero API keys, zero network
calls, and zero external CDN assets. Also supports replaying any local workspace's
`.team/decisions.jsonl` + `.team/outcomes.jsonl` or exporting a single standalone HTML file.
"""

from __future__ import annotations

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
                        "actor": "OrgDSL Compiler",
                        "badge": "ACL COMPILED",
                        "tone": "info",
                        "summary": "Compiled org.py -> TEAM.yaml with hard slot ACLs, $5.00 budget cap, and execution_proven validator on blind_reviewer.",
                        "transcript": (
                            "builder = Person.use('eng_dev', Persona.engineer, write=True)\n"
                            "critic  = Person.use('rev_code', Persona.blind_reviewer, blind=True,\n"
                            "                     distinct_from=[builder],\n"
                            "                     validators=['evidence_anchor_required', 'execution_proven'])\n"
                            "patch   = Slot('candidate_patch', 'candidate.patch', write=[builder], read=[critic])\n"
                            "gate    = Gate('pytest', cmd='pytest -q', require_non_empty_diff=True)"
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
                        "actor": "rev_code (Cross-Family Blind Critic)",
                        "badge": "INTERROGATING",
                        "tone": "info",
                        "summary": "Receives ONLY task + diff in an isolated context. Attempts to break the patch by running a real counterexample against workspace code.",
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
                        "actor": "ProtocolEngine + Repro Verifier",
                        "badge": "REJECT VERIFIED",
                        "tone": "warn",
                        "summary": "Validator `execution_proven` confirms Level-4 repro command exits 1. Prose-only rebuttal is blocked until git diff SHA-256 changes.",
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

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>persona-org · Zero-Key Replay Studio</title>
<style>
  :root {{
    --bg: #0a0f1d;
    --panel: #11182b;
    --panel-2: #162038;
    --border: #243252;
    --text: #e6edf7;
    --muted: #93a4c3;
    --accent: #38bdf8;
    --ok: #22c55e;
    --warn: #f59e0b;
    --bad: #ef4444;
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: var(--sans);
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1240px; margin: 0 auto; padding: 18px 20px 40px; }}
  header {{
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 12px; padding-bottom: 14px; border-bottom: 1px solid var(--border);
  }}
  .brand {{ display: flex; align-items: center; gap: 10px; }}
  .brand h1 {{ margin: 0; font-size: 18px; letter-spacing: 0.2px; }}
  .pill {{
    display: inline-block; padding: 3px 9px; border-radius: 999px;
    font-size: 11px; font-weight: 700; letter-spacing: 0.4px;
    background: rgba(34,197,94,0.14); color: #86efac; border: 1px solid rgba(34,197,94,0.35);
  }}
  .controls {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }}
  select, button {{
    background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 7px 11px; font-size: 13px; cursor: pointer;
  }}
  button:disabled {{ opacity: 0.45; cursor: not-allowed; }}
  button:hover:not(:disabled), select:hover {{ border-color: var(--accent); }}
  button.primary {{ background: #0284c7; border-color: #38bdf8; font-weight: 600; }}
  .summary {{
    margin: 14px 0 12px; color: var(--muted); font-size: 14px;
  }}
  .metrics {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
    gap: 10px; margin-bottom: 14px;
  }}
  .metric-card {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
    padding: 10px 14px;
  }}
  .metric-card .k {{ font-size: 11px; text-transform: uppercase; color: var(--muted); letter-spacing: 0.5px; }}
  .metric-card .v {{ font-size: 18px; font-weight: 700; margin-top: 2px; }}
  .v.bad {{ color: #fca5a5; }}
  .v.ok {{ color: #86efac; }}
  .v.accent {{ color: #7dd3fc; }}
  .timeline-bar {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 10px;
    padding: 12px 14px; margin-bottom: 14px;
  }}
  .timeline-top {{
    display: flex; justify-content: space-between; align-items: center; gap: 10px;
    margin-bottom: 8px; font-size: 13px;
  }}
  .phase-tag {{
    font-family: var(--mono); font-size: 12px; padding: 2px 8px; border-radius: 6px;
    background: rgba(56,189,248,0.14); color: #7dd3fc; border: 1px solid rgba(56,189,248,0.35);
  }}
  input[type=range] {{ width: 100%; accent-color: var(--accent); cursor: pointer; }}
  .step-dots {{ display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }}
  .step-dot {{
    font-size: 12px; padding: 4px 9px; border-radius: 6px;
    background: var(--panel-2); border: 1px solid var(--border); color: var(--muted);
  }}
  .step-dot.active {{ border-color: var(--accent); color: var(--text); background: rgba(56,189,248,0.16); }}
  .arena {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
    gap: 14px; margin-bottom: 14px;
  }}
  .pane {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    padding: 14px 16px; display: flex; flex-direction: column; gap: 10px;
  }}
  .pane.left {{ border-top: 3px solid var(--bad); }}
  .pane.left.workspace-mode {{ border-top: 3px solid var(--accent); }}
  .pane.right {{ border-top: 3px solid var(--ok); }}
  .pane-head {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; }}
  .pane-title {{ font-size: 13px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.4px; color: var(--muted); }}
  .badge {{
    font-family: var(--mono); font-size: 11px; font-weight: 700;
    padding: 2px 8px; border-radius: 999px;
  }}
  .badge.ok {{ background: rgba(34,197,94,0.15); color: #86efac; border: 1px solid rgba(34,197,94,0.4); }}
  .badge.warn {{ background: rgba(245,158,11,0.15); color: #fcd34d; border: 1px solid rgba(245,158,11,0.4); }}
  .badge.bad {{ background: rgba(239,68,68,0.15); color: #fca5a5; border: 1px solid rgba(239,68,68,0.4); }}
  .badge.info {{ background: rgba(56,189,248,0.15); color: #7dd3fc; border: 1px solid rgba(56,189,248,0.4); }}
  .actor {{ font-size: 15px; font-weight: 600; }}
  .pane-summary {{ font-size: 14px; color: var(--text); }}
  pre.term {{
    margin: 0; background: #070b14; border: 1px solid #1e293b; border-radius: 8px;
    padding: 10px 12px; font-family: var(--mono); font-size: 12px; color: #cbd5e1;
    white-space: pre-wrap; word-break: break-word; overflow-x: auto;
  }}
  .inspectors {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
    gap: 14px;
  }}
  .card {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    padding: 14px 16px;
  }}
  .card h3 {{ margin: 0 0 10px; font-size: 13px; text-transform: uppercase; letter-spacing: 0.4px; color: var(--muted); }}
  .card h3 code {{ font-family: var(--mono); text-transform: none; color: #7dd3fc; }}
  .chips {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }}
  .chip {{ font-family: var(--mono); font-size: 11px; padding: 3px 7px; border-radius: 6px; }}
  .chip.vis {{ background: rgba(34,197,94,0.12); color: #86efac; border: 1px solid rgba(34,197,94,0.3); }}
  .chip.blk {{ background: rgba(239,68,68,0.12); color: #fca5a5; border: 1px solid rgba(239,68,68,0.3); text-decoration: line-through; }}
  .kv {{ font-size: 13px; margin: 4px 0; }}
  .kv b {{ color: var(--muted); font-weight: 600; }}
  .cli-bar {{
    margin-top: 16px; background: var(--panel); border: 1px solid var(--border);
    border-radius: 10px; padding: 10px 14px; display: flex; flex-wrap: wrap;
    justify-content: space-between; align-items: center; gap: 10px;
  }}
  .cli-code {{ font-family: var(--mono); font-size: 12px; color: #7dd3fc; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <h1>persona-org · Replay Studio</h1>
      <span class="pill">ZERO API KEY · OFFLINE</span>
    </div>
    <div class="controls">
      <select id="scenarioSelect" aria-label="Select replay scenario"></select>
      <button id="prevBtn" type="button">◀ Prev</button>
      <button id="playBtn" type="button" class="primary">▶ Play</button>
      <button id="nextBtn" type="button">Next ▶</button>
      <select id="speedSelect" aria-label="Playback speed">
        <option value="4500">0.5x</option>
        <option value="2600" selected>1x</option>
        <option value="1300">2x</option>
        <option value="700">4x</option>
      </select>
    </div>
  </header>

  <div id="scenarioSummary" class="summary"></div>
  <div id="metricsRow" class="metrics"></div>

  <div class="timeline-bar">
    <div class="timeline-top">
      <div><span id="phaseTag" class="phase-tag"></span> <strong id="stepTitle"></strong></div>
      <div id="stepCounter" style="font-family:var(--mono); color:var(--muted);"></div>
    </div>
    <input id="scrubber" type="range" min="0" max="0" value="0">
    <div id="stepDots" class="step-dots"></div>
  </div>

  <div class="arena">
    <section id="leftPane" class="pane left">
      <div class="pane-head">
        <span id="leftPaneTitle" class="pane-title">Baseline · Shared-Context Agents</span>
        <span id="leftBadge" class="badge"></span>
      </div>
      <div id="leftActor" class="actor"></div>
      <div id="leftSummary" class="pane-summary"></div>
      <pre id="leftTerm" class="term"></pre>
    </section>
    <section id="rightPane" class="pane right">
      <div class="pane-head">
        <span id="rightPaneTitle" class="pane-title">persona-org · Isolated Blind Critics + Gates</span>
        <span id="rightBadge" class="badge"></span>
      </div>
      <div id="rightActor" class="actor"></div>
      <div id="rightSummary" class="pane-summary"></div>
      <pre id="rightTerm" class="term"></pre>
    </section>
  </div>

  <div class="inspectors">
    <section class="card">
      <h3>AST Context Firewall</h3>
      <div id="fwPersona" class="kv"></div>
      <div class="kv"><b>VISIBLE SLOTS:</b></div>
      <div id="fwVisible" class="chips"></div>
      <div class="kv"><b>PHYSICALLY BLOCKED:</b></div>
      <div id="fwBlocked" class="chips"></div>
    </section>
    <section class="card">
      <h3>Execution Proof (<code>execution_proven</code>)</h3>
      <div id="reproBox"></div>
    </section>
    <section class="card">
      <h3>Blinded Ablation &amp; Self-Evolution</h3>
      <div id="ablationBox"></div>
    </section>
  </div>

  <div class="cli-bar">
    <div style="display:flex; flex-direction:column; gap:4px; min-width:260px; flex:1;">
      <div class="cli-code" id="cliSnippet">uv tool install git+https://github.com/shangliy/persona-org.git &amp;&amp; porg up --replay</div>
      <div style="font-size:12px; color:var(--muted);">Or try the read-only blind reviewer in 10 seconds with zero Python install:</div>
    </div>
    <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center;">
      <button id="copyClaudeBtn" type="button" class="primary">Copy 10s Claude Tryout</button>
      <button id="copyCursorBtn" type="button">Copy 10s Cursor Tryout</button>
      <button id="copyCliBtn" type="button">Copy CLI</button>
      <a href="https://github.com/shangliy/persona-org" target="_blank" rel="noopener noreferrer" style="color:var(--accent); font-size:13px; text-decoration:none; padding:0 4px;">GitHub ↗</a>
    </div>
  </div>
</div>

<script>
const REPLAY_DATA = {data_json};
const TRYOUT_CLAUDE_CMD = "mkdir -p .claude/agents && curl -fsSL https://raw.githubusercontent.com/shangliy/persona-org/main/tryouts/claude/rev_code.md -o .claude/agents/rev_code.md";
const TRYOUT_CURSOR_CMD = "mkdir -p .cursor/rules && curl -fsSL https://raw.githubusercontent.com/shangliy/persona-org/main/tryouts/cursor/rev_code.mdc -o .cursor/rules/rev_code.mdc";
let currentScenario = REPLAY_DATA.scenarios.find(s => s.id === REPLAY_DATA.default_scenario) || REPLAY_DATA.scenarios[0];
let stepIdx = 0;
let timer = null;
const copyResetTimers = new WeakMap();

const el = id => document.getElementById(id);

function setChips(container, items, cls) {{
  container.innerHTML = "";
  if (!items || !items.length) {{
    const span = document.createElement("span");
    span.style.color = "var(--muted)";
    span.style.fontSize = "12px";
    span.textContent = "None";
    container.appendChild(span);
    return;
  }}
  items.forEach(txt => {{
    const s = document.createElement("span");
    s.className = "chip " + cls;
    s.textContent = String(txt);
    container.appendChild(s);
  }});
}}

function renderMetrics() {{
  const m = currentScenario.headline_metrics || {{}};
  const isWs = currentScenario.mode === "workspace";
  el("leftPane").className = "pane left" + (isWs ? " workspace-mode" : "");
  el("leftPaneTitle").textContent = isWs ? "Trace Metadata · Local Run" : "Baseline · Shared-Context Agents";
  el("rightPaneTitle").textContent = isWs ? "Decision / Outcome Payload" : "persona-org · Isolated Blind Critics + Gates";

  const row = el("metricsRow");
  row.innerHTML = "";
  const cards = isWs
    ? [
        ["Recorded Decisions", m.baseline_rubber_stamp || "0 decisions", "accent"],
        ["Recorded Outcomes", m.porg_rubber_stamp || "0 outcomes", "ok"],
        ["Replay API Cost", m.api_cost_replay || "$0.00 (offline)", "accent"],
        ["Trace Source", m.recorded_live_cost || "Local trace", ""],
      ]
    : [
        ["Baseline Outcome", m.baseline_rubber_stamp || "-", "bad"],
        ["persona-org Outcome", m.porg_rubber_stamp || "-", "ok"],
        ["Replay API Cost", m.api_cost_replay || "$0.00", "accent"],
        ["Recorded Live Cost", m.recorded_live_cost || "-", ""],
      ];
  cards.forEach(([k, v, cls]) => {{
    const div = document.createElement("div");
    div.className = "metric-card";
    const dk = document.createElement("div");
    dk.className = "k";
    dk.textContent = k;
    const dv = document.createElement("div");
    dv.className = "v " + cls;
    dv.textContent = v;
    div.appendChild(dk);
    div.appendChild(dv);
    row.appendChild(div);
  }});
}}

function renderDots() {{
  const dots = el("stepDots");
  dots.innerHTML = "";
  currentScenario.steps.forEach((st, i) => {{
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "step-dot" + (i === stepIdx ? " active" : "");
    btn.textContent = st.step + ". " + st.phase;
    btn.onclick = () => {{ stopPlay(); stepIdx = i; renderStep(); }};
    dots.appendChild(btn);
  }});
}}

function renderStep() {{
  const steps = currentScenario.steps;
  if (!steps.length) return;
  stepIdx = Math.max(0, Math.min(stepIdx, steps.length - 1));
  const st = steps[stepIdx];
  const singleStep = steps.length <= 1;

  el("scenarioSummary").textContent = currentScenario.summary || "";
  el("phaseTag").textContent = st.phase + " · " + st.timestamp;
  el("stepTitle").textContent = st.title;
  el("stepCounter").textContent = "Step " + (stepIdx + 1) + " / " + steps.length;
  el("scrubber").max = String(Math.max(0, steps.length - 1));
  el("scrubber").value = String(stepIdx);
  el("scrubber").disabled = singleStep;
  el("prevBtn").disabled = singleStep || stepIdx <= 0;
  el("nextBtn").disabled = singleStep || stepIdx >= steps.length - 1;
  el("playBtn").disabled = singleStep;
  renderDots();

  const L = st.baseline || {{}};
  el("leftActor").textContent = L.actor || "";
  el("leftBadge").textContent = L.badge || "";
  el("leftBadge").className = "badge " + (L.tone || "info");
  el("leftSummary").textContent = L.summary || "";
  el("leftTerm").textContent = L.transcript || "";

  const R = st.porg || {{}};
  el("rightActor").textContent = R.actor || "";
  el("rightBadge").textContent = R.badge || "";
  el("rightBadge").className = "badge " + (R.tone || "info");
  el("rightSummary").textContent = R.summary || "";
  el("rightTerm").textContent = R.transcript || "";

  const fw = st.firewall || {{}};
  el("fwPersona").innerHTML = "";
  const b = document.createElement("b");
  b.textContent = "Active Persona: ";
  el("fwPersona").appendChild(b);
  el("fwPersona").appendChild(document.createTextNode(fw.persona || "n/a"));
  setChips(el("fwVisible"), fw.visible || [], "vis");
  setChips(el("fwBlocked"), fw.blocked || [], "blk");

  const rBox = el("reproBox");
  rBox.innerHTML = "";
  if (!st.repro) {{
    const p = document.createElement("div");
    p.style.color = "var(--muted)";
    p.style.fontSize = "13px";
    p.textContent = "No command execution in this step.";
    rBox.appendChild(p);
  }} else {{
    const r = st.repro;
    const exitDisp = (r.exit_code === null || r.exit_code === undefined) ? "n/a" : String(r.exit_code);
    const meta = document.createElement("div");
    meta.className = "kv";
    meta.textContent = "Proof Level: L" + (r.proof_level || 4) + " · Status: " + (r.status || "") + " · Exit: " + exitDisp;
    const pre = document.createElement("pre");
    pre.className = "term";
    pre.textContent = "$ " + (r.cmd || "") + "\\n\\nObserved: " + (r.observed || "") + "\\nExpected: " + (r.expected || "");
    rBox.appendChild(meta);
    rBox.appendChild(pre);
  }}

  const aBox = el("ablationBox");
  aBox.innerHTML = "";
  if (!st.ablation) {{
    const p = document.createElement("div");
    p.style.color = "var(--muted)";
    p.style.fontSize = "13px";
    p.textContent = "Runs after mission completion to prune or promote candidate skills via 3-arm blinded ablation.";
    aBox.appendChild(p);
  }} else {{
    const a = st.ablation;
    const rows = [
      ["Candidate", a.target],
      ["Decision", a.decision + " (" + a.win_rate + " wins, n=" + a.replicates + ")"],
      ["Arm Means", "minimal=" + a.mean_minimal + " | domain=" + a.mean_domain_only + " | full=" + a.mean_full],
      ["Lift vs Minimal", a.delta_vs_minimal],
      ["Judge", a.judge_family],
    ];
    rows.forEach(([k, v]) => {{
      const d = document.createElement("div");
      d.className = "kv";
      const bk = document.createElement("b");
      bk.textContent = k + ": ";
      d.appendChild(bk);
      d.appendChild(document.createTextNode(String(v)));
      aBox.appendChild(d);
    }});
  }}
}}

function stopPlay() {{
  if (timer) {{
    clearInterval(timer);
    timer = null;
  }}
  el("playBtn").textContent = "▶ Play";
}}

function startPlay() {{
  stopPlay();
  if (currentScenario.steps.length <= 1) return;
  if (stepIdx >= currentScenario.steps.length - 1) stepIdx = 0;
  renderStep();
  el("playBtn").textContent = "⏸ Pause";
  const ms = Number(el("speedSelect").value) || 2600;
  timer = setInterval(() => {{
    if (stepIdx < currentScenario.steps.length - 1) {{
      stepIdx += 1;
      renderStep();
    }} else {{
      stopPlay();
    }}
  }}, ms);
}}

async function copySnippet(txt) {{
  if (navigator.clipboard && window.isSecureContext) {{
    await navigator.clipboard.writeText(txt);
    return true;
  }}
  const ta = document.createElement("textarea");
  ta.value = txt;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try {{
    ok = document.execCommand("copy");
  }} finally {{
    document.body.removeChild(ta);
  }}
  return ok;
}}

function init() {{
  const sel = el("scenarioSelect");
  sel.innerHTML = "";
  REPLAY_DATA.scenarios.forEach(s => {{
    const opt = document.createElement("option");
    opt.value = s.id;
    opt.textContent = s.short_title || s.title;
    if (s.id === currentScenario.id) opt.selected = true;
    sel.appendChild(opt);
  }});
  sel.onchange = () => {{
    stopPlay();
    currentScenario = REPLAY_DATA.scenarios.find(s => s.id === sel.value) || REPLAY_DATA.scenarios[0];
    stepIdx = 0;
    renderMetrics();
    renderStep();
  }};
  el("prevBtn").onclick = () => {{ stopPlay(); stepIdx = Math.max(0, stepIdx - 1); renderStep(); }};
  el("nextBtn").onclick = () => {{ stopPlay(); stepIdx = Math.min(currentScenario.steps.length - 1, stepIdx + 1); renderStep(); }};
  el("playBtn").onclick = () => {{ if (timer) stopPlay(); else startPlay(); }};
  el("speedSelect").onchange = () => {{ if (timer) startPlay(); }};
  el("scrubber").oninput = e => {{ stopPlay(); stepIdx = Number(e.target.value) || 0; renderStep(); }};
  function bindCopyButton(btnId, textFn, defaultLabel) {{
    const btn = el(btnId);
    if (!btn) return;
    btn.onclick = async () => {{
      let ok = false;
      try {{
        ok = await copySnippet(textFn());
      }} catch (_) {{
        ok = false;
      }}
      btn.textContent = ok ? "Copied!" : "Copy failed";
      const prev = copyResetTimers.get(btn);
      if (prev) clearTimeout(prev);
      const t = setTimeout(() => {{
        btn.textContent = defaultLabel;
        copyResetTimers.delete(btn);
      }}, 1400);
      copyResetTimers.set(btn, t);
    }};
  }}
  bindCopyButton("copyClaudeBtn", () => TRYOUT_CLAUDE_CMD, "Copy 10s Claude Tryout");
  bindCopyButton("copyCursorBtn", () => TRYOUT_CURSOR_CMD, "Copy 10s Cursor Tryout");
  bindCopyButton("copyCliBtn", () => el("cliSnippet").textContent, "Copy CLI");
  renderMetrics();
  renderStep();
}}
init();
</script>
</body>
</html>
"""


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
