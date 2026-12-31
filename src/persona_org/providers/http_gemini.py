"""Zero-dependency native Google Gemini GenerateContent API provider."""

from __future__ import annotations

import os
from pathlib import Path
import time
from typing import Any
import urllib.parse

from ..billing import compute_cost_usd_with_provenance, parse_gemini_usage
from .base import ProviderError, extract_json_object, http_post_json


class GeminiProvider:
    """Calls Google Gemini's v1beta generateContent endpoint directly via Python stdlib HTTP."""

    def __init__(
        self,
        *,
        name: str = "gemini",
        model: str | None = None,
        api_key: str | None = None,
        api_key_env: str = "GEMINI_API_KEY",
        base_url: str | None = None,
        temperature: float = 0.2,
        timeout: int = 300,
    ) -> None:
        self.name = name
        self.family = "google"
        self.model = (
            model
            or os.environ.get("GEMINI_MODEL")
            or "gemini-2.5-pro"
        )
        self._explicit_api_key = api_key
        self.api_key_env = api_key_env
        self.base_url = (
            base_url
            or os.environ.get("GEMINI_BASE_URL")
            or "https://generativelanguage.googleapis.com/v1beta"
        ).rstrip("/")
        self.temperature = temperature
        self.timeout = timeout

    def _resolve_api_key(self, scoped_env: dict[str, str] | None = None) -> str:
        if self._explicit_api_key:
            return self._explicit_api_key
        env_src = scoped_env if scoped_env is not None else os.environ
        fallbacks = (
            (self.api_key_env, "GOOGLE_CLOUD_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY")
            if self.api_key_env == "VERTEX_API_KEY"
            else (self.api_key_env, "GOOGLE_API_KEY")
        )
        for k in fallbacks:
            val = str(env_src.get(k) or "").strip()
            if val:
                return val
        return ""

    def is_available(self) -> bool:
        return bool(self._resolve_api_key())

    def run(self, bundle: dict[str, Any], prompt_path: Path) -> dict[str, Any]:
        scoped_env = bundle.get("_scoped_env") if isinstance(bundle, dict) else None
        api_key = self._resolve_api_key(scoped_env=scoped_env)
        if not api_key:
            raise ProviderError(
                f"GeminiProvider requires {self.api_key_env} or GOOGLE_API_KEY"
            )
        prompt = prompt_path.read_text(encoding="utf-8")
        bp = bundle.get("budget_policy") or {}
        eff_timeout = int(bp.get("timeout_sec") or self.timeout)
        gen_cfg: dict[str, Any] = {
            "temperature": self.temperature,
            "responseMimeType": "application/json",
        }
        if bp.get("max_output_tokens"):
            gen_cfg["maxOutputTokens"] = int(bp["max_output_tokens"])
        payload = {
            "systemInstruction": {
                "parts": [
                    {
                        "text": (
                            "Follow the Persona Contract strictly and output a single valid JSON object "
                            "matching decision_contract.required_fields."
                        )
                    }
                ]
            },
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": gen_cfg,
        }
        url = f"{self.base_url}/models/{self.model}:generateContent"
        t0 = time.monotonic()
        data = http_post_json(
            url,
            payload,
            headers={"x-goog-api-key": api_key},
            timeout=eff_timeout,
        )
        elapsed = time.monotonic() - t0
        candidates = data.get("candidates") or []
        if not candidates:
            raise ProviderError(f"No candidates returned by Gemini: {data}")
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        non_thought = [
            str(p.get("text") or "")
            for p in parts
            if isinstance(p, dict) and not p.get("thought") and p.get("text")
        ]
        text = "\n".join(non_thought).strip()
        if not text:
            finish = candidates[0].get("finishReason")
            raise ProviderError(
                f"Empty text returned by Gemini ({self.model}, finishReason={finish!r})"
            )
        parsed = extract_json_object(text)
        usage = parse_gemini_usage(data, wall_clock_sec=elapsed)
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
