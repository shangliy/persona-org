# persona-org

**Reuse the same AI reviewer across repos. Choose which lessons follow them.** The `porg` CLI assembles a team from saved profiles and lets you inspect each prompt before a model sees it.

## What reaches Mira’s prompt?

Mira reviews two projects, Atlas and Orbit. The demo turns a missing install step in Atlas’s README into a reminder for future reviews.

Run the [offline demo](examples/review_memory.py) from the repo root in a Python 3.10+ virtual environment. No API key or model needed.

```sh
python -m pip install -e .
python examples/review_memory.py
```

Of five checks, **only Orbit’s README review prints `included`** after approval. Atlas prints `absent` because a blind review skips lessons from its own project.

![A porg printer shows Mira’s approved README lesson in Orbit’s prompt and leaves it out of Atlas’s own blind review.](docs/figures/review-receipt.svg)

<details>
<summary>See all five checks and why they differ</summary>

The script creates two temporary projects, records a sample mistake and checks the text of each prompt. It approves and withdraws the lesson in a disposable pool.

```text
Atlas and Orbit both selected Mira for blind review.
Lesson from Atlas: "README skipped the install step."
Project Task           Status     In prompt
Orbit   Review README  pending    absent
Orbit   Review README  approved   included
Orbit   Review cache   approved   absent
Atlas   Review README  approved   absent
Orbit   Review README  withdrawn  absent
```

- **Approval** makes the lesson eligible. A pending proposal stays out.
- **Topic** limits this lesson to prompts containing the term `README`. A cache review misses that tag.
- **Origin** matters in blind review. Atlas’s own correction stays out of its blind review prompt.
- **Withdrawal** stops future use. It leaves existing prompts and exported copies intact.

</details>

[Review a patch](#review-a-patch-in-your-own-repo) · [Assemble a team](#plan-a-larger-team) · [Watch a replay](https://shangliy.github.io/persona-org/) · [Install](INSTALL.md)

## Review a patch in your own repo

A **Persona** defines a job and what it can see. A **Person** is the teammate who fills it, with their own skills and lessons. In the [blind reviewer role](src/persona_org/templates/software-dev/personas/blind_reviewer/PERSONA.md), the reviewer gets the spec and diff. The builder’s notes and earlier decisions stay out.

From a Git repo with staged changes, create a fresh review workspace next to it. To keep this walkthrough out of your regular people pool, first run `export PERSONA_ORG_HOME="$(mktemp -d)"` in a separate shell. Use that shell for all the steps below.

```sh
porg people init-starters
porg start "Review staged changes" \
  --template software-dev \
  --auto-staff --dest ../patch-review
git diff --cached > \
  ../patch-review/changes.diff
```

On a fresh install, look for `rev_code` as the blind reviewer. Add the expected behavior to `../patch-review/SPEC.md`, then build the prompt.

```sh
porg --workspace ../patch-review \
  bundle --task blind_review \
  --prompt "Review the staged patch" \
  --json
```

Open `prompt_path` and check for sensitive material. Give **only that prompt** to a fresh reviewer with no repo or chat access. The reviewer supplies the verdict. For recurring reviews, see the [provider loop and MCP integration](docs/INTEGRATIONS.md). Live runs need a configured provider or host.

<details>
<summary>Record the verdict and check what the reviewer found</summary>

Save the reviewer’s JSON reply as `../response.json`. Replace `RUN_ID` with the bundle’s `run_id` and `MODEL_FAMILY` with the reviewer’s model family.

```sh
porg --workspace ../patch-review \
  ingest --run-id RUN_ID \
  --response ../response.json \
  --model-family MODEL_FAMILY --json
```

Match the returned decision’s `run_id` and `verdict` to the entry in `../patch-review/.team/decisions.jsonl`.

In our sample, the spec said the discount was a percentage of the price. The staged patch contained this function.

```python
def discounted(price, percent):
    return price - percent
```

The reviewer returned `REQUEST_CHANGES` at `price.py:2`. A 10% discount on 200 should yield 180. The function returns 190. The CLI recorded the counterexample alongside the decision.

</details>

<details>
<summary>Save a correction for the next project</summary>

From the project where the mistake happened, record the outcome and inspect the proposals. For this sample, use a disposable project with a reviewer assigned and the isolated `PERSONA_ORG_HOME` above. Approving a lesson can change a reviewer’s global profile.

```sh
porg evolve outcome --result fail \
  --summary "README skipped the install step." \
  --tags topic:readme
porg evolve growth --status pending --json
```

Find the `person_card` proposal. Check the target person, the text and any card it would displace. To accept it, substitute its `proposal_id`.

```sh
porg evolve growth --approve PROPOSAL_ID
```

To preview withdrawal later, substitute the proposal’s `target_id` and `payload.card_id`. Add `--apply` only when ready to withdraw it.

```sh
porg people evolve PERSON_ID --card CARD_ID
```

Topic matching uses literal terms. Untagged cards can still be selected by utility.

</details>

## Plan a larger team

Try a README redesign. Inspect who would research, design and review the page before authorizing any work.

```sh
porg start "Improve the README" \
  --auto-staff --dest ../review
porg --workspace ../review \
  status --next --json
```

The plan shows names, skills, gaps, deliverables and budget caps. With just the starter profiles, you’ll see `eng_dev` and `rev_code`, plus gaps such as art direction. Planning makes no model calls.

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

## What the benchmark showed

How often did the resulting patch pass the held-out tests? The [archived comparison](benchmarks/n60-live-gemini-realistic/REPORT.md) ran four workflows on the same 60 tasks across six defect families.

| Workflow | Passed | Faulty approvals |
| --- | ---: | ---: |
| Unchanged patch | 0/60 | — |
| Shared context | 40/60 | 20/60 |
| Blind review | **57/60** | **0/60** |
| Blind review + gate | **57/60** | **0/60** |

Both blind workflows passed 17 more tasks than shared review. They also used different reviewer instructions. This comparison measures the whole workflow. It leaves the effect of memory untested.

<details>
<summary>Inspect the controls, costs and 240 traces</summary>

The `single_agent` baseline kept the seeded patch unchanged. The review arms used `gemini-3.5-flash-lite`. Shared review used 109,155 tokens, blind review 114,949 and blind review with a gate 130,947. The gate ran a local check that passed on 54 tasks. The table reports the separate held-out results.

Run the analysis from the checkout root.

```sh
porg bench analyze benchmarks/n60-live-gemini-realistic/traces.jsonl
```

[Raw traces](benchmarks/n60-live-gemini-realistic/traces.jsonl) · [Summary](benchmarks/n60-live-gemini-realistic/summary.json) · [Technical report](docs/TECHNICAL_REPORT.md) · [LaTeX](docs/arxiv/main.tex)

</details>

## CLI reference

| Command | What it does |
| --- | --- |
| `porg up` | Open the dashboard or replay a review. |
| `porg start` | Plan a project and match available teammates. |
| `porg new` | Compile a team from an `org.py` file. |
| `porg run` | Run a check, a step or a loop. |
| `porg status` | Show the next action, inbox or board. |
| `porg people` | List, equip, assign and share teammates. |
| `porg evolve` | Record outcomes and review proposed lessons. |
| `porg trigger` | Check and compile shortcuts for coding agents. |
| `porg bench` | Run benchmarks or analyze traces. |
| `porg schema` | Inspect project and response formats. |
| `porg mcp` | Start the MCP server or register host skills. |

<details>
<summary>Explore examples, checks and host shortcuts</summary>

Run `porg up --replay` for a local walkthrough of shared and isolated review. Use `porg templates` to browse teams. The [sample review loop](examples/showcase/01-security-pr-audit/org.py) hides builder notes from the critic and uses a `Gate` to run tests. Review commands before running gates locally.

```sh
porg trigger lint --strict
porg trigger compile --host all --dest ./fix-orm --dry-run
```

[Examples](examples/showcase/) · [Review flow](docs/figures/review-flow.svg) · [Architecture](docs/figures/fig1_architecture.svg) · [Replay preview](docs/figures/replay.png)

</details>

<details>
<summary><strong>Providers and development setup</strong></summary>

The core package depends on PyYAML. Live runs require a configured provider or host.

| Provider | Configuration | Normalized Family |
| :--- | :--- | :--- |
| `openai` / `deepseek` / `openrouter` / `groq` / `together` / `siliconflow` | Corresponding `*_API_KEY` env var (or `providers.yaml`) | `openai` / `deepseek` / inferred |
| `anthropic` / `gemini` / `vertex` | `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` / `VERTEX_API_KEY` | `anthropic` / `google` |
| `claude-cli` / `codex-cli` / `gemini-cli` | CLI on `PATH`. Blind roles run in a fresh temporary directory with provider-specific restrictions. | `anthropic` / `openai` / `google` |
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
