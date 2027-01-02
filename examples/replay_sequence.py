"""Offline CLI replay. Every command uses a fresh interpreter and the same test workspace."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile


def main():
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "fixture"
        env = dict(os.environ, PERSONA_ORG_HOME=str(Path(root) / "home"))
        env.pop("PORG_POOL_REPO", None)
        env.pop("PERSONA_ORG_SKILL_DIRS", None)
        # Give both roles the same trusted checklist outside the project.
        skill = Path(__file__).parent / "skills" / "first-run"
        shutil.copytree(skill, Path(env["PERSONA_ORG_HOME"]) / "skills" / skill.name)

        def cli(*args):
            cmd = [sys.executable, "-m", "persona_org.cli", *args, "--json"]
            out = subprocess.check_output(cmd, env=env, text=True)
            return json.loads(out)

        source = Path(__file__).with_name("readme_sequence.org.py").resolve()
        cli("new", "--from", source, "--dir", path, "--people-scope", "local")
        project = ("--workspace", path)
        page = path / "README.md"
        page.write_text("# Quick start")
        install = "python -m pip install -e ."
        draft = "From the repo root with Python 3.10+ in a virtual environment.\n"
        check = "Run porg --version and look for persona-org."
        private_note = "Local environment was already configured."
        cli(*project, "project", "activate", "--yes")
        handoff = {"verdict": "TASK_DONE", "summary": "Offline handoff"}
        patch = {"verdict": "PATCH_READY", "changes_made": ["Quick start"], "verification_summary": private_note}
        review = {"verdict": "APPROVE", "severity": "none", "findings": [], "required_fixes": []}
        reject = {
            **review, "verdict": "REQUEST_CHANGES",
            "rationale": "The first command assumes porg is installed.",
            "required_fixes": ["Add the install command before running porg."],
            "verified_defects": [dict(requirement="Start from a clean checkout", slot="page", quote=check,
                                      counterexample="Run the command in a fresh virtual environment.")],
        }
        runs = set()
        turns = [
            ("lead", handoff), ("jo", patch), ("mira", reject),
            ("jo", patch), ("mira", review), ("editor", handoff),
        ]
        for person, payload in turns:
            step = cli(*project, "run", "--resume")
            assert step["reason"] == "INGEST_PENDING_RUN"
            assert cli(*project, "run", "--resume") == step
            rid, = step["pending_run_ids"]
            assert rid not in runs
            runs.add(rid)
            folder = path / ".team" / "bundles" / rid
            bundle = json.loads((folder / "context_bundle.json").read_text())
            prompt = (folder / "prompt.md").read_text()
            assert bundle["person_id"] == person
            if person in {"jo", "mira"}:
                assert "first-run" in bundle["expanded_skills"]
                assert "Trace the path from a clean checkout" in prompt
            if person == "jo":
                if len(runs) == 2:
                    page.write_text(draft + check)
                else:
                    assert private_note in prompt
                    assert reject["required_fixes"][0] in prompt
                    page.write_text(draft + install + "\n" + check)
            if person == "mira":
                assert bundle["anonymized"]
                assert private_note not in prompt
                assert check in prompt
                assert (install in prompt) == (payload is review)
            if person == "editor":
                assert install in prompt
            reply = Path(root) / "reply.json"
            reply.write_text(json.dumps(payload))
            family = "openai" if "findings" in payload else "anthropic"
            cli(*project, "ingest", "--run-id", rid, "--response", reply, "--model-family", family)
            print(step["node"], person, bundle["persona"], payload["verdict"])
        final = cli(*project, "run", "--resume")
        assert final["status"] == "done" and final["accepted_batches"] == 6
        print(final["reason"], len(runs), "unique runs")


if __name__ == "__main__":
    main()
