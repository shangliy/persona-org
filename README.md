# `persona-org` (`porg`)

Turn a single idea into a self-running multi-persona organization (**Research/Paper**, **Software Dev**, **GTM/Brand**, **Content Creation**, **RSI/Benchmarks**) with **acceptance-criteria confirmation, strict blind-critic isolation, hard budget caps, and a live Kanban status board** — usable inside **Claude Code, Antigravity, Codex, Cursor, or any terminal**.

## 1-Minute Zero-Friction Workflow (Claude Code / Antigravity / Codex)

### Step 1: Copy ONE command to install & register the Agent Skill
```bash
uv tool install git+https://github.com/shangliy/persona-org.git && porg setup-agent --all-hosts
```
*(Or with pipx/pip: `pip install git+https://github.com/shangliy/persona-org.git && porg setup-agent --all-hosts`)*

This installs `porg` / `persona-org` globally and registers `SKILL.md` for **Antigravity (`~/.agents/skills/`)**, **Claude Code (`~/.claude/skills/`)**, and **Codex (`~/.codex/skills/`)** in one shot.

### Step 2: Give ONE idea (in terminal or directly in chat)
```bash
# Terminal 1-command start (auto-scaffolds PROJECT.yaml + IDEA.md + paper/main.tex or SPEC.md + BOARD.md):
porg start "Write a SIGIR paper on verifiable retrieval-augmented decoding" --auto-staff

# Or assign specific global People with zero copy-paste & launch immediately:
porg start "Build a FastAPI JWT auth and per-user rate-limiter" --assign architect=arch_chen,blind_reviewer=rev_strict --yes --rounds 2

# Let any coding agent ask the deterministic state machine what to do next:
porg next
```
Or simply tell your coding agent (**Claude Code / Antigravity / Codex**) after chatting a few rounds to shape your idea:
> *"Use `persona-org` to start this idea: write a paper on ..."*

Your coding agent will automatically:
1. Run `porg start "<idea>"` to scaffold `PROJECT.yaml`, starter artifacts, and `BOARD.md`.
2. **Confirm Acceptance Criteria** with you first (one-click in chat).
3. **Auto-launch all persona agents** (`reviewer` / `professor` / `phd_student` or `blind_reviewer` / `architect` / `engineer`) with zero manual setup, pausing only at HITL approval gates.

### Step 3: Watch live progress on the Kanban Board
Every step automatically refreshes `BOARD.md` in your project directory, and you can open the live **Looseleaf Paper-and-Ink Web Kanban UI** or terminal watcher anytime:
```bash
porg board --web     # Local live Kanban at http://127.0.0.1:8765 (auto-refreshes + 1-click HITL Approve)
porg board --watch   # Live terminal status dashboard
porg board           # Instant terminal snapshot
```

---

## Org-as-Code (`org.py`): Freedom + Standards + Trace-Driven Optimization

Instead of locking teams into static YAML files or letting agents chat without guardrails, `persona-org` lets any LLM or engineer express a custom organization in **~25 lines of clean, safely AST-compiled Python (`org.py`)** (zero `exec()`/`eval()`):

```python
project = Project("Write a SIGIR paper on verifiable retrieval", budget_usd=20.0)

builder = Person.use("student_alex", Persona.phd_student, write=True, skills=["paper-craft", "pub-figures"])
critic  = Person.use("rev_strict",   Persona.reviewer,    blind=True, distinct_from=[builder], validators=["evidence_anchor_required"])
advisor = Person.use("prof_zhang",   Persona.professor,   distinct_from=[builder])

manuscript = Slot("manuscript", "paper/main.tex",      write=[builder], read=[advisor, critic])
eval_logs  = Slot("eval_logs",  "out/eval_report.txt", write=[builder], read=[advisor], blind_hidden=True)

workflow = Loop(name="main_cycle", max_rounds=3, human_gate=["READY_TO_SUBMIT"], steps=[
    critic.blind_review(reads=[manuscript]),
    advisor.verdict(reads=[manuscript, eval_logs, "decisions"]),
    builder.evidence_rebuttal(reads=[manuscript, eval_logs, "decisions"], must_modify=[manuscript]),
])
```

```bash
# 1. Auto-synthesize a statically-verified minimal org.py recruiting your top calibrated global People + Skills:
porg synth "Write a SIGIR paper on verifiable retrieval" --compile-dir ./sigir-rag

# 2. Or edit org.py freely and compile with fail-closed isolation/heterogeneity/rebuttal checks:
porg compile ./sigir-rag/org.py --dest ./sigir-rag --force

# 3. Diagnose trace bottlenecks and archive Pareto-optimal blueprints into ~/.persona-org/orgs:
porg --workspace ./sigir-rag orgs diagnose
porg --workspace ./sigir-rag orgs record --org-id sigir-rag-v1 --score 0.91
porg orgs frontier
```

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
  --mount ~/Documents/SecondBrain/kb/cards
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
porg setup-agent --all-hosts   # installs Skill to Claude Code, Antigravity & Codex + prints MCP config

# Optional 100+ provider LiteLLM extra:
pip install -e ".[litellm]"
```

Installs two identical CLI entrypoints: `persona-org` and `porg`.

## Everyday Zero-Friction Commands

```bash
# 1. Start a project from one idea (scaffolds starter files + BOARD.md, confirms criteria, launches agents)
porg start "Polish my LinkedIn launch post without AI slop"
porg start "Polish my LinkedIn launch post without AI slop" --yes --rounds 2

# 2. Live Kanban board (Web UI, terminal watch, or Markdown)
porg board --web
porg board --watch

# 3. 1-second health check (detected API keys, local Ollama, claude/codex/gemini CLIs)
porg doctor

# 4. Auto-advance (confirms goal first if proposed, then runs the primary persona cycle)
porg go --rounds 2

# 5. Inspect & approve pending HITL decisions or memory proposals
porg inbox
porg approve --all

# 6. Generate a 1-line /goal trigger
porg goal-prompt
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
