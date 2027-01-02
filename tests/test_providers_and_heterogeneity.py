"""Tests for HTTP providers (OpenAI-compat, Anthropic, Gemini), CLI providers, providers.yaml, and model heterogeneity."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import stat
import sys
import threading
import pytest

from persona_org import (
    AnthropicProvider,
    CLIAgentProvider,
    GeminiProvider,
    OpenAICompatibleProvider,
    PersonaOrg,
    ProviderError,
    ProviderRegistry,
    normalize_family,
    scaffold_workspace,
)


def _start_mock_server(handler_cls: type[BaseHTTPRequestHandler]) -> tuple[HTTPServer, str]:
    srv = HTTPServer(("127.0.0.1", 0), handler_cls)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{port}"


def test_family_normalization_catches_aliases_and_gateways() -> None:
    assert normalize_family("claude") == "anthropic"
    assert normalize_family("claude-cli") == "anthropic"
    assert normalize_family("codex-cli") == "openai"
    assert normalize_family("gemini-cli") == "google"
    assert normalize_family("openrouter", model="anthropic/claude-3.7-sonnet") == "anthropic"
    assert normalize_family("openrouter", model="deepseek/deepseek-r1") == "deepseek"
    assert normalize_family("ollama", model="qwen2.5:14b") == "qwen"


def test_openai_anthropic_gemini_http_providers_end_to_end(tmp_path: Path) -> None:
    review_json = {
        "verdict": "Borderline Accept",
        "overall": 7.0,
        "fatal_flaw_severity": "minor",
        "fatal_flaws": [],
        "minor_issues": ["Fix typo"],
        "required_fixes_for_accept": [],
    }
    captured_paths: list[str] = []

    class MockHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            captured_paths.append(self.path)
            if self.path.endswith("/chat/completions"):
                body = {"choices": [{"message": {"content": json.dumps(review_json)}}]}
            elif self.path.endswith("/v1/messages"):
                body = {"content": [{"type": "text", "text": json.dumps(review_json)}]}
            elif ":generateContent" in self.path:
                body = {
                    "candidates": [
                        {"content": {"parts": [{"text": json.dumps(review_json)}]}}
                    ]
                }
            else:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv, base = _start_mock_server(MockHandler)
    try:
        ws = tmp_path / "ws"
        scaffold_workspace("paper-iteration", ws)
        work = ws / "paper1"
        (work / "paper").mkdir(parents=True)
        (work / "paper" / "main.tex").write_text("Draft v1\n", encoding="utf-8")
        org = PersonaOrg(ws, work_dir=work, team="paper-iteration")

        # 1. OpenAI-compatible (e.g. DeepSeek/Ollama/OpenAI)
        p_oai = OpenAICompatibleProvider(
            name="deepseek",
            base_url=f"{base}/v1",
            model="deepseek-chat",
            api_key="test-key",
        )
        r1 = org.run_step("blind_review", prompt="Review 1", provider=p_oai)
        assert r1["status"] == "COMPLETED"
        assert r1["decision"]["model_family"] == "deepseek"
        assert r1["decision"]["isolation_mode"] == "http_stateless"
        assert r1["decision"]["verdict"] == "Borderline Accept"

        # 2. Anthropic native
        p_ant = AnthropicProvider(base_url=base, api_key="test-key", model="claude-sonnet-4-20250514")
        r2 = org.run_step("blind_review", prompt="Review 2", provider=p_ant)
        assert r2["decision"]["model_family"] == "anthropic"

        # 3. Gemini native
        p_gem = GeminiProvider(base_url=f"{base}/v1beta", api_key="test-key", model="gemini-2.5-pro")
        r3 = org.run_step("blind_review", prompt="Review 3", provider=p_gem)
        assert r3["decision"]["model_family"] == "google"

        assert len(captured_paths) == 3
    finally:
        srv.shutdown()


def test_cli_agent_provider_and_heterogeneity_enforcement(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    scaffold_workspace("paper-iteration", ws)
    work = ws / "study"
    (work / "paper").mkdir(parents=True)
    (work / "paper" / "main.tex").write_text("Initial manuscript\n", encoding="utf-8")

    # Create a tiny executable mock CLI that edits paper/main.tex and prints valid JSON
    cli_bin = tmp_path / "mock_claude_cli.py"
    cli_bin.write_text(
        f"""#!{sys.executable}
import json, pathlib, sys
p = pathlib.Path("paper/main.tex")
p.write_text(p.read_text() + "\\nRevised by CLI\\n")
print(json.dumps({{
    "verdict": "REVISION_READY",
    "edits_applied": ["Updated paper/main.tex"],
    "verification_results": {{"pages": 9}},
    "remaining_risks": []
}}))
""",
        encoding="utf-8",
    )
    cli_bin.chmod(cli_bin.stat().st_mode | stat.S_IEXEC)

    # First record a prior reviewer verdict so EVIDENCE_REBUTTAL has a prior decision
    org = PersonaOrg(ws, work_dir=work, team="paper-iteration")
    b_rev = org.scheduler.prepare_step("blind_review", task_prompt="Review v1")
    org.scheduler.ingest_response(
        b_rev["run_id"],
        {
            "verdict": "Borderline Reject",
            "rationale": "The draft lacks a verifiable comparison.",
            "verified_defects": [dict(requirement="Include baseline results", slot="manuscript",
                                      quote="Initial manuscript", counterexample="Try to reproduce the baseline.")],
            "overall": 5.5,
            "fatal_flaw_severity": "moderate",
            "fatal_flaws": ["Fix table"],
            "minor_issues": [],
            "required_fixes_for_accept": ["Fix table"],
        },
        model_family="openai",
    )

    # CLIAgentProvider executes inside work_dir, edits paper/main.tex during its turn,
    # and EVIDENCE_REBUTTAL verifies the SHA-256 change at ingestion time!
    cli_prov = CLIAgentProvider(
        name="mock-claude",
        binary=str(cli_bin),
        args=["{prompt_path}"],
        family="anthropic",
    )
    res_stu = org.run_step("student_revise", prompt="Apply fixes", provider=cli_prov)
    assert res_stu["status"] == "COMPLETED"
    assert res_stu["decision"]["model_family"] == "anthropic"
    assert res_stu["decision"]["isolation_mode"] == "cli_workspace_write"
    assert "Revised by CLI" in (work / "paper" / "main.tex").read_text(encoding="utf-8")

    # Now professor has distinct_family_from: [phd_student] -> anthropic must be REJECTED!
    reg = ProviderRegistry()
    prof_spec = org.scheduler.personas["professor"]
    disallowed = org.scheduler._disallowed_families(prof_spec, org.scheduler.load_state())
    assert "anthropic" in disallowed
    with pytest.raises(ProviderError, match="distinct_family_from"):
        reg.resolve_for_persona(
            prof_spec,
            disallowed_families=disallowed,
            explicit_provider="anthropic",
        )


def test_providers_yaml_custom_endpoint_loaded(tmp_path: Path) -> None:
    cfg = tmp_path / "providers.yaml"
    cfg.write_text(
        """schema_version: 1
providers:
  corp_gateway:
    kind: openai_compat
    base_url: http://127.0.0.1:9999/v1
    model: qwen2.5-coder:32b
    family: qwen
    require_api_key: false
persona_bindings:
  reviewer: corp_gateway
""",
        encoding="utf-8",
    )
    reg = ProviderRegistry()
    reg.load_config(cfg)
    p = reg.get("corp_gateway")
    assert p.is_available() is True
    assert p.family == "qwen"
    assert reg.persona_bindings["reviewer"] == "corp_gateway"


def test_cli_blind_and_readonly_auto_isolation_blocks_workspace_snooping(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    scaffold_workspace("paper-iteration", ws)
    work = ws / "secret_paper"
    (work / "paper").mkdir(parents=True)
    (work / "paper" / "main.tex").write_text("Paper draft\n", encoding="utf-8")
    (work / "HANDOFF_SECRET.md").write_text("DO NOT SEE THIS", encoding="utf-8")

    # Mock CLI inspects its cwd, directory listing, argv, and prompt_path
    spy_cli = tmp_path / "spy_cli.py"
    spy_cli.write_text(
        f"""#!{sys.executable}
import json, os, pathlib, sys
cwd = pathlib.Path.cwd()
entries = sorted(p.name for p in cwd.iterdir())
argv = sys.argv[1:]
# Verify side-channel isolation: cwd must not contain .team or HANDOFF_SECRET.md
assert ".team" not in entries, f"Leaked .team in cwd: {{entries}}"
assert "HANDOFF_SECRET.md" not in entries, f"Leaked HANDOFF in cwd: {{entries}}"
assert "secret_paper" not in str(cwd), f"Leaked work_dir name in cwd: {{cwd}}"
assert "--locked-readonly" in argv, f"Expected read_only_args, got {{argv}}"
assert all("secret_paper" not in a for a in argv), f"Leaked real path in argv: {{argv}}"
print(json.dumps({{
    "verdict": "Borderline Accept",
    "overall": 7.0,
    "fatal_flaw_severity": "minor",
    "fatal_flaws": [],
    "minor_issues": [f"Isolated cwd entries: {{entries}}"],
    "required_fixes_for_accept": []
}}))
""",
        encoding="utf-8",
    )
    spy_cli.chmod(spy_cli.stat().st_mode | stat.S_IEXEC)

    org = PersonaOrg(ws, work_dir=work, team="paper-iteration")
    cli_prov = CLIAgentProvider(
        name="spy-cli",
        binary=str(spy_cli),
        args=["--write-mode", "{prompt_path}"],
        read_only_args=["--locked-readonly", "{prompt_path}"],
        family="anthropic",
    )
    res = org.run_step("blind_review", prompt="Audit cold.", provider=cli_prov)
    assert res["status"] == "COMPLETED"
    assert res["decision"]["isolation_mode"] == "cli_isolated_tmpdir"
    assert "['prompt.md']" in res["decision"]["payload"]["minor_issues"][0]


def test_builtin_cli_presets_lock_down_tools_in_isolated_mode(tmp_path: Path) -> None:
    dummy_bundle = {"work_dir": str(tmp_path), "anonymized": True, "tools_mode": "read_only"}
    p_claude = CLIAgentProvider(name="claude-cli")
    cmd_claude = p_claude.build_command(
        dummy_bundle,
        prompt="hello",
        effective_prompt_path=tmp_path / "prompt.md",
        effective_work_dir=tmp_path,
        isolated=True,
    )
    assert "--tools" in cmd_claude
    assert cmd_claude[cmd_claude.index("--tools") + 1] == ""
    assert p_claude.read_only_isolation_mode == "cli_no_tools_tmpdir"

    p_codex = CLIAgentProvider(name="codex-cli")
    cmd_codex = p_codex.build_command(
        dummy_bundle,
        prompt="hello",
        effective_prompt_path=tmp_path / "prompt.md",
        effective_work_dir=tmp_path,
        isolated=True,
    )
    assert "--sandbox" in cmd_codex
    assert cmd_codex[cmd_codex.index("--sandbox") + 1] == "read-only"
    assert p_codex.read_only_isolation_mode == "cli_readonly_tmpdir"

    p_gemini = CLIAgentProvider(name="gemini-cli")
    cmd_gemini = p_gemini.build_command(
        dummy_bundle,
        prompt="hello",
        effective_prompt_path=tmp_path / "prompt.md",
        effective_work_dir=tmp_path,
        isolated=True,
    )
    assert "--yolo" not in cmd_gemini
    assert "GEMINI_CLI_TRUST_WORKSPACE" not in p_gemini.read_only_env_overrides
    assert p_gemini.read_only_isolation_mode == "cli_readonly_tmpdir"

