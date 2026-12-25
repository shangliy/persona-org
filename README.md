# `persona-org`

General-purpose declarative multi-agent **Persona + Isolated Blackboard + Anti-Sycophancy Protocol** engine (`PERSONA.md` + `TEAM.yaml` + `memory.yaml`), installable as a standalone Python package and usable across **any LLM API, local OpenAI-compatible server, coding CLI, or MCP host**.

## Four Built-In Flagship Scenarios

`persona-org` ships with ready-to-use multi-persona organizations tailored to four high-leverage domains:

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

## Installation

```bash
pip install -e packages/persona-org
# Or from built wheel:
pip install packages/persona-org/dist/persona_org-0.1.0-py3-none-any.whl
# Optional 100+ provider LiteLLM extra:
pip install -e "packages/persona-org[litellm]"
```

Installs two identical CLI entrypoints: `persona-org` and `porg`.

## 30-Second Quickstart (Zero-Friction Porcelain)

```bash
# 1. Create a project from one plain-language goal (auto-selects scenario template & personas)
porg new "Polish my LinkedIn launch post without AI slop"
cd polish-linkedin-launch-post-without-ai

# 2. 1-second health check (detected API keys, local Ollama, claude/codex/gemini CLIs)
porg doctor

# 3. Auto-advance (confirms goal first if proposed, then runs the primary persona cycle)
porg go --rounds 2

# 4. Inspect & approve pending HITL decisions or memory proposals
porg inbox
porg approve --all

# 5. Generate a ready-to-paste /goal prompt or install the global Agent Skill
porg goal-prompt
porg setup-agent
```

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
