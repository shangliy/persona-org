---
name: persona-org
description: Use `porg` (`persona-org`) to create and run multi-persona projects with isolated blackboards, blind critics, HITL gates, and hard budgets across Research, Coding, GTM/Brand, Content Creation, and RSI/Benchmarks. Trigger when the user asks to create a persona project, run blind review/critique loops, check approval inbox, or iterate an artifact with multiple independent personas.
---

# `persona-org` (`porg`) Agent Skill

`persona-org` organizes multi-agent work into **Projects (`PROJECT.yaml`) + Teams (`TEAM.yaml`) + Personas (`PERSONA.md`)** with strict context isolation, blind anonymization, anti-prose-only rebuttals, and hard money/token budget caps.

## When to Use
- User asks to start a multi-persona project for **Research/Paper Writing**, **Coding/Software Dev**, **GTM/Brand Content**, **Content Creation**, or **RSI/Benchmark Iteration**.
- User asks to run a **blind review**, **cold audience/ICP test**, **architect/professor triage**, or **multi-round refinement loop**.
- User asks to inspect or approve pending HITL decisions or T2/T3 long-term memory proposals.

## Everyday Commands (Zero-Flag Porcelain)

Run inside any project directory (or pass `--workspace <path>`):

```bash
# 1. Create a new project from one plain-language goal (auto-picks template & personas)
porg new "Polish our LinkedIn launch post without AI slop"

# 2. Check environment health (API keys, local Ollama, claude/codex/gemini CLIs, PROJECT.yaml)
porg doctor

# 3. Auto-advance the project (confirms goal first if proposed, then runs primary cycle)
porg go --rounds 2

# 4. Inspect pending HITL approvals (decisions + memory proposals)
porg inbox

# 5. Approve pending items
porg approve <id>        # or: porg approve --all

# 6. Generate a 1-line `/goal` trigger from PROJECT.yaml
porg goal-prompt
```

## One-Line `/goal porg go <project_dir>` Autonomous Protocol
When the user says `/goal porg go <dir>` (or simply `/goal porg go` inside a project), ALL goals, acceptance criteria, non-goals, and budget caps live in `<dir>/PROJECT.yaml`—the user does NOT need to repeat them in chat. Follow this exact loop:
1. Run `porg --workspace <dir> doctor` and read `<dir>/PROJECT.yaml` (plus `frontier_landscape.md` if present).
2. If `goal.status == proposed` and `confirm_goal` exists: compile isolated bundles (`porg --workspace <dir> bundle --task confirm_goal --persona <p> ...`), run each required confirmer via a **fresh cold-start subagent** (or external API/CLI provider), and `porg ingest` their JSON until `goal.status == confirmed`.
3. Execute the project's `acceptance_criteria` while strictly obeying `non_goals` and `budget` caps.
4. For every review/iteration round, use `porg --workspace <dir> bundle` + fresh cold-start subagents (read-only for `anonymized: true` critics, never leaking `.team/` history) + `porg ingest` across the team's primary cycle route.
5. Stop cleanly when all `acceptance_criteria` are verified or when a HITL gate / budget cap triggers; write `OVERNIGHT_REPORT.md` and show `porg --workspace <dir> inbox`.

## Plumbing Commands (JSON Output for Automation / Subagent Bridge)

- `porg templates` — list all built-in templates across all scenarios
- `porg validate` — fail-closed validation of `PERSONA.md`, `memory.yaml`, `TEAM.yaml`
- `porg providers` — inspect detected LLM APIs & local CLIs
- `porg bundle --task <route> --prompt "..."` — compile SHA-256 sealed isolated `prompt.md`
- `porg run --task <route> --provider <name> --prompt "..."` — run one persona step
- `porg ingest --run-id <id> --response <file> --model-family <fam>` — ingest subagent JSON
- `porg mcp` — run stdio JSON-RPC 2.0 MCP server

## Discipline Rules
1. Never bypass blind critic isolation: when delegating a `SubagentBridge` bundle with `anonymized: true`, launch a **brand-new cold-start read-only subagent** with ONLY `prompt.md` and do not pass internal `.team/` history.
2. Never put literal API keys or passwords inside `PROJECT.yaml`; use environment variable names (`env_var`) only.
3. **Interactive Chat HITL UX:** Whenever `porg inbox` has pending items or state enters `AWAITING_HUMAN_DECISION` during an interactive chat session, DO NOT tell the user to manually copy-paste `porg approve` into a terminal—present the pending choices directly in chat (via `ask_question` when available) and run `porg approve` / `porg project activate` directly on their behalf once they choose.
