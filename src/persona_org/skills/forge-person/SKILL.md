---
name: forge-person
description: Forge strong, domain-specialized `persona-org` (`porg`) People by combining vetted external Agent Skills (with mandatory supply-chain security auditing) and distilled practice cards mined from real local git history, debugging traces, post-mortems, and rules. Use when building a new global Person or multi-agent team (e.g., Software Dev, GTM, Content, Research, Security, Infra) or upgrading existing People from real project lessons.
---

# `forge-person`: Building Strong, Battle-Tested `porg` People

A strong `porg` Person is **never** a bloated generic system prompt. It is a tightly scoped composition of:
1. **Audited External Skills (`How`)** — proven procedural SOPs installed as pure Markdown into `~/.persona-org/skills/`.
2. **Distilled Local Battle-Scar Cards (`What NOT to repeat`)** — 5–6 concise (`< 900` bytes each), Answer-Guard-clean FTS5 memory cards mined directly from this machine's real past modifications, bugs, and reviews.
3. **Role-Segregated Isolation (`Boundaries`)** — Advisor/Architect vs Builder/Executor vs Cold Blind Critic each receive distinct skills and cards so critics never inherit builder bias or context bloat.
4. **Live Calibration Loop (`Evolution`)** — `feedback` → `evolve` → `graduate` after real tasks.

---

## 5-Phase Forge Protocol

### Phase 1: Role Architecture & Anti-Bloat Contract
Before searching or creating anything, define the minimal role set (typically 3 orthogonal roles):
- **Advisor / Architect** (`architect`, `professor`, `brand_strategist`, `creative_director`): spec, interfaces, triage, anti-anchoring. Equip 3–4 planning/design skills; delegate mechanical execution to Builder + `Gate(...)`.
- **Builder / Executor** (`engineer`, `phd_student`, `gtm_operator`, `creator_writer`): TDD, debugging, implementation, verification, visual QA. Equip 4–6 execution/verification skills.
- **Cold Blind Critic** (`blind_reviewer`, `reviewer`, `skeptical_buyer`, `cold_audience`): **intentionally lean** (max 2–3 audit/rubric skills), zero author-context leakage, `evidence_anchor_required` + runnable counterexamples.

### Phase 2: External Skill Discovery + Mandatory Supply-Chain Audit
Search the open Agent Skills ecosystem (`skills.sh`, `npx skills find <query>`, or high-reputation GitHub repos such as `obra/superpowers`, `addyosmani/agent-skills`, `vercel-labs/agent-skills`, `anthropics/skills`):
1. **Vet provenance first**: prefer official or high-star repositories (`>= 100` stars / established maintainers). Never install unverified lookalike skills blindly (supply-chain campaigns like *LeaderboardCoup* target skill registries).
2. **Clone to a scratch directory and audit before installing**:
   - Inspect the file tree and reject unexpected binaries/executables (`.sh`, `.cjs`, `.py`, `.exe`) unless explicitly reviewed line-by-line.
   - Scan all Markdown for suspicious commands (`curl`, `wget`, `base64`, `eval(`, `chmod +x`, `~/.ssh`, prompt-injection strings like `ignore previous`).
   - Verify valid YAML frontmatter (`name:` and `description:`) compatible with `porg people skills`.
3. **Install pure Markdown + pin provenance**:
   - Copy ONLY audited `*.md` files into `~/.persona-org/skills/<skill-name>/`.
   - Write `~/.persona-org/skills/<skill-name>/PROVENANCE.txt` recording the exact repo URL, git commit hash, and audit status.

### Phase 3: Mine Local Engineering / Research Modification History
Never invent generic platitudes for `cards/*.md`. Extract concrete failure modes and verified rules from real local sources on this machine:
- `git log` / recent refactor diffs & bugfix commits in active repos
- Post-mortems & empirical reports (`PROOF_REPORT.md`, `OVERNIGHT_REPORT.md`, `.team/decisions.jsonl`, `negative_registry.jsonl`)
- Existing user guardrails / project rules (`GEMINI.md`, global rules, pre-submit gates)
- Graduated or local skills from prior sandboxes (`projects/*/.porg_home/skills/`)

**Card Quality Rubric (Gold Standard):**
- **5–6 cards per Person**, each **1 concise paragraph (~300–900 bytes)**, `--general` enabled.
- Split cleanly by `kind`: `lesson` (repeatable winning workflow) vs `anti_pattern` (concrete failure scar to block).
- Always attach `--tags`, `--sources` (exact incident/report ID), and `--project-origin`.
- Must pass `porg`'s built-in **Answer-Guard** (no task-specific answer keys or benchmark leaks).
- Zero duplication across sibling cards: if a mechanic belongs in an equipped Skill or a deterministic `Gate(...)`, write a delegation card instead of re-explaining the Skill.

### Phase 4: Instantiate via `porg` CLI & Verify Auto-Recruitment
Create each Person through `porg` (so `PERSON.yaml`, card frontmatter, Answer-Guard, and SQLite FTS5 indexes are all verified):

```bash
porg people create <person_id> --persona <role> --scope global --force \
  --name "<Display Name>" \
  --trait "<Trait 1>" --trait "<Trait 2>" --trait "<Trait 3>" --trait "<Trait 4>" \
  --skill <skill_1> --skill <skill_2>

porg people learn <person_id> --id <card_id> --kind <lesson|anti_pattern> --general \
  --title "<Concise Title>" --tags "<t1,t2,t3>" \
  --sources "<incident-id>" --project-origin "<repo>" \
  --body "<Concrete, actionable rule grounded in real evidence.>"
```

Then run a **3-point Forge Verification Check**:
1. `porg people list` & `porg people show <person_id>` — confirm global scope, exact skill count, and `active_cards`.
2. `porg new "<realistic domain test idea>" --synth --dest /tmp/forge_smoke` — verify `org_synth` automatically recruits the newly forged global People with their Skills and compiles `org.py` cleanly with zero static errors (delete `/tmp/forge_smoke` afterward).
3. Confirm no temporary clones or scratch debris remain.

### Phase 5: Post-Project Calibration & Graduation Loop
After real projects run using the forged People:
```bash
porg people feedback <person_id> <card_id> --helpful      # or --unhelpful
porg people evolve <person_id> --stale-days 30 --apply    # decay/merge low-utility cards
porg people graduate <person_id> --to-skill <new-skill>   # promote proven cards into shared SKILL.md
```
