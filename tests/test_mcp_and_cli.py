"""Tests for the JSON-RPC 2.0 MCP stdio server and the `persona-org` CLI."""

from __future__ import annotations

import io
import json
from pathlib import Path

from persona_org import PersonaMCPServer, scaffold_workspace
from persona_org.cli import main as cli_main


def test_mcp_server_full_stdio_workflow(tmp_path: Path) -> None:
    ws = tmp_path / "mcp_ws"
    scaffold_workspace("paper-iteration", ws)
    work = ws / "paper_a"
    (work / "paper").mkdir(parents=True)
    (work / "paper" / "main.tex").write_text("Authors: Secret\nPaper body.\n", encoding="utf-8")

    server = PersonaMCPServer()

    # 1. initialize + tools/list + persona_validate + persona_list_providers via stdio stream
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "persona_validate", "arguments": {"workspace": str(ws)}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "persona_list_providers", "arguments": {}},
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "persona_bundle",
                "arguments": {
                    "workspace": str(ws),
                    "work_dir": str(work),
                    "task": "blind_review",
                    "prompt": "Review cold",
                },
            },
        },
    ]
    inp = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    out = io.StringIO()
    server.serve_stdio(stdin=inp, stdout=out)

    responses = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
    assert len(responses) == 5  # notification produces no response
    assert responses[0]["result"]["serverInfo"]["name"] == "persona-org"
    tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
    assert {"persona_validate", "persona_bundle", "persona_run", "persona_ingest", "persona_decide", "persona_memory"} <= tool_names

    val_payload = json.loads(responses[2]["result"]["content"][0]["text"])
    assert val_payload["status"] == "valid"

    prov_payload = json.loads(responses[3]["result"]["content"][0]["text"])
    assert any(p["name"] == "openai" for p in prov_payload["providers"])

    bundle_payload = json.loads(responses[4]["result"]["content"][0]["text"])
    assert bundle_payload["anonymized"] is True
    run_id = bundle_payload["run_id"]

    # 2. Ingest via MCP tools/call
    ing_resp = server.handle_request(
        {
            "jsonrpc": "2.0",
            "id": 6,
            "method": "tools/call",
            "params": {
                "name": "persona_ingest",
                "arguments": {
                    "workspace": str(ws),
                    "work_dir": str(work),
                    "run_id": run_id,
                    "model_family": "anthropic",
                    "response": {
                        "verdict": "Clear Accept",
                        "overall": 8.0,
                        "fatal_flaw_severity": "none",
                        "fatal_flaws": [],
                        "minor_issues": [],
                        "required_fixes_for_accept": [],
                    },
                },
            },
        }
    )
    assert ing_resp is not None
    assert ing_resp["result"]["isError"] is False
    ing_data = json.loads(ing_resp["result"]["content"][0]["text"])
    assert ing_data["decision"]["verdict"] == "Clear Accept"


def test_cli_init_validate_providers_and_dry_run(tmp_path: Path, capsys) -> None:
    dest = tmp_path / "cli_proj"
    rc = cli_main(["init", "--template", "code-review", "--dest", str(dest)])
    assert rc == 0
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["status"] == "initialized"

    rc = cli_main(["--workspace", str(dest), "validate"])
    assert rc == 0
    val_out = json.loads(capsys.readouterr().out)
    assert val_out["status"] == "valid"
    assert val_out["team"] == "code-review"

    rc = cli_main(["--workspace", str(dest), "providers"])
    assert rc == 0
    prov_out = json.loads(capsys.readouterr().out)
    names = {p["name"] for p in prov_out["providers"]}
    assert {"openai", "anthropic", "gemini", "deepseek", "ollama", "claude-cli", "subagent"} <= names

    # Run a dry-run step via CLI
    work = dest / "pr1"
    work.mkdir()
    (work / "SPEC.md").write_text("# Spec\n", encoding="utf-8")
    (work / "changes.diff").write_text("+ok = True\n", encoding="utf-8")
    fixtures = tmp_path / "fixtures.json"
    fixtures.write_text(
        json.dumps(
            {
                "blind_reviewer": {
                    "verdict": "APPROVE",
                    "severity": "none",
                    "findings": [],
                    "required_fixes": [],
                }
            }
        ),
        encoding="utf-8",
    )
    rc = cli_main(
        [
            "--workspace",
            str(dest),
            "run",
            "--work-dir",
            str(work),
            "--task",
            "blind_review",
            "--prompt",
            "Review PR",
            "--provider",
            "dry-run",
            "--dry-run-json",
            str(fixtures),
        ]
    )
    assert rc == 0
    run_out = json.loads(capsys.readouterr().out)
    assert run_out["status"] == "COMPLETED"
    assert run_out["decision"]["verdict"] == "APPROVE"
