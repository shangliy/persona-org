![persona-org — Blind review for AI teams](docs/figures/persona-org.svg)

**[Replay](https://shangliy.github.io/persona-org/)** · [Install](INSTALL.md) · [Integrations](docs/INTEGRATIONS.md) · [Study](docs/TECHNICAL_REPORT.md)

**`porg`** is a CLI for building AI teams. Give reviewers the patch and test results while keeping the author’s reasoning private. Set a spending limit and decide which checks must pass before merge.

## Try it locally

Replay the same patch in two settings. One reviewer sees the author's chat, the other sees only the evidence. No API key required.

```bash
uv tool install git+https://github.com/shangliy/persona-org.git
porg up --replay
```

[Try without Python](tryouts/README.md) · [Set up Claude Code, Codex, Cursor or Antigravity](INSTALL.md)

<details>
<summary>Preview the side-by-side review</summary>

[![Replay Studio showing a shared-context review beside an isolated review](docs/figures/replay.png)](https://shangliy.github.io/persona-org/)

</details>

## Build your first team

From your repository, describe the goal and choose a fresh project directory outside the source tree.

```bash
porg start "Redesign the README" --auto-staff --dest ../docs-review
porg --workspace ../docs-review status --next --json
```

Review the proposed team, skills, gaps and budget before launch. Existing assignments stay in place. If a named primary assignee becomes unavailable, resolve that assignment before starting.

<details>
<summary>Connect a shared talent pool</summary>

To import missing People from a trusted Git repository before staffing, add `--sync-pool` to the planning command. To use the same source across projects, set `PORG_POOL_REPO` in your shell.

```bash
porg start "Redesign the README" --auto-staff --dest ../docs-review \
  --sync-pool https://github.com/shangliy/persona-pool.git
```

The default branch supplies new People and their bundled skills. Existing profiles stay intact. Profiles that fail bundle verification appear under `rejected`. Other branches appear as candidates only. Without a configured source, planning stays local.

For README design, the standard software team looks for art direction, responsive UI and independent visual review alongside positioning and readability. These are separate review routes. Assigning a reviewer does not run a review. Use `--json` to inspect `team_plan`.

</details>

<details>
<summary>Give your coding agent a goal instead</summary>

```bash
porg mcp --setup-all-hosts
porg people init-starters
```

Then try this prompt in Codex.

```text
$persona-org Improve the README and test the first-run experience.
```

</details>

## How blind review works

1. **Choose what to share.** A builder writes a patch and private notes to different slots. The reviewer can read only the allowed inputs.
2. **Run a check.** A `Gate` runs a command such as `pytest -q` and records the result.
3. **Review the evidence.** The critic inspects the patch and report in isolation. The team can require a changed diff before accepting a rebuttal and reserve merge approval for a human.

[Review flow](docs/figures/review-flow.svg) · [Architecture diagram](docs/figures/fig1_architecture.svg) · [Runnable examples](examples/showcase/) · [Noodle, MCP and CI integration](docs/INTEGRATIONS.md)

<details>
<summary><strong>Define a review loop in org.py</strong></summary>

The compiler reads a restricted Python syntax tree without executing the file. This example makes the builder’s notes invisible to the critic.

```python
project = Project("Fix Django ORM annotation bug", domain="software-dev", budget_usd=15.0)

builder = Person.use("eng_dev",  Persona.engineer,       write=True, skills=["swe-verified-patching"])
critic = Person.use(
    "rev_code", Persona.blind_reviewer, blind=True, distinct_from=[builder],
    validators=["evidence_anchor_required", "execution_proven"],
)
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

</details>

## What the benchmark showed

In a small [SWE-bench Verified study](docs/TECHNICAL_REPORT.md), the shared-context reviewers approved five faulty patches in seven review turns. **All three configurations solved 4 of 6 held-out tasks.** The study predates native test gates.

| Measure | Single agent | Shared context | Blind review |
| --- | ---: | ---: | ---: |
| Faulty patches approved, held-out review turns | — | 71.4% (5/7) | 0% reported¹ |
| Verified reproductions, evaluated opportunities | 0/2 | 0/2 | 7/7 |
| Tasks solved on first attempt | 4/6 | 4/6 | 4/6 |

¹ The study did not archive a separate held-out turn count for blind review. The reported 14 executable bugs came from all 10 tasks, including four development tasks. See the [report source](docs/arxiv/main.tex) for details.

## CLI reference

Run `porg templates` to explore software, research, marketing, content and benchmarking teams. A Persona defines the role. A Person carries skills and experience between projects. After a verified outcome, `porg evolve` can propose updates for review.

| Command | Use it to |
| --- | --- |
| `porg up` | Open the dashboard or run a replay with `--replay` |
| `porg new` | Compile an existing organization with `--from org.py` |
| `porg run` | Execute a gate, a step or a loop |
| `porg status` | Inspect the next step, review inbox or live board |
| `porg people` | List, equip, assign and share People |
| `porg evolve` | Review learning proposals and record outcomes |
| `porg schema` | Inspect contracts for projects, personas and results |
| `porg mcp` | Start the MCP server or register host skills |

<details>
<summary><strong>Workflow commands and learning from outcomes</strong></summary>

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

</details>

<details>
<summary><strong>Providers and development setup</strong></summary>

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
python3 -m pip install -e ".[dev]"
python3 -m pytest -q
```

</details>

[MIT license](LICENSE) · [Installation](INSTALL.md) · [Integration guide](docs/INTEGRATIONS.md)

## Pro Squad Packs

<details>
<summary>Optional specialist packs and private setup</summary>


`persona-org` core runtime, AST compiler, deterministic `Gate(...)`, and 3 starter personas are **100% MIT open source**. If you want specialist squads (multi-persona `.person.tar.gz` bundles + standalone `.claude/agents/*.md`, `.cursor/rules/*.mdc`, `SKILL.md`, `org.py` blueprints, and offline `ERC-8434/8338` verification receipts):

- **Academic Paper Defense Squad Pro** (`$29` early access / `$49` regular): 4 calibrated research personas (Blind PC Referee, Claim-to-Evidence Auditor, Novelty Scout, First-Time Reader Critic) + `paper-defense.org.py` blueprint.
- **Staff PR & Security Audit Squad Pro** (`$29` early access / `$49` regular): 4 calibrated engineering & security personas (`execution_proven` repro-required critics) + `pr-security-audit.org.py` blueprint.
- **Done-For-You Private Team Setup** (`$999` / team): custom `org.py`, deterministic CI gates, and local `GrowthDirector` setup in your private repo.

Want early access or a free live blind audit on 1 active PR / manuscript draft? [Open a request issue](https://github.com/shangliy/persona-org/issues/new?title=Pro%20Squad%20Pack%20%2F%20Free%20Live%20Blind%20Audit) *(direct Polar.sh / Gumroad checkout links will be posted here as soon as the storefront goes live)*.

</details>
