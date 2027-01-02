"""Make a separate public index. Raw packets, paths, model text and project files stay local."""
import argparse
import json
from pathlib import Path
import re

from verify import digest, verify


def export(root, output):
    verify(root)
    prev = None
    with output.open("w", encoding="utf-8") as public:
        for line in (root / "events.jsonl").read_text(encoding="utf-8").splitlines():
            private = json.loads(line)
            row = {k: private[k] for k in ("n", "at", "phase", "kind", "actor", "revision")}
            row.update(source=private["hash"], prev=prev, evidence={
                str(i): sha for i, sha in enumerate(private["evidence"].values())})
            kind = row["kind"]
            if kind in ("dispatch", "receipt"):
                suffix = "context_bundle.json" if kind == "dispatch" else ".receipt.json"
                ref = next(v for k, v in private["evidence"].items() if k.endswith(suffix))
                data = json.loads((root / "objects" / ref).read_bytes())
                packet = data.get("bundle", data)
                for k in ("run_id", "person_id", "persona", "protocol", "anonymized", "bundle_sha256"):
                    row[k] = packet[k]
                row["workspace"] = "V" if "/verification/" in packet["prompt_path"] else "P"
                row["plan"] = packet.get("plan_revision")
                row["inputs"] = packet["input_digests"]
                row["methods"] = packet.get("lesson_versions", [])
                if kind == "receipt":
                    decision = data["decision"]
                    row["family"] = decision["model_family"]
                    row["decision"] = decision["decision_sha256"]
                    row["artifacts"] = decision["empirical_digests"]
                    ref = next(v for k, v in private["evidence"].items() if k.endswith(".response.json"))
                    payload = json.loads((root / "objects" / ref).read_bytes())
                    row["verdict"] = payload["verdict"]
                    if payload.get("assessment") in ("ACCEPT", "REVISE"):
                        row["assessment"] = payload["assessment"]
            if kind == "resolution":
                ref = next(v for k, v in private["evidence"].items() if k.endswith("-override.json"))
                resolution = json.loads((root / "objects" / ref).read_bytes())["resolution"]
                row.update(target=resolution["target_decision_sha256"], action=resolution["action"],
                           resolution=resolution["resolution_sha256"])
            if kind == "test":
                match = re.search(r"exit (\d+)$", private["observation"])
                if match:
                    row["exit"] = int(match[1])
            if kind == "govern":
                row["action"] = private["observation"]
            row["hash"] = prev = digest(json.dumps(row, sort_keys=True).encode())
            public.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    export(args.root, args.output)
