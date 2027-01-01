![persona-org · Four AI teammates at a rooftop workshop research, build, review and save a lesson.](docs/figures/team-workshop.png)

<h2 align="center">Build an AI team that learns from feedback</h2>

<p align="center">
  Give <code>porg</code> a goal. This Python CLI matches agents to roles, flags gaps and plans handoffs.<br>
  You decide which lessons your team takes to the next project.
</p>

<p align="center">
  <strong><a href="#quick-start">Quick&nbsp;start</a></strong> · <a href="#how-to-run">How&nbsp;to&nbsp;run</a> · <a href="#what-the-benchmark-showed">Benchmark</a>
</p>

<p align="center">
  <a href="https://shangliy.github.io/persona-org/"><img src="docs/figures/replay-link.png" width="410" alt="Replay a patch review"></a>
  <a href="https://shangliy.github.io/persona-org/intro/"><img src="docs/figures/intro-link.png" width="410" alt="Try passing a lesson to another project"></a>
</p>

<p align="center">
  <a href="INSTALL.md">Agent&nbsp;setup</a> · <a href="docs/INTEGRATIONS.md">Integrations</a> · <a href="docs/TECHNICAL_REPORT.md">Report</a> ·
  <a href="docs/intro.pdf">Slides</a> · <a href="https://github.com/shangliy/persona-org/issues">Community</a> · <a href="#cite">Cite</a>
</p>

## What travels with Mira?

Say an **Atlas** engineer sends Mira a README patch. She reviews the spec and diff without the engineer’s private notes. The team misses an install step. You approve a lesson.

> **Orbit · Mira’s next README review**<br>
> “README skipped the install step.”

It stays out of cache reviews and Atlas’s own blind review. Withdraw it to stop future reuse. Verify the prompts with `python examples/review_memory.py` after setup.

<a id="quickstart"></a>

## Quick start

From a checkout in a Python 3.10+ virtual environment, run the five prompt checks. No model or API key required.

```sh
python -m pip install -e .
python examples/review_memory.py
```

Look for `included` only in the approved Orbit README case. [Inspect all five results](#try-the-memory-demo).

**Plan your own team.** Add starter profiles to your local pool, then ask for a project plan.

```sh
porg people init-starters
porg start "Improve the README" \
  --auto-staff --dest ../review
```

With only the starters, look for engineer `eng_dev`, reviewer `rev_code` and a gap for art direction. Check the seven stages, assignments and budget.

**Planning stops here.** Approval activates the project. A [configured coding agent](INSTALL.md) coordinates the redesign and collects evidence. For a single review, [hand a staged patch to a reviewer](#review-a-patch-in-your-own-repo) or [configure a provider](docs/INTEGRATIONS.md).

[How to run](#how-to-run) · [Team examples](#different-goals-different-teams) · [Benchmark](#what-the-benchmark-showed) · [CLI reference](#cli-reference)

## How to run

- **Watch a sample review** in the [interactive replay](https://shangliy.github.io/persona-org/) or open it locally with `porg up --replay`. No API key needed.
- **Try a team offline.** Install the test tools with `python -m pip install -e ".[dev]"`, then run `python examples/showcase/run_showcase.py` to see scripted fixes for code, a paper and a launch post.
- **Check what a teammate remembers.** [Run the five prompt checks](#try-the-memory-demo) before and after approval.
- **Use your own agents.** [Set up your coding agent](INSTALL.md), [add specialists](#plan-a-larger-team) or [review a staged patch](#review-a-patch-in-your-own-repo).

## How teams evolve

![One approved lesson can guide a teammate. A shared skill can guide others. A workflow gate checks every change.](docs/figures/team-progress.svg)

- **A person remembers a lesson.** Record a missed check with `porg evolve outcome`. Check for private details before approval. A lesson saved to a global profile can reach other projects. Withdrawal stops future use but leaves existing prompts and exports intact.
- **A team shares a skill.** Turn useful cards into a reusable `SKILL.md` with `porg people graduate`. Equip another teammate with the same procedure.
- **A workflow gains a check.** For a custom `org.py`, use `porg evolve diagnose` to find missing safeguards. Run `porg evolve mutate` to preview changes in `org.evolved.py`. In the [worked example](tests/test_gate_and_evolve.py#L147-L202), the proposal adds a test gate and requires reviewers to cite evidence.

### What changed on this page

A previous draft explained how one reviewer remembers a correction. Readers still had to guess how teammates worked together. We added a check to the [README workflow](src/persona_org/skills/SKILL.md). Can someone name the sender, the artifact and the recipient from the opening alone?

In the next comparison, reviewers saw three anonymous drafts at phone and desktop widths. The route map made the handoff clearest. We kept the offline command close to the example so readers can check what changed.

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
| `porg people build-team --plan-only` | Preview roles, skills and gaps without creating profiles. |
| `porg chat` | Ask a teammate or the whole team a question. |
| `porg handoff` | Deliver a ticket to a receiving project’s declared inbox. |
| `porg run` | Run a check, a step or a loop. |
| `porg status` | Show the next action, inbox or board. |
| `porg people` | List, equip, assign and share teammates. |
| `porg evolve` | Record outcomes and review proposed lessons. |
| `porg trigger` | Check and compile shortcuts for coding agents. |
| `porg bench` | Run benchmarks or analyze traces. |
| `porg schema` | Inspect project and response formats. |
| `porg mcp` | Start the MCP server or register host skills. |

[Plan a team, chat with a reviewer and deliver a handoff](docs/TEAM_WORKFLOWS.md)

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

- **Academic Paper Defense Squad Pro** (`$29` early access / `$49` regular): 4 research personas (Blind PC Referee, Claim-to-Evidence Auditor, Novelty Scout, First-Time Reader Critic) + `paper-defense.org.py` blueprint.
- **Staff PR & Security Audit Squad Pro** (`$29` early access / `$49` regular): 4 engineering & security personas (`execution_proven` repro-required critics) + `pr-security-audit.org.py` blueprint.
- **Done-For-You Private Team Setup** (`$999` / team): custom `org.py`, deterministic CI gates, and local `GrowthDirector` setup in your private repo.

Want early access or a free live blind audit on 1 active PR / manuscript draft? [Open a request issue](https://github.com/shangliy/persona-org/issues/new?title=Pro%20Squad%20Pack%20%2F%20Free%20Live%20Blind%20Audit) *(direct Polar.sh / Gumroad checkout links will be posted here as soon as the storefront goes live)*.

</details>
