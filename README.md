![persona-org · Two teammates pass a marked proof across a workshop at night.](docs/figures/night-shift.png)

**Build an AI team you can reuse.**

Give `persona-org` (`porg`) a goal. This Python CLI matches people to roles, flags gaps and coordinates work with your coding agent.

**Person · Who owns the work?** Jo writes the README. Mira reviews it. Each can carry approved lessons into the next project.

**Skill · What do they share?** One [first-run checklist](examples/skills/first-run/SKILL.md). Jo uses it to write the setup steps. Mira uses it to find what’s missing.

**Workflow · Who sees what, and when?** Mira reads the page without Jo’s notes. She flags a missing install command. Jo fixes it. Mira approves, then the editor gets the page.

**[Try it without an API key →](https://shangliy.github.io/persona-org/intro/)** Approve a lesson on Atlas. Watch it reach Mira’s next README review on Orbit and skip her cache review.

<p align="center">
  <strong><a href="#quick-start">Quick&nbsp;start</a> · <a href="#how-to-run">How&nbsp;to&nbsp;run</a> · <a href="https://shangliy.github.io/persona-org/">Patch&nbsp;replay</a></strong>
</p>

<p align="center">
  <a href="#plan-a-larger-team">Teams</a> · <a href="INSTALL.md">Install</a> · <a href="docs/INTEGRATIONS.md">Integrations</a> · <a href="#what-the-benchmark-showed">Benchmark</a><br>
  <a href="docs/TECHNICAL_REPORT.md">Report</a> · <a href="docs/intro.pdf">Slides</a> · <a href="https://github.com/shangliy/persona-org/issues">Community</a> · <a href="#cite">Cite</a>
</p>

<a id="quickstart"></a>

## Quick start

### Install in your coding CLI

With [uv](https://docs.astral.sh/uv/) and Git on your PATH, run this once for Codex.

```sh
uv tool install git+https://github.com/shangliy/persona-org.git && porg install codex
```

Replace `codex` with `claude`, `gemini`, `cursor`, `opencode`, `antigravity` or `all`. Already have `porg`? Add several hosts at once with `porg install claude gemini`. [Copy a command for your CLI](INSTALL.md#one-command-install).

Start a new agent session and ask it to **use the porg skill to plan a README redesign**. You should see assignments, gaps and a budget for approval. The installer adds three starter profiles. Your coding agent runs the work.

### Watch the team work offline

From the repo root in a Python 3.10+ virtual environment, run the two scripted examples. Neither calls a model.

```sh
python -m pip install -e .
python examples/replay_sequence.py
python examples/review_memory.py
```

The first example checks the handoffs below. The second [checks five prompts](#try-the-memory-demo) for an approved lesson.

## How to run

[Plan a team](#plan-a-larger-team) · [Team examples](#different-goals-different-teams) · [Review a patch](#review-a-patch-in-your-own-repo) · [CLI reference](#cli-reference)

### Follow a README through two rounds of review

The [team definition](examples/readme_sequence.org.py) gives two people the same skill and different permissions. Jo can edit. Mira can request a revision. Change the checklist once and both get the new instructions.

```python
author = Person("jo", "author", write=True, skills=["first-run"])
critic = Person("mira", "critic", blind=True, distinct_from=[author], skills=["first-run"])
```

The [workflow](examples/readme_sequence.org.py) puts a review loop between planning and delivery.

```python
delivery = Sequence(name="delivery", steps=[
    lead.handoff(),
    Loop(max_rounds=2, stop_on=["APPROVE"], steps=[
        author.handoff(reads=["decisions"]),
        critic.blind_review(reads=[page]),
    ]),
    editor.handoff(reads=[page]),
])
```

The [replay](examples/replay_sequence.py) prints the step, person, role and verdict.

```text
0.1.0 lead planner TASK_DONE
1.1.0 jo author PATCH_READY
1.1.1 mira critic REQUEST_CHANGES
1.2.0 jo author PATCH_READY
1.2.1 mira critic APPROVE
2.1.0 editor editor TASK_DONE
SEQUENCE_COMPLETE 6 unique runs
```

The replies are scripted. The replay opens the saved prompts and checks that both people received the checklist. Mira sees the install command only on her second pass. Jo’s notes stay out of both reviews. The editor receives the corrected page.

Each CLI call starts a fresh process. Repeating `run --resume` before a reply returns the same pending job. The workflow caps review at two rounds.

**What actually crossed the boundary?** In this [five-agent test](tests/test_unified_staffing.py#L113-L139), a researcher submits a unique finding. The test checks that the architect receives it, the blind reviewer never sees it and QA receives the engineer’s test result. It reads each saved prompt, so naming the right team alone cannot pass the test.

- **Compare what reviewers see** in the [patch replay](https://shangliy.github.io/persona-org/) or run `porg up --replay` locally.
- **Try other teams offline.** Run `python -m pip install -e ".[dev]"`, then run `python examples/showcase/run_showcase.py` for scripted code, paper and launch revisions.
- **Run with your agents.** [Connect a host](INSTALL.md) or [configure a model provider](docs/INTEGRATIONS.md). Live calls may incur charges.

## How teams evolve

[![A gold approval slip travels from Atlas to Orbit. Open the interactive example to check what reaches Mira.](docs/figures/approved-lesson.svg)](https://shangliy.github.io/persona-org/intro/)

**A missed install step gives you three choices.** Each changes a different part of the next project.

- **Person · Give Mira a reminder.** Record the mistake with `porg evolve outcome`. Review the text for private details before approving it. A lesson on Mira’s global profile can follow her to another project.
- **Skill · Share the checklist.** Turn useful lessons into a shared `SKILL.md` with `porg people graduate`. A writer can use the install checklist to draft the steps. A reviewer can use the same checklist to find omissions.
- **Workflow · Require a passing check.** Add a check to `org.py`. Run `porg evolve diagnose` to find missing safeguards and `porg evolve mutate` to preview a change in `org.evolved.py`. This [worked example](tests/test_gate_and_evolve.py#L147-L202) adds a test gate and asks reviewers for evidence.

<a id="what-travels-with-mira"></a>

### Try the memory demo

In this separate example, you record a missed install step on Atlas and approve the reminder `porg` proposes. On Orbit, Mira’s next README prompt includes **“README skipped the install step.”** The script checks which prompts contain the lesson. Whether it improves the next review remains an open question.

Run `python examples/review_memory.py` in the checkout. The demo creates two temporary projects and a disposable pool.

| Review | Lesson | In prompt |
| --- | --- | --- |
| Orbit README | Pending | Absent |
| Orbit README | Approved | **Included** |
| Orbit cache | Approved | Absent |
| Atlas README | Approved | Absent |
| Orbit README | Withdrawn | Absent |

The lesson matches the literal term `README`. Blind review filters out lessons from the same project. Withdrawal stops future reuse. Check older prompts and exports separately for sensitive text.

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

Topic matching uses literal terms. If no cards match, untagged cards can still qualify through the [utility fallback](src/persona_org/people.py#L646-L680).

</details>

## Different goals, different teams

| Goal | Who hands off to whom | What must change |
| --- | --- | --- |
| [Fix a patch](src/persona_org/templates/software-dev/teams/software-dev/TEAM.yaml) | Reviewer → architect → engineer | The diff or test report |
| [Revise a paper](src/persona_org/templates/paper-iteration/teams/paper-iteration/TEAM.yaml) | Reviewer → professor → PhD student | Manuscript or experiment report |
| [Test a hypothesis](src/persona_org/templates/auto-research/teams/auto-research/TEAM.yaml) | Research scientist → PhD student → blind judge | Results against a matched control |
| [Rewrite a launch post](src/persona_org/templates/gtm-brand/teams/gtm-brand/TEAM.yaml) | Skeptical buyer → strategist → GTM operator | The draft |

**Same role, different people.** The paper and experiment workflows both need a `phd_student`. In the [staffing test](tests/test_team_planning.py#L48-L78), the paper gets an author with citation skills. The experiment gets an operator who checks evaluation methods. Each workflow defines its own deliverable and independent reviewer.

Follow [two rounds of paper review](tests/test_loop_hitl_and_memory.py#L54-L136). Scripted reviewers and authors take five turns. The scheduler pauses for a human decision before submission.

Explore the [offline showcase](examples/showcase/) to see checks fail and pass on scripted revisions. Run `porg templates` to see the available teams.

## Plan a larger team

Start with a goal. These commands add starter profiles to your local pool and create a plan in a fresh sibling directory.

```sh
porg people init-starters
porg start "Improve the README" \
  --auto-staff --dest ../review \
  --budget 0
porg --workspace ../review \
  status --next --json
```

With only the starters, the plan pauses at `CONFIRM_CRITERIA`. **Two roles filled, sixteen open.** Here’s how to read that result.

- **Engineer and blind reviewer.** Both `eng_dev` and `rev_code` know `cold-diff-audit`. Only `rev_code` has the `blind_reviewer` role. That leaves `eng_dev` to write the patch. The third starter, `prof_paper`, reviews papers.
- **Two required openings.** The project needs an architect and a QA scout. The architect and the blind reviewer are the pending confirmers.
- **Fourteen advisory openings.** For example, a redesign needs someone to compare layouts and visual hierarchy. None of the starters has the `fe_art_director` role.

### Fill the two required roles

Try this in the new practice workspace. Create two local profiles and repeat the planning command from the original directory.

```sh
(
  cd ../review || exit 1
  porg people create arch_local \
    --persona architect \
    --scope local
  porg people create qa_local \
    --persona qa_scout \
    --scope local
)
porg start "Improve the README" \
  --auto-staff --dest ../review \
  --budget 0
```

The same project now has **four assignments** and **fourteen advisory openings**. The new profiles start with no skills or model bindings. For real work, bring in qualified people from your pool and check the criteria, assignments and budget with the team.

Once you approve the practice plan, activate it and inspect the next step.

```sh
porg --workspace ../review \
  project activate --yes
porg --workspace ../review \
  status --next --json
```

Expect `README_DISCOVERY`. A [configured coding agent](INSTALL.md) can now coordinate the [README workflow](src/persona_org/skills/SKILL.md). Activation alone leaves your README untouched.

<details>
<summary>How the planner ranks candidates and chooses design roles</summary>

**What if several people fit?** The [planner](src/persona_org/dx.py#L536-L569) keeps existing assignments. For an open role it [ranks active candidates](src/persona_org/people.py#L1058-L1104) by task relevance, preferred skills and past results. Ties go to higher relevance, more recorded steps, more active cards and finally descending profile ID.

**Why ask for design help?** The [README rules](src/persona_org/staffing.py#L91-L139) skip design reviews for a goal like “README typos only”. For a redesign, a director and a critic can share the same design skill. The director proposes layouts. The critic judges anonymous renders and can reject all three.

</details>

<a id="what-changed-on-this-page"></a>

<details>
<summary>Bring in specialists from a shared pool</summary>

To plan with specialists from the start, use a fresh destination. If your team maintains a Git repository of People, pass its trusted local path or an HTTPS URL you can access. This example assumes a sibling checkout called `persona-pool`.

```bash
porg start "Improve the README" \
  --auto-staff --dest ../studio \
  --sync-pool ../persona-pool
```

Missing profiles and their bundled skills are imported into your local pool. Existing profiles and assignments stay in place. The default branch supplies new candidates. Other branches appear for inspection only when they add People or blueprints. Check `team_plan.pool_sync` with `--json` for rejected profiles. Set `PORG_POOL_REPO` to reuse a trusted source on future runs.

</details>

<details>
<summary>Use the shortcut in a coding agent</summary>

Run `porg install codex` for Codex or [choose another CLI](INSTALL.md#one-command-install). In Codex, try the following prompt.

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

For example, suppose the spec defines a percentage discount and the staged patch contains this function.

```python
def discounted(price, percent):
    return price - percent
```

A reviewer could request changes with a counterexample. A 10% discount on 200 should yield 180. The function returns 190.

</details>

## What the benchmark showed

**Blind review passed 57 of 60 tasks. Shared review passed 40.** The [archived comparison](benchmarks/n60-live-gemini-realistic/REPORT.md) ran four workflows on the same 60 tasks across six defect families.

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

The blind and shared workflows used [different reviewer instructions](src/persona_org/benchmark.py#L855-L934). This comparison measures the whole workflow. It leaves the effect of memory untested.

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
| `porg install codex` | Install bundled skills and starter profiles for selected coding CLIs. |
| `porg up` | Open the dashboard or replay a review. |
| `porg start` | Plan a project and match available teammates. |
| `porg new` | Compile a team from an `org.py` file. |
| `porg people build-team "Review a patch" --plan-only` | Preview roles, skills and gaps without creating profiles. |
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
