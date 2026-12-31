---
name: persona-org
description: Use `porg` (`persona-org`) to stop AI reviewers from rubber-stamping their own code and turn any idea or repository task into a self-running multi-persona organization with physically isolated blind critics, deterministic `Gate(...)` checks, hard USD budget caps, live Mission Studio dashboard (`porg up`), self-describing contracts (`porg schema`), and auto-triggered `GrowthDirector` self-evolution. Trigger when the user asks to start a project, run cold-start blind code/paper/GTM audits, enforce deterministic verification gates, or manage reusable People & Skills.
---

# `persona-org` (`porg`) v0.3 Agent Skill

`persona-org` compiles a ~25-line Python org (`org.py`, zero `exec()`/`eval()`) into **physically isolated blind critics, deterministic `Gate(...)` checks, hard USD budget caps, reusable calibrated `People`, and an auto-triggered `GrowthDirector`**.

## When to Trigger (and When NOT to)
- **Skip `porg`** for 1-turn Q&A, 2-line typos, or quick lookups.
- **Trigger `porg`** for adversarial/blind review, multi-step engineering/paper/GTM/RSI projects, gate-verified loops, or evolving reusable People & Skills.

## Team selection and confirmation

1. Reuse the matching project. Read PROJECT.yaml and run `porg --workspace <dir> status --next --json`. For a new goal use `porg start "<goal>" --auto-staff --dest <fresh-project-dir> --json`. Pass the goal as a single literal argument. Keep the project separate from the target source, never overwrite files. Respect PERSONA_ORG_HOME and existing assignments. Check for unmatched roles before creating anyone. If the user supplied a trusted pool, use `--sync-pool` with its HTTPS URL or local Git path. Respect `PORG_POOL_REPO` when configured. Inspect `team_plan.pool_sync` for rejected profiles and candidate branches. Never import unmerged work without authorization.
2. Before the first confirmation, compare the full goal with the returned `team_plan`. Check the active pool for missing capabilities, including work outside the template. Reuse suitable People. Respect existing assignments and custom routes. Report uncovered responsibilities explicitly. For a revised goal, refresh the plan using the saved goal and criteria before launch.
3. Show the goal, acceptance checks and budget caps together with one visible team table in chat. Include each person's ID, role, relevant skills, task and selection reason. Identify separate review routes and remaining gaps. For design work, check for the Frontend Craft Studio roles and dispatch a blind visual review with actual rendered desktop and mobile screenshots before claiming visual approval. Do not hide the roster inside a confirmation option. Ask once for the complete scope and actual spend unless already approved. Never assume --yes or bulk approval.
4. Follow `porg --workspace <dir> status --next --json` and the repository verification instructions. Run real checks and independent review. Report unverified work, missing reviewers, budget stops and pending decisions honestly. Use `porg board --web` for the live board.

## v0.3 Eight-Verb CLI Surface (Legacy Aliases Supported)

```bash
# 0. Install & register skill
uv tool install git+https://github.com/shangliy/persona-org.git && porg mcp --setup-all-hosts

# 1. `porg up`: Mission Studio, Live Dashboard & Zero-Key Replay Studio
porg up --replay                                 # offline Replay Studio (`porg up --replay --export replay.html`)
porg up                                          # interactive Web Studio + Live Dashboard
porg up "Fix Django ORM bug" --yes --rounds 2    # non-interactive end-to-end run
porg up "Audit auth" --pull github:<owner>/<pool>/rev_code --web

# 2. `porg new`: Synthesize / AST-compile / decompile `org.py`
porg new "Fix Django ORM bug" --synth --dest ./fix-orm
porg new --from ./org.py --dest ./my-proj        # fail-closed AST compiler (zero exec())
porg new --decompile                             # export project as clean org.py
porg start "Fix Django ORM bug" --auto-staff     # legacy shortcut

# 3. `porg run`: Loops, single steps, native `Gate(...)`, or repro verification
porg run --gate verify_gate                      # execute declared Gate(...) & log GATE_PASS/FAIL
porg run --verify-findings critic.json           # re-run critic repro_cmd findings & drop unverified
porg run --loop --rounds 2 --auto-approve-safe   # loop -> reflect -> safe Person cards only
porg run --loop --rounds 2 --no-reflect          # skip post-loop reflection

# 4. `porg status`: Kanban (`--web`/`--watch`), `--next`, HITL `--inbox`/`--approve`, `--doctor`
porg status --web                                # live Kanban at http://127.0.0.1:8765 (legacy: porg board --web)
porg status --watch                              # terminal dashboard
porg status --next --json                        # deterministic next action
porg status --doctor                             # environment health check
porg status --inbox                              # pending HITL decisions & memory proposals
porg status --approve --all                      # approve pending HITL items

# 5. `porg people`: Talent pool, FTS5 memory, Skills & portable bundles
porg people init-starters                        # seed 3 starter People + 2 Markdown Skills
porg people list                                 # list global & local People
porg people skills                               # discover skills across project & host dirs
porg people create rev_sec --persona blind_reviewer --name "Security Auditor" --skill cold-diff-audit
porg people equip rev_sec cold-diff-audit
porg people assign blind_reviewer rev_sec
porg people graduate rev_sec --to-skill sec-audit
porg people pack rev_sec --out ./rev_sec.person.tar.gz
porg people verify ./rev_sec.person.tar.gz
porg people export rev_sec --to claude --out .claude/agents/rev_sec.md
porg people pull github:<owner>/<pool>/rev_sec

# 6. `porg evolve`: Diagnose, mutate, prose audit, blinded ablation, hooks & receipts
porg evolve diagnose
porg evolve mutate --gate-cmd "pytest -q" --apply
porg evolve audit-prose --path .                 # flag mechanical rules in prose, drift, slop, duplicates
porg evolve ablate --results ablation.json       # 3-arm blinded ablation prune/promote gate
porg evolve outcome --result fail --summary "Missed lock" --missed "Token swap race" --auto-approve-safe
porg evolve reflect --auto-approve-safe
porg evolve growth --approve-safe                # or `--approve <id> --ablation-json report.json`
porg evolve install-hooks --target all
porg evolve watch --root ~/projects --auto-approve-safe
porg evolve receipt --task-id bounty-42 --out receipt.json
porg evolve receipt --verify receipt.json

# 7. `porg schema`: Live self-describing contracts
porg schema list                                 # org-dsl, ingest, persona, project, board, growth
porg schema ingest                               # porg ingest contracts & validators
porg schema board --json

# 8. `porg mcp`: Stdio MCP server & host skill setup
porg mcp
porg mcp --setup-all-hosts
```

## Plumbing Commands
- `porg templates` · `porg validate` · `porg providers`
- `porg bundle --task <route> --prompt "..."` — SHA-256 sealed isolated `prompt.md`
- `porg ingest --run-id <id> --response <file> --model-family <fam>`
- `porg decide --decision-id <id> --action approve|override --reason "..."`

## Discipline Rules
1. **Never bypass blind isolation:** launch a cold-start read-only subagent with ONLY `prompt.md` when `anonymized: true`.
2. **Zero literal secrets in `PROJECT.yaml`:** store `env_var` names only.
3. **Interactive HITL:** show diff + choices in chat on `AWAITING_HUMAN_DECISION` and execute approval/override for the user.
4. **Query `porg schema` before writing JSON or `org.py`.**
