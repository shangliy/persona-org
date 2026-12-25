"""Zero-dependency native Google Gemini GenerateContent API provider."""

from __future__ import annotations

import os
from pathlib import Path
import time
from typing import Any
import urllib.parse

from ..billing import compute_cost_usd, parse_gemini_usage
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

    def _resolve_api_key(self) -> str:
        return (
            self._explicit_api_key
            or os.environ.get(self.api_key_env, "").strip()
            or os.environ.get("GOOGLE_API_KEY", "").strip()
        )

    def is_available(self) -> bool:
        return bool(self._resolve_api_key())

    def run(self, bundle: dict[str, Any], prompt_path: Path) -> dict[str, Any]:
        api_key = self._resolve_api_key()
        if not api_key:
            raise ProviderError(
                f"GeminiProvider requires {self.api_key_env} or GOOGLE_API_KEY"
            )
        prompt = prompt_path.read_text(encoding="utf-8")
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
            "generationConfig": {
                "temperature": self.temperature,
                "responseMimeType": "application/json",
            },
        }
        q = urllib.parse.urlencode({"key": api_key})
        url = f"{self.base_url}/models/{self.model}:generateContent?{q}"
        t0 = time.monotonic()
        data = http_post_json(url, payload, headers={}, timeout=self.timeout)
        elapsed = time.monotonic() - t0
        candidates = data.get("candidates") or []
        if not candidates:
            raise ProviderError(f"No candidates returned by Gemini: {data}")
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        text = "\n".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
        parsed = extract_json_object(text)
        usage = parse_gemini_usage(data, wall_clock_sec=elapsed)
        cost_usd = compute_cost_usd(self.model, usage, provider=self.name)
        return {
            "status": "COMPLETED",
            "provider": self.name,
            "model_family": self.family,
            "model_id": self.model,
            "isolation_mode": "http_stateless",
            "usage": usage.to_dict(),
            "cost_usd": cost_usd,
            "response": parsed,
        }
