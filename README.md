# persona-org

**Build an AI team you can bring to your next project.** The `porg` CLI matches reviewers by skill. Choose which lessons follow them across repos and inspect each prompt before it goes to a model.

![Mira, a blind reviewer, carries an approved lesson from Atlas into Orbit’s README review. It stays out of the cache review.](docs/figures/mira.svg)

[Demo](#see-what-mira-remembers) · [Review a patch](#review-a-patch-in-your-own-repo) · [Team](#plan-a-larger-team) · [Replay](https://shangliy.github.io/persona-org/)

## See what Mira remembers

Mira reviews two projects. Atlas missed an install step. You approve a reminder for future README reviews. See why it reaches Orbit’s README review and stays out of four others.

From the root of this checkout, run the [example](examples/review_memory.py) in a Python 3.10+ virtual environment. No API key required.

```sh
python -m pip install -e .
python examples/review_memory.py
```

The script creates two temporary projects and checks five prompts. It approves and withdraws a sample lesson in a disposable pool. No model runs.

| Review | Lesson | In prompt |
| --- | --- | --- |
| Orbit README | Pending | No |
| Orbit README | Approved | **Yes** |
| Orbit cache | Approved | No |
| Atlas README | Approved | No |
| Orbit README | Withdrawn | No |

The lesson carries the tag `topic:readme`, so a cache review skips it. Blind review also excludes cards from the project under review. That keeps Atlas’s own correction out of its blind review.

## Review a patch in your own repo

A **Persona** is a role, such as a blind reviewer. A **Person** is the teammate assigned to it. Two reviewers can fill the same role with different skills and different lessons.

From a Git repo with staged changes, seed the starter profiles and pick a fresh sibling directory for the review.

```bash
porg people init-starters
porg start "Review staged changes" \
  --template software-dev \
  --auto-staff --dest ../patch-review
git diff --cached > ../patch-review/changes.diff
```

On a clean install, look for `rev_code` as the blind reviewer. The plan lists gaps for other roles. For this single review, add the expected behavior to `../patch-review/SPEC.md` and prepare the reviewer’s prompt.

```bash
porg --workspace ../patch-review \
  bundle --task blind_review \
  --prompt "Review the staged patch"
```

Open the returned `prompt_path`. Check the spec and diff for sensitive material before sharing. Give **only that prompt** to a fresh reviewer with no repository or chat access. Save its JSON reply as `../response.json`. Substitute the returned `run_id` and your reviewer’s model family below.

```bash
porg --workspace ../patch-review \
  ingest --run-id RUN_ID \
  --response ../response.json \
  --model-family MODEL_FAMILY
```

In a sample review, the spec said “Discount is a percentage of price.” The patch returned `price - percent`. The reviewer requested changes and gave a counterexample. A 10% discount on 200 should return 180, but the patch returned 190. The CLI prepared the prompt and recorded the verdict. The reviewer supplied the reasoning.

## Plan a larger team

For a bigger job, try a README redesign. Inspect the proposed names, skills, deliverables and budget before dispatch.

```bash
porg start "Improve the README" \
  --auto-staff --dest ../review
porg --workspace ../review \
  status --next --json
```

With just the starter profiles, you get `eng_dev` for implementation and `rev_code` for blind review. Other roles, including art direction, appear as gaps. Planning makes no model calls.

<details>
<summary>Bring in specialists from a shared pool</summary>

If your team maintains a Git repository of People, pass its trusted local path or an HTTPS URL you can access. This example assumes a sibling checkout called `persona-pool`.

```bash
porg start "Improve the README" \
  --auto-staff --dest ../review \
  --sync-pool ../persona-pool
```

Missing profiles and their bundled skills are imported into your local pool. Existing profiles and assignments stay in place. The default branch supplies new candidates. Other branches appear for inspection only when they add People or blueprints. Check `team_plan.pool_sync` with `--json` for rejected profiles. Set `PORG_POOL_REPO` to reuse a trusted source on future runs.

</details>

<details>
<summary>Use the shortcut in a coding agent</summary>

Run `porg mcp --setup-all-hosts` to install the bundled skills in supported hosts. In Codex, try the following prompt.

```text
$porg Improve the README and test the first-run experience.
```

The host coordinates product discovery, research, positioning, three independent designs, anonymous comparison, implementation and final review. Ask to see the evidence behind the scores.

[Host setup](INSTALL.md) · [Try the standalone prompts without Python](tryouts/README.md)

</details>

## What goes into a blind review?

Give the reviewer the patch and the inputs allowed by the project, such as the spec or a test report. Keep the builder’s private reasoning out of the review prompt. A `Gate` can run a command such as `pytest -q` and record the result. You can reserve the merge decision for a human.

[Watch the browser replay](https://shangliy.github.io/persona-org/) or run `porg up --replay` locally. This walkthrough compares shared and isolated review of the same patch using a built-in scenario.

<details>
<summary>Preview Replay Studio</summary>

[![Side-by-side review with shared and isolated context](docs/figures/replay.png)](https://shangliy.github.io/persona-org/)

</details>

[Review flow](docs/figures/review-flow.svg) · [Architecture](docs/figures/fig1_architecture.svg) · [Examples](examples/showcase/) · [Noodle, MCP and CI](docs/INTEGRATIONS.md)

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
    advisor.verdict(reads=[patch_slot, gate_report, "decisions"]),
])
```

</details>

## What the benchmark showed

In a small [SWE-bench Verified study](docs/TECHNICAL_REPORT.md), shared-context reviewers approved a faulty patch in five of seven review turns. **All three configurations solved 4 of 6 held-out tasks.** The study predates native test gates.

| Measure | Single agent | Shared context | Blind review |
| --- | ---: | ---: | ---: |
| Held-out turns approving a faulty patch | — | 71.4% (5/7) | 0% reported¹ |
| Verified reproductions, evaluated opportunities | 0/2 | 0/2 | 7/7 |
| Tasks solved on first attempt | 4/6 | 4/6 | 4/6 |

¹ The study did not archive a separate held-out turn count for blind review. The reported 14 executable bugs came from all 10 tasks, including four development tasks. See the [report source](docs/arxiv/main.tex) for details.

## CLI reference

Run `porg templates` to explore software, research, marketing, content and benchmarking teams. Use `porg evolve` to turn a real outcome into a proposal you can inspect.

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
<summary>Inspect and withdraw a lesson</summary>

Record a real correction in the project where it happened. For example, if a README left out installation instructions, tag the correction so it only matches prompts mentioning README.

```bash
porg evolve outcome --result fail --summary "README skipped the install step." --tags topic:readme
porg evolve growth --status pending
```

Check the target Person, text and any proposed eviction. Replace the placeholders with IDs from your own output. Approval makes the card eligible for retrieval. Run the last command only if you want to withdraw it.

```bash
porg evolve growth --approve PROPOSAL_ID
porg people evolve PERSON_ID --card CARD_ID
porg people evolve PERSON_ID --card CARD_ID --apply
```

Topic matching uses literal text. Untagged cards retain the default utility-based fallback. Withdrawing a card leaves previously generated prompts and exported copies intact.

</details>

<details>
<summary><strong>Providers and development setup</strong></summary>

The core package depends on PyYAML. Live runs require a configured provider or host.

| Provider | Configuration | Normalized Family |
| :--- | :--- | :--- |
| `openai` / `deepseek` / `openrouter` / `groq` / `together` / `siliconflow` | Corresponding `*_API_KEY` env var (or `providers.yaml`) | `openai` / `deepseek` / inferred |
| `anthropic` / `gemini` | `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` | `anthropic` / `google` |
| `claude-cli` / `codex-cli` / `gemini-cli` | Local CLI binary on `PATH` (auto-sandboxed for blind roles) | `anthropic` / `openai` / `google` |
| `ollama` / `vllm` / `litellm` / `subagent` / `dry-run` | Local endpoint, `pip install ".[litellm]"`, or built-in bridge | inferred / `subagent` / `dry-run` |

```bash
# Develop from source
python3 -m pip install -e ".[dev]"
python3 -m pytest -q
```

</details>

[MIT license](LICENSE) · [Installation](INSTALL.md) · [Integration guide](docs/INTEGRATIONS.md)

<details>
<summary>Optional specialist packs and private setup</summary>

`persona-org` core runtime, AST compiler, deterministic `Gate(...)`, and 3 starter personas are **100% MIT open source**. If you want specialist squads (multi-persona `.person.tar.gz` bundles + standalone `.claude/agents/*.md`, `.cursor/rules/*.mdc`, `SKILL.md`, `org.py` blueprints, and offline `ERC-8434/8338` verification receipts):

- **Academic Paper Defense Squad Pro** (`$29` early access / `$49` regular): 4 calibrated research personas (Blind PC Referee, Claim-to-Evidence Auditor, Novelty Scout, First-Time Reader Critic) + `paper-defense.org.py` blueprint.
- **Staff PR & Security Audit Squad Pro** (`$29` early access / `$49` regular): 4 calibrated engineering & security personas (`execution_proven` repro-required critics) + `pr-security-audit.org.py` blueprint.
- **Done-For-You Private Team Setup** (`$999` / team): custom `org.py`, deterministic CI gates, and local `GrowthDirector` setup in your private repo.

Want early access or a free live blind audit on 1 active PR / manuscript draft? [Open a request issue](https://github.com/shangliy/persona-org/issues/new?title=Pro%20Squad%20Pack%20%2F%20Free%20Live%20Blind%20Audit) *(direct Polar.sh / Gumroad checkout links will be posted here as soon as the storefront goes live)*.

</details>
