---
name: persona-org
description: Use `porg` (`persona-org`) to turn a single idea or rough direction into a self-running multi-persona project (Research/Paper, Software Dev, GTM/Brand, Content Creation, or RSI/Benchmarks) with criteria confirmation, isolated blackboards, blind critics, HITL gates, and a live Kanban status board (`BOARD.md` / `porg board --web`). Trigger when the user gives an idea to start a paper/app/campaign, asks to run blind review/critique loops, check approval inbox, or iterate an artifact with multiple independent personas.
---

# `persona-org` (`porg`) Agent Skill

`persona-org` turns a user's raw idea into a structured, self-running multi-agent **Project (`PROJECT.yaml`) + Team (`TEAM.yaml`) + Personas (`PERSONA.md`)** with strict context isolation, blind anonymization, anti-prose-only rebuttals, hard budget caps, and a **live Kanban status board** (`BOARD.md` + `porg board --web`).

## When to Auto-Trigger (and When NOT to)
- **Skip `porg`** for 1-turn Q&A, 2-line bugfixes, or quick lookups (zero overhead).
- **Auto-trigger `porg`** whenever the user brings a multi-step project/direction (paper, app feature, GTM campaign, video series, RSI benchmark), requests adversarial/blind review, or wants budget-capped multi-round iteration with HITL gates.

## Zero-Friction 3-Step User Flow (Default Behavior in Any Coding Agent)

Whenever the user brings an idea or rough direction (e.g., *"I want to write a paper on ..."*, *"Let's build an app for ..."*, or finishes a few brainstorming turns and says *"let's start"*), execute this exact 3-step loop so the user does ZERO manual plumbing:

1. **Scaffold & Auto-Staff from Idea (1 Command):**
   Run `porg start "<idea>" --auto-staff` (or `--assign role=person_id` to reuse calibrated global People with zero copy-paste).
   - Automatically creates `PROJECT.yaml`, `IDEA.md`, domain starter artifacts (`paper/main.tex`, `SPEC.md`, `draft.md`, `script.md`, etc.), `personas/`, `teams/`, and initial live `BOARD.md`.
2. **Confirm Acceptance Criteria First (Direct In-Chat Approval):**
   - Present the proposed `acceptance_criteria`, assigned People/skills, and USD budget cap directly to the user in chat (use `ask_question` when available: **Approve & Launch Agents**, **Tighten Criteria First**, or **Adjust Budget/Scope**).
   - If the user wants stricter criteria or `confirm_goal` is enabled, run cold-start persona confirmers (`porg bundle --task confirm_goal ...` + `porg ingest`) and fold their refinements into `PROJECT.yaml`.
3. **Follow `porg next` Loop & Maintain Live Status Board:**
   - Call `porg next --json` to let the deterministic state machine tell you the exact next step (`DISPATCH_BLIND_SUBAGENT`, `DISPATCH_BUILDER`, `DISPATCH_ADVISOR`, `ASK_HUMAN_HITL`, or `DONE`).
   - `BOARD.md` updates automatically on every step; tell the user they can open the live Looseleaf Kanban UI anytime with `porg board --web` (or watch in terminal with `porg board --watch`).
   - Whenever `porg next` returns `ASK_HUMAN_HITL`, present the decision directly in chat via `ask_question` and execute `porg approve` on the user's behalf.

## Everyday Commands (v0.2 Six-Verb CLI — Legacy Aliases Still Supported)

```bash
# 0. One-line install & register skill for Claude Code, Antigravity, and Codex
uv tool install git+https://github.com/shangliy/persona-org.git && porg mcp --setup-all-hosts

# 1. Create / synthesize / compile / decompile (`porg new`)
porg new "Write a SIGIR paper on verifiable retrieval-augmented decoding" --synth --dest ./sigir-rag
porg new --from ./org.py --dest ./my-proj          # safe AST compiler (zero exec(), fail-closed checks incl. Gate(...))
porg new --decompile                                # export any project as a clean 25-line org.py
porg start "Build a FastAPI JWT auth service" --auto-staff  # legacy shortcut still works identically

# 2. Run loops, single steps, or native deterministic Gates (`porg run`)
porg run --loop --rounds 2                          # execute TEAM.yaml workflow (incl. native Gate steps!)
porg run --gate verify_gate                         # execute a declared Gate(...) directly & log to decisions.jsonl

# 3. Status, Kanban board, next-step machine, doctor & HITL approval (`porg status`)
porg status --web                                   # local Looseleaf Paper-and-Ink Kanban at http://127.0.0.1:8765
porg status --watch                                 # live auto-refresh terminal board
porg status --next --json                           # deterministic next action for coding agents
porg status --doctor                                # 1-second health check (APIs, CLIs, PROJECT.yaml)
porg status --inbox                                 # inspect pending HITL decisions & memory proposals
porg status --approve --all                         # approve pending items

# 4. Concrete People (`person = new Persona()`) + Cross-Host Skills (`porg people`)
#    (To forge new strong global People from vetted external Skills + local git/bug history, use the companion `forge-person` skill!)
porg people skills                                  # discover skills across project, ~/.persona-org, ~/.agents, ~/.claude, ~/.codex
porg people create prof_zhang --persona professor --name "Prof. Zhang" --skill paper-craft --mount ~/Documents/SecondBrain/kb/cards
porg people equip prof_zhang de-ai-polish           # equip extra skill (auto Progressive Disclosure at runtime!)
porg people assign professor prof_zhang
porg people learn prof_zhang --id zero-gpu-audit --title "Verify logs before reruns" --body "..." --general
porg people feedback prof_zhang zero-gpu-audit --helpful
porg people graduate prof_zhang --to-skill zero-gpu-paper-audit   # promote verified cards into a shared SKILL.md!
porg people evolve prof_zhang --apply

# 5. Trace-driven organization evolution & Pareto archive (`porg evolve`)
porg evolve diagnose                                # inspect real failures (missing Gate, anchoring, same-family blind spots)
porg evolve mutate --gate-cmd "pytest -q" --apply   # AST-verified surgical mutation of org.py + recompile
porg evolve record --org-id sigir-v2 --score 0.92   # archive into ~/.persona-org/orgs Pareto frontier
porg evolve frontier                                # inspect Pareto-optimal org.py blueprints

# 6. MCP server & host skill setup (`porg mcp`)
porg mcp                                            # stdio JSON-RPC 2.0 MCP server
porg mcp --setup-all-hosts                          # sync SKILL.md to Antigravity, Claude Code & Codex
```

## One-Line `/goal porg go <project_dir>` Autonomous Protocol
When the user says `/goal porg go <dir>` (or simply `/goal porg go` inside a project), ALL goals, acceptance criteria, non-goals, and budget caps live in `<dir>/PROJECT.yaml`—the user does NOT need to repeat them in chat. Follow this exact loop:
1. Run `porg --workspace <dir> doctor` and read `<dir>/PROJECT.yaml` (plus `IDEA.md` / `frontier_landscape.md` if present).
2. If `goal.status == proposed` and `confirm_goal` exists: compile isolated bundles (`porg --workspace <dir> bundle --task confirm_goal --persona <p> ...`), run each required confirmer via a **fresh cold-start subagent** (or external API/CLI provider), and `porg ingest` their JSON until `goal.status == confirmed`.
3. Execute the project's `acceptance_criteria` while strictly obeying `non_goals` and `budget` caps.
4. For every review/iteration round, use `porg --workspace <dir> bundle` + fresh cold-start subagents (read-only for `anonymized: true` critics, never leaking `.team/` history) + `porg ingest` across the team's primary cycle route. `BOARD.md` refreshes automatically after every step.
5. Stop cleanly when all `acceptance_criteria` are verified or when a HITL gate / budget cap triggers; write `OVERNIGHT_REPORT.md` and present any pending `porg inbox` decisions directly in chat.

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
3. **Interactive Chat HITL UX:** Whenever acceptance criteria need confirmation, `porg inbox` has pending items, or state enters `AWAITING_HUMAN_DECISION` during an interactive chat session, DO NOT tell the user to manually copy-paste `porg approve` into a terminal—present the choices directly in chat (via `ask_question` when available) and run `porg approve` / `porg project activate` directly on their behalf once they choose.
