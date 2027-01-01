![persona-org — four AI teammates research, build, inspect and save a lesson in a rooftop workshop](docs/figures/team-workshop.png)

<h1 align="center">Build an AI team that learns from feedback</h1>

<p align="center">
  <a href="#quickstart"><img src="docs/figures/nav/quick-start.svg" alt="Quick Start" width="128"></a>
  <a href="#how-to-run"><img src="docs/figures/nav/run.svg" alt="How to run · Demos" width="128"></a>
  <a href="INSTALL.md"><img src="docs/figures/nav/agents.svg" alt="Agent Setup · AI agents" width="128"></a>
  <a href="https://shangliy.github.io/persona-org/intro/"><img src="docs/figures/nav/intro.svg" alt="Interactive intro · HTML" width="128"></a>
  <a href="docs/intro.pdf"><img src="docs/figures/nav/slides.svg" alt="Intro Slides · PDF" width="128"></a>
  <a href="https://shangliy.github.io/persona-org/"><img src="docs/figures/nav/replay.svg" alt="Interactive replay" width="128"></a>
  <br>
  <a href="docs/TECHNICAL_REPORT.md">Technical&nbsp;Report</a> ·
  <a href="#what-the-benchmark-showed">Benchmark</a> ·
  <a href="#cite">Cite</a> ·
  <a href="https://github.com/shangliy/persona-org">★&nbsp;Star&nbsp;on&nbsp;GitHub</a> ·
  <a href="https://github.com/shangliy/persona-org/issues">💬&nbsp;Community</a>
</p>

Give **persona-org** a goal. The `porg` CLI assembles a team and routes work between roles. **Approve a lesson** from one README review and the same reviewer can use it on the next project.

### Example · It worked in CI

![A reviewer spots a missing install step. An architect asks for a clean test. An engineer hands back a patch and log.](docs/figures/handoff.svg)

CI already had `orbit`. The engineer adds the install step to the README and tests a clean checkout. The [reviewer](src/persona_org/templates/software-dev/personas/blind_reviewer/PERSONA.md) sees the revised patch without the debate. **You decide whether to merge.**

**Next project** · The approved install reminder appears in the next README review. A cache review skips it. [Run the five checks](#try-the-memory-demo) · [How teams evolve](#how-teams-evolve)

## Quickstart

From this repo’s root, use a Python 3.10+ virtual environment to plan a README redesign. No API key needed. The starter command adds profiles to your local pool.

```sh
python -m pip install -e .
porg people init-starters
porg start "Improve the README" \
  --auto-staff --dest ../review
```

On a fresh install, look for engineer `eng_dev`, reviewer `rev_code` and a gap for art direction. The plan shows seven stages, named teammates, unfilled roles and a budget. **Planning stops for confirmation.** Your coding agent coordinates the redesign after approval. [Try the offline memory demo](#try-the-memory-demo) with the same installation.

## How to run

- **Watch a review** in the [interactive replay](https://shangliy.github.io/persona-org/) or open it locally with `porg up --replay`. No API key needed.
- **Try a team offline.** Install the test tools with `python -m pip install -e ".[dev]"`, then run `python examples/showcase/run_showcase.py` to see scripted fixes for code, a paper and a launch post.
- **Check what a teammate remembers.** [Run the five prompt checks](#try-the-memory-demo) before and after approval.
- **Use your own agents.** [Set up your coding agent](INSTALL.md), [add specialists](#plan-a-larger-team) or [review a staged patch](#review-a-patch-in-your-own-repo).

## How teams evolve

![A notebook for a personal lesson, a toolbox for a shared skill and connected steps for a workflow](docs/figures/team-progress.svg)

- **A person remembers a lesson.** Record a missed check with `porg evolve outcome`. Inspect the proposed card and decide whether that teammate should use it again.
- **A team shares a skill.** Turn useful cards into a reusable `SKILL.md` with `porg people graduate`. Equip another teammate with the same procedure.
- **A workflow gains a check.** For a custom `org.py`, use `porg evolve diagnose` to find missing safeguards. Run `porg evolve mutate` to preview changes in `org.evolved.py`. In the [worked example](tests/test_gate_and_evolve.py#L147-L202), the proposal adds a test gate and requires reviewers to cite evidence.

### What changed on this page

Three AI designers worked independently. Reviewers compared anonymous drafts and spotted a mobile layout problem. The maintainer caught a larger miss. The page explained one reviewer’s memory but barely showed the team.

We changed the design brief to require a visible handoff. Then we tried the correction in a separate test pool. After approval, the visual critic received it on another project’s README review. The same critic’s settings review left it out.

### Try the memory demo

```sh
python examples/review_memory.py
```

In the [offline example](examples/review_memory.py), Mira reviews Atlas and Orbit. Atlas’s README skipped an install step. The script checks five prompts in two temporary projects. Only Orbit’s README review after approval prints `included`. The example runs without a model and checks prompt contents, so it cannot tell you whether the next review gets better.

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

<details>
<summary>Save a correction for the next project</summary>

From the project where the mistake happened, record the outcome and inspect the proposals. For this sample, use a disposable project with a reviewer assigned and a temporary `PERSONA_ORG_HOME` set before creating the project. Approving a lesson can change a reviewer’s global profile.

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

## Different goals, different teams

| Goal | Who hands off to whom | What must change |
| --- | --- | --- |
| [Fix a patch](src/persona_org/templates/software-dev/teams/software-dev/TEAM.yaml) | Reviewer → architect → engineer | The diff or test report |
| [Revise a paper](src/persona_org/templates/paper-iteration/teams/paper-iteration/TEAM.yaml) | Reviewer → professor → PhD student | Manuscript or experiment report |
| [Rewrite a launch post](src/persona_org/templates/gtm-brand/teams/gtm-brand/TEAM.yaml) | Skeptical buyer → strategist → GTM operator | The draft |

Follow [two rounds of paper review](tests/test_loop_hitl_and_memory.py#L54-L136). Scripted reviewers and authors take five turns. The scheduler pauses for a human decision before submission.

Explore the [offline showcase](examples/showcase/) to see checks fail and pass on scripted revisions. Run `porg templates` to see the available teams.

## Plan a larger team

The quickstart creates a plan in `../review`. Run the following command from the same directory to see the pending decision.

```sh
porg --workspace ../review \
  status --next --json
```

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

## Review a patch in your own repo

A **Persona** defines a job and what it can see. A **Person** is the teammate who fills it, with their own skills and lessons. In the [blind reviewer role](src/persona_org/templates/software-dev/personas/blind_reviewer/PERSONA.md), the reviewer gets the spec and diff. The builder’s notes and earlier decisions stay out.

From a Git repo with staged changes, create a fresh review workspace next to it. To keep this walkthrough out of your regular people pool, first run `export PERSONA_ORG_HOME="$(mktemp -d)"` in a separate shell. Run `unset PORG_POOL_REPO` there to use only the starters. Use that shell for the rest of this example.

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

## What the benchmark showed

How often did the resulting patch pass the held-out tests? The [archived comparison](benchmarks/n60-live-gemini-realistic/REPORT.md) ran four workflows on the same 60 tasks across six defect families.

![Held-out tests passed out of 60. Unchanged patch 0, shared context 40, blind review 57, blind review with a gate 57.](docs/figures/benchmark.svg)

<details>
<summary>Compare passes and faulty approvals</summary>

| Workflow | Passed | Faulty approvals |
| --- | ---: | ---: |
| Unchanged patch | 0/60 | — |
| Shared context | 40/60 | 20/60 |
| Blind review | **57/60** | **0/60** |
| Blind review + gate | **57/60** | **0/60** |

</details>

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

## Cite

For the [technical report](docs/TECHNICAL_REPORT.md), copy the [BibTeX entry](docs/report.bib). For experiments, include the Git commit of the code you ran.

[MIT license](LICENSE) · [Installation](INSTALL.md) · [Integration guide](docs/INTEGRATIONS.md)

<details>
<summary>Optional specialist packs and private setup</summary>

`persona-org` core runtime, AST compiler, deterministic `Gate(...)`, and 3 starter personas are **100% MIT open source**. If you want specialist squads (multi-persona `.person.tar.gz` bundles + standalone `.claude/agents/*.md`, `.cursor/rules/*.mdc`, `SKILL.md`, `org.py` blueprints, and offline `ERC-8434/8338` verification receipts):

- **Academic Paper Defense Squad Pro** (`$29` early access / `$49` regular): 4 calibrated research personas (Blind PC Referee, Claim-to-Evidence Auditor, Novelty Scout, First-Time Reader Critic) + `paper-defense.org.py` blueprint.
- **Staff PR & Security Audit Squad Pro** (`$29` early access / `$49` regular): 4 calibrated engineering & security personas (`execution_proven` repro-required critics) + `pr-security-audit.org.py` blueprint.
- **Done-For-You Private Team Setup** (`$999` / team): custom `org.py`, deterministic CI gates, and local `GrowthDirector` setup in your private repo.

Want early access or a free live blind audit on 1 active PR / manuscript draft? [Open a request issue](https://github.com/shangliy/persona-org/issues/new?title=Pro%20Squad%20Pack%20%2F%20Free%20Live%20Blind%20Audit) *(direct Polar.sh / Gumroad checkout links will be posted here as soon as the storefront goes live)*.

</details>
