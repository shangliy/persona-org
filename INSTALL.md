# Install persona-org

## One-command install

Choose your coding CLI. Run one line in a shell with Git, [uv](https://docs.astral.sh/uv/getting-started/installation/) and the [uv tool directory](https://docs.astral.sh/uv/concepts/tools/#the-tool-bin-directory) on your PATH. Python 3.10 or later is required. The commands install `porg` and its skills for your user account. Install the coding CLI itself separately.

**Codex**

```sh
uv tool install git+https://github.com/shangliy/persona-org.git && porg install codex
```

**Claude Code**

```sh
uv tool install git+https://github.com/shangliy/persona-org.git && porg install claude
```

**Gemini CLI**

```sh
uv tool install git+https://github.com/shangliy/persona-org.git && porg install gemini
```

**Cursor**

```sh
uv tool install git+https://github.com/shangliy/persona-org.git && porg install cursor
```

**OpenCode**

```sh
uv tool install git+https://github.com/shangliy/persona-org.git && porg install opencode
```

**Antigravity**

```sh
uv tool install git+https://github.com/shangliy/persona-org.git && porg install antigravity
```

**All six**

```sh
uv tool install git+https://github.com/shangliy/persona-org.git && porg install all
```

From a local checkout, use `uv tool install . && porg install codex`. If `porg` is already installed, use `porg install codex claude` to add just those targets. Run `uv tool update-shell` and reopen your terminal if your shell cannot find `porg`.

Each target gets the `porg` shortcut, `persona-org` guide and `forge-person` skill. All share the same starter pool. No model calls, API keys or MCP configuration are required for setup.

| CLI | Default user skill directory |
| --- | --- |
| [Codex](https://developers.openai.com/codex/skills/) | `$HOME/.agents/skills/` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `$HOME/.claude/skills/` |
| [Gemini CLI](https://geminicli.com/docs/cli/skills/) | `$HOME/.gemini/skills/` |
| Cursor | `$HOME/.cursor/skills/` |
| [OpenCode](https://opencode.ai/docs/skills/) | `$HOME/.config/opencode/skills/` |
| [Antigravity](https://antigravity.google/docs/skills/) | `$HOME/.gemini/config/skills/` |

Some hosts also read the shared `$HOME/.agents/skills/` directory. Selecting a target controls where files are written. Other agents may discover shared skills.

**Verify the installation.** Run `porg schema list` and `porg people list --json`. Start a new agent session and ask it to use the `porg` skill to plan a README redesign. In Codex, type `$porg` followed by your goal. In Claude Code, use `/porg` followed by your goal.

**Repeat or update.** Repeating an install skips identical files and preserves existing starter profiles. If a skill differs, review and back it up first. Use `porg install codex --force` to replace the three bundled skill files in that target. This flag leaves your People alone. The legacy `porg mcp --setup-all-hosts` still targets its original three directories.

## Manual setup

**Skip if:** You completed the one-command install and verified the skills and profiles above. Continue with Step 3 to set up a project.

### Step 1. Install the CLI

```sh
python3 -m pip install --user git+https://github.com/shangliy/persona-org.git
porg schema list
```

### Step 2. Add hosts or just the starter pool

Use `porg install codex` or substitute any host above. For a headless setup, run `porg people init-starters` alone. The starter pool contains `rev_code`, `eng_dev` and `prof_paper` plus the `cold-diff-audit` and `paper-blind-audit` skills under `$HOME/.persona-org/` by default. Set `PERSONA_ORG_HOME` to change the pool location.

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
