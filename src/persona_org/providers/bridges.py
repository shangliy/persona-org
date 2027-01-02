"""Interactive Subagent Bridge, Dry-Run fixture, Callable SDK, and optional LiteLLM adapters."""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any, Callable

from ..spec import normalize_family
from .base import ProviderError, extract_json_object


class SubagentBridgeProvider:
    """Emits an isolated prompt.md + dispatch.json for interactive host/IDE subagent delegation."""

    def __init__(self, *, name: str = "subagent", family: str = "subagent") -> None:
        self.name = name
        self.family = family
        self.model = None

    def is_available(self) -> bool:
        return True

    def run(self, bundle: dict[str, Any], prompt_path: Path) -> dict[str, Any]:
        bdir = prompt_path.parent
        dispatch_path = bdir / "dispatch.json"
        response_target = bdir / "response.json"
        eligible = bundle["model_policy"]["eligible_families"]
        default_fam = "openai" if eligible == ["any"] else eligible[0]
        payload = {
            "status": "AWAITING_SUBAGENT_DISPATCH",
            "run_id": bundle["run_id"],
            "persona": bundle["persona"],
            "role_type": bundle["role_type"],
            "eligible_families": eligible,
            "disallowed_families": bundle["model_policy"].get("disallowed_families", []),
            "anonymized": bundle["anonymized"],
            "prompt_path": str(prompt_path),
            "expected_response_path": str(response_target),
            "ingest_command": shlex.join([
                "porg", "--workspace", str(bundle["workspace_root"]), "--team", bundle["team"],
                "ingest", "--work-dir", str(bundle["work_dir"]), "--run-id", bundle["run_id"],
                "--response", str(response_target), "--model-family", default_fam,
            ]),
        }
        dispatch_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        return payload


class DryRunProvider:
    """Deterministic offline provider for CI unit tests and workflow dry-runs."""

    def __init__(
        self,
        responses: dict[str, Any],
        *,
        name: str = "dry-run",
        model_family: str | None = None,
    ) -> None:
        self.name = name
        self.responses = responses
        self.forced_family = model_family
        self.family = normalize_family(model_family or "dry-run")
        self.model = "dry-run-fixture"
        self.calls: list[dict[str, Any]] = []
        self._call_counts: dict[str, int] = {}

    def is_available(self) -> bool:
        return True

    def run(self, bundle: dict[str, Any], prompt_path: Path) -> dict[str, Any]:
        persona = bundle["persona"]
        eligible = bundle["model_policy"]["eligible_families"]
        disallowed = set(bundle["model_policy"].get("disallowed_families") or ())
        if self.forced_family:
            family = normalize_family(self.forced_family)
        elif eligible == ["any"]:
            for cand in ("anthropic", "openai", "google", "deepseek"):
                if cand not in disallowed:
                    family = cand
                    break
            else:
                family = "dry-run"
        else:
            family = normalize_family(eligible[0])

        idx = self._call_counts.get(persona, 0)
        self._call_counts[persona] = idx + 1
        self.calls.append(
            {
                "run_id": bundle["run_id"],
                "persona": persona,
                "model_family": family,
                "prompt_path": str(prompt_path),
                "call_index": idx,
            }
        )
        if persona not in self.responses:
            raise KeyError(f"DryRunProvider has no fixture response for persona {persona!r}")
        entry = self.responses[persona]
        if isinstance(entry, list):
            resp = entry[min(idx, len(entry) - 1)]
        elif callable(entry):
            resp = entry(bundle, prompt_path, idx)
        else:
            resp = entry
        return {
            "status": "COMPLETED",
            "provider": self.name,
            "model_family": family,
            "model_id": self.model,
            "isolation_mode": "dry_run",
            "response": resp,
        }


class CallableProvider:
    """Python SDK adapter wrapping any user-supplied callable(prompt_text, bundle) -> dict | str."""

    def __init__(
        self,
        fn: Callable[[str, dict[str, Any]], Any],
        *,
        name: str = "custom",
        family: str = "custom",
        model: str = "custom",
    ) -> None:
        self._fn = fn
        self.name = name
        self.family = normalize_family(family, model=model)
        self.model = model

    def is_available(self) -> bool:
        return True

    def run(self, bundle: dict[str, Any], prompt_path: Path) -> dict[str, Any]:
        prompt = prompt_path.read_text(encoding="utf-8")
        raw = self._fn(prompt, bundle)
        parsed = raw if isinstance(raw, dict) else extract_json_object(str(raw))
        return {
            "status": "COMPLETED",
            "provider": self.name,
            "model_family": self.family,
            "model_id": self.model,
            "isolation_mode": "callable_sdk",
            "response": parsed,
        }


class LiteLLMProvider:
    """Optional adapter using `litellm.completion` (supports 100+ providers when installed)."""

    def __init__(
        self,
        *,
        model: str,
        name: str = "litellm",
        family: str | None = None,
        temperature: float = 0.2,
        timeout: int = 300,
    ) -> None:
        self.name = name
        self.model = model
        self.family = normalize_family(family or "litellm", model=model)
        self.temperature = temperature
        self.timeout = timeout

    def is_available(self) -> bool:
        try:
            import litellm  # noqa: F401
            return True
        except ImportError:
            return False

    def run(self, bundle: dict[str, Any], prompt_path: Path) -> dict[str, Any]:
        try:
            import litellm
        except ImportError as exc:
            raise ProviderError(
                "LiteLLMProvider requires `pip install persona-org[litellm]`"
            ) from exc
        prompt = prompt_path.read_text(encoding="utf-8")
        resp = litellm.completion(
            model=self.model,
            temperature=self.temperature,
            timeout=self.timeout,
            messages=[
                {
                    "role": "system",
                    "content": "Follow the Persona Contract and return a single valid JSON object.",
                },
                {"role": "user", "content": prompt},
            ],
        )
        content = str(resp.choices[0].message.content or "")
        return {
            "status": "COMPLETED",
            "provider": self.name,
            "model_family": self.family,
            "model_id": self.model,
            "isolation_mode": "litellm_stateless",
            "response": extract_json_object(content),
        }
