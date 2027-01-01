# Team workflows

Use `porg start --auto-staff` for the existing project proposal and approval flow. Use the team builder when you want to inspect specific roles and generate an editable `org.py`.

## Preview and build

```sh
porg people build-team "Improve a Python CLI" --plan-only --json
porg new "Improve a Python CLI" --build-team --people-scope local --dest ../cli-team
```

The first command lists roles, profile matches, skill gaps and suggestions. The second writes the team, `org.py` and `TEAM_BLUEPRINT.json` into a new workspace. The local scope keeps profiles and generated skills in that workspace. The default global scope can create or update shared profiles.

- Pass `--mine-memory PATH` only for material you intend to reuse. Selected notes, reports and commit subjects can appear in the blueprint, skill files and reusable profile cards. Review them before sharing.
- `--search-web` uses an installed `skills` CLI for discovery. Offline suggestions can be stale. `--install-external` permits cloning candidate repositories and installing matching text files. The file checks cannot establish trust in the instructions. Review the source before enabling installation.
- For repeated runs, use a fresh destination. Review existing files before using `--force`.

## Consult a teammate

```sh
porg --workspace ../cli-team chat --provider claude --once "@architect Summarize the acceptance criteria."
porg --workspace ../cli-team chat --web
```

Chat requires an authenticated Claude or Codex CLI. It sends the question and the role’s assembled context to the provider. Calls may incur charges. Automatic selection tries Claude first. Only provider-reported costs are recorded, so a zero in the ledger may mean that no price was reported.

Use `@role`, an assigned Person ID or `@all`. A roundtable calls each role separately. Blind reviewers receive no chat history. Other teammates can see recent conversation, including prior answers. Messages are saved locally in the team state directory. Keep private material out of shared questions.

The web meeting room runs on loopback. Chat requests do not grant workspace writes. In the terminal only, `/gate NAME` runs a declared project command. Inspect the command and trust the workspace before using it.

## Deliver a handoff

The receiver must opt in to a source **project ID**. For example, an existing receiver with an architect named `arch` can declare this slot in its `org.py` before compiling.

```python
inbox = Slot("inbox", "inbox.md", read=[arch], write=[arch], accepts_handoff=["improve-a-python-cli"])
```

Use the sender’s actual project ID from its `PROJECT.yaml`. Project IDs route tickets between trusted local workspaces. They do not authenticate remote senders.

```sh
porg --workspace ../cli-team handoff --to ../review --slot inbox \
  --ticket-id cli-42 --message "Please verify the install step."
```

The receiver gets one entry, and both projects keep receipts. Retrying the same ticket and payload is idempotent. Changing the payload requires a new ticket ID. Delivery requires POSIX file locks. Built-in, hidden, blind-readable and gate output slots cannot be used as inboxes.
