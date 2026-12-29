# Installing & Setting Up `persona-org` (`porg`)

This file is an **idempotent, agent-executable runbook**. Give it directly to your coding agent (Claude Code, Cursor, Codex, Antigravity) or follow the steps yourself. Every step has a **Skip if** guard so re-running is safe.

> **Mental model:** Keep using your existing coding agent or orchestrator to write code. `persona-org` adds **physically isolated blind critics**, **deterministic `Gate(...)` verification**, **hard USD budget caps**, and **auto-triggered `GrowthDirector` memory** so AI reviewers stop rubber-stamping their own diffs.

---

## Step 1: Install `porg` CLI

**Skip if:** `command -v porg >/dev/null 2>&1` succeeds and `porg schema list` prints schemas.

Prefer `uv tool install` (isolated global CLI) or `pip`:

```bash
uv tool install git+https://github.com/shangliy/persona-org.git
# Fallback if uv is not installed:
# python3 -m pip install --user git+https://github.com/shangliy/persona-org.git
```

Verify installation:

```bash
porg schema list
```

---

## Step 2: Register Agent Skill & Seed Starter People

**Skip if:** `porg people list --json` already lists `rev_code`, `eng_dev`, and `prof_paper` AND the bundled `persona-org/SKILL.md` is already installed for your host.

```bash
porg mcp --setup-all-hosts     # installs SKILL.md to Antigravity (~/.agents), Claude Code (~/.claude), and Codex (~/.codex)
porg people init-starters
```

*(Using **Cursor**? Install the standalone Cursor rule via `tryouts/README.md` or copy the skill explicitly with `porg mcp --setup-dest .cursor/rules/persona-org.mdc`.)*

This seeds 3 sanitized starter People (`rev_code` blind diff reviewer, `eng_dev` engineer, `prof_paper` academic blind referee) and 2 pure-Markdown Skills (`cold-diff-audit`, `paper-blind-audit`) into `~/.persona-org/`.

---

## Step 3: Inspect the Target Repository

Before creating a workspace, inspect the user's current repository to infer a **real deterministic `Gate(...)` command** (do not guess `pytest -q` if the repo uses Go, Node, Rust, or `make`):

1. Check build/test files (`pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml`, `Makefile`).
2. Inspect the last 10 commits (`git log -n 10 --oneline`) to see the repo's verification style and failure patterns.
3. Run `porg status --doctor` to verify which cloud API keys or local CLIs (`claude-cli`, `codex-cli`, `gemini-cli`) are available.

---

## Step 4: Synthesize a Repo-Tailored Organization (`org.py`) at Repo Root

**Skip if:** `./org.py` and `./PROJECT.yaml` already exist and pass `porg --workspace . validate`.

Because `Gate("verify_gate", cmd="<TEST_CMD>", cwd=".")` executes strictly inside the workspace root (fail-closed against `..` directory traversal), compile `org.py` at the **repository root (`.`)** so `verify_gate` runs your repo's real test suite directly:

1. Inspect live DSL rules first (never guess field names):
   ```bash
   porg schema org-dsl
   ```
2. Synthesize and compile a workspace at `.` (replace `<TEST_CMD>` in the generated `org.py` with the command discovered in Step 3, e.g., `pytest -q`, `go test ./...`, or `npm test`):
   ```bash
   porg new "Review and harden changes in this repository" \
     --synth \
     --domain coding-software \
     --dest .
   ```
3. Open `./org.py` and confirm `Gate("verify_gate", cmd="<TEST_CMD>", cwd=".", ...)` uses the repo's actual test command. If you edited `org.py`, recompile cleanly:
   ```bash
   porg new --from ./org.py --dest . --force
   ```
4. Review the acceptance criteria in `PROJECT.yaml` with the user, then activate the goal cleanly:
   ```bash
   porg --workspace . project activate --yes
   ```
5. Optionally add runtime state (`.team/`, `BOARD.md`, `changes.diff`, `gate_report.json`, `solver_notes.md`) to `.gitignore` while keeping `org.py` tracked.

---

## Step 5: Verify & Run Your First Cold Blind Audit

1. Verify contracts and provider readiness:
   ```bash
   porg --workspace . status --doctor
   ```
2. Launch either:
   - **Interactive 4-Stage Mission Studio + Live Dashboard (recommended for first run):**
     ```bash
     porg up --dir . --web
     ```
   - **Headless / CI Gate + Loop with Tiered Safe Auto-Evolution:**
     ```bash
     porg --workspace . run --gate verify_gate
     porg --workspace . run --loop --rounds 2 --auto-approve-safe
     ```
   - **Interactive Subagent Bridge (zero extra API keys inside Claude Code / Antigravity / Cursor):**
     ```bash
     porg --workspace . status --next --json
     ```
     Run `porg schema ingest` to see the exact JSON response schema before calling `porg ingest`.

---

## Step 6: Optional — Enable Auto-Triggered Self-Evolution Hooks

**Skip if:** the user does not want Git or GitHub Actions hooks installed in this repository.

```bash
porg evolve install-hooks --target all
```

- Installs a non-destructive POSIX subshell block in `.git/hooks/post-merge` (runs `porg evolve watch --root <repo> --once --auto-approve-safe` — applies low-risk `person_card` lessons only; `skill_graduate` and `org_mutation` remain HITL).
- Installs a least-privilege (`contents: read`) `.github/workflows/persona-org-evolve.yml` daily Evolution Audit workflow.

---

## Done Check

Summarize for the user in 3 lines:
1. Where `porg` and the starter People were installed.
2. The detected `<TEST_CMD>` embedded in `./org.py`.
3. The exact next command to launch (`porg up --dir . --web` or `porg --workspace . run --gate verify_gate`).
