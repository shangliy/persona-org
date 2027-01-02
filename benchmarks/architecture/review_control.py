"""Post-trial format diagnostic on the same outputs. Never overwrites first judgments."""
import json
from pathlib import Path
import sys

from paired import POLICY, chat, stable, write

SCHEMA = {"type": "object", "properties": {
    "A": {"type": "boolean"}, "B": {"type": "boolean"}, "reason": {"type": "string"}},
    "required": ["A", "B", "reason"], "additionalProperties": False}


def run(root, dest):
    samples = json.loads((root / "samples.json").read_text())
    dest.mkdir()
    write(dest / "protocol.json", dict(model=POLICY["critic"], schema=SCHEMA, purpose="diagnostic only"))
    summaries = {}
    for name, sample in samples.items():
        judgments = []
        for prefix in ("review-", "reverse-"):
            source = root / (prefix + name) / "prompt.md"
            if not source.is_file():
                break
            result = chat(dest / (prefix + name), "critic", source.read_text(), sample["seed"], schema=SCHEMA)
            judgments.append(json.loads(result["text"]) if result.get("ok") else {})
        summaries[name] = len(judgments) == 2 and stable(*judgments)
        print(name, summaries[name], flush=True)
    write(dest / "consistency.json", summaries)


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
