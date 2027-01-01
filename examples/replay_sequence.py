"""Offline CLI replay. Every command uses a fresh interpreter and the same test workspace."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile


def main():
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "fixture"
        env = dict(os.environ, PERSONA_ORG_HOME=str(Path(root) / "home"))
        env.pop("PORG_POOL_REPO", None)

        def cli(*args):
            cmd = [sys.executable, "-m", "persona_org.cli", *args, "--json"]
            out = subprocess.check_output(cmd, env=env, text=True)
            return json.loads(out)

        source = Path(__file__).with_name("readme_sequence.org.py").resolve()
        cli("new", "--from", source, "--dir", path, "--people-scope", "local")
        project = ("--workspace", path)
        (path / "README.md").write_text("Demo repository")
        cli(*project, "project", "activate", "--yes")
        handoff = {"verdict": "TASK_DONE", "summary": "Offline handoff"}
        patch = {"verdict": "PATCH_READY", "changes_made": ["intro"], "verification_summary": "fixture"}
        review = {"verdict": "APPROVE", "severity": "none", "findings": [], "required_fixes": []}
        reject = {**review, "verdict": "REQUEST_CHANGES", "required_fixes": ["add example"]}
        runs = set()
        for payload in [handoff, patch, reject, patch, review, handoff]:
            step = cli(*project, "run", "--resume")
            assert step["reason"] == "INGEST_PENDING_RUN"
            assert cli(*project, "run", "--resume") == step
            rid, = step["pending_run_ids"]
            assert rid not in runs
            runs.add(rid)
            bundle = json.loads((path / ".team" / "bundles" / rid / "context_bundle.json").read_text())
            if payload is patch:
                (path / "README.md").write_text(f"Demo revision {len(runs)}")
            reply = Path(root) / "reply.json"
            reply.write_text(json.dumps(payload))
            family = "openai" if "findings" in payload else "anthropic"
            cli(*project, "ingest", "--run-id", rid, "--response", reply, "--model-family", family)
            print(step["node"], bundle["persona"], payload["verdict"])
        final = cli(*project, "run", "--resume")
        assert final["status"] == "done" and final["accepted_batches"] == 6
        print(final["reason"], len(runs), "unique runs")


if __name__ == "__main__":
    main()
