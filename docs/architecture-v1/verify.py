"""Read-only verifier for the local v1 evidence archive or its redacted index."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode())


def verify(root, *, expected=None, public=False, through=None):
    events = root / ("index.jsonl" if public else "events.jsonl")
    objects, previous, dispatches, receipts = set(), None, {}, {}
    decisions, resolved = set(), set()
    count = 0
    for count, line in enumerate(events.read_text(encoding="utf-8").splitlines(), 1):
        row = json.loads(line)
        seal = row.pop("hash")
        if row["n"] != count or row["prev"] != previous or digest(json.dumps(row, sort_keys=True).encode()) != seal:
            raise ValueError(f"Broken event chain at {count}")
        previous = seal
        if public and row["kind"] in ("dispatch", "receipt"):
            run, binding = row["run_id"], row["bundle_sha256"]
            if row["kind"] == "dispatch":
                if run in dispatches:
                    raise ValueError("Duplicate dispatch")
                dispatches[run] = binding
            else:
                if run in receipts or dispatches.get(run) != binding:
                    raise ValueError("Unmatched receipt")
                receipts[run] = binding
                decisions.add(row["decision"])
        if row["kind"] == "resolution":
            if public:
                target, action = row["target"], row["action"]
            else:
                refs = [h for k, h in row["evidence"].items() if k.endswith("-override.json")]
                if len(refs) != 1 or not re.fullmatch("[0-9a-f]{64}", refs[0]):
                    raise ValueError("Expected one resolution receipt")
                path = root / "objects" / refs[0]
                if path.is_symlink() or digest(path.read_bytes()) != refs[0]:
                    raise ValueError("Invalid resolution reference")
                result = json.loads(path.read_bytes())["resolution"]
                core = {k: v for k, v in result.items() if k not in ("resolution_sha256", "recorded_at")}
                if (result["resolution_sha256"] != canonical(core) or result["actor"] != "human"
                        or not result["reason"].strip()):
                    raise ValueError("Invalid human resolution")
                target, action = result["target_decision_sha256"], result["action"]
            if target not in decisions or target in resolved or action != "override":
                raise ValueError("Unmatched or duplicate human override")
            resolved.add(target)
        for ref, sha in row["evidence"].items():
            if not re.fullmatch("[0-9a-f]{64}", sha):
                raise ValueError("Malformed content reference")
            if public:
                continue
            path = root / "objects" / sha
            if path.is_symlink() or digest(path.read_bytes()) != sha:
                raise ValueError(f"Modified object {sha} at {count}")
            objects.add(sha)
            if row["kind"] == "dispatch" and ref.endswith("context_bundle.json"):
                packet = json.loads(path.read_bytes())
                run = packet["run_id"]
                core = {k: v for k, v in packet.items() if k not in ("created_at", "bundle_sha256", "protocol")}
                prompt_ref = next(v for k, v in row["evidence"].items() if k.endswith("/prompt.md"))
                prompt = (root / "objects" / prompt_ref).read_text(encoding="utf-8")
                if canonical(core) != packet["bundle_sha256"] or canonical(prompt) != packet["prompt_sha256"]:
                    raise ValueError(f"Invalid task packet {run}")
                if run in dispatches:
                    raise ValueError(f"Repeated run {run}")
                dispatches[run] = packet["bundle_sha256"]
            if row["kind"] == "receipt" and ref.endswith(".receipt.json"):
                data = json.loads(path.read_bytes())
                packet, decision = data["bundle"], data["decision"]
                payload_ref = next(v for k, v in row["evidence"].items() if k.endswith(".response.json"))
                response = json.loads((root / "objects" / payload_ref).read_bytes())
                core = {k: v for k, v in decision.items() if k not in ("decision_sha256", "recorded_at")}
                if (canonical(core) != decision["decision_sha256"] or response != decision["payload"]
                        or any(decision[k] != packet[k] for k in ("person_id", "run_id", "protocol", "bundle_sha256"))):
                    raise ValueError(f"Modified decision at {count}")
                run = packet["run_id"]
                if run in receipts or dispatches.get(run) != packet["bundle_sha256"]:
                    raise ValueError(f"Unmatched receipt {run}")
                receipts[run] = packet["bundle_sha256"]
                decisions.add(decision["decision_sha256"])
        if count == through:
            break
    if not count or (through and count != through) or (expected and previous != expected):
        raise ValueError("Archive does not match the supplied checkpoint")
    return dict(events=count, head=previous, objects=len(objects), dispatches=len(dispatches),
                receipts=len(receipts), open_runs=sorted(dispatches.keys() - receipts.keys()),
                human_overrides=len(resolved), mode="public summary only" if public else "local evidence")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--head")
    parser.add_argument("--public", action="store_true")
    parser.add_argument("--through", type=int)
    args = parser.parse_args()
    print(json.dumps(verify(args.root, expected=args.head, public=args.public, through=args.through), indent=2))
