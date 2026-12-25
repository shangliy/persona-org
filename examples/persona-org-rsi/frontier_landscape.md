# Frontier Landscape & Benchmark Dossier (2025–2026 Live Web Survey)

Compiled from live web search on 2026-12-25 for the `persona-org-rsi` self-hosting project.

---

## 1. Multi-Agent & Blackboard Frameworks Landscape

| Framework | Core Mental Model | Key Strengths | Open Gap `persona-org` Exploits |
| :--- | :--- | :--- | :--- |
| **LangGraph** | Stateful cyclic graph / control room | Durable checkpoints, HITL, production control | Heavy imperative Python boilerplate; no declarative `PERSONA.md`, no blind anonymization, no built-in anti-sycophancy family heterogeneity |
| **CrewAI** | Role-based corporate org chart | Fast DX, readable role/goal/backstory | Weak deterministic verification; allows free-form groupthink; no hard budget ledger or cryptographic rebuttal gates |
| **OpenAI Agents SDK** | Minimalist loop (supersedes Swarm) | Low overhead, fast | Tightly coupled to OpenAI ecosystem |
| **Google ADK** | Enterprise GCP/Gemini toolkit | Cloud grounding & eval plugins | Tightly coupled to GCP/Gemini |
| **Claude Agent SDK** | Subagent + computer-use runtime | Deep context handling, native MCP | Anthropic-centric runtime; no declarative multi-provider team/project governance |
| **Microsoft Agent Framework** | Event-driven actors (merges archived AutoGen + SK) | Enterprise .NET/Azure scale | Heavy enterprise framing; no declarative `PERSONA.md` + blind-critic isolation |
| **Flock (`whiteducksoftware/flock`)** | Declarative Blackboard multi-agent | Typed I/O, public allowlists | Closest blackboard cousin; lacks blind anonymization, CLI auto-isolation, model heterogeneity, project budget/credential scoping, and RSI archive |

---

## 2. Harness-Level RSI SOTA (2025–2026)

Modern RSI holds base model weights frozen and mutates the **harness layer** (prompts, tools, context compilation, routing, verifiers):

1. **Meta-Harness (Lee et al.)**:
   - Gives a coding-agent proposer direct filesystem access to raw source code, execution traces, and historical scores (instead of compressed scalar summaries).
   - **Verified Gain**: TerminalBench-2 (hard subset) climbed from **28.5% → 46.5%** in **7 iterations**.
2. **Darwin Gödel Machine (DGM — Sakana AI & UBC)**:
   - Open-ended evolutionary archive of agent variants rewriting their own code + empirical verification.
   - **Verified Gain**: SWE-bench climbed from **20.0% → 50.0%** over ~80 iterations (~$22k compute).
3. **AFlow / ADAS / AlphaEvolve**:
   - Automated workflow/topology search and verifier-guided algorithm evolution.
4. **Two Universal Failure Modes Identified Across All RSI Papers**:
   - **Evaluator Gaming / Reward Hacking**: Without an isolated adversarial critic and frozen held-out evaluators, self-modifying agents hack tests or overfit dev tasks.
   - **The Harness Tax (1.3x–5x cost explosion)**: Naïve multi-agent loops burn massive tokens for marginal gains unless governed by a hard money/token ledger and Pareto archive.

---

## 3. Agentic Benchmarks & Top-3 Targeting Strategy

| Benchmark | Frontier Top-3 Reference (2026 Survey) | Why Target / Not Target First |
| :--- | :--- | :--- |
| **Terminal-Bench (v2 / v4.1)** (`tbench.ai`) | Copilot Fusion 71.2%, Claude Opus 5.6 70.3%, Sonnet 5.6 69.4% (v4.1); Meta-Harness +18pt on v2 hard | **#1 Primary Target (Open-Harness Track)**: High sensitivity to harness quality (context, tool loops, verification), open leaderboard, clear iso-model comparison, fast Docker evals. |
| **SWE-bench Verified / Pro** | Claude Opus 4.7 ~87.6%, Opus 4.5 ~80.9%, Gemini 3.1 Pro / DeepSeek V4 Pro ~80.6% | **#2 Target (Iso-Model Harness & Cost-Pareto Track)**: Verified is nearing ceiling; SWE-bench Pro / iso-model cost-normalized gains remain high-value. |
| **PaperBench / RE-Bench** | PaperBench: IterativeAgent o1-high 24–26% (Qwen3.8 Max 93% lab-reported); RE-Bench: o3 0.38, Claude 3.7 0.29 | **#3 Target (Research-Domain Proof)**: Huge open-harness headroom and directly validates our Research & Paper Writing flagship domain. |
| **MLE-bench / GAIA** | Saturated by proprietary frontier labs (95%+ lab-reported) | Deprioritize as primary target; use selectively as secondary generalization check. |

---

## 4. `persona-org`'s Differentiated Wedge

No existing open-source library unifies:
1. **Declarative `PROJECT.yaml` + `TEAM.yaml` + `PERSONA.md`** (persona-confirmed goals, scoped env-only credentials, DB bindings, hard USD/token budget ledger).
2. **True Anti-Sycophancy Isolation** (cold anonymized critics, automatic CLI empty-tmpdir + `--tools ""` lockdown, normalized cross-provider model heterogeneity, SHA-256 `EVIDENCE_REBUTTAL`).
3. **Trace-Driven Harness-RSI Archive** (Meta-Harness raw-trace inspection + DGM Pareto stepping-stone archive, guarded by a blind `benchmark_critic` against reward hacking and harness tax).
4. **4-Scenario Day-1 Usability** (Research, Coding, GTM/Brand, Content Creator) via pure stdlib HTTP providers + local CLIs + zero-dep MCP server.
