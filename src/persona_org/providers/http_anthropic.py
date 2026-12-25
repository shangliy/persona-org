"""Zero-dependency native Anthropic Messages API provider."""

from __future__ import annotations

import os
from pathlib import Path
import time
from typing import Any

from ..billing import compute_cost_usd_with_provenance, parse_anthropic_usage
from .base import ProviderError, extract_json_object, http_post_json


class AnthropicProvider:
    """Calls Anthropic's /v1/messages endpoint directly via Python stdlib HTTP."""

    def __init__(
        self,
        *,
        name: str = "anthropic",
        model: str | None = None,
        api_key: str | None = None,
        api_key_env: str = "ANTHROPIC_API_KEY",
        base_url: str | None = None,
        max_tokens: int = 8192,
        temperature: float = 0.2,
        timeout: int = 300,
    ) -> None:
        self.name = name
        self.family = "anthropic"
        self.model = (
            model
            or os.environ.get("ANTHROPIC_MODEL")
            or "claude-sonnet-4-20250514"
        )
        self._explicit_api_key = api_key
        self.api_key_env = api_key_env
        self.base_url = (
            base_url
            or os.environ.get("ANTHROPIC_BASE_URL")
            or "https://api.anthropic.com"
        ).rstrip("/")
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.timeout = timeout

    def _resolve_api_key(self, scoped_env: dict[str, str] | None = None) -> str:
        if self._explicit_api_key:
            return self._explicit_api_key
        if scoped_env is not None:
            return str(scoped_env.get(self.api_key_env) or "").strip()
        return os.environ.get(self.api_key_env, "").strip()

    def is_available(self) -> bool:
        return bool(self._resolve_api_key())

    def run(self, bundle: dict[str, Any], prompt_path: Path) -> dict[str, Any]:
        scoped_env = bundle.get("_scoped_env") if isinstance(bundle, dict) else None
        api_key = self._resolve_api_key(scoped_env=scoped_env)
        if not api_key:
            raise ProviderError(
                f"AnthropicProvider requires environment variable {self.api_key_env}"
            )
        prompt = prompt_path.read_text(encoding="utf-8")
        bp = bundle.get("budget_policy") or {}
        eff_max_tokens = int(bp.get("max_output_tokens") or self.max_tokens)
        eff_timeout = int(bp.get("timeout_sec") or self.timeout)
        payload = {
            "model": self.model,
            "max_tokens": eff_max_tokens,
            "temperature": self.temperature,
            "system": (
                "Follow the Persona Contract strictly and output a single valid JSON object "
                "matching decision_contract.required_fields."
            ),
            "messages": [{"role": "user", "content": prompt}],
        }
        url = f"{self.base_url}/v1/messages"
        t0 = time.monotonic()
        data = http_post_json(
            url,
            payload,
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            timeout=eff_timeout,
        )
        elapsed = time.monotonic() - t0
        blocks = data.get("content") or []
        text = "\n".join(
            str(b.get("text") or "")
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text"
        )
        parsed = extract_json_object(text)
        usage = parse_anthropic_usage(data, wall_clock_sec=elapsed)
        cost_usd, pricing_known = compute_cost_usd_with_provenance(self.model, usage, provider=self.name)
        usage_dict = usage.to_dict()
        usage_dict["pricing_known"] = pricing_known
        return {
            "status": "COMPLETED",
            "provider": self.name,
            "model_family": self.family,
            "model_id": self.model,
            "isolation_mode": "http_stateless",
            "usage": usage_dict,
            "cost_usd": cost_usd,
            "pricing_known": pricing_known,
            "response": parsed,
        }
