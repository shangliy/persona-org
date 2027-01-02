# Integrations: Using `persona-org` as Your Blind Quality Gate

Keep your favorite coding agent or parallel orchestrator for **throughput**. Plug `persona-org` in at the verification boundary so **no AI agent grades its own homework**.

---

## 1. Using `persona-org` Inside [Noodle](https://github.com/poteto/noodle) as a Physically Blind Quality Gate

Noodle excels at parallel git-worktree execution (`execute -> quality -> reflect`), while its built-in `quality` skill relies on prompt conventions. You can upgrade Noodle's `quality` stage with `persona-org`'s **physically isolated blind critic + deterministic `Gate(...)`** in 3 steps:

1. Install `porg` and seed starter People once (`porg people init-starters`).
2. Compile a repo-root `org.py` (`porg new "Audit changes" --synth --domain coding-software --dest . && porg --workspace . project activate --yes`) with `Gate("verify_gate", cmd="go test ./...", cwd=".")` (or `pytest -q` / `pnpm test`). Because `Gate` executes strictly inside the workspace root, placing `org.py` at the repo root lets `verify_gate` run directly inside each Noodle worktree checkout.
3. In `.agents/skills/quality/SKILL.md`, capture the diff into the synthesized `changes.diff` slot and run `porg` inside the cook's worktree before emitting `stage_message`:

```bash
# Deterministic gate + physically isolated cold blind audit (different model family)
git diff main > changes.diff
porg --workspace . run --gate verify_gate --json
porg --workspace . run --loop --rounds 1 \
  --provider-map blind_reviewer=anthropic,architect=openai \
  --auto-approve-safe --json
```

- If `verify_gate` fails or `blind_reviewer` raises a P0/P1 anchored finding, emit a blocking `stage_message` so Noodle parks the order instead of merging.
- When real production/PR outcomes arrive later, feed them back with `porg --workspace . evolve outcome --result fail --summary "..." --missed "..." --auto-approve-safe` so `rev_code` evolves across repos under `GrowthDirector`'s Anti-Goodhart objective-signal gate.

---

## 2. Claude Code, Cursor, Codex & Antigravity

### Zero-Install 10-Second Drop-In
See [`tryouts/README.md`](../tryouts/README.md) for 1-line `curl` commands that install `rev_code` (read-only blind diff reviewer) or `prof_paper` (academic blind referee) directly into `.claude/agents/`, `.cursor/rules/`, or repo-local `.agents/skills/`.

### Full Skill + MCP Server Integration
```bash
uv tool install git+https://github.com/shangliy/persona-org.git
porg install codex claude
```

See the [one-command installers](../INSTALL.md#one-command-install) for other hosts. MCP registration is optional. For clients that accept JSON, add this stdio server.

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

Exposes 9 MCP tools: `persona_validate`, `persona_list_providers`, `persona_status`, `persona_next`, `persona_bundle`, `persona_run`, `persona_ingest`, `persona_decide`, and `persona_memory`.

Coding agents can query live contracts anytime without guessing:
```bash
porg schema list        # org-dsl | ingest | persona | project | board | growth
porg schema ingest      # exact verdict & required_fields contracts
```

---

## 3. Git Hooks & GitHub Actions (Auto-Evolution Audit)

Install both non-destructive local `.git/hooks/post-merge` and least-privilege (`permissions: contents: read`) `.github/workflows/persona-org-evolve.yml` in one command:

```bash
porg evolve install-hooks --target all
```

- **Local `post-merge`**: runs inside an isolated POSIX subshell (`porg evolve watch --root <repo> --once --auto-approve-safe`), applying low-risk `person_card` memory updates while keeping `skill_graduate` and `org_mutation` pending for human approval.
- **GitHub Actions**: runs daily read-only trace sweeps, writes the Markdown Proof-of-Growth report to `$GITHUB_STEP_SUMMARY`, and uploads JSON audit artifacts via `actions/upload-artifact@v4`.

---

## 4. Tamper-Evident Audit Receipts & Portable Agent Cards (ERC-8434 / 8338 / 8414 / 8471)

For enterprise audit trails, bounty payouts, or cross-network agent collaboration, `persona-org` ships zero-dependency, offline-verifiable cryptographic envelopes backed by SHA-256 Merkle roots and a fail-closed privacy firewall:

```bash
# Export & offline-verify a portable Agent Identity Card (ERC-8434 AID + ERC-8338 dual-hash skills + ERC-8419 KYA)
porg people export rev_code --to erc8434 --out rev_code.erc8434.json
porg people verify rev_code.erc8434.json

# Generate & verify a tamper-evident Task Completion & Dispute Receipt (ERC-8414 + ERC-8471 + ERC-8548 ledger)
porg --workspace ./my-mission evolve receipt --task-id pr-42 --out receipt.json
porg evolve receipt --verify receipt.json
```
