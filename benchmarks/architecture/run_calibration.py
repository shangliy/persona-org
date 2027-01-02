"""Optional single local trial. Run only with an explicit budget for all 20 prompts."""
import argparse
import json
from pathlib import Path
import urllib.request

import calibration
from paired import POLICY, chat, write


def run(root):
    historical = json.loads(calibration.ARCHIVE.read_text(encoding="utf-8"))["paired-b"]
    model = POLICY["critic"]
    with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=5) as response:
        installed = {m["name"]: m["digest"] for m in json.load(response)["models"]}
    if installed.get(model) != historical["models"]["critic"]:
        raise ValueError("The original local reviewer is unavailable or has changed")
    items = calibration.packets()
    if len(items) != 20:
        raise ValueError("Expected exactly 20 registered review prompts")
    calibration.prepare(root)
    write(root/"trial.json", dict(model=model, digest=installed[model], seed=POLICY["seed"],
          context=POLICY["context"], max_output=POLICY["max_output"]["critic"],
          timeout_seconds=POLICY["timeout_seconds"], max_calls=len(items), retries=0,
          external_spend_usd=0, order=sorted(items), temperature=0))
    calls = root/"calls"
    calls.mkdir()
    for i, key in enumerate(sorted(items), 1):
        # Supply the frozen prompt only. Neither the key nor any earlier judgment is sent.
        result = chat(calls/key, "critic", items[key]["prompt"], POLICY["seed"], schema=calibration.SCHEMA)
        if result["ok"]:
            with (root/"responses"/f"{key}.json").open("x", encoding="utf-8") as out:
                out.write(result["text"])
        print(i, key[:10], result.get("stop", "error"), flush=True)
    report = calibration.score(root)
    write(root/"score.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    result = run(parser.parse_args().output)
    print(json.dumps({k: v for k, v in result.items()
                      if k not in ("details", "registration", "response_sha256")}, indent=2))
