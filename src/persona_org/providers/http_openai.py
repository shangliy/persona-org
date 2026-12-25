"""Zero-dependency OpenAI-compatible HTTP provider (OpenAI, DeepSeek, OpenRouter, Groq, Together, SiliconFlow, Ollama, vLLM, custom)."""

from __future__ import annotations

import os
from pathlib import Path
import socket
import time
from typing import Any
from urllib.parse import urlparse

from ..billing import compute_cost_usd_with_provenance, parse_openai_usage
from ..spec import normalize_family
from .base import ProviderError, extract_json_object, http_post_json


OPENAI_COMPAT_PRESETS: dict[str, dict[str, Any]] = {
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "api_key_env": "OPENAI_API_KEY",
        "model": "gpt-4o",
        "family": "openai",
        "require_api_key": True,
    },
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "api_key_env": "DEEPSEEK_API_KEY",
        "model": "deepseek-chat",
        "family": "deepseek",
        "require_api_key": True,
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "api_key_env": "OPENROUTER_API_KEY",
        "model": "openai/gpt-4o-mini",
        "family": "openrouter",
        "require_api_key": True,
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "api_key_env": "GROQ_API_KEY",
        "model": "llama-3.3-70b-versatile",
        "family": "groq",
        "require_api_key": True,
    },
    "together": {
        "base_url": "https://api.together.xyz/v1",
        "api_key_env": "TOGETHER_API_KEY",
        "model": "meta-llama/Meta-Llama-3.1-70B-Instruct-Turbo",
        "family": "together",
        "require_api_key": True,
    },
    "siliconflow": {
        "base_url": "https://api.siliconflow.cn/v1",
        "api_key_env": "SILICONFLOW_API_KEY",
        "model": "deepseek-ai/DeepSeek-V3",
        "family": "siliconflow",
        "require_api_key": True,
    },
    "ollama": {
        "base_url": "http://127.0.0.1:11434/v1",
        "api_key_env": "OLLAMA_API_KEY",
        "model": "qwen2.5:14b",
        "family": "ollama",
        "require_api_key": False,
    },
    "vllm": {
        "base_url": "http://127.0.0.1:8000/v1",
        "api_key_env": "VLLM_API_KEY",
        "model": "default",
        "family": "vllm",
        "require_api_key": False,
    },
}


class OpenAICompatibleProvider:
    """Calls any /chat/completions OpenAI-compatible endpoint using Python stdlib HTTP."""

    def __init__(
        self,
        *,
        name: str = "openai",
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        api_key_env: str | None = None,
        family: str | None = None,
        require_api_key: bool | None = None,
        timeout: int = 300,
        temperature: float = 0.2,
        json_mode: bool = True,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        preset = OPENAI_COMPAT_PRESETS.get(name, {})
        self.name = name
        self.base_url = (
            base_url
            or os.environ.get(f"{name.upper().replace('-', '_')}_BASE_URL")
            or preset.get("base_url")
            or "https://api.openai.com/v1"
        ).rstrip("/")
        self.model = (
            model
            or os.environ.get(f"{name.upper().replace('-', '_')}_MODEL")
            or preset.get("model")
            or "gpt-4o"
        )
        self.api_key_env = api_key_env or preset.get("api_key_env") or "OPENAI_API_KEY"
        self._explicit_api_key = api_key
        self.require_api_key = (
            preset.get("require_api_key", True)
            if require_api_key is None
            else require_api_key
        )
        raw_family = family or preset.get("family") or name
        self.family = normalize_family(raw_family, model=self.model)
        self.timeout = timeout
        self.temperature = temperature
        self.json_mode = json_mode
        self.extra_headers = dict(extra_headers or {})

    def _resolve_api_key(self, scoped_env: dict[str, str] | None = None) -> str:
        if self._explicit_api_key:
            return self._explicit_api_key
        if scoped_env is not None:
            return str(scoped_env.get(self.api_key_env) or "").strip()
        return os.environ.get(self.api_key_env, "").strip()

    def _tcp_probe(self, timeout_sec: float = 0.15) -> bool:
        try:
            parsed = urlparse(self.base_url)
            host = parsed.hostname
            if not host:
                return False
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            with socket.create_connection((host, port), timeout=timeout_sec):
                return True
        except OSError:
            return False

    def is_available(self) -> bool:
        if not self.require_api_key:
            if self.name in ("ollama", "vllm"):
                return self._tcp_probe()
            return True
        return bool(self._resolve_api_key())

    def run(self, bundle: dict[str, Any], prompt_path: Path) -> dict[str, Any]:
        scoped_env = bundle.get("_scoped_env") if isinstance(bundle, dict) else None
        api_key = self._resolve_api_key(scoped_env=scoped_env)
        if self.require_api_key and not api_key:
            raise ProviderError(
                f"Provider {self.name!r} requires environment variable {self.api_key_env}"
            )
        prompt = prompt_path.read_text(encoding="utf-8")
        headers = dict(self.extra_headers)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        bp = bundle.get("budget_policy") or {}
        eff_timeout = int(bp.get("timeout_sec") or self.timeout)
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Follow the Persona Contract strictly and respond with a single valid JSON object "
                        "matching decision_contract.required_fields. Do not wrap in commentary."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
        }
        if bp.get("max_output_tokens"):
            payload["max_tokens"] = int(bp["max_output_tokens"])
        if self.json_mode:
            payload["response_format"] = {"type": "json_object"}

        url = f"{self.base_url}/chat/completions"
        t0 = time.monotonic()
        try:
            data = http_post_json(url, payload, headers=headers, timeout=eff_timeout)
        except ProviderError:
            if not self.json_mode:
                raise
            # Some OpenAI-compatible servers reject response_format; retry once without it
            payload.pop("response_format", None)
            data = http_post_json(url, payload, headers=headers, timeout=eff_timeout)
        elapsed = time.monotonic() - t0

        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise ProviderError(f"Empty choices returned by {self.name}: {data}")
        msg = choices[0].get("message") or {}
        content = str(msg.get("content") or "")
        parsed = extract_json_object(content)
        usage = parse_openai_usage(data, wall_clock_sec=elapsed)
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
