"""Zero-dependency JSON-RPC 2.0 MCP stdio server (`porg mcp`) for Claude Code, Cursor, Codex, and Antigravity."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, TextIO

from . import __version__
from .dx import compute_next_action
from .providers import ProviderRegistry
from .scheduler import TaskScheduler
from .spec import validate_organization


PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "persona-org", "version": __version__}


MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "persona_validate",
        "description": "Fail-closed validation of personas/*/PERSONA.md, memory.yaml, and TEAM.yaml in a workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string", "description": "Workspace root containing personas/ and teams/"},
                "team": {"type": "string", "description": "Optional team directory name under teams/"},
            },
            "required": ["workspace"],
        },
    },
    {
        "name": "persona_list_providers",
        "description": "Detect available LLM APIs, local OpenAI-compatible servers, and coding CLIs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "providers_config": {"type": "string", "description": "Optional path to providers.yaml"},
            },
        },
    },
    {
        "name": "persona_next",
        "description": "Deterministic state-machine guide returning the exact next step (CONFIRM_CRITERIA, REQUEST_DECISION_EVIDENCE, INGEST_PENDING_RUN, DISPATCH_BLIND_SUBAGENT, DISPATCH_BUILDER, DISPATCH_ADVISOR, ASK_HUMAN_HITL, or DONE).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
                "work_dir": {"type": "string"},
                "team": {"type": "string"},
            },
            "required": ["workspace"],
        },
    },
    {
        "name": "persona_status",
        "description": "Inspect .team state machine, decision count, and pending HITL or memory proposals.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
                "work_dir": {"type": "string"},
                "team": {"type": "string"},
            },
            "required": ["workspace", "work_dir"],
        },
    },
    {
        "name": "persona_bundle",
        "description": "Compile a SHA-256 sealed, ACL-isolated context bundle and prompt.md for one persona (supports anonymized blind review).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
                "work_dir": {"type": "string"},
                "team": {"type": "string"},
                "task": {"type": "string", "description": "Task route name from TEAM.yaml"},
                "prompt": {"type": "string", "description": "Task instruction for this step"},
                "persona": {"type": "string"},
                "protocol": {"type": "string"},
                "domain": {"type": "string"},
                "context_tags": {"type": "object", "description": "Optional key-value tags for T2 memory filtering (e.g. channel, format, stack)"},
            },
            "required": ["workspace", "work_dir", "task", "prompt"],
        },
    },
    {
        "name": "persona_run",
        "description": "Run one persona step through a chosen or auto-selected provider (API, CLI, or subagent bridge).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
                "work_dir": {"type": "string"},
                "team": {"type": "string"},
                "task": {"type": "string"},
                "prompt": {"type": "string"},
                "persona": {"type": "string"},
                "protocol": {"type": "string"},
                "provider": {"type": "string", "description": "auto, openai, anthropic, gemini, deepseek, openrouter, ollama, claude-cli, codex-cli, gemini-cli, subagent"},
                "model": {"type": "string"},
                "base_url": {"type": "string"},
                "domain": {"type": "string"},
                "context_tags": {"type": "object", "description": "Optional key-value tags for T2 memory filtering"},
            },
            "required": ["workspace", "work_dir", "task", "prompt"],
        },
    },
    {
        "name": "persona_ingest",
        "description": "Verify and ingest a persona JSON response for a previously bundled run_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
                "work_dir": {"type": "string"},
                "team": {"type": "string"},
                "run_id": {"type": "string"},
                "response": {"type": "object", "description": "JSON response matching persona decision_contract"},
                "model_family": {"type": "string"},
                "protocol": {"type": "string"},
                "waive_heterogeneity_reason": {
                    "type": "string",
                    "description": "Explicit auditable waiver for single-host offline subagent sessions",
                },
            },
            "required": ["workspace", "work_dir", "run_id", "response", "model_family"],
        },
    },
    {
        "name": "persona_decide",
        "description": "Approve or override a pending HITL gated decision.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
                "work_dir": {"type": "string"},
                "team": {"type": "string"},
                "decision_id": {"type": "string"},
                "action": {"type": "string", "enum": ["approve", "override"]},
                "reason": {"type": "string"},
            },
            "required": ["workspace", "work_dir", "decision_id", "action"],
        },
    },
    {
        "name": "persona_memory",
        "description": "List, propose, approve, reject, or consolidate T2/T3 long-term memory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "workspace": {"type": "string"},
                "work_dir": {"type": "string"},
                "team": {"type": "string"},
                "action": {"type": "string", "enum": ["list", "propose", "approve", "reject", "consolidate"]},
                "tier": {"type": "string", "enum": ["T2", "T3"]},
                "persona": {"type": "string"},
                "entry": {"type": "object"},
                "proposal_id": {"type": "string"},
                "reason": {"type": "string"},
                "status": {"type": "string"},
            },
            "required": ["workspace", "work_dir", "action"],
        },
    },
]


class PersonaMCPServer:
    """Stateless JSON-RPC 2.0 MCP server handler (easily testable without sockets/threads)."""

    def _make_registry(self, workspace: Path | None = None, providers_config: str | None = None) -> ProviderRegistry:
        reg = ProviderRegistry()
        cfg_path = Path(providers_config) if providers_config else (workspace / "providers.yaml" if workspace else None)
        if cfg_path and cfg_path.is_file():
            reg.load_config(cfg_path)
        return reg

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "persona_validate":
            return validate_organization(
                Path(args["workspace"]),
                team_name=args.get("team"),
            )
        if name == "persona_list_providers":
            reg = self._make_registry(providers_config=args.get("providers_config"))
            return {"providers": reg.detect_available()}

        ws = Path(args["workspace"])
        wd = Path(args.get("work_dir") or ws)
        sched = TaskScheduler(wd, workspace_root=ws, team_name=args.get("team"))

        if name == "persona_next":
            return compute_next_action(sched)
        if name == "persona_status":
            return {
                "state": sched.load_state(),
                "decisions_count": len(sched.bb.read_decisions()),
                "pending_memory_proposals": len(sched.memory.list_proposals(status="pending")),
            }
        if name == "persona_bundle":
            return sched.prepare_step(
                args["task"],
                task_prompt=args["prompt"],
                persona_name=args.get("persona"),
                protocol=args.get("protocol"),
                domain=args.get("domain") or "general",
                context_tags=args.get("context_tags"),
            )
        if name == "persona_run":
            reg = self._make_registry(workspace=ws)
            spec, _ = sched._resolve_persona_and_protocol(
                args["task"], args.get("persona"), args.get("protocol")
            )
            disallowed = sched._disallowed_families(spec, sched.load_state())
            prov = sched.resolve_provider(
                reg,
                spec,
                disallowed_families=disallowed,
                explicit_provider=args.get("provider") or "auto",
                model=args.get("model"),
                base_url=args.get("base_url"),
            )
            return sched.run_step(
                args["task"],
                provider=prov,
                task_prompt=args["prompt"],
                persona_name=spec.name,
                protocol=args.get("protocol"),
                domain=args.get("domain") or "general",
                context_tags=args.get("context_tags"),
            )
        if name == "persona_ingest":
            return sched.ingest_response(
                args["run_id"],
                args["response"],
                model_family=args["model_family"],
                protocol=args.get("protocol"),
                heterogeneity_waiver_reason=args.get("waive_heterogeneity_reason"),
            )
        if name == "persona_decide":
            return sched.resolve_human_decision(
                args["decision_id"],
                action=args["action"],
                reason=args.get("reason") or "",
            )
        if name == "persona_memory":
            act = args["action"]
            if act == "list":
                return {"proposals": sched.memory.list_proposals(status=args.get("status"))}
            if act == "propose":
                return sched.memory.propose(
                    args["tier"],
                    entry=args["entry"],
                    target_persona=args.get("persona"),
                    reason=args.get("reason") or "",
                )
            if act == "approve":
                return sched.memory.approve(args["proposal_id"], note=args.get("reason") or "")
            if act == "reject":
                return sched.memory.reject(args["proposal_id"], reason=args.get("reason") or "rejected")
            if act == "consolidate":
                return sched.memory.consolidate(args["persona"])
            raise ValueError(f"Unknown memory action: {act!r}")

        raise ValueError(f"Unknown MCP tool: {name!r}")

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params") or {}

        # Notifications (no id) do not get a response
        if method and method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                result: Any = {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": MCP_TOOLS}
            elif method == "tools/call":
                tool_name = params.get("name")
                arguments = params.get("arguments") or {}
                out = self.call_tool(str(tool_name), dict(arguments))
                result = {
                    "content": [
                        {"type": "text", "text": json.dumps(out, indent=2, ensure_ascii=False)}
                    ],
                    "isError": False,
                }
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            if method == "tools/call":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }

    def serve_stdio(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> None:
        inp = stdin or sys.stdin
        out = stdout or sys.stdout
        for line in inp:
            s = line.strip()
            if not s:
                continue
            try:
                req = json.loads(s)
            except json.JSONDecodeError as exc:
                resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
            else:
                resp = self.handle_request(req)
            if resp is not None:
                out.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out.flush()
