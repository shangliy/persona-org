---
name: persona-org
description: Use porg to build an AI team for a project, match people to roles, share skills, and run workflows with independent review. Trigger for team planning, blind code or paper reviews, approval gates, project handoffs, and turning feedback into reusable lessons.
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

## Creative Design Studio

Use the existing team plan for UI and web work. Keep a narrow fix narrow. For a redesign, assign composition, responsive UI and blind review to separate people. Add an interaction engineer for motion. Add illustration, camera direction or video editing only for the requested medium. Confirm the actual names and routes in the plan.

- Compare two distinct layouts using identical real content and an external benchmark. Remove a competing element in one pass. Name the user benefit and what became harder. For related pages, check a shared identity, a stable way back and one continuous task.
- Try the main action on a phone and desktop. Verify the actual result, interruption or error, recovery, keyboard operation and reduced motion where relevant. For inline text feedback use `frontend_craft_gate.py --html demo.html --feedback '#next' '#result'` on a trusted fixture. Supply actual selectors. Never automate consequential actions.
- Give the independent reviewer anonymous renders. Report the weakest region and its effect, evidence from the interaction and remaining gaps. A generated route or passing script alone grants no visual approval. Carry a repeatable failure into the existing tests or skill. Reuse README Studio evidence when applicable.

## README Studio

For `@porg 优化这个repo的readme`, `$porg improve this repo's README` and equivalent broad requests, own the full product, research, design and evaluation process. Respect narrower edits such as translation, typo fixes or link repair. A quoted example or a request to improve the workflow itself is not an instruction to redesign a repository now.

**Before editing or opening the existing README**

- Resolve the actual repository, branch, language and user constraints. Keep the old README, sales copy and prior design discussions out of initial discovery. If the host has already seen them, delegate discovery to a fresh context. Preserve any required repository instructions.
- Reuse only a project for this target and goal. For a broad redesign, use `porg start` with the literal goal and `--auto-staff` even when refreshing an existing plan. Check local People, trusted pool metadata and available branches before claiming expertise is missing. With a user-owned local pool clone, inspect the current default branch and candidate blueprints. Never silently install draft branches. Surface stale or inaccessible sources.
- Present `first_response` in the first proposal, in the user's language. Keep the actual IDs, skills, assignments, gaps, stage owners, deliverables, rubric and caps visible together. Flag any uncovered work before asking for confirmation. If the installed CLI lacks this field, build the same proposal from the roster and stages below.
- Act as chief of staff. Challenge assumptions and fill gaps before the first proposal. Show the actual team, skills, selection reasons, scope, outputs, scoring and budget as described above. Group by product, research, brand, design and independent review. Ask once if confirmation is needed. Assignment is not participation. Track actual dispatches and outputs.
- After approval, follow `porg --workspace <dir> status --next --json`. For `README_*` actions the host coordinates the work, saving evidence under `evidence_dir` outside the target. Do not substitute the software development loop. If an older CLI lacks these actions, follow the same stages manually. Keep human decisions and provider limits intact.

- On a CLI with host receipts, use `porg --workspace <dir> run --resume --json` for the current stage. The host sends each outstanding person their own brief and verified inputs. For blind work share only the anonymous brief and sanitized files. Keep the roster and previous answers private. Resolve unfilled roles before dispatch.
- When `README_RECEIPTS_REQUIRED` appears, the host fills the returned `requests` from actual contributions. Use each real run ID, a specific contribution and a verbatim quote from the listed text artifact. For a research-based decision, cite the line containing the comparisons file digest. Submit one reply or a batch with `porg --workspace <dir> project receipt --request <file.json> --json`. Follow the returned `next` until ready for independent review. Preserve any stale work, redo affected steps and never infer participation from files alone. Users need not fill in these records.

**Stages**

1. Discovery. Product lead, founder representative and architect independently inspect code, CLI behavior, tests, examples and release history. Write `discovery.md` with target user, painful job, first success, strongest demonstrable differentiator, alternatives, unsupported claims and exact source anchors. Treat founder intent as a hypothesis unless supplied. For persona-org, explicitly test reusable People, cross-project learning, staffing and independent verification as competing value propositions. Do not assume any wins.
2. Research. Start from the user's job and the hardest thing the product must show. Search for direct alternatives, adjacent products solving the same communication problem and outstanding visual examples outside the category. Follow user suggestions and look for stronger examples independently. Visit primary pages and demos. In `comparisons.md` log searches, dates, links, exclusions and why the chosen examples set the bar. The art director must inspect rendered work and save the chosen visual reference as `visual-reference.png` in the evidence directory only. The researcher and art director share visual research. In the existing notes keep a small reference library with the page, date, screenshot, purpose and one tradeoff. For two distinct sources derive an observation, the resulting design decision and an observable test before opening the existing README. Test what the reader can do as well as what they can see. Respect offline constraints, use verifiable saved sources where available and flag gaps if blocked.
3. Strategy. Compare at least three independent product positions, then audit the existing README. In `positioning.md` record the selected story, tradeoffs, first action, real demonstration, proof and deeper docs. Use the project's language. Have the art director define how a product-specific motif, typography, color and spacing connect the opening, demonstration and diagrams. The art director owns creative direction. Describe one moment that would still identify the product without the wordmark. Inventory real setup, demo, agent, evidence, citation and community destinations. Choose which belong up front and explain omissions. Avoid fabricated endorsements or a fixed set of badges. For team products, include the handoff in the product criterion. Require an answer from the opening alone. Who passes which artifact or request to which other role? For learning claims, what changes on the next task? Borrow principles from references and create original work.
4. Competition. Dispatch three fresh, isolated design workers. Give each a common evidence brief and distinct concept direction. Do not share others' drafts, ranking or preferences. Build A, B and C separately, each with a complete first screen, actual product demo or verified reproducible example, and main content outline. Save `story.md`, `demo.md` and rendered `desktop.png` (1440px wide) and `mobile.png` (390px wide) inside each letter's folder. Differentiate the underlying promise, hierarchy and art direction. Color variants do not count.
5. Blind comparison. Shuffle the designs and hide authors, rationale and preferences. Give cold reviewers rendered designs, the same rubric and both benchmark tests with source evidence. Compare each design with the references. In `comparison.md` save scores, objections, mapping and reasons. Choose the strongest design that passes both tests. If none qualifies or reviewers find a blocking weakness, use `reject_all`. Rework the designs within budget, refresh status and repeat blind comparison with the new digest. If blocked, report the unresolved gap. Never lower the bar to force a winner.
6. Implement the winner in the target. The UI engineer compares the selected concept with a refinement at matching viewport widths. Vary one meaningful detail such as type size, navigation grouping or the prominence of proof. Keep the stronger treatment and record the observable difference. The motion engineer shows the task, handoff and outcome in a demo that remains understandable with motion off. Preserve unrelated edits and working links. Cite primary evidence, run commands, record a genuine product demo, verify GitHub markdown and render at 390px and 1440px in light and dark mode. Use the frontend craft gate when available. Label local previews honestly. Save `final/README.md`, `final/verification.md` and `final/{light,dark}-{390,1440}.png`.
7. Independent acceptance. Dispatch separate cold visual, first-time reader, skeptical developer and technical evidence reviews. Store actual reports in `final/{visual,recall,skeptic,evidence}.md`. For the 20 visual points assess distinctiveness, hierarchy, consistency across the whole page and readability against the reference. Have the cold visual reviewer inspect renders alongside the external references. Identify the primary action, find the promised resources and name the visible product demonstration on both screens. Rate product and visual criteria separately. For team products require the reviewer to name the sender, handoff and recipient in product evidence. When cross-project learning is claimed, also name the change on the next task. Mark product below if any required part is missing. A roster or one person reappearing on two projects cannot establish a handoff. A missing required user path, illegible evidence or a missing handoff required by the brief is below benchmark. Visual style alone cannot settle the judgment. Treat regressions on either benchmark test as blockers. For first impressions show the opening alone before asking what the product does, what distinguishes it and what to try. A simulated review is never a measured five-second human test. Label human and simulated results separately. Do not send anything to external participants without authorization.
8. In `final/scorecard.yaml` record `winner` (A/B/C), `review_digest` from the review action, `blocking_findings` (list), `recall_source` (human or simulated), `recall_pass` (boolean), and integer points under `scores` using these maxima: value 20, visual 20, demo 20, differentiation 15, comprehension 10, evidence 10, mobile 5. Base points on independent reports. Fix and re-review below 90/100, failed recall, unsupported claims or open blockers. If evidence is unavailable report incomplete verification. Never self-certify, invent agent runs, or treat file checks as proof of quality.
9. Return the winning rationale, alternatives, previews, evidence, remaining limitations and verified outcomes. For a verified user correction identify what was missed, whether it concerned staffing, skill, workflow or evaluation, and how to test the next attempt. Record this with `porg evolve outcome --result fail --summary "..." --tags topic:readme` in the project and leave it pending for review. Include README in future relevant task prompts and check for recurrence before delivery. Do not publish, push or merge without authorization.

**Evidence format**

Start `comparisons.md` with YAML front matter like this. Replace all examples with actual observations. Put the full research notes after the closing delimiter.

```yaml
---
search: "Which tools show an approval decision end to end?"
product:
  url: https://example.org/product
  observation: "The demo names the reviewer who stopped a release."
  decision: "Show the objection and the patch returned to the reviewer."
  criterion: "Can a reader identify who stopped the change and why?"
visual:
  url: https://example.org/design
  observation: "A status symbol recurs in the illustration and the output."
  decision: "Repeat the approval mark beside the confirmed action."
  criterion: "Can a reader trace the same decision across the page without relying on color?"
---
```

Start `positioning.md` with YAML front matter such as the following. Choose real targets for this repository. Include at least the first action. Use inline Markdown links or HTML anchors before the first `##` or `<h2>` section. Verify visibility and click each link in the rendered page.

```yaml
---
opening_links: ["#quickstart", "docs/report.md"]
---
```

Start `comparison.md` with the following fields. Copy `comparison_digest` from the current blind comparison action. Use the original concept letter after unblinding. Either failed check or `reject_all` returns the team to concepts even with a perfect score. The final scorecard must match the winner.

```yaml
---
comparison_digest: "<from status --next --json>"
winner: reject_all
product:
  passed: true
  evidence: "B shows the reviewer and failing check in the first example."
visual:
  passed: false
  evidence: "All three switch from symbols to color-only labels in the demo."
---
```

Start `final/verification.md` with YAML front matter documenting an actual iteration against the selected desktop and mobile concept renders. Include the real demo, links and command results below the metadata.

```yaml
---
iteration: "At 390px five equal buttons left one isolated. A separate text row for references kept the main action visible."
---
```

Start the independent `final/visual.md` with these fields. Use the current review digest from status. Rate each dimension `below`, `meets` or `exceeds` with concrete observations. Any `below` requires revision even at 100/100. Recheck the new renders after a change.

```yaml
---
review_digest: "<from status --next --json>"
product:
  rating: meets
  evidence: "The objection and revised patch are visible together."
visual:
  rating: below
  evidence: "At 390px the approval mark disappears from the demo."
---
```

## CLI reference

```bash
# 0. Install & register skill
uv tool install git+https://github.com/shangliy/persona-org.git && porg install codex
# Choose hosts explicitly, e.g. porg install claude gemini, or use porg install all.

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

# Plan without changing profiles. Use approved sources only for --mine-memory.
porg people build-team "Improve the CLI" --plan-only --json
# Chat sends role context to the chosen provider. Check consent and budget first.
porg chat --once "@architect Summarize the plan"
# Only send a handoff to a receiver that explicitly accepts the source project.
porg handoff --to ../review --slot inbox --ticket-id report-1 --message "Tests passed"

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
# REQUEST_DECISION_EVIDENCE keeps the original run open. Return the validation errors
# to the original veto holder. Require a reason, concrete fixes and verified_defects
# with requirement, counterexample, slot and literal quote. Respect BUDGET_LIMIT.
# Review each historical MISSING rejection individually. Never infer human consent.

# 5. `porg people`: Talent pool, FTS5 memory, Skills & portable bundles
porg people init-starters                        # seed 3 starter People + 2 Markdown Skills
porg people list                                 # list global & local People
porg people skills                               # discover skills across project & host dirs
porg people create rev_sec --persona blind_reviewer --name "Security Auditor" --skill cold-diff-audit
porg people equip rev_sec cold-diff-audit
porg people assign blind_reviewer rev_sec
porg people evolve rev_sec --card CARD_ID       # preview a single withdrawal, add --apply to confirm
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
