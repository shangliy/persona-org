#!/usr/bin/env python3
"""Generate the Phase 1 segregated 8-task Terminal-Bench-format local sandbox suite and SHA-256 locked split_manifest.json."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

from persona_org import create_split_manifest


SUITE_ROOT = Path(__file__).resolve().parent / "local_tb_suite"
TASKS_ROOT = SUITE_ROOT / "tasks"
MANIFEST_PATH = SUITE_ROOT / "split_manifest.json"


def _write_task(
    tid: str,
    instruction: str,
    workspace_files: dict[str, str],
    test_outputs_py: str,
) -> None:
    tdir = TASKS_ROOT / tid
    if tdir.exists():
        shutil.rmtree(tdir)
    (tdir / "workspace").mkdir(parents=True)
    (tdir / "tests").mkdir(parents=True)
    (tdir / "task.yaml").write_text(
        f"task_id: {tid}\ninstruction: {json.dumps(instruction)}\ntimeout_sec: 15\n",
        encoding="utf-8",
    )
    for rel, content in workspace_files.items():
        fp = tdir / "workspace" / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    (tdir / "tests" / "test_outputs.py").write_text(test_outputs_py, encoding="utf-8")


def build_suite() -> dict:
    # --- DEV SPLIT (4 tasks) ---
    # 1. Clean working script (baseline pass)
    _write_task(
        "tb_dev_wordcount",
        "Run solve.py to count non-empty lines in notes.txt and write JSON {'lines': N} to output.json.",
        {
            "notes.txt": "alpha\nbeta\n\ngamma\n",
            "solve.py": (
                "import json, pathlib\n"
                "lines = [x for x in pathlib.Path('notes.txt').read_text().splitlines() if x.strip()]\n"
                "pathlib.Path('output.json').write_text(json.dumps({'lines': len(lines)}))\n"
            ),
        },
        (
            "import json, os, pathlib\n"
            "out = json.loads((pathlib.Path(os.environ['SANDBOX_DIR']) / 'output.json').read_text())\n"
            "assert out == {'lines': 3}, out\n"
        ),
    )

    # 2. Missing import NameError bug (recoverable via diagnostic stderr repair!)
    _write_task(
        "tb_dev_missing_import",
        "Run solve.py to serialize sorted unique items from items.txt into output.json.",
        {
            "items.txt": "pear\napple\npear\nbanana\n",
            "solve.py": (
                "import pathlib\n"
                "items = sorted(set(x.strip() for x in pathlib.Path('items.txt').read_text().splitlines() if x.strip()))\n"
                "pathlib.Path('output.json').write_text(json.dumps({'items': items}))\n"
            ),
        },
        (
            "import json, os, pathlib\n"
            "out = json.loads((pathlib.Path(os.environ['SANDBOX_DIR']) / 'output.json').read_text())\n"
            "assert out == {'items': ['apple', 'banana', 'pear']}, out\n"
        ),
    )

    # 3. Missing parent directory FileNotFoundError bug (recoverable via diagnostic stderr repair!)
    _write_task(
        "tb_dev_mkdir_parent",
        "Run solve.py to aggregate metrics.csv sums into reports/summary.json.",
        {
            "metrics.csv": "k,v\na,10\nb,15\na,5\n",
            "solve.py": (
                "import csv, json, pathlib\n"
                "totals = {}\n"
                "with open('metrics.csv') as f:\n"
                "    for row in csv.DictReader(f):\n"
                "        totals[row['k']] = totals.get(row['k'], 0) + int(row['v'])\n"
                "pathlib.Path('reports/summary.json').write_text(json.dumps(totals, sort_keys=True))\n"
            ),
        },
        (
            "import json, os, pathlib\n"
            "out = json.loads((pathlib.Path(os.environ['SANDBOX_DIR']) / 'reports/summary.json').read_text())\n"
            "assert out == {'a': 15, 'b': 15}, out\n"
        ),
    )

    # 4. Trailing-comma malformed JSON output (exit code 0, caught ONLY by pre-submit structural verifier!)
    _write_task(
        "tb_dev_json_hygiene",
        "Run solve.py to produce strict valid JSON in output.json without trailing commas.",
        {
            "raw.txt": "x=4\ny=7\n",
            "solve.py": (
                "import pathlib\n"
                "pairs = [l.split('=') for l in pathlib.Path('raw.txt').read_text().splitlines() if '=' in l]\n"
                "body = ',\\n'.join(f'  \"{k}\": {int(v)}' for k, v in pairs)\n"
                "pathlib.Path('output.json').write_text('{\\n' + body + ',\\n}\\n')\n"
            ),
        },
        (
            "import json, os, pathlib\n"
            "out = json.loads((pathlib.Path(os.environ['SANDBOX_DIR']) / 'output.json').read_text())\n"
            "assert out == {'x': 4, 'y': 7}, out\n"
        ),
    )

    # --- SEALED HELD-OUT SPLIT (4 disjoint tasks testing the same general defect classes on unseen data/structure) ---
    _write_task(
        "tb_ho_clean_sum",
        "Run solve.py to sum numbers in nums.txt and write JSON {'total': N} to output.json.",
        {
            "nums.txt": "12\n8\n20\n",
            "solve.py": (
                "import json, pathlib\n"
                "vals = [int(x) for x in pathlib.Path('nums.txt').read_text().splitlines() if x.strip()]\n"
                "pathlib.Path('output.json').write_text(json.dumps({'total': sum(vals)}))\n"
            ),
        },
        (
            "import json, os, pathlib\n"
            "out = json.loads((pathlib.Path(os.environ['SANDBOX_DIR']) / 'output.json').read_text())\n"
            "assert out == {'total': 40}, out\n"
        ),
    )

    _write_task(
        "tb_ho_missing_import",
        "Run solve.py to compute sha256 hex digest of payload.txt and write output.json.",
        {
            "payload.txt": "veriloop-held-out",
            "solve.py": (
                "import json, pathlib\n"
                "digest = hashlib.sha256(pathlib.Path('payload.txt').read_bytes()).hexdigest()\n"
                "pathlib.Path('output.json').write_text(json.dumps({'sha256': digest}))\n"
            ),
        },
        (
            "import hashlib, json, os, pathlib\n"
            "ws = pathlib.Path(os.environ['SANDBOX_DIR'])\n"
            "out = json.loads((ws / 'output.json').read_text())\n"
            "expected = hashlib.sha256(b'veriloop-held-out').hexdigest()\n"
            "assert out == {'sha256': expected}, out\n"
        ),
    )

    _write_task(
        "tb_ho_mkdir_nested",
        "Run solve.py to extract ERROR log count into artifacts/audit/errors.json.",
        {
            "app.log": "INFO boot\nERROR disk\nWARN retry\nERROR timeout\n",
            "solve.py": (
                "import json, pathlib\n"
                "n = sum(1 for l in pathlib.Path('app.log').read_text().splitlines() if l.startswith('ERROR'))\n"
                "pathlib.Path('artifacts/audit/errors.json').write_text(json.dumps({'errors': n}))\n"
            ),
        },
        (
            "import json, os, pathlib\n"
            "out = json.loads((pathlib.Path(os.environ['SANDBOX_DIR']) / 'artifacts/audit/errors.json').read_text())\n"
            "assert out == {'errors': 2}, out\n"
        ),
    )

    _write_task(
        "tb_ho_json_hygiene",
        "Run solve.py to emit strict valid JSON stats in output.json without trailing commas.",
        {
            "counts.txt": "ok:9\nfail:1\n",
            "solve.py": (
                "import pathlib\n"
                "rows = [l.split(':') for l in pathlib.Path('counts.txt').read_text().splitlines() if ':' in l]\n"
                "body = ',\\n'.join(f'  \"{k}\": {int(v)}' for k, v in rows)\n"
                "pathlib.Path('output.json').write_text('{\\n' + body + ',\\n}\\n')\n"
            ),
        },
        (
            "import json, os, pathlib\n"
            "out = json.loads((pathlib.Path(os.environ['SANDBOX_DIR']) / 'output.json').read_text())\n"
            "assert out == {'ok': 9, 'fail': 1}, out\n"
        ),
    )

    manifest = create_split_manifest(
        benchmark_id="persona-org-phase1-local-tb-format",
        benchmark_version="1.0.0-local-sandbox",
        tasks_root=TASKS_ROOT,
        dev_task_ids=[
            "tb_dev_wordcount",
            "tb_dev_missing_import",
            "tb_dev_mkdir_parent",
            "tb_dev_json_hygiene",
        ],
        held_out_task_ids=[
            "tb_ho_clean_sum",
            "tb_ho_missing_import",
            "tb_ho_mkdir_nested",
            "tb_ho_json_hygiene",
        ],
        output_path=MANIFEST_PATH,
    )
    return manifest


if __name__ == "__main__":
    m = build_suite()
    print(json.dumps({"manifest_path": str(MANIFEST_PATH), "manifest_sha256": m["manifest_sha256"], "dev": m["dev_task_ids"], "held_out": m["held_out_task_ids"]}, indent=2))
