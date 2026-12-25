"""Local coding CLI agent providers with automatic isolated tmpdir + tool lockdown for blind/read-only personas."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

from ..spec import normalize_family
from .base import ProviderError, extract_json_object


CLI_PRESETS: dict[str, dict[str, Any]] = {
    "claude-cli": {
        "binary": "claude",
        "family": "anthropic",
        "args": ["-p", "{prompt}", "--output-format", "text"],
        "read_only_args": ["-p", "{prompt}", "--output-format", "text", "--tools", ""],
        "read_only_isolation_mode": "cli_no_tools_tmpdir",
    },
    "codex-cli": {
        "binary": "codex",
        "family": "openai",
        "args": ["exec", "{prompt}"],
        "read_only_args": ["exec", "--sandbox", "read-only", "{prompt}"],
        "read_only_isolation_mode": "cli_readonly_tmpdir",
    },
    "gemini-cli": {
        "binary": "gemini",
        "family": "google",
        "args": ["-p", "{prompt}", "--yolo"],
        "read_only_args": ["-p", "{prompt}"],
        "read_only_isolation_mode": "cli_readonly_tmpdir",
        "env": {"GEMINI_CLI_TRUST_WORKSPACE": "true"},
        "read_only_env": {},
    },
}


class CLIAgentProvider:
    """Executes a stateless local coding CLI agent.

    - For `workspace_write` / `sandbox_exec` non-anonymized personas: runs in `bundle["work_dir"]`
      so the agent can edit files and run verification commands (`cli_workspace_write`).
    - For `anonymized: true` or `tools_mode == "read_only"` personas: automatically runs in a
      fresh empty temporary directory with restricted/disabled tools and a sanitized copy of
      `prompt.md`, preventing side-channel reads of `.team/decisions.jsonl` or workspace paths.
    """

    def __init__(
        self,
        *,
        name: str = "claude-cli",
        binary: str | None = None,
        args: list[str] | tuple[str, ...] | None = None,
        read_only_args: list[str] | tuple[str, ...] | None = None,
        family: str | None = None,
        model: str | None = None,
        timeout: int = 600,
        env_overrides: dict[str, str] | None = None,
    ) -> None:
        preset = CLI_PRESETS.get(name, {})
        self.name = name
        self.binary = binary or preset.get("binary") or name.removesuffix("-cli")
        self.args = tuple(args) if args is not None else tuple(preset.get("args") or ("-p", "{prompt}"))
        self.read_only_args = (
            tuple(read_only_args)
            if read_only_args is not None
            else tuple(preset.get("read_only_args") or self.args)
        )
        self.read_only_isolation_mode = str(
            preset.get("read_only_isolation_mode") or "cli_isolated_tmpdir"
        )
        self.model = model
        self.family = normalize_family(family or preset.get("family") or self.binary, model=model)
        self.timeout = timeout
        self.env_overrides = {**(preset.get("env") or {}), **(env_overrides or {})}
        self.read_only_env_overrides = {
            **(preset.get("read_only_env") or {}),
            **(env_overrides or {}),
        }

    def is_available(self) -> bool:
        return shutil.which(self.binary) is not None

    @staticmethod
    def _needs_isolation(bundle: dict[str, Any]) -> bool:
        return bool(bundle.get("anonymized")) or bundle.get("tools_mode") == "read_only"

    def build_command(
        self,
        bundle: dict[str, Any],
        *,
        prompt: str,
        effective_prompt_path: Path,
        effective_work_dir: Path,
        isolated: bool,
    ) -> list[str]:
        template = self.read_only_args if isolated else self.args
        cmd = [self.binary]
        for token in template:
            cmd.append(
                token.replace("{prompt}", prompt)
                .replace("{prompt_path}", str(effective_prompt_path))
                .replace("{work_dir}", str(effective_work_dir))
            )
        return cmd

    def run(self, bundle: dict[str, Any], prompt_path: Path) -> dict[str, Any]:
        if not self.is_available():
            raise ProviderError(
                f"CLI binary {self.binary!r} not found on PATH for provider {self.name!r}"
            )
        prompt = prompt_path.read_text(encoding="utf-8")
        isolated = self._needs_isolation(bundle)
        env = os.environ.copy()
        env.update(self.read_only_env_overrides if isolated else self.env_overrides)

        if isolated:
            isolation_mode = self.read_only_isolation_mode
            with tempfile.TemporaryDirectory(prefix="persona_org_iso_") as tmpdir:
                iso_dir = Path(tmpdir)
                iso_prompt = iso_dir / "prompt.md"
                iso_prompt.write_text(prompt, encoding="utf-8")
                cmd = self.build_command(
                    bundle,
                    prompt=prompt,
                    effective_prompt_path=iso_prompt,
                    effective_work_dir=iso_dir,
                    isolated=True,
                )
                proc = subprocess.run(
                    cmd,
                    cwd=str(iso_dir),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout,
                    env=env,
                )
        else:
            isolation_mode = "cli_workspace_write"
            work_dir = Path(bundle["work_dir"])
            cmd = self.build_command(
                bundle,
                prompt=prompt,
                effective_prompt_path=prompt_path,
                effective_work_dir=work_dir,
                isolated=False,
            )
            proc = subprocess.run(
                cmd,
                cwd=str(work_dir),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                env=env,
            )

        if proc.returncode != 0:
            raise ProviderError(
                f"{self.name} failed (rc={proc.returncode}): {(proc.stderr or proc.stdout)[:400]}"
            )
        parsed = extract_json_object(proc.stdout)
        return {
            "status": "COMPLETED",
            "provider": self.name,
            "model_family": self.family,
            "model_id": self.model or self.binary,
            "isolation_mode": isolation_mode,
            "response": parsed,
        }
