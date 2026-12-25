"""Base abstractions, JSON extraction, and stdlib HTTP helpers for multi-provider adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any, Protocol
import urllib.error
import urllib.request

from ..spec import normalize_family


class ProviderError(RuntimeError):
    """Raised when a provider backend fails to execute or return valid JSON."""


class ProviderAdapter(Protocol):
    name: str
    family: str
    model: str | None

    def is_available(self) -> bool: ...

    def run(self, bundle: dict[str, Any], prompt_path: Path) -> dict[str, Any]: ...


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    kind: str  # openai_compat | anthropic | gemini | cli | subagent | litellm | dry_run
    family: str
    model: str = ""
    base_url: str = ""
    api_key_env: str = ""
    require_api_key: bool = True
    timeout: int = 300
    extra_headers: dict[str, str] = field(default_factory=dict)
    cli_command: tuple[str, ...] = ()

    @property
    def normalized_family(self) -> str:
        return normalize_family(self.family, model=self.model or None)


def extract_json_object(text: str) -> dict[str, Any]:
    """Robustly extract the outermost JSON object from LLM text or fenced code blocks."""
    cleaned = text.strip()
    # Prefer fenced ```json ... ``` blocks if present
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.S)
    for candidate in reversed(fenced):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue

    s, e = cleaned.find("{"), cleaned.rfind("}")
    if s < 0 or e <= s:
        raise ProviderError(f"No JSON object found in provider output: {cleaned[:280]}")
    try:
        obj = json.loads(cleaned[s : e + 1])
    except json.JSONDecodeError as exc:
        raise ProviderError(
            f"Malformed JSON in provider output ({exc}): {cleaned[s : s + 280]}"
        ) from exc
    if not isinstance(obj, dict):
        raise ProviderError("Provider JSON output must be a JSON object")
    return obj


def http_post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str],
    timeout: int = 300,
) -> dict[str, Any]:
    """Zero-dependency stdlib HTTP POST returning parsed JSON response."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise ProviderError(f"HTTP {exc.code} from {url}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise ProviderError(f"Connection error calling {url}: {exc.reason}") from exc

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ProviderError(f"Non-JSON response from {url}: {raw[:300]}") from exc
    if not isinstance(parsed, dict):
        raise ProviderError(f"Unexpected JSON response shape from {url}")
    return parsed
