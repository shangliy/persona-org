# `persona-org` (`porg`)

**Stop AI reviewers from grading their own homework.**

> **[▶ Launch Live Interactive Replay (Zero Install, Zero API Key)](https://shangliy.github.io/persona-org/)** · **[⚡ 10-Second Claude / Cursor Tryout](tryouts/README.md)** · **[📦 Pro Squad Packs](#pro-squad-packs)**

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](pyproject.toml)
[![Core Deps: PyYAML Only](https://img.shields.io/badge/core%20deps-PyYAML%20only-brightgreen.svg)](pyproject.toml)
[![Version: 0.3.0](https://img.shields.io/badge/version-0.3.0-blue.svg)](pyproject.toml)

When multi-agent prompts share a chat thread, critics rubber-stamp broken diffs (**71.4% sycophancy rate** in our held-out SWE-bench Verified audit). `persona-org` compiles a ~25-line Python org (`org.py`, zero `exec()`) into **physically isolated blind critics, deterministic `Gate(...)` checks, hard USD budget caps, and an auto-triggered `GrowthDirector`** that evolves reusable `People` and `Skills` from real outcomes.

Keep using **Claude Code, Cursor, Codex, Antigravity, or [Noodle](docs/INTEGRATIONS.md)** to write code — plug `persona-org` in as your adversarial QA & calibrated specialist layer.

---

## Install in 60 Seconds (Agent-First)

Give this to your coding agent:

```text
Install persona-org and set up this project. Follow the instructions at https://raw.githubusercontent.com/shangliy/persona-org/main/INSTALL.md
```

Or install directly in your terminal (auto-seeds 3 sanitized starter People + 2 Markdown Skills on first run):

```bash
uv tool install git+https://github.com/shangliy/persona-org.git && porg mcp --setup-all-hosts
porg up --replay                               # Zero-API-key interactive Replay Studio (Shared-MA 71.4% vs persona-org 0%)
porg up                                        # 4-stage Mission Studio + Live Dashboard (with diff preview & HITL review)
porg up "Fix Django ORM bug" --yes --rounds 2  # non-interactive: staff -> compile -> verify -> run
```

**Want to try a blind reviewer in 10 seconds with zero Python install?** Grab a single-file drop-in via `curl` for Claude Code, Cursor, Codex, or Antigravity in [`tryouts/README.md`](tryouts/README.md).

---

## Proof & Interactive Demos

- **Zero-API-Key Visual Replay Studio:** Open the **[hosted web replay](https://shangliy.github.io/persona-org/)** or run `porg up --replay` locally (`--export replay.html` for standalone offline HTML) — watch side-by-side Shared-MA rubber-stamping vs AST-isolated blind critics + `execution_proven` repro commands + 3-arm blinded ablation.
- **4-Domain Runnable Showcase (Zero API Keys):** `python3 examples/showcase/run_showcase.py` — see [`examples/showcase/`](examples/showcase/) (Security PR Audit, Academic Paper Forensics, Anti-Slop GTM Copy, and Background Growth + Tamper-Evident Receipts).
- **Technical Report & arXiv LaTeX:** Read [`docs/TECHNICAL_REPORT.md`](docs/TECHNICAL_REPORT.md) or compile [`docs/arxiv/main.tex`](docs/arxiv/main.tex).
- **Integrations (Noodle Blind Gate, MCP, CI Hooks, Audit Receipts):** See [`docs/INTEGRATIONS.md`](docs/INTEGRATIONS.md).

### Empirical Verification on Official `SWE-bench Verified` (Held-Out, Zero-Leakage)

Evaluated across 10 verbatim hard tasks from `princeton-nlp/SWE-bench_Verified` (4 Dev + 6 strictly Held-Out Test tasks; ground-truth tests physically locked with `chmod 000`):

| Metric (Held-Out Test Split, N=6 hard repos) | Single-Agent | Shared-MA (No Isolation) | `persona-org` (Blind + People + Skills) |
| :--- | :---: | :---: | :---: |
| **Multi-Agent Sycophancy / Rubber-Stamp Rate** | N/A | **71.4% (5/7)** | **0.0%** (14 real executable bugs caught, 0% FP) |
| **Executable Repro Verification (Skill Transfer)** | 0/2 (0%) | 0/2 (0%) | **7/7 (100%)** via graduated `swe-verified-patching` skill |
| **Official SWE-bench Verified Resolve@1** | 4/6 (66.7%) | 4/6 (66.7%) | 4/6 (66.7%) *(both misses motivated native `Gate(...)` + `porg evolve`)* |

---

## Org-as-Code (`org.py`) + Native `Gate(...)` + Auto-Evolution

Express **People, isolated Slots, deterministic execution Gates, and Loops** in ~25 lines of safely AST-compiled Python (`org.py`, zero `exec()`/`eval()`):

```python
project = Project("Fix Django ORM annotation bug", domain="software-dev", budget_usd=15.0)

builder = Person.use("eng_dev",  Persona.engineer,       write=True, skills=["swe-verified-patching"])
critic  = Person.use("rev_code", Persona.blind_reviewer, blind=True, distinct_from=[builder], validators=["evidence_anchor_required", "execution_proven"])
advisor = Person.use("arch_kai", Persona.architect,      distinct_from=[builder])

patch_slot  = Slot("candidate_patch", "candidate.patch", write=[builder], read=[advisor, critic])
gate_report = Slot("gate_report",     "gate_report.json", read=[builder, advisor, critic], format="json")
solver_log  = Slot("solver_notes",    "solver_notes.md",  write=[builder], read=[advisor], blind_hidden=True)

verify_gate = Gate(
    "verify_gate",
    cmd="pytest -q",
    cwd=".",
    require_non_empty_diff=True,
    require_diff_changed_slot=patch_slot,
    output_slot=gate_report,
)

workflow = Loop(name="fix_cycle", max_rounds=3, human_gate=["APPROVE_MERGE"], steps=[
    builder.handoff(reads=[patch_slot], must_modify=[patch_slot, solver_log]),
    verify_gate.check(),
    critic.blind_review(reads=[patch_slot, gate_report]),
    advisor.evidence_rebuttal(reads=[patch_slot, gate_report, "decisions"], must_modify=[patch_slot]),
])
```

```bash
# 1. Auto-synthesize & compile a verified org.py (auto-embeds Gate(...) for software/RSI domains):
porg new "Fix Django ORM annotation bug" --synth --dest ./fix-orm

# 2. Run a deterministic gate or full loop (auto-reflects on finish; --auto-approve-safe applies Person cards only):
porg --workspace ./fix-orm run --gate verify_gate
porg --workspace ./fix-orm run --loop --rounds 2 --auto-approve-safe

# 3. Real-world outcomes, tiered safe auto-evolution & one-command Git/CI hooks:
porg --workspace ./fix-orm evolve outcome --result fail --summary "Missed token swap race" --missed "Missing lock" --auto-approve-safe
porg evolve growth --approve-safe                                      # apply Person memory cards; keep Skill/org upgrades for HITL
porg evolve install-hooks --target all                                 # non-destructive Git post-merge + GitHub Actions Evolution Audit
porg evolve watch --root ~/projects --interval 5 --auto-approve-safe   # always-on background GrowthDirector daemon
```

---

## v0.3 Eight-Verb CLI Surface

All legacy v0.1/v0.2 aliases remain 100% supported. Agents can inspect live JSON/DSL contracts anytime via `porg schema`.

| Command | Purpose | Examples |
| :--- | :--- | :--- |
| **`porg up`** | 4-stage Mission Studio, Live Dashboard & Zero-Key Replay Studio | `porg up --replay` · `porg up` · `porg up "Fix bug" --yes --web` |
| **`porg new`** | Synthesize, AST-compile, or decompile `org.py` → `PROJECT.yaml` + `TEAM.yaml` | `porg new "Fix bug" --synth` · `porg new --from org.py` |
| **`porg run`** | Run a workflow loop (with auto-reflection), single turn, **`Gate`**, or repro check | `porg run --loop --rounds 2 --auto-approve-safe` · `porg run --gate verify_gate` · `porg run --verify-findings critic.json` |
| **`porg status`** | Live Kanban (`--web`/`--watch`), deterministic `--next`, HITL `--inbox`/`--approve`, `--doctor` | `porg status --web` · `porg status --next --json` · `porg status --approve --all` |
| **`porg people`** | Reusable People (`person = new Persona()`), FTS5 utility memory, Skills & portable bundles | `porg people init-starters` · `porg people export rev_code --to claude` · `porg people pull ...` |
| **`porg evolve`** | Trace diagnosis, AST mutation, prose audit, blinded ablation, `GrowthDirector` & receipts | `porg evolve audit-prose` · `porg evolve ablate --results ...` · `porg evolve outcome ...` |
| **`porg schema`** | Self-describing live schemas for agents (`org-dsl`, `ingest`, `persona`, `project`, `board`, `growth`) | `porg schema list` · `porg schema ingest` · `porg schema org-dsl --json` |
| **`porg mcp`** | Zero-dep JSON-RPC 2.0 MCP stdio server & cross-host Agent Skill installer | `porg mcp` · `porg mcp --setup-all-hosts` |

---

## Core Engineering Guarantees

- **4-Layer Physical Blind Isolation:** Compile-time AST ACL checks, blackboard allowlist/anonymization (`redaction_map.json`), read-only empty-tmpdir CLI sandboxing (`claude --tools ""`, `codex --sandbox read-only`), and SHA-256 diff verification rejecting prose-only rebuttals (`ProseOnlyRebuttalError`).
- **Four-Layer Architecture (`Person = new Persona()`):** Separates immutable role contracts (`PERSONA.md`) from reusable individuals (`PERSON.yaml` + SQLite FTS5 utility memory + cross-project calibration + `Prune before Promote` eviction).
- **Anti-Goodhart Auto-Evolution:** `GrowthDirector` requires at least one objective signal (`OUTCOME`, `GATE`, `HUMAN_RESOLUTION`, or hard validator failure) before proposing cognitive cards, and isolates low-risk `person_card` updates from HITL-gated `skill_graduate` / `org_mutation` upgrades.
- **Hard Budgets & Zero-Secret Leakage:** Enforces hard USD/token/iteration limits in `.team/budget_ledger.jsonl`, rejects literal API keys in `PROJECT.yaml`, strips ungranted env vars per persona, and ships a fail-closed privacy firewall for bundle sharing and tamper-evident receipts.
- **Five Built-In Domains:** Software Dev (`software-dev`, `code-review`), Research Papers (`paper-iteration`, `research-team`), GTM & Brand (`gtm-brand`), Content Creation (`content-creator`), and RSI Benchmarks (`rsi-library-dev`). List all anytime: `porg templates`.

---

## Supported Providers & Development Setup

Core depends **only on `PyYAML`** (HTTP adapters and JSON-RPC 2.0 MCP server use Python stdlib):

| Provider | Configuration | Normalized Family |
| :--- | :--- | :--- |
| `openai` / `deepseek` / `openrouter` / `groq` / `together` / `siliconflow` | Corresponding `*_API_KEY` env var (or `providers.yaml`) | `openai` / `deepseek` / inferred |
| `anthropic` / `gemini` | `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` | `anthropic` / `google` |
| `claude-cli` / `codex-cli` / `gemini-cli` | Local CLI binary on `PATH` (auto-sandboxed for blind roles) | `anthropic` / `openai` / `google` |
| `ollama` / `vllm` / `litellm` / `subagent` / `dry-run` | Local endpoint, `pip install ".[litellm]"`, or built-in bridge | inferred / `subagent` / `dry-run` |

```bash
# Develop from source
git clone https://github.com/shangliy/persona-org.git && cd persona-org
pip install -e .
python3 -m pytest -q
```

---

## Pro Squad Packs

`persona-org` core runtime, AST compiler, deterministic `Gate(...)`, and 3 starter personas are **100% MIT open source**. If you want battle-tested specialist squads (multi-persona `.person.tar.gz` bundles + standalone `.claude/agents/*.md`, `.cursor/rules/*.mdc`, `SKILL.md`, `org.py` blueprints, and offline `ERC-8434/8338` verification receipts):

- **Academic Paper Defense Squad Pro** (`$29` early access / `$49` regular): 4 calibrated research personas (Blind PC Referee, Claim-to-Evidence Auditor, Novelty Scout, First-Time Reader Critic) + `paper-defense.org.py` blueprint.
- **Staff PR & Security Audit Squad Pro** (`$29` early access / `$49` regular): 4 calibrated engineering & security personas (`execution_proven` repro-required critics) + `pr-security-audit.org.py` blueprint.
- **Done-For-You Private Team Setup** (`$999` / team): custom `org.py`, deterministic CI gates, and local `GrowthDirector` setup in your private repo.

Want early access or a free live blind audit on 1 active PR / manuscript draft? [Open a request issue](https://github.com/shangliy/persona-org/issues/new?title=Pro%20Squad%20Pack%20%2F%20Free%20Live%20Blind%20Audit) *(direct Polar.sh / Gumroad checkout links will be posted here as soon as the storefront goes live)*.

