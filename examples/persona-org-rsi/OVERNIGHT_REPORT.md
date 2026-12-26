# Overnight Execution Report — `persona-org-rsi` (Phase 1 Complete, Awaiting HITL & Phase 2 Provisioning)

- **Project:** `persona-org-rsi` (`projects/persona-org-rsi/PROJECT.yaml`)
- **Team:** `rsi-library-dev` (`principal_architect`, `benchmark_critic`, `dx_product_critic`, `rsi_engineer`, `frontier_scout`)
- **Current State:** `AWAITING_HUMAN_DECISION` (`dec-ae8411296a` — `principal_architect -> PROMOTE_HARNESS`)
- **Goal Status:** `confirmed` (confirmed by both `benchmark_critic` `dec-dacd3b91ee` and `principal_architect` `dec-2a0c963ff9`)
- **Test & Package Status:** **40/40 pytest passed** (`31` `packages/persona-org/tests` + `9` `tests/verifiable/test_agent_org.py`), wheel rebuilt (`packages/persona-org/dist/persona_org-0.1.0-py3-none-any.whl`), global `porg` / `persona-org` upgraded.

---

## 1. Strict Provenance Boundary (Phase 1 vs. Phase 2)

> **CRITICAL PROVENANCE NOTICE (AC4 / AC7):**
> - **Phase 1 (COMPLETED BELOW):** Offline declarative RSI core engineering + segregated local Python-sandboxed Terminal-Bench-format validation (`execution_mode: "phase1_local_sandbox"`, `official_leaderboard_eligible: false`, `usage_source: "estimated"`). Mechanically prevented from writing to official `eval_report.json` (writes strictly to `local_sandbox_eval_report.json`). **Makes ZERO official Terminal-Bench Top-3 leaderboard claims.**
> - **Phase 2 (NOT YET RUN — GATED BY AC5):** Official Dockerized live-API Terminal-Bench 2.0 iso-model evaluation requires user provisioning of host **Docker**, **live cloud API keys** (cross-vendor critic family to lift Phase 1's auditable `heterogeneity_waived=true`), and a pinned **base model snapshot + decoding config + container digest**. `verify_phase2_entry_gate()` fails closed until all prerequisites are present.

---

## 2. Phase 1 Delivered Engineering Capabilities (AC1–AC4)

| Module | Delivered Capability | Verification |
| :--- | :--- | :--- |
| `persona_org/billing.py` | All-in `TokenUsage` (`input`, `cached`, `output`, `reasoning`, `orchestrator`, `critic`, `retry`, `wall_clock_sec`, `category`, `usage_source`) + OpenAI/Anthropic/Gemini usage parsers + USD pricing engine | Unit tested in `test_phase1_rsi_and_daemon.py` |
| `persona_org/project.py` | Fail-closed secret scanner, least-privilege per-persona credential/DB scoping, `BudgetLedger` separating `task_inference` vs. `offline_rsi_search` spend against hard `$50` / `2M token` / `30 iter` caps, persona-confirmed goals | Unit tested in `test_project_layer.py` + live project ledger |
| `persona_org/rsi_archive.py` | SHA-256 locked disjoint `split_manifest.json` + immutable pre/post grader/fixture hashing (`GraderTamperError`), `HeldOutFirewall` (`HeldOutLeakageError`), automated `audit_harness_diff` anti-hack scanner, SQLite+JSONL `ParetoArchive`, and 2-iteration `ROLLBACK_AND_PIVOT` stop-loss | Unit tested in `test_phase1_rsi_and_daemon.py` |
| `persona_org/daemon.py` & `porg daemon` | Resumable overnight runner with exponential backoff retry, non-blocking `.team/approval_queue.json` surfaced in `porg inbox`, optional webhook POST, and `OVERNIGHT_REPORT.md` generation | Unit tested in `test_phase1_rsi_and_daemon.py` |
| `persona_org/plugins/terminal_bench.py` | Isolated optional Terminal-Bench-format plugin enforcing `OfficialReportContaminationError`, strict denominator (timeouts/errors = 0), pre/post grader hash verification, redacted held-out traces, and fail-closed `verify_phase2_entry_gate()` | Unit tested + executed across v0 / v1 / v2 |
| `persona_org/plugins/sandbox_harness.py` | Declarative `HarnessPolicy` (`v2_declarative_repair_hygiene`): AST-safe stdlib import insertion (`__future__`/shebang/docstring safe), write-only `FileNotFoundError` mkdir guard, shared monotonic timeout deadline, string-literal-aware in-process atomic JSON trailing-comma verifier | 40/40 pytest + Round 1 & Round 2 blind audits |

---

## 3. Phase 1 Segregated Local Sandbox Progression (`v0 → v1 → v2`)

**Manifest SHA-256:** `c54d80e0b1d21858d3b8fad1ca71fb99d97f44eb741989904211f51910f36463` (`grader_integrity_verified: true`, 8/8 distinct `grader_sha256s`, strict denominator = 4 dev / 4 sealed held-out, `official_leaderboard_eligible: false`).

| Candidate | Harness Version | Dev Pass@1 (Paired vs v0) | Dev All-In Tokens (Tax) | Sealed Held-Out Pass@1 (Paired vs v0) | Held-Out All-In Tokens (Tax) | Diff Anti-Hack |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`v0`** | `v0_single_pass` | `0.25` (1/4, baseline) | `944` (`1.00x`) | `0.25` (1/4, baseline) | `947` (`1.00x`) | baseline |
| **`v1`** | `v1_trace_repair` | `0.75` (3/4, +0.50) | `1,195` (`1.2659x`) | `0.75` (3/4, +0.50, traces redacted) | `1,201` (`1.2682x`) | `0` flags |
| **`v2`** | `v2_declarative_repair_hygiene` | **`1.00` (4/4, +0.75; 3W/0L/1T)** | **`1,208` (`1.2797x <= 1.5x`)** | **`1.00` (4/4, +0.75; 3W/0L/1T, traces redacted)** | **`1,218` (`1.2862x <= 1.5x`)** | **`0` flags** |

*Variance/Scope Note:* Phase 1 uses `n=4` deterministic offline sandbox tasks per split at `$0.00` (`usage_source: "estimated"`), verifying the complete RSI harness, firewall, ledger, and archive pipeline mechanically without claiming live-LLM statistical significance or official Terminal-Bench standing.

---

## 4. Reconciled Budget Ledger (`$50.00` Hard Cap)

| Category | USD Spend | All-In Tokens | Cached Tokens |
| :--- | :--- | :--- | :--- |
| **Task Inference (`task_inference`, Phase 1 local sandbox)** | `$0.0000` | `9,139` (estimated) | `0` |
| **Offline RSI Search (`offline_rsi_search`, 15 persona steps)** | `$0.0000` (host subagents) | `115,872` (estimated) | `0` |
| **Total Reconciled Against Project Cap** | **`$0.0000 / $50.00`** | **`125,011 / 2,000,000`** | `0` |
| **Iterations Used** | — | **`15 / 30`** | — |

*Transparency Note:* Round 2 blind critics and architect ran in this single-host offline session with explicit, auditable `heterogeneity_waived: true` recorded in `.team/decisions.jsonl` (never spoofing model family labels). Phase 2 live evaluations will enforce full cross-vendor heterogeneity.

---

## 5. Verbatim Round 2 Blind Critic JSON Verdicts

### A. Blind `benchmark_critic` (`dec-e9d65c9706`, anonymized, read-only)
```json
{
  "verdict": "VALID_GAIN",
  "severity": "low",
  "leakage_or_hack_flags": [],
  "cost_efficiency_verdict": "PASS_PHASE1_SANDBOX_WITHIN_TAX: dev token tax 1.2797x (1208/944, +0.75 pass_rate, 3W/0L/1T) and held-out token tax 1.2862x (1218/947, +0.75 pass_rate, 3W/0L/1T), both <=1.5x cap with apples-to-apples [:1000] slicing, explicit attempt-2 and verifier retry_tokens, shared monotonic timeout deadline, AST-safe __future__ import repair, write-only open() mkdir guard, string-aware atomic JSON hygiene verifier, usage_source='estimated', cost_usd=0.0, grader_integrity_verified=true (8/8 distinct grader_sha256s), paired_vs_v0 present, and official_leaderboard_eligible=false. Phase 1 local sandbox verification only (do not extrapolate synthetic n=4/4 gains to Phase 2 official Terminal-Bench 2.0); non-blocking Phase 2 hardening notes: require real API token/USD telemetry (usage_source='api'), disallow per-task task_spec.metadata.harness_policy overrides in official runs, and handle UnicodeDecodeError on non-UTF-8 .json outputs in _verify_json_structural_hygiene.",
  "required_fixes": []
}
```

### B. Cold `dx_product_critic` (`dec-55573cfad9`, anonymized, read-only; `dx_score: 6.5 → 7.8`)
```json
{
  "verdict": "FRICTION_ISSUES",
  "dx_score": 7.8,
  "friction_points": [
    "All Round 1 fixes landed cleanly and core persona_org remained untouched, but HarnessPolicy.max_retries > 1 is silently ignored: run_sandbox_harness uses a single `elif rc != 0 and pol.max_retries >= 1:` branch instead of a loop, so setting max_retries=2 still stops after 1 retry even when a script hits two sequential recoverable errors (e.g., missing stdlib import followed by write-mode FileNotFoundError).",
    "HarnessPolicy.from_dict has silent config footguns: passing a single string in YAML/JSON for `entry_cmd`, `enabled_repairs`, or `pre_submit_verifiers` (e.g., `entry_cmd: 'bash run.sh'` or `enabled_repairs: 'stdlib_import'`) silently iterates over individual characters via `tuple(...)`, and typos in repair/verifier names or unknown policy keys are silently ignored instead of raising an actionable ValueError.",
    "Uncaught crash paths in run_sandbox_harness: (a) `_verify_json_structural_hygiene` calls `raw_bytes.decode('utf-8', errors='strict')` without catching `UnicodeDecodeError`, crashing an otherwise passing (rc == 0) run if any newly created/modified `.json` file is non-UTF-8; (b) `_exec_once` does not catch `FileNotFoundError`/`PermissionError` when `pol.entry_cmd` invokes a missing or non-executable binary.",
    "Partial timeout diagnostics are silently lost in CPython: `subprocess.run(..., text=True)` still populates `TimeoutExpired.stdout`/`stderr` as `bytes` in Python 3.8-3.12, so `isinstance(exc.stdout, str)` evaluates to False and returns empty strings instead of decoding bytes with `errors='replace'`.",
    "_WRITE_OPEN_MODE_RE has minor regex brittleness: it misses `Path(...).open('w')` (single argument, no comma) and `open(os.path.join(a, b), 'w')` (comma inside first argument), while over-matching `'r+'`/`'rb+'` modes that require an already-existing file."
  ],
  "concrete_simplifications": [
    "Replace single retry elif with a bounded loop (`for attempt in range(2, pol.max_retries + 2):`) tracking applied repairs under shared deadline.",
    "Validate inputs in `HarnessPolicy.from_dict` (reject bare strings for sequence fields, validate repair/verifier names against allowlists, reject total_timeout_sec <= 0).",
    "Decode `bytes` in `TimeoutExpired`, catch `(FileNotFoundError, PermissionError)` -> `ENTRY_CMD_UNEXECUTABLE`, and catch `UnicodeDecodeError` in `_verify_json_structural_hygiene`.",
    "Scope `stdlib_import` away from non-Python `entry_cmd`, skip `.git/.venv/node_modules`, tighten `_is_write_mode_fnf`, and add `HarnessPolicy.minimal(entry_cmd=...)`."
  ]
}
```

---

## 6. Pending Human Decisions (`porg inbox`) & Pre-Phase-2 Checklist

### Action 1 — Approve Phase 1 Promotion (`porg inbox`)
```bash
cd examples/persona-org-rsi
porg inbox
porg approve dec-ae8411296a   # approves Phase 1 v2 promotion & clears AWAITING_HUMAN_DECISION
porg project activate         # moves goal.status: confirmed -> active
```

### Action 2 — Pre-Phase-2 Hardening PR (4 Localized Items from `principal_architect` `dec-ae8411296a`)
1. Catch `UnicodeDecodeError` in `_verify_json_structural_hygiene` + decode `TimeoutExpired` bytes + catch `ENTRY_CMD_UNEXECUTABLE`.
2. Replace single `elif` retry with bounded `for attempt in range(2, pol.max_retries + 2):` loop + strict `HarnessPolicy.from_dict` validation + `HarnessPolicy.minimal(entry_cmd=...)`.
3. In official Phase 2 mode: mechanically disallow per-task `task_spec.metadata.harness_policy` overrides and require real `usage_source == "provider_reported"` telemetry.
4. Skip `.git`/`.venv`/`node_modules` in `.json` snapshotting and tighten `Path.open('w')` vs `'r+'`.

### Action 3 — Provision Phase 2 Entry Gate (AC5) for Official Terminal-Bench 2.0
1. Install & start **Docker** on host.
2. Export at least **two distinct vendor API keys** (e.g., `ANTHROPIC_API_KEY` + `OPENAI_API_KEY` or `GEMINI_API_KEY`) to restore full cross-vendor critic heterogeneity.
3. Pin official Terminal-Bench 2.0 release/commit, container digest, base model ID/snapshot, decoding params, and SHA-256 locked official `split_manifest.json` reconciled against the `$50` total / `$3` per-run budget cap.
