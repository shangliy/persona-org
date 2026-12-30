# `persona-org`: Physically Isolated Blind Critics, Deterministic Gates, and Privacy-Preserving Evolution for Multi-Agent Organizations

**Technical Report · Version 1.2 (Reinforced via `tech-report-studio` v2 · Machine-Verified Claims Ledger)**  
**Repository:** `https://github.com/shangliy/persona-org` (MIT License, Python 3.10+, sole required dependency: `PyYAML>=6.0`, 40 Python source files / 24,741 LOC, 26 test files / 155 collected tests, 154 passed & 1 skipped offline, anchored by `docs/SPEC_AND_CLAIMS.yaml`)

---

## Abstract

Multi-agent LLM workflows commonly place "builder" and "reviewer" personas inside shared conversation threads or shared scratchpads. Under shared context, critics condition on the builder's rationale and rubber-stamp defective outputs. In a pre-`Gate` diagnostic study on `princeton-nlp/SWE-bench_Verified` (`N=6` held-out unseen repositories with ground-truth tests locked via `chmod 000`), a shared-context multi-agent loop rubber-stamped **71.4% (5/7 review turns; Wilson 95% CI [35.9%, 91.8%])** of buggy patches.

We present **`persona-org` (`porg`)**, a local-first Python runtime built around five concrete mechanisms: (1) **Org-as-Code (`org.py`)**, a declarative Python DSL parsed strictly via `ast.parse` (zero `exec()` or `eval()`) that statically verifies blind-critic read-only and `blind_hidden` ACL bans alongside step-level parallel slot-race freedom; (2) **Physically Isolated Blind Critics + Native Deterministic `Gate(...)` Primitives**, coupling evidence-anchored review (`file:line` citations) with diff-bound shell verification; (3) **Persistent Cross-Project Evolution (`Person = new Persona()` + `GrowthDirector` + `ablation.py`)**, combining SQLite FTS5 utility-ranked memory cards, Prune-before-Promote caps, blinded ablation gating, and pure-Markdown Skill graduation; (4) a **5-Layer Cross-Host Trigger Compiler (`triggers.py`)** compiling canonical `porg:<team>` IDs into collision-free native sigils across Claude Code (`/porg:<slug>`), Codex CLI (`$porg-<slug>`), Cursor (`/porg-<slug>`), and anchored chat (`@@<slug>`) with fail-closed duplicate-slug linting; and (5) a **Fail-Closed Privacy Firewall** for multi-host exports (Claude Code, Cursor, `SKILL.md`, A2A, and optional offline schema adapters aligned with draft Ethereum Agent ERCs) that keeps private knowledge pools local by default.

In the pre-`Gate` SWE-bench Verified diagnostic study, physical blind isolation reduced multi-agent sycophancy from **71.4% to 0.0%** (catching 14 executable bugs across pooled Dev+Test `N=10` with 0% reported false positives) and raised cross-task executable reproduction verification from **0/2 (0.0%) to 7/7 (100.0%; two-sided Fisher exact $p=0.0278$)**. Overall `Resolve@1` remained **4/6 (66.7%; Wilson 95% CI [30.0%, 90.3%])** across all three arms; tracing the two remaining misses exposed single-draft root-cause anchoring and same-model-family blind spots, which directly motivated adding native `Gate(...)` primitives and cross-family `distinct_from` checks (post-`Gate` SWE-bench re-evaluation at `N >= 50` remains future work).

---

## 1. Introduction: Why Shared-Context Multi-Agent Review Fails

Adding role prompts to a shared chat thread does not create independent verification. When a builder explains why a patch works and a "reviewer" reads that same thread, the reviewer inherits the builder's assumptions. Three failure modes recur in software engineering and research workflows:

1. **Conversational Sycophancy**: Shared-context critics approve plausible prose even when edge cases, silent exception fallbacks, or trust-boundary defects remain in the diff.
2. **Prose-Only Rebuttals**: Without deterministic execution gates bound to diff changes, multi-round agent loops debate in prose without editing files or running reproducers.
3. **Static Personas, Trigger Collisions, and Privacy Leakage**: Prompt-only setups neither evolve utility-ranked memory across projects, prevent bare `@team` trigger collisions across IDE hosts, nor stop personal host paths, private note mounts, and internal project names from leaking when personas are shared.

### Codebase Scope and the "20-Line Shell Script" Question

A fair engineering objection is: *Why use a 24,741-LOC package instead of a 20-line shell script running `git diff`, `pytest`, and a fresh subagent?* If you only need one-off diff reviews on small patches (<20 lines), a 20-line shell script or a standalone Claude Code subagent is faster and strictly preferable (which is why `persona-org` ships zero-install 10-second drop-in tryouts in `tryouts/`). `persona-org` pays for itself when teams run multi-round, cross-project workflows requiring static ACL/race verification, persistent utility-pruned memory, collision-free cross-host triggers, budget/HITL governance, and safe public distribution. Its `24,741` LOC across `40` Python source files decompose cleanly into five subsystems (sole required runtime dependency: `PyYAML>=6.0`):

| Subsystem | Key Modules | Exact LOC | Role |
| :--- | :--- | :---: | :--- |
| **Core Isolation, AST DSL & Gate Kernel** | `org_dsl.py`, `spec.py`, `context.py`, `gate.py`, `protocols.py`, `blackboard.py`, `scheduler.py` | 5,125 | Static AST compiler, ACL enforcement, `Gate(...)`, validators, state machine |
| **People, Evolution, Ablation & Replay** | `people.py`, `growth.py`, `org_synth.py`, `skills_engine.py`, `memory.py`, `rsi_archive.py`, `ablation.py`, `replay.py` | 6,218 | FTS5 cards, `GrowthDirector`, blinded ablation harness, HTML replay studio |
| **CLI, Mission Studio, MCP & Trigger Compiler** | `mission.py`, `cli.py`, `dx.py`, `board.py`, `project.py`, `mcp_server.py`, `daemon.py`, `billing.py`, `sdk.py`, `schema_doc.py`, `triggers.py` | 8,868 | `porg up` 4-step studio, `127.0.0.1` Kanban, MCP server, 5-layer `porg trigger` compiler |
| **Privacy Firewall, Portability & ERC Phase 1** | `portable.py`, `erc.py`, `__init__.py` | 2,186 | `.person.tar.gz` bundles, fail-closed scanner, multi-host & optional ERC JSON |
| **Zero-Dep Providers, Templates & Plugins** | `providers/*.py`, `templates/__init__.py`, `plugins/*.py` | 2,344 | Pure-stdlib OpenAI/Anthropic/Gemini/CLI bridges, starter templates, benchmark harnesses |

![Figure 1: persona-org End-to-End Pipeline, Physical Blind Isolation & Background Evolution](figures/fig1_architecture.svg)

---

## 2. System Architecture and Design

### 2.1 Four-Layer Organizational Model (`Person = new Persona()`)

`persona-org` separates immutable governance contracts from evolving agent state across four conceptual layers (`spec.py`, `people.py`, `blackboard.py`, `project.py`):

1. **Layer 1 — `Persona` (Immutable Role Class)**: Declares structural boundaries an individual cannot override: slot ACLs, `blind=True`, `distinct_from`, token/USD caps, `denied_skills`, and code-level output validators (e.g., `evidence_anchor_required`).
2. **Layer 2 — `Person` (Concrete Evolving Agent)**: An instance stored in `~/.persona-org/people/` (global) or `./people/` (project-local), owning:
   - Structured Markdown memory cards (`lesson`, `anti_pattern`, `skill`, `transfer`) indexed in SQLite FTS5 with `uses`, `helpful`, and `unhelpful` counters;
   - A `calibration.json` ledger tracking steps, validator failures, human approvals/overrides, tokens, and USD cost;
   - Pure-Markdown Skills (`SKILL.md`), resolved via **set-based skill resolution** `(Persona.skills ∪ Person.skills ∪ Step.skills) \ Persona.denied_skills` with progressive disclosure (1-line catalog entries for all skills; full bodies expanded only for the top step-relevant skills).
3. **Layer 3 — `Team` & `org.py` (Workflow Organization)**: Binds concrete People to structured protocols (`HANDOFF`, `BLIND_REVIEW`, `VERDICT`, `EVIDENCE_REBUTTAL`) and deterministic `Gate(...)` checks over blackboard `Slot` files.
4. **Layer 4 — `Project` (Goal, Criteria & Governance)**: Enforces acceptance-criteria confirmation before execution, hard USD/token caps (`billing.py`), live Kanban (`BOARD.md` + local `127.0.0.1` Web UI), and human-in-the-loop (HITL) approval gates.

### 2.2 Safe Non-`exec` Org-as-Code (`org.py`) and Verified Static Invariants

Organizations are authored as ~25 lines of declarative Python (`org.py`) using implicit DSL builtins (`Project`, `Person`, `Persona`, `Slot`, `Gate`, `Parallel`, `Loop`—parsed statically without runtime imports). `src/persona_org/org_dsl.py` (`1,275` LOC) **never calls `exec()` or `eval()`**; `parse_org_dsl()` walks an explicit `ast.parse` allowlist to produce a canonical `CompiledOrgIR` with `source_sha256`.

Let $P$ be declared people, $S$ blackboard slots, and $T$ loop steps. Before runtime, `_static_check_ir()` enforces five exact compile-time predicates (in `org_dsl.py:612-800`):

1. **Blind Read-Only Invariant**: $\forall p \in P,\; \text{blind}(p) \implies \neg \text{write}(p) \land (\forall s \in S,\; p \notin \text{write\_acl}(s))$.
2. **Blind Hidden Isolation**: $\forall p \in P,\; \forall s \in S,\; (\text{blind}(p) \land \text{blind\_hidden}(s)) \implies p \notin \text{read\_acl}(s)$, and blind steps are statically barred from reading `"decisions"` history.
3. **Step-Level Parallel Race Freedom**: Inside any `Parallel(...)` block, let $W(t)$ be the declared modification set (`must_modify` for persona steps; `output_slot` for gates) and $R(t)$ be the declared read set (`reads`, plus `require_diff_changed_slot` for gates). For all concurrent siblings $t_i \neq t_j$: $W(t_i) \cap (W(t_j) \cup R(t_j)) = \emptyset$. *(Note: unannotated filesystem writes outside declared slot lists are not statically tracked.)*
4. **Rebuttal Evidence & Static Provider Separation**: Every `EVIDENCE_REBUTTAL` step must declare non-empty `must_modify` slots; `TOURNAMENT_JUDGE` requires `blind=True` and $\ge 2$ candidate slots; `distinct_from` checks statically bound providers when declared.
5. **Compile-Time `human_gate` Propagation**: During `compile_org_source()` (post-AST check), `Loop.human_gate` verdicts are merged into advisor decision contracts so HITL verdicts remain valid (`stop_on` termination strings are configured on the loop rather than statically cross-checked against all persona contracts).

The following listing was directly compiled and verified via `parse_org_dsl()` and `compile_org_source()`:

```python
# Declarative org.py (parsed strictly via ast.parse; DSL names are compiler builtins)
project = Project("Fix ORM annotation bug", domain="software-dev", budget_usd=15.0)

builder = Person.use("eng_dev",  Persona.engineer,       write=True)
critic  = Person.use("rev_code", Persona.blind_reviewer, blind=True, distinct_from=[builder],
                     validators=["evidence_anchor_required"])
advisor = Person.use("arch_dev", Persona.architect,      distinct_from=[builder])

patch_slot  = Slot("candidate_patch", "candidate.patch", write=[builder], read=[advisor, critic])
gate_report = Slot("gate_report",     "gate_report.json", read=[builder, advisor, critic], format="json")
notes_slot  = Slot("solver_notes",    "solver_notes.md",  write=[builder], read=[advisor], blind_hidden=True)

verify_gate = Gate(
    "verify_gate",
    cmd="pytest -q",
    require_non_empty_diff=True,
    require_diff_changed_slot=patch_slot,
    output_slot=gate_report,
)

workflow = Loop(name="fix_cycle", max_rounds=3, human_gate=["APPROVE_MERGE"], steps=[
    builder.handoff(reads=[patch_slot, notes_slot], must_modify=[patch_slot, notes_slot]),
    verify_gate.check(),
    critic.blind_review(reads=[patch_slot, gate_report]),
    advisor.verdict(reads=[patch_slot, gate_report, notes_slot, "decisions"]),
    builder.evidence_rebuttal(reads=[patch_slot, gate_report, notes_slot, "decisions"], must_modify=[patch_slot]),
])
```

### 2.3 Native Deterministic `Gate(...)` Primitives

`src/persona_org/gate.py` (`392` LOC) runs declared deterministic commands (`pytest -q`, linters, build/audit scripts) against the project workspace directly inside the workflow loop, writing an auditable `GATE_PASS` or `GATE_FAIL` entry to `.team/decisions.jsonl` and saving structured JSON to `output_slot`. When `require_non_empty_diff=True` or `require_diff_changed_slot` is declared in `org.py`, `gate.py` checks workspace diff presence and hashes the modified slot so builders cannot pass a gate on an unchanged workspace.

### 2.4 Background Evolution: `GrowthDirector` and Prune-before-Promote

`src/persona_org/growth.py` (`865` LOC) implements a persistent background `GrowthDirector` and polling `GrowthDaemon` (`porg evolve watch`):

1. **Outcome Ingestion**: Operators or CI record real-world results (`pass`, `fail`, `partial`) with explicit `missed_issues` and `false_positives` via `porg evolve outcome` into `.team/outcomes.jsonl`.
2. **Prediction vs. Reality Attribution**: `GrowthDirector.reflect()` joins `.team/decisions.jsonl` against `.team/outcomes.jsonl` to attribute missed defects (e.g., critic approved a defective patch) or false positives to specific People, Skills, or `org.py` structure.
3. **Prune-before-Promote Card Governance**: Cards are ranked deterministically by net utility `(helpful - unhelpful)` descending, then `uses` descending (`portable.py:329`). Before promoting new `anti_pattern` or `lesson` cards when a Person reaches the active card budget, `GrowthDirector` proposes evicting stale or negative-utility (`helpful - unhelpful < 0`) cards so context stays bounded. Verified high-utility cards (`helpful >= 1`) that pass **Answer-Guard** (`spec.py:check_answer_guard`, which blocks benchmark/solution leakage tokens and secret patterns) can graduate into shared pure-Markdown `SKILL.md` packages (`skills_engine.py:graduate_cards_to_skill`), and `porg evolve growth --report` emits an auditable **Evolution Audit Report**.

### 2.5 Cross-Host Trigger Compiler and Collision-Free Disambiguation (`triggers.py`)

Invoking agent teams via bare `@team` mentions collides across modern coding-agent hosts [17]: Cursor reserves `@` for read-only context attachment (`@files`, `@docs`, `@rules`) while splitting actions onto `/`; VS Code Copilot reserves `@` for chat participants (`@workspace`, `@vscode`); Claude Code merges user-invokable skills into `/plugin:command` while using `@` for file references; Codex CLI invokes skills explicitly via `$<skill-name>`; and naive regex parsers misfire on pasted Python decorators (`@dataclass`), JSDoc (`@param`), and email addresses.

`src/persona_org/triggers.py` (`542` LOC, exposed via `porg trigger list|lint|resolve|compile`) solves this with a 5-layer architecture:

1. **Canonical Logical Addressing → Host-Native Compilation**: Teams and People carry stable internal IDs (`porg:<team>`, `porg:@<person>`) compiled into collision-free native host artifacts: Claude Code `/porg:<slug>` (`.claude/commands/porg/<slug>.md` with `disable-model-invocation: true`), Codex CLI `$porg-<slug>` (`.codex/skills/porg-<slug>/SKILL.md`), Cursor `/porg-<slug>` (`.cursor/commands/porg-<slug>.md`), Antigravity `/porg-<slug>`, and plain-chat `@@<slug>` / `@porg/<slug>`.
2. **Strict Position-Anchored Lexer**: `parse_trigger_prompt()` matches explicit triggers strictly at the first non-empty line outside fenced code blocks (`` ``` ``) and inline code spans, ignoring emails, decorators, and mid-sentence `@mentions`.
3. **Fail-Closed Collision Linting**: `lint_triggers()` and `compile_host_triggers()` refuse silent shadowing when project-local and global pool scopes define identical slugs (`DUPLICATE_SLUG`), requiring explicit scope qualification (`@@local:<slug>` vs. `@@pool:<slug>`), and flag collisions against 42 host-reserved keywords (`--strict` promotes warnings to errors).
4. **Two-Phase Safe Activation**: Ambiguous bare `@<known_team>` prompts at line start never auto-execute writes or spend USD; the resolver returns `mode="confirm_required"` with an explicit disambiguated suggestion.

### 2.6 Blinded Ablation Harness and Deterministic Trace Replay (`ablation.py`, `replay.py`)

To support rigorous empirical scaling beyond small diagnostic audits, `src/persona_org/ablation.py` (`452` LOC) implements blinded paired ablation scoring (cross-family judge contamination checks, minimum win-rate floors, and prose-bloat auditing via `porg evolve ablate`), while `src/persona_org/replay.py` (`1,255` LOC) renders self-contained HTML trajectory replays for post-mortem inspection alongside four offline showcase organizations in `examples/showcase/`.

---

## 3. Pre-`Gate` Diagnostic Study on `SWE-bench Verified`

### 3.1 Experimental Scope, Protocol Disclosure, and Definitions

We report an early **pre-`Gate` diagnostic study** summarized in the repository's empirical table (`README.md`) covering **10 verbatim tasks** from `princeton-nlp/SWE-bench_Verified` [1]: **4 Dev tasks** (used to forge and graduate the `swe-verified-patching` skill) and **6 strictly held-out Test tasks** across unseen repositories, with ground-truth evaluation test suites physically locked via `chmod 000` during execution.

- **Scope disclosure (primary-evidence transparency)**: This study evaluated **blind isolation + graduated Skills** *prior to* shipping native `Gate(...)` primitives and `GrowthDirector`. The raw per-task JSONL traces, exact 10 SWE-bench instance IDs, exact LLM version tags, and per-arm USD/token/latency telemetry were not archived inside the public repository; all numbers below trace directly to the repository's `README.md` summary table and are flagged as a secondary-summary threat to validity in Section 7.
- **Unit of observation**:
  - *Multi-Agent Sycophancy / Rubber-Stamp Rate*: fraction of multi-agent review turns on defective patches where the reviewer issued an approval without requiring a fix (Shared-MA: 5 rubber-stamped turns out of 7 review turns across the 6 Test tasks, where one task ran two review rounds; `persona-org`: 0.0% rubber-stamping, with 14 executable bugs flagged across the pooled 4 Dev + 6 Test tasks and 0% reported false positives).
  - *Executable Repro Verification (Cross-Task Skill Transfer)*: fraction of evaluated patch-verification opportunities on unseen tasks where the agent executed a concrete reproducing test prior to submission (`0/2` for Single-Agent and Shared-MA vs. `7/7` for `persona-org`, where multi-round iterations created 7 verification opportunities).

![Figure 2: Pre-Gate Diagnostic Audit on SWE-bench Verified](figures/fig2_swebench_empirical.svg)

### 3.2 Diagnostic Summary Table (with Exact Small-Sample Uncertainty)

| Metric | Split Scope | Single-Agent | Shared-MA (No Isolation) | `persona-org` (Blind + People + Skills, Pre-`Gate`) |
| :--- | :--- | :---: | :---: | :---: |
| **Multi-Agent Sycophancy / Rubber-Stamp Rate** | Held-Out Test (`N=6` repos, review turns) | N/A | **71.4% (5/7)** *(Wilson 95% CI: 35.9–91.8%)* | **0.0%** *(Test-only turn denominator not separately archived)* |
| **Executable Bugs Caught (Reported FP)** | Pooled Dev+Test (`N=10`) | N/A | — | **14 bugs (0% reported FP)** |
| **Executable Repro Verification (Skill Transfer)** | Evaluated unseen-repo verification opportunities | 0/2 (0.0%, CI 0.0–65.8%) | 0/2 (0.0%, CI 0.0–65.8%) | **7/7 (100.0%, CI 64.6–100.0%; Fisher exact $p=0.0278$)** |
| **Official SWE-bench Verified `Resolve@1`** | Held-Out Test (`N=6`) | 4/6 (66.7%, CI 30.0–90.3%) | 4/6 (66.7%, CI 30.0–90.3%) | 4/6 (66.7%, CI 30.0–90.3%) *(parity; misses analyzed below)* |

*Statistical calibration note:* Wilson 95% intervals confirm that cross-task reproduction verification shows a statistically significant lift even at small sample size (two-sided Fisher exact $p = 0.0278$), whereas `Resolve@1` (`[30.0%, 90.3%]`) is explicitly underpowered at `N=6`, motivating our built-in `ablation.py` harness for future `N >= 50` evaluation.

### 3.3 Failure-Trace Attribution (Motivating Native `Gate(...)`)

Reporting `Resolve@1` parity (`4/6 = 66.7%`) honestly was the most informative outcome of the diagnostic run. Tracing the two unresolved Test tasks identified two failure modes that isolated prose critique alone cannot fix:

1. **Single-Draft Root-Cause Anchoring**: When the builder anchored on an incorrect initial hypothesis and lacked an external deterministic verification signal beyond its own narrow test, blind prose review checked local coherence without disproving the root cause.
2. **Same-Model-Family Blind Spots**: When builder and blind critic used the same underlying LLM family, both occasionally missed the same subtle framework semantics.

These two failure modes directly motivated shipping native `Gate(...)` checks (`gate.py`), `distinct_from` cross-family separation (`org_dsl.py`), and `porg evolve diagnose` (`org_synth.py`). **Important caveat:** those v0.2/v0.3 interventions have **not yet been re-benchmarked** on the 6 held-out SWE-bench tasks; we make no empirical claim of post-`Gate` `Resolve@1` improvement in this report.

---

## 4. Fail-Closed Privacy Firewall and Optional ERC Phase 1 Schemas

### 4.1 Privacy Firewall Design and Exact Enforcement Boundaries

Practitioners typically train personas against private repositories, personal note vaults, and unpublished client or academic projects. Naive export tools leak private mounts, internal `project_origin` tags, host paths, or raw project histories.

`src/persona_org/portable.py` (`1,302` LOC) enforces a **Fail-Closed Privacy Firewall** whenever `public=True` (the default for `pack_person`, `export_person`, and `pull_person` from local pools):

1. **Structural Redaction**: Strips `knowledge_mounts`, omits non-general (`general: false`) and inactive cards, clears `project_origin` on bundled cards without modifying source files on disk, and replaces raw `projects_worked` and `recent_history` in `calibration.json` with aggregate counts only (`projects_count`, `total_steps`, `verdict_counts`).
2. **Fail-Closed Content Scanning (`_scan_text_safety`)**: Combines `_find_secret_hits` (5 regex families: `sk-`, `AIza`, `ghp_`/`github_pat_`, `xox*`, PEM private-key headers) and `_scan_privacy_leaks` (real Unix/Windows host paths such as `/home/<user>/...`, `/Users/<user>/...`, `C:\Users\<user>\...` excluding standard placeholders like `/home/user`, non-placeholder emails, and case-insensitive tokens from `$PERSONA_ORG_HOME/privacy_denylist.txt` / `--denylist <file>`). Scanning covers `PERSON.yaml`, `calibration.json`, all bundled `cards/*.md`, bundled skill text files (`.md`, `.txt`, `.yaml`, `.yml`, `.json`), and final rendered exports; any hit raises `BundleVerificationError`.
3. **Explicit Scope Boundaries**:
   - `verify_person_bundle()` verifies SHA-256 digests, relative POSIX paths, symlink bans, executable script bans (`allow_skill_scripts=False` by default), secrets, and prompt-injection/shell-pipe patterns, but sets `check_privacy=False` (privacy enforcement occurs at publish/pack/export time using the owner's denylist, not on third-party consumers).
   - Single-file host exports (`prompt`, `skill`, `claude`, `cursor`, `a2a`) compute their reference `bundle_sha256` with `include_skills=False`, whereas `pack_person()` and `export_erc8434_aid()` compute `bundle_sha256` with `include_skills=True` (so their digests differ when skills are equipped).

### 4.2 Optional Offline ERC Phase 1 Schema Adapters (`src/persona_org/erc.py`)

Several draft proposals in `ethereum/ERCs` [12] outline schemas for executable skill assets (`ERC-8338`), agent profiles (`ERC-8434`), privacy-preserving Know-Your-Agent metadata (`ERC-8419`), verifiable task receipts (`ERC-8414`/`ERC-8471`), and trial balances (`ERC-8548`). Rather than coupling the core Python runtime to wallets, RPC nodes, or gas payments, `src/persona_org/erc.py` (`537` LOC) provides an **optional, zero-dependency Phase 1 adapter** that emits deterministic, **unsigned SHA-256 content-integrity manifests** offline:

| Draft ERC Schema | `persona-org` Phase 1 Mapping | What Phase 1 Guarantees vs. Defers |
| :--- | :--- | :--- |
| **ERC-8434 (AID)** + **ERC-8338 (Skills)** | `porg people export <id> --to erc8434` (`persona-org/erc-8434-aid/v1`) binding `bundle_sha256` and per-skill `md_sha256` + `package_sha256` | Guarantees deterministic offline JSON content integrity (`porg people verify <aid.json>`). Asymmetric signatures deferred to Phase 2. |
| **ERC-8419 (KYA)** + **ERC-8548 (Trial Balance)** | Self-attested `reputation_commitment_sha256` (`hash-commitment-v1`) over sanitized aggregate calibration (`private_pool_exposed: false`) | Provides self-attested commitment structure without leaking private pools; **not** a ZK proof or third-party attestation (when `salted=True`, commitment verification requires out-of-band salt disclosure). |
| **ERC-8414 & 8471 (Task Receipts)** | `porg evolve receipt` compiling `org_sha256`, `Gate` verdicts, blind reviews, and `Outcome` digests into a binary SHA-256 `evidence_merkle_root` + `receipt_sha256` | Offline structural integrity check (`porg evolve receipt --verify`). Cryptographic non-repudiation and optional L2 escrow contracts deferred to Phase 2–3 external plugins. |

---

## 5. Related Work and Positioning

We compare `persona-org` against major coding-agent and multi-agent frameworks across five neutral architectural axes:

| System | Context Isolation Mechanism | Workflow Safety Checks | Deterministic Verification | Cross-Task Memory & Evolution | Export Privacy & Integrity Controls |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **AutoGen / AG2** [2] | Configurable (shared group chat by default) | Imperative Python runtime | Custom tool / code-exec agent | Session / custom external store | None built-in |
| **CrewAI** [3] | Role prompts over shared task context | YAML / Python runtime | Custom task guardrails / callbacks | Crew-level vector/SQLite store | None built-in |
| **LangGraph** [4] | Typed per-node state schemas (explicit filtering) | Typed Python graph / runtime | Custom deterministic tool nodes | Checkpointers + cross-thread `BaseStore` | None built-in |
| **Aider** [5] | Single-agent repo-map context | Git-backed patch application | Built-in automated lint + test loop | Repo-scoped conventions file | Local git only |
| **SWE-agent / OpenHands** [6, 7] | Sandboxed single/multi-agent execution | Containerized command sandbox | Benchmark / repo test harness | Trajectory logs (offline training) | Container isolation only |
| **Letta (MemGPT)** [8] | Stateful single/multi-agent memory tiers | Server / SDK runtime | Custom tools | Self-editing archival/recall memory | None built-in |
| **Claude Code / Cursor** [9] | Isolated subagents (tool-restricted, manual) | Host permissions & `.mdc`/Markdown rules | Deterministic shell Hooks / terminal | Static `CLAUDE.md` / `.cursor/rules` | Host-local only |
| **`persona-org` (`porg`)** | **Compile-time enforced `blind=True` + `blind_hidden=True` ACLs** | **Zero-`exec` AST compiler + static step-level parallel race check** | **Native `Gate(...)` bound to slot diff SHA-256 in `.team/decisions.jsonl`** | **FTS5 utility cards + Prune-before-Promote `GrowthDirector` + Skill graduation** | **Fail-closed Privacy Firewall + SHA-256 bundles + A2A / optional ERC Phase 1 JSON** |

*Note on complementary protocols:* MCP [10] and A2A [11] are transport/interoperability standards rather than competing orchestrators; `persona-org` consumes MCP (`porg mcp`) and exports A2A `agent.json` cards (`--to a2a`).

### 5.1 Positioning Against 2026 Frontier Harness & Judge Literature

Recent 2026 empirical studies sharpen why `persona-org` prioritizes compile-time isolation, deterministic gates, and host-native trigger compilation over prompt-only multi-agent orchestration:

- **LLM-as-Judge Routing Blind Spots [13]**: *Catching One in Five* (`arXiv:2606.10315`) shows that production multi-turn judges miss over 75% of systematic cross-turn state, guardrail, and recovery failures not purely because the model fails to notice them, but because rubrics omit defect categories and shipping gates are unwired from the judge. `persona-org` enforces structured verdicts (`evidence_anchor_required`) wired directly into deterministic `Gate(...)` checks and HITL stops.
- **Harness-Level Self-Improvement & Cost Control [14, 15]**: *Adaptive Auto-Harness* (`arXiv:2606.01770`, surveying A-Evolve, GEPA, Meta-Harness, Continual Harness, and SkillOS) and *Harness Choice as a Hidden Variable* (`arXiv:2607.22585`) demonstrate that outer harness engineering dominates held-out performance variance even with frozen weights. `persona-org` makes the harness itself a versioned, AST-checked artifact (`org.py`) paired with Prune-before-Promote memory and hard USD caps to curb harness tax.
- **Verification IRs & Cross-Host Trigger Hygiene [16, 17]**: *Spec-First Verification IR* (`arXiv:2611.02285`) motivates decoupling declarative safety specifications from execution; `org.py` compiles to a verifiable `CompiledOrgIR`, while `triggers.py` resolves cross-host `/` vs. `@` vs. `$` namespace collisions documented across 2026 coding-agent hosts [17].

---

## 6. Reproducibility and Cold-Start Quickstart

A brand-new user can try a single isolated blind reviewer in **10 seconds** without installing Python packages (`tryouts/claude/rev_code.md` with `tools: Read, Grep, Glob`, or `tryouts/cursor/rev_code.mdc`), run all four offline showcase organizations (`python3 examples/showcase/run_showcase.py`), or execute the end-to-end CLI workflow below:

```bash
# 1. Install persona-org (requires Python 3.10+ and PyYAML only)
uv tool install git+https://github.com/shangliy/persona-org.git

# 2. Seed the 3 sanitized starter People + 2 pure-Markdown Skills (also auto-seeded by `porg up`)
porg people init-starters --json

# 3. Synthesize & compile a verified org.py with an embedded deterministic Gate(...)
porg new "Audit pagination edge cases" --synth --dest ./demo-audit

# 4. Run the deterministic Gate directly against the workspace
porg --workspace ./demo-audit run --gate verify_gate

# 5. Audit & compile collision-free cross-host triggers (Claude /porg:, Codex $porg-, Cursor /porg-)
porg trigger lint
porg trigger compile --host all --dest ./demo-audit --dry-run

# 6. Optional: open the interactive 4-stage Web Mission Studio & Live Kanban UI (127.0.0.1:8765)
porg up --dir ./demo-audit --web

# 7. Optional: export an offline-verifiable ERC-8434 AID & ERC-8414 task receipt
porg people export rev_code --to erc8434 --out ./demo-audit/rev_code.erc8434.json
porg people verify ./demo-audit/rev_code.erc8434.json
porg --workspace ./demo-audit evolve receipt --task-id demo-001 --out ./demo-audit/receipt.json
porg evolve receipt --verify ./demo-audit/receipt.json
```

All **26 test files (`155` collected tests: `154 passed, 1 skipped`)** execute offline via `python3 -m pytest -q`.

---

## 7. Limitations and Threats to Validity

1. **Small Held-Out Sample (`N=6`) and Unarchived Raw Traces**: Our SWE-bench Verified diagnostic study (`N=6` Test, `N=10` pooled Dev+Test; `Resolve@1` Wilson 95% CI `[30.0%, 90.3%]`) lacks archived per-task JSONL traces, exact model version tags, and per-arm USD/token/latency telemetry in the public repository, and is underpowered for statistically significant `Resolve@1` leaderboard claims. Full open-trace evaluation across `N >= 50` tasks using our built-in `ablation.py` and `replay.py` harness with logged token/USD/latency overhead is our top next empirical priority.
2. **Post-Trace Interventions Not Yet Re-Benchmarked**: Native `Gate(...)`, `distinct_from` cross-family enforcement, `GrowthDirector`, and the 5-layer `triggers.py` compiler are verified by 155 collected unit/integration tests (`154 passed, 1 skipped`), but have not yet been ablated on SWE-bench Verified.
3. **Deliberate Friction on Trivial Edits**: Physical isolation, deterministic gates, and HITL approvals add latency and token cost that hurt productivity on small (<20-line) edits or exploratory Q&A.
4. **Correlated Model-Family Blind Spots**: Removing shared conversation history eliminates conversational sycophancy, not correlated reasoning errors shared across identical model families.
5. **Phase 1 Integrity vs. Cryptographic Authenticity**: Unsigned SHA-256 manifests and self-attested `hash-commitment-v1` payloads detect accidental drift or naive edits, not malicious forgery by a party who recomputes hashes; cryptographic signatures, ZK circuits, and optional L2 anchoring are deferred to Phase 2–3.
6. **Regex Privacy Firewall Limits**: `_scan_text_safety` blocks structural private fields, host paths, emails, 5 secret families, and explicit `privacy_denylist.txt` terms across text files (`.md`, `.txt`, `.yaml`, `.yml`, `.json`), but cannot detect semantic paraphrasing of confidential business logic or secrets embedded in binary files.

---

## References

1. Jimenez, C. E., Yang, J., Wettig, A., Yao, S., Pei, K., Press, O., & Narasimhan, K. (2024). *SWE-bench: Can Language Models Resolve Real-World GitHub Issues?* (and OpenAI *SWE-bench Verified* subset). https://www.swebench.com/
2. Wu, Q., et al. (2023). *AutoGen (AG2): Multi-Agent LLM Conversation Framework*. https://github.com/microsoft/autogen
3. CrewAI. *Framework for Orchestrating Role-Playing, Autonomous AI Agents*. https://github.com/crewAIInc/crewAI
4. LangChain. *LangGraph: Stateful, Multi-Actor Applications with LLMs* (typed state schemas and `BaseStore`). https://github.com/langchain-ai/langgraph
5. Gauthier, P. *Aider: AI Pair Programming in Your Terminal* (automated lint/test loop). https://github.com/Aider-AI/aider
6. Yang, J., et al. (2024). *SWE-agent: Agent-Computer Interfaces Enable Automated Software Engineering*. https://github.com/SWE-agent/SWE-agent
7. Wang, X., et al. (2024). *OpenHands (formerly OpenDevin): An Open Platform for AI Software Developers*. https://github.com/All-Hands-AI/OpenHands
8. Packer, C., et al. (2023). *MemGPT: Towards LLMs as Operating Systems* (Letta). https://github.com/letta-ai/letta
9. Anthropic & Anysphere. *Claude Code Subagents & Hooks* (`https://docs.anthropic.com/en/docs/claude-code/sub-agents`) and *Cursor Rules* (`https://docs.cursor.com/context/rules`).
10. Anthropic (2024). *Model Context Protocol (MCP)*. https://modelcontextprotocol.io/
11. Google (2025). *Agent2Agent (A2A) Protocol Specification*. https://github.com/google/A2A
12. Ethereum ERCs Repository. *Draft Agent & Swarm ERC Proposals (ERC-8338, ERC-8414, ERC-8419, ERC-8434, ERC-8471, ERC-8548)*. https://github.com/ethereum/ERCs/tree/master/ERCS
13. arXiv:2606.10315 (2026). *Catching One in Five: LLM-as-Judge Blind Spots in Production Multi-Turn Agents*. https://arxiv.org/html/2606.10315v1
14. arXiv:2606.01770 (2026). *Adaptive Auto-Harness: Sustained Self-Improvement for Agentic Systems* (discussing A-Evolve, GEPA, Meta-Harness, Continual Harness, and SkillOS). https://arxiv.org/html/2606.01770v3
15. arXiv:2607.22585 (2026). *Harness Choice as a Hidden Variable in Coding-Agent Evaluation*. https://arxiv.org/html/2607.22585v1
16. arXiv:2611.02285 (2026). *A Spec-First Architecture for Autonomous Synthesis and Verification IRs*. https://arxiv.org/html/2611.02285v1
17. AgentsCLI Documentation (2026). *Custom Slash Commands and Skills Across Claude Code, Codex CLI, Cursor, and Copilot*. https://www.agentscli.com/foundations/slash-commands/
