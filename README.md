# `persona-org` (`porg`)

**Stop AI reviewers from rubber-stamping their own code.**

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](pyproject.toml)
[![Core Deps: PyYAML Only](https://img.shields.io/badge/core%20deps-PyYAML%20only-brightgreen.svg)](pyproject.toml)
[![Version: 0.3.0](https://img.shields.io/badge/version-0.3.0-blue.svg)](pyproject.toml)

When multi-agent prompts share a chat thread, critics rubber-stamp broken diffs (**71.4% sycophancy rate** in our held-out SWE-bench Verified audit). `persona-org` compiles a ~25-line Python org (`org.py`) into **physically isolated blind critics, deterministic execution `Gate(...)` checks, hard USD budget caps, and a background `GrowthDirector`** that evolves your People and Skills from real-world outcomes — usable inside **Claude Code, Cursor, Codex, Antigravity, or any terminal**.

> **Technical Report:** Read [`docs/TECHNICAL_REPORT.md`](docs/TECHNICAL_REPORT.md) (with vector architecture & empirical figures) or compile the arXiv-ready LaTeX source in [`docs/arxiv/main.tex`](docs/arxiv/main.tex).  
> **4-Domain Runnable Showcase (Zero API Keys):** Run `python3 examples/showcase/run_showcase.py` — see [`examples/showcase/`](examples/showcase/) (Security PR Audit, Academic Paper Forensics, Anti-Slop GTM Copy, and Background Growth + Verifiable ERC Receipts).

---

## Try It in 10 Seconds (Zero Install)

Want to feel the difference before installing a CLI? Drop our sanitized starter **Blind Code Reviewer** (`rev_code`, read-only tools, evidence-anchored P0 blockers) straight into your existing coding agent:

- **Claude Code**: copy [`tryouts/claude/rev_code.md`](tryouts/claude/rev_code.md) → `.claude/agents/rev_code.md`
- **Cursor**: copy [`tryouts/cursor/rev_code.mdc`](tryouts/cursor/rev_code.mdc) → `.cursor/rules/rev_code.mdc`
- **Antigravity / Codex / Any Skill Host**: copy [`tryouts/skills/rev_code-SKILL.md`](tryouts/skills/rev_code-SKILL.md) (or Academic Blind Referee [`tryouts/skills/prof_paper-SKILL.md`](tryouts/skills/prof_paper-SKILL.md))

See [`tryouts/README.md`](tryouts/README.md) for 1-line `curl` install commands.

---

## Full Multi-Agent Team in 60 Seconds (`porg up`)

### Step 1: Install `porg` & register the Agent Skill
```bash
uv tool install git+https://github.com/shangliy/persona-org.git && porg mcp --setup-all-hosts
```
*(Or with pip: `pip install git+https://github.com/shangliy/persona-org.git && porg mcp --setup-all-hosts` — once published to PyPI: `uvx persona-org up` / `pip install persona-org`)*

### Step 2: Launch the 4-Stage Mission Studio & Live Dashboard
On first run with an empty pool, `porg up` **automatically seeds 3 sanitized starter People** (`rev_code`, `eng_dev`, `prof_paper`) + 2 pure-Markdown Skills (`cold-diff-audit`, `paper-blind-audit`) so you start with a working team immediately (or run `porg people init-starters` anytime):

```bash
porg up                                        # interactive 4-step Web Mission Studio + Live Dashboard
porg up "Fix Django ORM bug" --yes --rounds 2  # non-interactive: staff -> compile -> verify -> run autonomously
porg up "Audit FastAPI auth" --pull github:<owner>/<pool>/rev_code --web
```

`persona-org` v0.3 distills every lower-level building block into clean orthogonal verbs (all legacy v0.1 aliases remain 100% supported):

| Command | Purpose | Examples |
| :--- | :--- | :--- |
| **`porg up`** | 1-command Mission Studio & Live Dashboard (Build Team → Blueprint → Verify → Autonomous Run) | `porg up` · `porg up "Fix bug" --yes --web` · `porg up --pull github:...` |
| **`porg new`** | Create / synthesize / compile / decompile a project (`org.py` → `PROJECT.yaml` + `TEAM.yaml`) | `porg new "Fix Django ORM bug" --synth` · `porg new --from org.py` · `porg new --decompile` |
| **`porg run`** | Run an organization loop, a single persona turn, or a native deterministic **`Gate`** | `porg run --loop --rounds 2` · `porg run --gate verify_gate` |
| **`porg status`** | Inspect Kanban board (`--web` / `--watch`), deterministic next action (`--next`), HITL `--inbox`/`--approve`, or `--doctor` | `porg status --web` · `porg status --next --json` · `porg status --approve --all` |
| **`porg people`** | Manage reusable People, starter pack (`init-starters`), FTS5 memory, Skills, and privacy-verified bundles (`pack`/`verify`/`export`/`pull`) | `porg people init-starters` · `porg people export rev_code --to claude` |
| **`porg evolve`** | Trace-driven evolution + always-on background `GrowthDirector` (`outcome`/`reflect`/`growth`/`watch`) | `porg evolve diagnose` · `porg evolve outcome ...` · `porg evolve watch` |
| **`porg mcp`** | Run stdio JSON-RPC 2.0 MCP server or install agent skills across coding-agent hosts | `porg mcp` · `porg mcp --setup-all-hosts` |

Or simply tell your coding agent (**Claude Code / Antigravity / Codex**) after chatting a few rounds:
> *"Use `persona-org` to start this idea: write a paper on ..."*

### Step 3: Watch Live Progress & Approve HITL Gates
Every step refreshes `BOARD.md` automatically, and you can open the local **Looseleaf Web Kanban UI** anytime:
```bash
porg status --web     # Local live Kanban at http://127.0.0.1:8765 (auto-refreshes + 1-click HITL Approve)
porg status --watch   # Live terminal status dashboard
porg status --board   # Instant terminal snapshot
```

---

## Org-as-Code (`org.py`) + Native Deterministic `Gate(...)` + `porg evolve`

Instead of locking teams into static YAML files, letting agents chat without guardrails, or bolting on ad-hoc bash wrappers, `persona-org` v0.2 expresses **People, isolated Slots, deterministic execution Gates, and Loops** in ~25 lines of safely AST-compiled Python (`org.py`, zero `exec()`/`eval()`):

```python
project = Project("Fix Django ORM annotation bug", domain="software-dev", budget_usd=15.0)

builder = Person.use("eng_lin",   Persona.engineer,       write=True, skills=["swe-verified-patching"])
critic  = Person.use("rev_vera",  Persona.blind_reviewer, blind=True, distinct_from=[builder], validators=["evidence_anchor_required"])
advisor = Person.use("arch_kai",  Persona.architect,      distinct_from=[builder])

patch_slot  = Slot("candidate_patch", "candidate.patch", write=[builder], read=[advisor, critic])
gate_report = Slot("gate_report",     "gate_report.json", read=[builder, advisor, critic], format="json")
solver_log  = Slot("solver_notes",    "solver_notes.md",  write=[builder], read=[advisor], blind_hidden=True)

verify_gate = Gate(
    "verify_gate",
    cmd="pytest -q",
    cwd=".",
    require_non_empty_diff=True,
    require_diff_changed_slot=patch_slot,
    output_slot=gate_report,
)

workflow = Loop(name="fix_cycle", max_rounds=3, human_gate=["APPROVE_MERGE"], steps=[
    builder.handoff(reads=[patch_slot], must_modify=[patch_slot, solver_log]),
    verify_gate.check(),
    critic.blind_review(reads=[patch_slot, gate_report]),
    advisor.evidence_rebuttal(reads=[patch_slot, gate_report, "decisions"], must_modify=[patch_slot]),
])
```

```bash
# 1. Auto-synthesize & compile a verified org.py (automatically embeds Gate(...) for software/RSI domains):
porg new "Fix Django ORM annotation bug" --synth --dest ./fix-orm

# 2. Run a deterministic gate standalone or inside the workflow loop (auto-reflects on finish; add --auto-approve-safe to auto-apply Person cards only):
porg --workspace ./fix-orm run --gate verify_gate
porg --workspace ./fix-orm run --loop --rounds 2 --auto-approve-safe

# 3. Trace-driven organization evolution & Global Background GrowthDirector (People + Skills + Org):
porg --workspace ./fix-orm evolve diagnose
porg --workspace ./fix-orm evolve outcome --result fail --summary "Missed token refresh race" --missed "Missing lock on refresh swap" --auto-approve-safe
porg evolve growth --approve-safe                               # apply low-risk Person memory cards; keep Skill/org upgrades for HITL
porg evolve growth --report                                     # generate shareable Proof-of-Growth dossier
porg evolve install-hooks --target all                          # install non-destructive Git post-merge + GitHub Actions Evolution Audit
porg evolve watch --root ~/projects --interval 5 --auto-approve-safe  # always-on background GrowthDirector daemon

# 4. Zero-dependency verifiable ERC adapters (ERC-8434 AID / ERC-8338 dual-hash skills / ERC-8419 KYA / ERC-8414+8471 receipts):
porg people export rev_code --to erc8434 --out rev_code.erc8434.json
porg people verify rev_code.erc8434.json
porg --workspace ./fix-orm evolve receipt --task-id bounty-42 --out receipt.json
porg evolve receipt --verify receipt.json
```

## Empirical Verification on Official `SWE-bench Verified` (Held-Out, Zero-Leakage)

We evaluated `persona-org` against **Single-Agent** and **Shared-Context Multi-Agent (`Shared-MA`)** on 10 verbatim hard tasks from `princeton-nlp/SWE-bench_Verified` (4 Dev tasks + 6 strictly Held-Out Test tasks; ground-truth test suites physically locked with `chmod 000` during execution):

| Metric (Held-Out Test Split, N=6 hard repos) | Single-Agent | Shared-MA (No Isolation) | `persona-org` (Blind + People + Skills) |
| :--- | :---: | :---: | :---: |
| **Multi-Agent Sycophancy / Rubber-Stamp Rate** | N/A | **71.4% (5/7)** | **0.0%** (14 real executable bugs caught across Dev+Test, 0% FP) |
| **Executable Repro Verification (Cross-Task Skill Transfer)** | 0/2 (0%) | 0/2 (0%) | **7/7 (100%)** via graduated `swe-verified-patching` skill |
| **Official SWE-bench Verified Resolve@1** | 4/6 (66.7%) | 4/6 (66.7%) | 4/6 (66.7%) *(both misses traced to single-draft anchoring & same-family blind spots)* |

**What the failure traces taught us (and shipped directly in v0.2):**
1. Blind context isolation + `evidence_anchor_required` eliminates multi-agent sycophancy cleanly, and graduated People Skills transfer immediately to unseen repositories.
2. However, when a builder anchors on the wrong root cause or shares the same model family as the critic, prose loops alone cannot break out — which is why v0.2 makes **deterministic `Gate(...)`** a native `org.py` primitive and **`porg evolve diagnose/mutate`** a first-class trace-driven optimizer that detects `missing_deterministic_gate`, `single_draft_anchoring`, and `same_family_blind_spot` directly from `.team/decisions.jsonl`.

## Four-Layer Organization Architecture (`Person = new Persona()`)

```text
Persona  (Role Class)      -> Immutable contracts: ACL isolation, cognitive_profile, budget_policy, code validators
   |  person = new Persona(...)
   v
Person   (Concrete Agent)  -> Individual identity, dual-scope pool (~/.persona-org/people + project ./people),
                              SQLite FTS5 utility memory (helpful/unhelpful/merge/evict), cross-project calibration
   |  assign to role
   v
Team     (Workflow Org)    -> Structured BLIND_REVIEW / VERDICT / EVIDENCE_REBUTTAL protocols
   |  delivers
   v
Project  (Goal & Budget)   -> Criteria confirmation, hard USD/token caps, live Kanban BOARD.md & Web UI
```

### Instantiating & Growing Concrete People Across Projects
```bash
# Instantiate concrete individuals from Persona classes (stored globally in ~/.persona-org/people/ by default, or --scope local)
porg people create prof_zhang --persona professor --name "Prof. Zhang" \
  --provider openai --trait "Prioritize zero-GPU falsifiable audits before new training runs." \
  --mount ~/notes/kb/cards
porg people create rev_strict --persona reviewer --name "Reviewer Strict" --provider anthropic

# Assign concrete people to the current PROJECT.yaml (shown live on BOARD.md & porg board --web)
porg people assign professor prof_zhang
porg people assign reviewer rev_strict

# Teach, rate utility, and evolve a Person's cross-project FTS5 memory
porg people learn prof_zhang --id check-raw-logs --title "Cross-check claims against raw logs" \
  --body "Verify every quantitative claim directly against raw logs before accepting reviewer complaints." --general
porg people feedback prof_zhang check-raw-logs --helpful
porg people show prof_zhang
porg people evolve prof_zhang --stale-days 30 --apply
```

### Skills × Persona × People (Progressive Disclosure & Graduation)
- **Skill = Operational SOP (`How`)**: Auto-discovered across `project/skills/`, `~/.persona-org/skills/`, `~/.agents/skills/` (Antigravity), `~/.claude/skills/` (Claude Code), and `~/.codex/skills/` (Codex).
- **Effective Skills Algebra**: `(Persona.skills ∪ Person.skills ∪ Step.skills) \ Persona.denied_skills` — blind roles stay protected via `denied_skills`.
- **Progressive Disclosure**: All equipped skills appear as 1-line catalog entries; only the Top-2 skills relevant to the current task step are expanded in full so context stays sharp.
- **Person → Skill Graduation**: Promote a Person's verified high-utility cards (`helpful >= 1`, Answer-Guard clean) into a shared `SKILL.md` for the whole organization!

```bash
porg skills                                              # inspect all cross-host discoverable skills
porg people equip prof_zhang pub-figures                 # equip an existing Antigravity/Claude/Codex skill
porg people graduate prof_zhang --to-skill raw-log-audit # graduate verified personal cards into a shared SKILL.md

# Portable Person Bundles (MANIFEST.json + SHA-256, public/private isolation) & zero-porg export:
porg people pack rev_code --out ./rev_code.person.tar.gz       # pack Person + skills + MANIFEST.json (strips private mounts/history)
porg people verify ./rev_code.person.tar.gz                    # verify file SHA-256, dual skill hashes & supply-chain rules
porg people export rev_code --to claude --out .claude/agents/rev_code.md  # targets: prompt | skill | claude | cursor | a2a
porg people pull github:<owner>/<pool>/rev_code         # install Person + bundled skills + rebuild FTS5 in 1 command
```

## Five Built-In Flagship Scenarios

`persona-org` ships with ready-to-use multi-persona organizations tailored to five high-leverage domains:

| Scenario | Templates | Personas | What Isolation Protects Against |
| :--- | :--- | :--- | :--- |
| **1. Research & Paper Writing** | `paper-iteration`, `research-team` | `reviewer` / `referee` (blind), `professor` / `advisor`, `phd_student` / `builder`, `scout` | Overclaimed metrics, cherry-picked baselines, scoop blindness, prose-only rebuttals |
| **2. Coding & Software Dev** | `software-dev`, `code-review` | `blind_reviewer` (cold diff audit), `architect`, `engineer`, `qa_scout` | Silent fallbacks, security/ACL bugs, author rationalization bias, untested merges |
| **3. GTM & Personal/Brand Reputation** | `gtm-brand` | `skeptical_buyer` (cold ICP critic), `brand_strategist`, `gtm_operator`, `market_scout` | Generic "AI slop", hollow buzzwords, unverified claims, reputation-damaging hype |
| **4. Content Creator** | `content-creator` | `cold_audience` (first-time viewer/reader), `creative_director`, `creator_writer`, `trend_scout` | Weak 5-second hooks, pacing drag, recycled boilerplate, losing distinctive voice |
| **5. RSI & Benchmark-Chasing Library** | `rsi-library-dev` | `frontier_scout`, `benchmark_critic` (blind anti-hack), `dx_product_critic` (blind UX), `principal_architect`, `rsi_engineer` | Reward hacking, benchmark leakage, harness-tax cost bloat (>1.5x), academic DX rot |

List all templates anytime: `persona-org templates`.

## Project Layer (`PROJECT.yaml`) — Goals, Context/DBs, Credentials & Hard Budgets

Above `PERSONA.md` and `TEAM.yaml`, `persona-org` provides a declarative **Project** abstraction (`PROJECT.yaml`):

- **Persona-Confirmed Goals**: Projects start in `goal.status: proposed`. Required persona confirmers (e.g., `principal_architect` + `benchmark_critic`) audit and confirm/refine acceptance criteria before execution starts.
- **Scoped Credentials & Databases**: Literal API keys/passwords in `PROJECT.yaml` fail closed immediately. Only `env_var` / `uri_env` references are allowed, and `allowed_personas` ensures blind critics never inherit write tokens or DB credentials.
- **Hard Money / Token / Iteration Ledger**: Tracks spend in `.team/budget_ledger.jsonl` and hard-stops runaway loops with `BudgetExceededError`.
- **One-Command Auto-Generator**:

```bash
persona-org project generate \
  --dest ./my-rsi-project \
  --project-id my-rsi \
  --name "My Self-Improving Harness" \
  --goal "Reach Top-3 on Terminal-Bench open harness track within 1.5x token cost" \
  --budget-usd 50.0

persona-org --workspace ./my-rsi-project project status
persona-org --workspace ./my-rsi-project run --task confirm_goal --persona benchmark_critic --prompt "Audit goal"
persona-org --workspace ./my-rsi-project run --task confirm_goal --persona principal_architect --prompt "Confirm goal"
persona-org --workspace ./my-rsi-project project activate
```

## Core Engineering Guarantees

- **Declarative Personas (`PERSONA.md`)**: YAML frontmatter hard contracts (`tools`, `context_contract`, `memory_policy`, `model_policy`, `decision_contract`) + Markdown cognitive lens.
- **Two-Tier Isolated Blackboard**: Shared read-only artifact slots with SHA-256 digests + per-persona private spaces + deterministic blind-critic path/author anonymization.
- **Automatic CLI Sandbox Isolation**: When running a `read_only` or `anonymized` persona via local CLI (`claude-cli`, `codex-cli`, `gemini-cli`), `persona-org` automatically isolates the subprocess into a fresh empty temp directory and locks down tools (`claude --tools ""`, `codex --sandbox read-only`, `gemini` without `--yolo`), logging `isolation_mode` into `decisions.jsonl`.
- **Context-Tagged Anti-Rot Memory (`T1/T2/T3`)**: Filter persona T2 memory by arbitrary runtime tags (`--tags channel=linkedin`, `--tags format=short_video`, `--tags stack=python`); require explicit human approval for T2/T3 writes and high-stakes verdicts (`READY_TO_SUBMIT`, `APPROVE_MERGE`, `READY_TO_PUBLISH`, `READY_TO_PRODUCE`).
- **Zero-Bloat Multi-Provider Engine**: Core depends only on `PyYAML` (HTTP providers and JSON-RPC 2.0 MCP server use Python stdlib).

## Installation (From Source / Development)

```bash
git clone https://github.com/shangliy/persona-org.git
cd persona-org
pip install -e .
porg mcp --setup-all-hosts     # installs Skill to Claude Code, Antigravity & Codex + prints MCP config

# Optional 100+ provider LiteLLM extra:
pip install -e ".[litellm]"
```

Installs two identical CLI entrypoints: `persona-org` and `porg`.

## Everyday Zero-Friction Commands (6-Verb Surface)

```bash
# 1. Create or synthesize a project (scaffolds org.py + PROJECT.yaml + starter files + BOARD.md)
porg new "Polish my LinkedIn launch post without AI slop" --synth
porg new --from ./org.py --dest ./my-project

# 2. Execute loops or native deterministic Gates
porg run --loop --rounds 2
porg run --gate verify_gate

# 3. Inspect live Kanban board, next step, health, or HITL inbox
porg status --web
porg status --next --json
porg status --doctor
porg status --inbox
porg status --approve --all

# 4. Evolve the organization from real execution traces
porg evolve diagnose
porg evolve mutate --apply
porg evolve frontier
```

## Concrete End-to-End Walkthroughs

### Example 1: Developing & Shipping a Web App Feature (`software-dev`)

Suppose you are building a **JWT authentication & rate-limiter feature** for a FastAPI web app and want adversarial security review before merging.

#### 1. Scaffold the project (1 command)
```bash
porg new "Build JWT auth and per-user rate limiting for our FastAPI app" \
  --template software-dev --budget 15
cd build-jwt-auth-and-per-user-rate-lim
```

Place your working spec, current git diff, and test output in the folder:
```text
build-jwt-auth-and-per-user-rate-lim/
├── PROJECT.yaml          # Goal, acceptance criteria, $15 hard budget cap, scoped env vars
├── SPEC.md               # Feature spec: JWT expiry, 429 rate-limit rules, zero silent fallbacks
├── changes.diff          # `git diff main > changes.diff`
├── test_report.txt       # `pytest -q > test_report.txt`
├── personas/             # blind_reviewer, architect, engineer, qa_scout
└── teams/software-dev/TEAM.yaml
```

#### 2. Run the heterogeneous multi-persona loop
```bash
export ANTHROPIC_API_KEY=...
export OPENAI_API_KEY=...

# Blind reviewer uses Anthropic (cold, zero author notes),
# Architect uses OpenAI (with Python stack memory activated via --tags stack=python),
# Engineer uses local claude-cli to edit code and re-run pytest:
porg go --rounds 3 \
  --tags stack=python \
  --provider-map blind_reviewer=anthropic,architect=openai,engineer=claude-cli
```
*(Or with zero external API keys inside Claude Code / Antigravity / Cursor: just type `/goal porg go .`)*

#### 3. What actually happens round by round
- **Round 1 — `blind_reviewer` (stateless, anonymized, reads ONLY `SPEC.md` + `changes.diff`):**
  - Cannot see author excuses or prior `.team/decisions.jsonl`.
  - Flags two P0 bugs: `jwt.decode(..., options={"verify_exp": False})` skips expiry, and the Redis rate-limiter silently swallows connection timeouts (`except Exception: return True`).
  - Emits `verdict: "REQUEST_CHANGES"`.
- **Round 1 — `architect` (reads `SPEC.md` + `changes.diff` + `test_report.txt` + `decisions` + T2 memory `arc-002` for `stack=python`):**
  - Verifies both P0 bugs, dismisses a minor variable-naming nitpick, and issues a surgical `FIX_PLAN` requiring explicit timeouts + regression tests across all auth endpoints.
- **Round 1 — `engineer` (`EVIDENCE_REBUTTAL`):**
  - **Anti-sycophancy guard:** If `engineer` tries to argue in prose without modifying `changes.diff` or `test_report.txt`, `persona-org` throws `ProseOnlyRebuttalError` and rejects the turn.
  - Fixes both bugs, adds `test_expired_jwt_rejected` and `test_redis_timeout_fails_closed`, refreshes `changes.diff` & `test_report.txt`, and emits `PATCH_READY`.
- **Round 2 — Fresh cold `blind_reviewer` → `APPROVE` → `architect` → `APPROVE_MERGE`:**
  - `APPROVE_MERGE` automatically **pauses at the HITL gate** (`AWAITING_HUMAN_DECISION`) so nothing merges without your sign-off.

#### 4. Approve in one step
```bash
porg inbox          # Shows [DECISION] dec-... | architect -> APPROVE_MERGE
porg approve --all  # Approves merge decision and records signed HUMAN_RESOLUTION
```

---

### Example 2: Writing & Polishing a Research Paper to Accept (`paper-iteration`)

Suppose you have a conference manuscript draft (`paper/main.tex`) and raw experiment logs (`out/eval_report.txt`) targeting SIGIR / ICML / NeurIPS.

#### 1. Scaffold the project
```bash
porg new "Polish our SIGIR 2027 paper draft to clean Accept with zero overclaims" \
  --template paper-iteration --budget 20
cd polish-our-sigir-2027-paper-draft-to
```

Drop your existing paper artifacts into the workspace:
```text
polish-our-sigir-2027-paper-draft-to/
├── PROJECT.yaml
├── paper/main.tex            # Current LaTeX draft
├── out/eval_report.txt       # Raw verified experiment logs
├── HANDOFF.md                # Known hardware/deadline constraints (hidden from blind reviewer!)
├── personas/                 # reviewer (blind), professor (advisor), phd_student (builder)
└── teams/paper-iteration/TEAM.yaml
```

#### 2. Run the alternating 3-persona loop
```bash
# Terminal (with API keys / local CLI):
porg go --rounds 3 \
  --provider-map reviewer=anthropic,professor=openai,phd_student=claude-cli

# Or inside an interactive AI coding agent (Antigravity / Claude Code / Cursor):
# /goal porg go .
```

#### 3. What actually happens round by round
- **Round 1 — Blind `reviewer` (`anonymize_sources: true`, `stateless`, reads ONLY `paper/main.tex`):**
  - Automatically strips repo paths, folder names, and `Authors:` lines into `redaction_map.json`; never sees `HANDOFF.md` or `out/eval_report.txt`.
  - Catches an inconsistent bold/underline mark in Table 2, an overstated `"beats baseline on 10/11 metrics"` claim (2 metrics are statistical ties), and asks for an expensive new 12-layer GPU re-run.
  - Emits `verdict: "Borderline Reject" (overall: 5.5)`.
- **Round 1 — `professor` (reads `paper/main.tex` + `out/eval_report.txt` + `HANDOFF.md` + `decisions` + T2 memory `prof-001`):**
  - Cross-checks every reviewer claim against `out/eval_report.txt`.
  - **Upholds** the real table/claim defects, **catches a reviewer overstatement** (only 3/8 wins have 95% CIs; 5 are point estimates), and **rejects infeasible scope creep** (no multi-day GPU re-run before deadline).
  - Issues a prioritized zero-GPU `REVISION_PLAN`.
- **Round 1 — `phd_student` (`EVIDENCE_REBUTTAL`):**
  - Edits `paper/main.tex` and regenerates figures; `EVIDENCE_REBUTTAL` verifies the SHA-256 digest of `paper/main.tex` actually changed before recording `REVISION_READY`.
- **Round 2 — Fresh stateless `reviewer`:**
  - Reviews the updated anonymized `paper/main.tex` cold with zero memory of Round 1 → `Borderline Accept (overall: 7.0, fatal_flaw_severity: minor)`.
- **Round 2 — `professor` → `READY_TO_SUBMIT` (HITL pause):**
  - Pauses cleanly for your final sign-off via `porg inbox` → `porg approve --all`.

## Quickstart Across All 4 Domains (Explicit Plumbing)

```bash
# 1) Research & Paper Writing
persona-org init --template paper-iteration --dest ./my-paper
persona-org --workspace ./my-paper loop --work-dir ./my-paper/sogu --task paper_iteration \
  --provider-map reviewer=anthropic,professor=openai,phd_student=claude-cli \
  --prompt "Iterate until clean Accept."

# 2) Coding & Software Development
persona-org init --template software-dev --dest ./my-repo-org
persona-org --workspace ./my-repo-org loop --work-dir ./my-repo-org/pr-42 --task dev_cycle \
  --tags stack=python --provider-map blind_reviewer=anthropic,architect=openai,engineer=codex-cli \
  --prompt "Audit and harden PR-42."

# 3) GTM & Brand Reputation
persona-org init --template gtm-brand --dest ./my-gtm
persona-org --workspace ./my-gtm loop --work-dir ./my-gtm/launch-post --task gtm_cycle \
  --tags channel=linkedin --provider-map skeptical_buyer=anthropic,brand_strategist=openai,gtm_operator=claude-cli \
  --prompt "Polish founder launch post without AI slop."

# 4) Content Creator
persona-org init --template content-creator --dest ./my-studio
persona-org --workspace ./my-studio loop --work-dir ./my-studio/ep-12 --task creator_cycle \
  --tags format=short_video --provider-map cold_audience=anthropic,creative_director=openai,creator_writer=claude-cli \
  --prompt "Sharpen 60s script hook and retention."
```

## Supported Providers

| Provider | Configuration | Normalized Family |
| :--- | :--- | :--- |
| `openai` / `deepseek` / `openrouter` / `groq` / `together` / `siliconflow` | Corresponding `*_API_KEY` env var (or `providers.yaml`) | `openai` / `deepseek` / inferred from model |
| `ollama` / `vllm` / Custom OpenAI-compat | Local server (`:11434/v1` / `:8000/v1`) or `--base-url` | inferred from model or `providers.yaml` |
| `anthropic` / `gemini` | `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` | `anthropic` / `google` |
| `claude-cli` / `codex-cli` / `gemini-cli` | Local CLI binary on `PATH` (auto-isolated for blind/read-only roles!) | `anthropic` / `openai` / `google` |
| `litellm` | `pip install persona-org[litellm]` | inferred from model |
| `subagent` / `dry-run` | Built-in interactive bridge / CI fixture | `subagent` / `dry-run` |

## MCP Server Mode (Claude Code / Cursor / Codex / Antigravity)

```json
{
  "mcpServers": {
    "persona-org": {
      "command": "persona-org",
      "args": ["mcp"]
    }
  }
}
```

Exposes 8 MCP tools: `persona_validate`, `persona_list_providers`, `persona_status`, `persona_bundle`, `persona_run`, `persona_ingest`, `persona_decide`, and `persona_memory`.
