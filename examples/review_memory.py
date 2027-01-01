"""Watch an approved correction enter and leave a real review prompt. No model calls."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def demo(root: Path) -> None:
    env = {**os.environ, "PERSONA_ORG_HOME": str(root / "pool")}
    env.pop("PORG_POOL_REPO", None)  # Keep even configured workstations offline.

    def porg(project, *args):
        workspace = ["--workspace", project] if project else []
        output = subprocess.check_output(
            [sys.executable, "-m", "persona_org.cli", "--json", *workspace, *args],
            cwd=root,
            env=env,
            encoding="utf-8",
        )
        return json.loads(output)

    porg(None, "people", "create", "mira", "--persona", "blind_reviewer")
    for project in ("atlas", "orbit"):
        plan = porg(
            None,
            "start",
            f"Review {project}",
            "--template",
            "software-dev",
            "--auto-staff",
            "--dest",
            project,
        )
        if plan["assignments"].get("blind_reviewer") != "mira":
            raise RuntimeError("Unexpected reviewer")
    print("Atlas and Orbit both selected Mira for blind review.")

    correction = "README skipped the install step."
    porg(
        "atlas",
        "evolve",
        "outcome",
        "--result",
        "fail",
        "--summary",
        correction,
        "--tags",
        "topic:readme",
    )
    (proposal,) = porg("atlas", "evolve", "growth", "--status", "pending")["proposals"]
    card = proposal["payload"]["card_id"]

    def probe(project, task, state, expected):
        bundle = porg(project, "bundle", "--task", "blind_review", "--prompt", task)
        prompt = Path(bundle["prompt_path"]).read_text(encoding="utf-8")
        present = card in bundle["included_person_card_ids"]
        if (
            bundle["person_id"] != "mira"
            or not bundle["anonymized"]
            or present != expected
            or (correction in prompt) != expected
        ):
            raise RuntimeError(f"Unexpected review context in {project} ({state})")
        print(
            f"{project.title():6}  {task:13}  {state:9}  {'included' if present else 'absent'}"
        )

    print(f'Lesson from Atlas: "{correction}"')
    print("Project Task           Status     In prompt")
    probe("orbit", "Review README", "pending", False)
    # Approve only the synthetic proposal in this disposable pool.
    porg("atlas", "evolve", "growth", "--approve", proposal["proposal_id"])
    probe("orbit", "Review README", "approved", True)
    probe("orbit", "Review cache", "approved", False)
    probe("atlas", "Review README", "approved", False)
    porg("atlas", "people", "evolve", "mira", "--card", card, "--apply")
    probe("orbit", "Review README", "withdrawn", False)


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        demo(Path(temp))
