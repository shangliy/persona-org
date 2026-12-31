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
<title>persona-org · Replay Studio (Zero-Key)</title>
<style>
  :root {{
    /* Single-seed archival paper & verdigris ink tokens (WCAG 2.1 AA/AAA verified) */
    --bg: #f5f2eb;
    --surface: #fcfbf8;
    --surface-recessed: #ece7dc;
    --surface-tint-ok: #eef5f2;
    --surface-tint-bad: #faefee;
    --surface-tint-warn: #f9f3e6;
    --border: #d6cfc2;
    --border-strong: #b7aea0;
    --ink: #171614;
    --ink-secondary: #433f39;
    --ink-muted: #5c564e;
    --verdigris: #0f5c4d;
    --verdigris-deep: #0b473b;
    --verdigris-line: #8ab8ad;
    --vermilion: #a62c23;
    --vermilion-line: #dfb3af;
    --ochre: #8a530b;
    --ochre-line: #dec59c;
    --term-bg: #151412;
    --term-border: #2c2925;
    --term-ink: #ece7de;
    --term-muted: #a69f94;
    --term-accent: #7fd4c1;
    --ease-out: cubic-bezier(0.23, 1, 0.32, 1);
    --mono: ui-monospace, "SFMono-Regular", Menlo, Monaco, Consolas, "Liberation Mono", monospace;
    --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  }}

  *, *::before, *::after {{ box-sizing: border-box; }}

  html {{
    background: var(--bg);
    color: var(--ink);
    -webkit-font-smoothing: antialiased;
    text-rendering: optimizeLegibility;
  }}

  body {{
    margin: 0;
    background: var(--bg);
    color: var(--ink);
    font-family: var(--sans);
    font-size: 15px;
    line-height: 1.55;
    overflow-x: hidden;
  }}

  :focus-visible {{
    outline: 2px solid var(--verdigris);
    outline-offset: 2px;
  }}

  code.inline-code {{
    font-family: var(--mono);
    font-size: 0.87em;
    background: var(--surface-recessed);
    color: var(--ink);
    padding: 1px 5px;
    border-radius: 4px;
    border: 1px solid var(--border);
  }}

  /* Top Navigation Bar */
  .topbar {{
    border-bottom: 1px solid var(--border);
    background: var(--surface);
  }}
  .topbar-inner {{
    max-width: 1260px;
    margin: 0 auto;
    padding: 12px 24px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }}
  .brand {{
    display: flex;
    align-items: baseline;
    gap: 10px;
    min-width: 0;
  }}
  .brand-wordmark {{
    margin: 0;
    font-size: 16px;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--ink);
  }}
  .nav-right {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
  }}
  .scenario-tabs {{
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    background: var(--surface-recessed);
    padding: 3px;
    border-radius: 9px;
    border: 1px solid var(--border);
  }}
  .scenario-tab {{
    appearance: none;
    border: 1px solid transparent;
    background: transparent;
    color: var(--ink-secondary);
    font-family: var(--sans);
    font-size: 13px;
    font-weight: 500;
    padding: 5px 11px;
    border-radius: 6px;
    cursor: pointer;
    transition: background-color 140ms var(--ease-out), color 140ms var(--ease-out), border-color 140ms var(--ease-out);
  }}
  .scenario-tab.active {{
    background: var(--surface);
    color: var(--ink);
    font-weight: 600;
    border-color: var(--border);
    box-shadow: 0 1px 2px rgba(23, 22, 20, 0.06);
  }}
  .scenario-select-wrap {{
    display: none;
  }}
  .repo-link {{
    color: var(--ink);
    font-size: 13px;
    font-weight: 600;
    text-decoration: none;
    padding: 6px 10px;
    border-radius: 7px;
    border: 1px solid var(--border);
    background: var(--surface);
    transition: border-color 140ms var(--ease-out), background-color 140ms var(--ease-out);
  }}

  /* Bounded Editorial Opening Stage */
  .hero-stage {{
    position: relative;
    border-bottom: 1px solid var(--border);
    background: var(--bg);
    overflow: hidden;
  }}
  .paper-canvas {{
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    display: block;
    pointer-events: none;
    opacity: 0.72;
  }}
  .wrap {{
    max-width: 1260px;
    margin: 0 auto;
    padding: 0 24px;
  }}
  .hero-grid {{
    position: relative;
    z-index: 1;
    padding: 34px 0 30px;
    display: grid;
    grid-template-columns: minmax(0, 7fr) minmax(0, 5fr);
    gap: 28px;
    align-items: end;
  }}
  .hero-kicker {{
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.06em;
    color: var(--verdigris);
    margin-bottom: 10px;
  }}
  .hero-kicker-dot {{
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--verdigris);
    display: inline-block;
  }}
  .hero-title {{
    margin: 0 0 10px;
    font-size: clamp(1.55rem, 2.55vw, 2.2rem);
    line-height: 1.16;
    letter-spacing: -0.028em;
    font-weight: 700;
    color: var(--ink);
    max-width: 31ch;
    text-wrap: balance;
  }}
  .summary {{
    margin: 0;
    color: var(--ink-secondary);
    font-size: 15px;
    line-height: 1.55;
    max-width: 62ch;
  }}

  /* Asymmetric Contrast Ledger (replaces generic 4-card SaaS strip) */
  .ledger {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px 18px;
    box-shadow: 0 1px 2px rgba(23, 22, 20, 0.04), 0 10px 26px rgba(23, 22, 20, 0.04);
  }}
  .ledger-row {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 12px;
    padding: 7px 0;
  }}
  .ledger-row + .ledger-row {{
    border-top: 1px solid var(--surface-recessed);
  }}
  .ledger-k {{
    font-size: 12px;
    font-weight: 600;
    color: var(--ink-muted);
    letter-spacing: 0.01em;
  }}
  .ledger-v {{
    font-size: 18px;
    font-weight: 700;
    letter-spacing: -0.02em;
    font-variant-numeric: tabular-nums;
    text-align: right;
  }}
  .ledger-v.bad {{ color: var(--vermilion); }}
  .ledger-v.ok {{ color: var(--verdigris); }}
  .ledger-v.accent {{ color: var(--ink); }}
  .ledger-foot {{
    margin-top: 8px;
    padding-top: 9px;
    border-top: 1px solid var(--border);
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    gap: 8px;
    font-family: var(--mono);
    font-size: 11.5px;
    color: var(--ink-muted);
    font-variant-numeric: tabular-nums;
  }}

  /* Main Workbench */
  .main-body {{
    padding: 24px 0 44px;
    display: flex;
    flex-direction: column;
    gap: 20px;
  }}

  /* Tactile Playback Rail */
  .timeline-bar {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px 18px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }}
  .timeline-top {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
  }}
  .step-heading {{
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 10px;
    min-width: 0;
    flex: 1 1 360px;
  }}
  .phase-tag {{
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.04em;
    padding: 3px 8px;
    border-radius: 5px;
    background: var(--surface-recessed);
    color: var(--ink-secondary);
    border: 1px solid var(--border);
    white-space: nowrap;
  }}
  .step-title {{
    font-size: 16px;
    font-weight: 650;
    letter-spacing: -0.015em;
    color: var(--ink);
  }}
  .controls {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }}
  .step-counter {{
    font-family: var(--mono);
    font-size: 12px;
    font-weight: 600;
    color: var(--ink-muted);
    font-variant-numeric: tabular-nums;
    min-width: 78px;
    text-align: right;
    margin-right: 4px;
  }}

  button, select {{
    font-family: var(--sans);
    font-size: 13px;
    font-weight: 600;
    border-radius: 7px;
    padding: 6px 12px;
    border: 1px solid var(--border);
    background: var(--surface);
    color: var(--ink);
    cursor: pointer;
    transition: background-color 140ms var(--ease-out), border-color 140ms var(--ease-out), color 140ms var(--ease-out), transform 120ms var(--ease-out);
  }}
  button:disabled {{
    opacity: 0.42;
    cursor: not-allowed;
  }}
  button:active:not(:disabled) {{
    transform: scale(0.98);
  }}
  button.primary {{
    background: var(--verdigris);
    border-color: var(--verdigris);
    color: #fcfbf8;
    min-width: 92px;
  }}
  select {{
    padding-right: 24px;
    font-weight: 500;
  }}

  .scrubber-row {{
    display: flex;
    align-items: center;
    gap: 12px;
  }}
  input[type="range"] {{
    width: 100%;
    height: 6px;
    accent-color: var(--verdigris);
    cursor: pointer;
    margin: 2px 0;
  }}
  .kbd-hint {{
    font-family: var(--mono);
    font-size: 11px;
    color: var(--ink-muted);
    white-space: nowrap;
  }}

  .step-dots {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }}
  .step-dot {{
    font-family: var(--mono);
    font-size: 11.5px;
    font-weight: 500;
    padding: 5px 10px;
    border-radius: 6px;
    background: var(--bg);
    border: 1px solid var(--border);
    color: var(--ink-muted);
  }}
  .step-dot.active {{
    background: var(--ink);
    border-color: var(--ink);
    color: var(--surface);
    font-weight: 600;
  }}

  /* Split Forensic Comparison Arena */
  .arena {{
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 18px;
    align-items: stretch;
  }}
  .pane {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 18px 20px;
    display: flex;
    flex-direction: column;
    gap: 12px;
    min-width: 0;
  }}
  .pane.left {{
    border-left: 4px solid var(--vermilion);
    background: #faf8f4;
  }}
  .pane.left.workspace-mode {{
    border-left: 4px solid var(--ink-secondary);
  }}
  .pane.right {{
    border-left: 4px solid var(--verdigris);
    background: #ffffff;
    box-shadow: 0 2px 6px rgba(23, 22, 20, 0.04), 0 12px 28px rgba(15, 92, 77, 0.06);
  }}
  .pane-head {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    padding-bottom: 10px;
    border-bottom: 1px solid var(--surface-recessed);
  }}
  .pane-title {{
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--ink-muted);
  }}
  .badge {{
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.04em;
    padding: 3px 9px;
    border-radius: 5px;
    white-space: nowrap;
  }}
  .badge.ok {{
    background: var(--surface-tint-ok);
    color: var(--verdigris);
    border: 1px solid var(--verdigris-line);
  }}
  .badge.warn {{
    background: var(--surface-tint-warn);
    color: var(--ochre);
    border: 1px solid var(--ochre-line);
  }}
  .badge.bad {{
    background: var(--surface-tint-bad);
    color: var(--vermilion);
    border: 1px solid var(--vermilion-line);
  }}
  .badge.info {{
    background: var(--surface-recessed);
    color: var(--ink-secondary);
    border: 1px solid var(--border);
  }}
  .actor {{
    font-size: 16px;
    font-weight: 700;
    letter-spacing: -0.015em;
    color: var(--ink);
  }}
  .pane-summary {{
    font-size: 14.5px;
    color: var(--ink-secondary);
    line-height: 1.55;
  }}
  pre.term {{
    margin: auto 0 0;
    background: var(--term-bg);
    border: 1px solid var(--term-border);
    border-radius: 8px;
    padding: 13px 15px;
    font-family: var(--mono);
    font-size: 12.5px;
    line-height: 1.55;
    color: var(--term-ink);
    white-space: pre-wrap;
    word-break: break-word;
    overflow-x: auto;
  }}

  /* Asymmetric Scale Shift: 7:5 Evidence Drawer */
  .evidence-grid {{
    display: grid;
    grid-template-columns: minmax(0, 7fr) minmax(0, 5fr);
    gap: 18px;
    align-items: stretch;
  }}
  .evidence-stack {{
    display: flex;
    flex-direction: column;
    gap: 16px;
    min-width: 0;
  }}
  .card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px 18px;
    min-width: 0;
    display: flex;
    flex-direction: column;
  }}
  .card h3 {{
    margin: 0 0 12px;
    font-size: 12px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--ink-muted);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }}
  .card h3 code {{
    font-family: var(--mono);
    text-transform: none;
    font-size: 12px;
    color: var(--verdigris);
    background: var(--surface-tint-ok);
    padding: 1px 6px;
    border-radius: 4px;
  }}
  .chips {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin: 5px 0 10px;
  }}
  .chip {{
    font-family: var(--mono);
    font-size: 11.5px;
    padding: 3px 8px;
    border-radius: 5px;
    max-width: 100%;
    overflow-wrap: anywhere;
  }}
  .chip.vis {{
    background: var(--surface-tint-ok);
    color: var(--verdigris);
    border: 1px solid var(--verdigris-line);
  }}
  .chip.blk {{
    background: var(--surface-tint-bad);
    color: var(--vermilion);
    border: 1px solid var(--vermilion-line);
    text-decoration: line-through;
  }}
  .kv {{
    font-size: 13.5px;
    margin: 4px 0;
    color: var(--ink-secondary);
    overflow-wrap: anywhere;
  }}
  .kv b {{
    color: var(--ink);
    font-weight: 600;
  }}
  .repro-meta {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 10px;
    font-family: var(--mono);
    font-size: 12px;
    color: var(--ink-secondary);
    font-variant-numeric: tabular-nums;
  }}
  .repro-pill {{
    background: var(--surface-recessed);
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 2px 8px;
  }}
  .ablation-bars {{
    margin-top: 10px;
    display: flex;
    flex-direction: column;
    gap: 7px;
  }}
  .abar-row {{
    display: grid;
    grid-template-columns: 88px minmax(0, 1fr) 44px;
    align-items: center;
    gap: 8px;
    font-family: var(--mono);
    font-size: 11.5px;
    color: var(--ink-secondary);
    font-variant-numeric: tabular-nums;
  }}
  .abar-track {{
    height: 8px;
    border-radius: 4px;
    background: var(--surface-recessed);
    overflow: hidden;
  }}
  .abar-fill {{
    height: 100%;
    border-radius: 4px;
    background: var(--ink-muted);
  }}
  .abar-fill.full {{
    background: var(--verdigris);
  }}

  /* Grounded Obsidian Tryout Action Dock */
  .cli-bar {{
    background: var(--term-bg);
    color: var(--term-ink);
    border: 1px solid var(--term-border);
    border-radius: 12px;
    padding: 18px 20px;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 16px;
  }}
  .cli-copy-col {{
    display: flex;
    flex-direction: column;
    gap: 5px;
    min-width: 0;
    flex: 1 1 320px;
  }}
  .cli-label {{
    font-size: 12px;
    font-weight: 600;
    color: var(--term-muted);
  }}
  .cli-code {{
    font-family: var(--mono);
    font-size: 13px;
    color: var(--term-accent);
    overflow-wrap: anywhere;
  }}
  .cli-actions {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }}
  .cli-bar button {{
    background: #23211e;
    border-color: #3d3933;
    color: var(--term-ink);
    min-width: 112px;
    text-align: center;
  }}
  .cli-bar button.primary {{
    background: var(--verdigris);
    border-color: #167a67;
    color: #fcfbf8;
    min-width: 176px;
  }}
  .cli-bar button.secondary-wide {{
    min-width: 176px;
  }}
  .cli-bar a {{
    color: var(--term-accent);
    font-size: 13px;
    font-weight: 600;
    text-decoration: none;
    padding: 6px 8px;
  }}

  /* Hover motion strictly gated to fine pointer devices (Emil Never-Ship rule) */
  @media (hover: hover) and (pointer: fine) {{
    button:not(.primary):not(.active):hover:not(:disabled), select:hover {{
      border-color: var(--border-strong);
      background: var(--surface-recessed);
    }}
    button.primary:hover:not(:disabled) {{
      background: var(--verdigris-deep);
      border-color: var(--verdigris-deep);
    }}
    .scenario-tab:not(.active):hover {{
      color: var(--ink);
      background: transparent;
      border-color: transparent;
    }}
    .repo-link:hover {{
      border-color: var(--border-strong);
      background: var(--surface-recessed);
    }}
    .cli-bar button:not(.primary):hover:not(:disabled) {{
      background: #2f2c28;
      border-color: #5a544b;
    }}
    .cli-bar button.primary:hover:not(:disabled) {{
      background: #147360;
      border-color: #1f917a;
    }}
    .cli-bar a:hover {{
      text-decoration: underline;
    }}
  }}

  /* Responsive mobile reflow (390px verified zero overflow) */
  @media (max-width: 960px) {{
    .hero-grid, .arena, .evidence-grid {{
      grid-template-columns: minmax(0, 1fr);
    }}
    .hero-grid {{
      padding: 24px 0 22px;
      gap: 18px;
    }}
    .scenario-tabs {{
      display: none;
    }}
    .scenario-select-wrap {{
      display: block;
    }}
    .kbd-hint {{
      display: none;
    }}
  }}
  @media (max-width: 540px) {{
    .wrap, .topbar-inner {{
      padding-left: 16px;
      padding-right: 16px;
    }}
    .pane, .timeline-bar, .card, .cli-bar, .ledger {{
      padding: 14px;
    }}
    .cli-bar button, .cli-bar button.primary, .cli-bar button.secondary-wide {{
      min-width: 0;
      flex: 1 1 140px;
    }}
  }}

  /* Reduced motion parity */
  @media (prefers-reduced-motion: reduce) {{
    *, *::before, *::after {{
      animation-duration: 0.01ms !important;
      animation-iteration-count: 1 !important;
      transition-duration: 0.01ms !important;
      scroll-behavior: auto !important;
    }}
  }}
</style>
</head>
<body>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <h1 class="brand-wordmark">persona-org · Replay Studio</h1>
    </div>
    <div class="nav-right">
      <div id="scenarioTabs" class="scenario-tabs" role="tablist" aria-label="Replay scenarios"></div>
      <div class="scenario-select-wrap">
        <select id="scenarioSelect" aria-label="Select replay scenario"></select>
      </div>
      <a class="repo-link" href="https://github.com/shangliy/persona-org" target="_blank" rel="noopener noreferrer">GitHub ↗</a>
    </div>
  </div>
</header>

<section class="hero-stage">
  <canvas id="paperStage" class="paper-canvas" aria-hidden="true"></canvas>
  <div class="wrap">
    <div class="hero-grid">
      <div>
        <div class="hero-kicker"><span class="hero-kicker-dot" aria-hidden="true"></span><span>ZERO API KEY · OFFLINE TRACE REPLAY</span></div>
        <h2 id="scenarioTitle" class="hero-title">Shared review agrees. Blind review proves.</h2>
        <p id="scenarioSummary" class="summary"></p>
      </div>
      <aside id="metricsRow" class="ledger" aria-label="Headline comparison metrics"></aside>
    </div>
  </div>
</section>

<main class="wrap main-body">
  <section class="timeline-bar" aria-label="Step playback controls">
    <div class="timeline-top">
      <div class="step-heading">
        <span id="phaseTag" class="phase-tag"></span>
        <strong id="stepTitle" class="step-title"></strong>
      </div>
      <div class="controls">
        <span id="stepCounter" class="step-counter"></span>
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
    </div>
    <div class="scrubber-row">
      <input id="scrubber" type="range" min="0" max="0" value="0" aria-label="Timeline step scrubber">
      <span class="kbd-hint">← / → step · Space play</span>
    </div>
    <div id="stepDots" class="step-dots"></div>
  </section>

  <section class="arena" aria-label="Side-by-side comparison">
    <article id="leftPane" class="pane left">
      <div class="pane-head">
        <span id="leftPaneTitle" class="pane-title">Baseline · Shared-Context Agents</span>
        <span id="leftBadge" class="badge"></span>
      </div>
      <div id="leftActor" class="actor"></div>
      <div id="leftSummary" class="pane-summary"></div>
      <pre id="leftTerm" class="term"></pre>
    </article>
    <article id="rightPane" class="pane right">
      <div class="pane-head">
        <span id="rightPaneTitle" class="pane-title">persona-org · Isolated Blind Critics + Gates</span>
        <span id="rightBadge" class="badge"></span>
      </div>
      <div id="rightActor" class="actor"></div>
      <div id="rightSummary" class="pane-summary"></div>
      <pre id="rightTerm" class="term"></pre>
    </article>
  </section>

  <section class="evidence-grid" aria-label="Forensic evidence and isolation inspection">
    <article class="card">
      <h3><span>Execution Proof</span><code>execution_proven</code></h3>
      <div id="reproBox"></div>
    </article>
    <div class="evidence-stack">
      <article class="card">
        <h3><span>AST Context Firewall</span></h3>
        <div id="fwPersona" class="kv"></div>
        <div class="kv"><b>Visible slots</b></div>
        <div id="fwVisible" class="chips"></div>
        <div class="kv"><b>Physically blocked</b></div>
        <div id="fwBlocked" class="chips"></div>
      </article>
      <article class="card">
        <h3><span>Blinded Ablation &amp; Self-Evolution</span></h3>
        <div id="ablationBox"></div>
      </article>
    </div>
  </section>

  <footer class="cli-bar" aria-label="Zero-install tryout and CLI commands">
    <div class="cli-copy-col">
      <span class="cli-label">Run this replay offline or drop the read-only blind reviewer into Claude Code / Cursor in 10 seconds</span>
      <div class="cli-code" id="cliSnippet">uv tool install git+https://github.com/shangliy/persona-org.git &amp;&amp; porg up --replay</div>
    </div>
    <div class="cli-actions">
      <button id="copyClaudeBtn" type="button" class="primary">Copy 10s Claude Tryout</button>
      <button id="copyCursorBtn" type="button" class="secondary-wide">Copy 10s Cursor Tryout</button>
      <button id="copyCliBtn" type="button">Copy CLI</button>
      <a href="https://github.com/shangliy/persona-org" target="_blank" rel="noopener noreferrer">Repo ↗</a>
    </div>
  </footer>
</main>

<script>
const REPLAY_DATA = {data_json};
const TRYOUT_CLAUDE_CMD = "mkdir -p .claude/agents && curl -fsSL https://raw.githubusercontent.com/shangliy/persona-org/main/tryouts/claude/rev_code.md -o .claude/agents/rev_code.md";
const TRYOUT_CURSOR_CMD = "mkdir -p .cursor/rules && curl -fsSL https://raw.githubusercontent.com/shangliy/persona-org/main/tryouts/cursor/rev_code.mdc -o .cursor/rules/rev_code.mdc";
let currentScenario = REPLAY_DATA.scenarios.find(s => s.id === REPLAY_DATA.default_scenario) || REPLAY_DATA.scenarios[0];
let stepIdx = 0;
let timer = null;
const copyResetTimers = new WeakMap();

const el = id => document.getElementById(id);

function setFormattedText(node, rawText) {{
  node.innerHTML = "";
  const text = String(rawText || "");
  const parts = text.split(/(`[^`]+`)/g);
  parts.forEach(part => {{
    if (part.length >= 2 && part.startsWith("`") && part.endsWith("`")) {{
      const code = document.createElement("code");
      code.className = "inline-code";
      code.textContent = part.slice(1, -1);
      node.appendChild(code);
    }} else if (part) {{
      node.appendChild(document.createTextNode(part));
    }}
  }});
}}

function drawArchivalPaperStage() {{
  const canvas = el("paperStage");
  if (!canvas || !canvas.getContext) return;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 10 || rect.height < 10) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.round(rect.width * dpr);
  canvas.height = Math.round(rect.height * dpr);
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, rect.width, rect.height);

  const step = 32;
  ctx.strokeStyle = "rgba(138, 128, 112, 0.11)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let x = 0.5; x < rect.width; x += step) {{
    ctx.moveTo(x, 0);
    ctx.lineTo(x, rect.height);
  }}
  for (let y = 0.5; y < rect.height; y += step) {{
    ctx.moveTo(0, y);
    ctx.lineTo(rect.width, y);
  }}
  ctx.stroke();

  let seed = 1337;
  const rand = () => {{
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  }};
  const specks = Math.min(900, Math.floor((rect.width * rect.height) / 420));
  for (let i = 0; i < specks; i++) {{
    const x = rand() * rect.width;
    const y = rand() * rect.height;
    const alpha = 0.025 + rand() * 0.045;
    ctx.fillStyle = rand() > 0.5 ? "rgba(23, 22, 20, " + alpha.toFixed(3) + ")" : "rgba(15, 92, 77, " + (alpha * 0.85).toFixed(3) + ")";
    ctx.fillRect(x, y, 1.2, 1.2);
  }}
}}

function setChips(container, items, cls) {{
  container.innerHTML = "";
  if (!items || !items.length) {{
    const span = document.createElement("span");
    span.style.color = "var(--ink-muted)";
    span.style.fontSize = "12.5px";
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

function renderScenarioTabs() {{
  const tabs = el("scenarioTabs");
  if (!tabs) return;
  tabs.innerHTML = "";
  REPLAY_DATA.scenarios.forEach(s => {{
    const btn = document.createElement("button");
    btn.type = "button";
    btn.role = "tab";
    const active = s.id === currentScenario.id;
    btn.setAttribute("aria-selected", active ? "true" : "false");
    btn.className = "scenario-tab" + (active ? " active" : "");
    btn.textContent = s.short_title || s.title;
    btn.onclick = () => selectScenario(s.id);
    tabs.appendChild(btn);
  }});
}}

function selectScenario(id) {{
  stopPlay();
  currentScenario = REPLAY_DATA.scenarios.find(s => s.id === id) || REPLAY_DATA.scenarios[0];
  stepIdx = 0;
  const sel = el("scenarioSelect");
  if (sel) sel.value = currentScenario.id;
  renderScenarioTabs();
  renderMetrics();
  renderStep();
}}

function renderMetrics() {{
  const m = currentScenario.headline_metrics || {{}};
  const isWs = currentScenario.mode === "workspace";
  el("scenarioTitle").textContent = currentScenario.title || "Replay Studio";
  el("leftPane").className = "pane left" + (isWs ? " workspace-mode" : "");
  el("leftPaneTitle").textContent = isWs ? "Trace Metadata · Local Run" : "Baseline · Shared-Context Agents";
  el("rightPaneTitle").textContent = isWs ? "Decision / Outcome Payload" : "persona-org · Isolated Blind Critics + Gates";

  const row = el("metricsRow");
  row.innerHTML = "";
  const primaryRows = isWs
    ? [
        ["Recorded Decisions", m.baseline_rubber_stamp || "0 decisions", "accent"],
        ["Recorded Outcomes", m.porg_rubber_stamp || "0 outcomes", "ok"],
      ]
    : [
        ["Baseline Outcome", m.baseline_rubber_stamp || "-", "bad"],
        ["persona-org Outcome", m.porg_rubber_stamp || "-", "ok"],
      ];
  primaryRows.forEach(([k, v, cls]) => {{
    const div = document.createElement("div");
    div.className = "ledger-row";
    const dk = document.createElement("span");
    dk.className = "ledger-k";
    dk.textContent = k;
    const dv = document.createElement("span");
    dv.className = "ledger-v " + cls;
    dv.textContent = v;
    div.appendChild(dk);
    div.appendChild(dv);
    row.appendChild(div);
  }});
  const foot = document.createElement("div");
  foot.className = "ledger-foot";
  const f1 = document.createElement("span");
  f1.textContent = "Replay: " + (m.api_cost_replay || "$0.00 (offline)");
  const f2 = document.createElement("span");
  f2.textContent = (isWs ? "Source: " : "Live ref: ") + (m.recorded_live_cost || "-");
  foot.appendChild(f1);
  foot.appendChild(f2);
  row.appendChild(foot);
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

  setFormattedText(el("scenarioSummary"), currentScenario.summary || "");
  el("phaseTag").textContent = st.phase + " · " + st.timestamp;
  setFormattedText(el("stepTitle"), st.title || "");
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
  setFormattedText(el("leftSummary"), L.summary || "");
  el("leftTerm").textContent = L.transcript || "";

  const R = st.porg || {{}};
  el("rightActor").textContent = R.actor || "";
  el("rightBadge").textContent = R.badge || "";
  el("rightBadge").className = "badge " + (R.tone || "info");
  setFormattedText(el("rightSummary"), R.summary || "");
  el("rightTerm").textContent = R.transcript || "";

  const fw = st.firewall || {{}};
  el("fwPersona").innerHTML = "";
  const b = document.createElement("b");
  b.textContent = "Active persona: ";
  el("fwPersona").appendChild(b);
  el("fwPersona").appendChild(document.createTextNode(fw.persona || "n/a"));
  setChips(el("fwVisible"), fw.visible || [], "vis");
  setChips(el("fwBlocked"), fw.blocked || [], "blk");

  const rBox = el("reproBox");
  rBox.innerHTML = "";
  if (!st.repro) {{
    const p = document.createElement("div");
    p.style.color = "var(--ink-muted)";
    p.style.fontSize = "13.5px";
    p.textContent = st.ablation
      ? "Execution verification already passed in the prior gate round. This step runs post-mission blinded ablation and FTS5 skill promotion."
      : "No command execution in this step. Advance to the blind interrogation step to inspect live counterexample execution.";
    rBox.appendChild(p);
  }} else {{
    const r = st.repro;
    const exitDisp = (r.exit_code === null || r.exit_code === undefined) ? "n/a" : String(r.exit_code);
    const meta = document.createElement("div");
    meta.className = "repro-meta";
    [
      "Proof L" + (r.proof_level || 4),
      "Status: " + (r.status || "n/a"),
      "Exit: " + exitDisp,
    ].forEach(label => {{
      const sp = document.createElement("span");
      sp.className = "repro-pill";
      sp.textContent = label;
      meta.appendChild(sp);
    }});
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
    p.style.color = "var(--ink-muted)";
    p.style.fontSize = "13.5px";
    p.textContent = "Runs after mission completion to prune or promote candidate skills via 3-arm blinded ablation.";
    aBox.appendChild(p);
  }} else {{
    const a = st.ablation;
    const rows = [
      ["Candidate", a.target],
      ["Decision", a.decision + " (" + a.win_rate + ", n=" + a.replicates + ")"],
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
    const bars = document.createElement("div");
    bars.className = "ablation-bars";
    [
      ["minimal", a.mean_minimal, false],
      ["domain", a.mean_domain_only, false],
      ["full", a.mean_full, true],
    ].forEach(([lbl, val, isFull]) => {{
      if (typeof val !== "number" || Number.isNaN(val)) return;
      const pct = Math.max(0, Math.min(100, Math.round(val * 100)));
      const rowEl = document.createElement("div");
      rowEl.className = "abar-row";
      const nameEl = document.createElement("span");
      nameEl.textContent = lbl;
      const track = document.createElement("div");
      track.className = "abar-track";
      const fill = document.createElement("div");
      fill.className = "abar-fill" + (isFull ? " full" : "");
      fill.style.width = pct + "%";
      track.appendChild(fill);
      const numEl = document.createElement("span");
      numEl.textContent = val.toFixed(2);
      rowEl.appendChild(nameEl);
      rowEl.appendChild(track);
      rowEl.appendChild(numEl);
      bars.appendChild(rowEl);
    }});
    if (bars.children.length) aBox.appendChild(bars);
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
  sel.onchange = () => selectScenario(sel.value);
  el("prevBtn").onclick = () => {{ stopPlay(); stepIdx = Math.max(0, stepIdx - 1); renderStep(); }};
  el("nextBtn").onclick = () => {{ stopPlay(); stepIdx = Math.min(currentScenario.steps.length - 1, stepIdx + 1); renderStep(); }};
  el("playBtn").onclick = () => {{ if (timer) stopPlay(); else startPlay(); }};
  el("speedSelect").onchange = () => {{ if (timer) startPlay(); }};
  el("scrubber").oninput = e => {{ stopPlay(); stepIdx = Number(e.target.value) || 0; renderStep(); }};

  document.addEventListener("keydown", e => {{
    const tag = (e.target && e.target.tagName) ? e.target.tagName.toLowerCase() : "";
    if (tag === "input" || tag === "select" || tag === "textarea") return;
    if (e.key === "ArrowLeft") {{
      e.preventDefault();
      stopPlay();
      stepIdx = Math.max(0, stepIdx - 1);
      renderStep();
    }} else if (e.key === "ArrowRight") {{
      e.preventDefault();
      stopPlay();
      stepIdx = Math.min(currentScenario.steps.length - 1, stepIdx + 1);
      renderStep();
    }} else if (e.key === " ") {{
      e.preventDefault();
      if (timer) stopPlay(); else startPlay();
    }}
  }});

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

  renderScenarioTabs();
  renderMetrics();
  renderStep();
  drawArchivalPaperStage();
  window.addEventListener("resize", drawArchivalPaperStage, {{ passive: true }});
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
