"""All-in token usage & USD cost accounting (separating task inference vs. offline RSI search spend)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


# Reference USD pricing per 1M tokens: (input_per_1m, output_per_1m, cached_input_per_1m)
DEFAULT_PRICING_PER_1M: dict[str, tuple[float, float, float]] = {
    # OpenAI
    "gpt-4o": (2.50, 10.00, 1.25),
    "gpt-4o-mini": (0.15, 0.60, 0.075),
    "gpt-4.1": (2.00, 8.00, 0.50),
    "o3": (2.00, 8.00, 0.50),
    "o4-mini": (1.10, 4.40, 0.275),
    # Anthropic
    "claude-sonnet-4": (3.00, 15.00, 0.30),
    "claude-3-7-sonnet": (3.00, 15.00, 0.30),
    "claude-3-5-sonnet": (3.00, 15.00, 0.30),
    "claude-opus-4": (15.00, 75.00, 1.50),
    "claude-3-5-haiku": (0.80, 4.00, 0.08),
    # Google Gemini
    "gemini-2.5-pro": (1.25, 10.00, 0.3125),
    "gemini-2.5-flash": (0.15, 0.60, 0.0375),
    "gemini-2.0-flash": (0.10, 0.40, 0.025),
    # DeepSeek
    "deepseek-chat": (0.27, 1.10, 0.07),
    "deepseek-reasoner": (0.55, 2.19, 0.14),
    # Local / zero-API-cost
    "ollama": (0.0, 0.0, 0.0),
    "vllm": (0.0, 0.0, 0.0),
    "dry-run": (0.0, 0.0, 0.0),
}


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    orchestrator_tokens: int = 0
    critic_tokens: int = 0
    retry_tokens: int = 0
    wall_clock_sec: float = 0.0
    category: str = "offline_rsi_search"  # "task_inference" | "offline_rsi_search"
    usage_source: str = "provider_reported"  # "provider_reported" | "estimated"

    @property
    def billable_input_tokens(self) -> int:
        return max(0, int(self.input_tokens) - int(self.cached_tokens))

    @property
    def all_in_tokens(self) -> int:
        """All-in token count (never hides reasoning, orchestrator, critic, or retry tokens)."""
        return (
            int(self.input_tokens)
            + int(self.output_tokens)
            + int(self.reasoning_tokens)
            + int(self.orchestrator_tokens)
            + int(self.critic_tokens)
            + int(self.retry_tokens)
        )

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["all_in_tokens"] = self.all_in_tokens
        return d

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "TokenUsage":
        if not raw:
            return cls()
        return cls(
            input_tokens=int(raw.get("input_tokens") or 0),
            cached_tokens=int(raw.get("cached_tokens") or 0),
            output_tokens=int(raw.get("output_tokens") or 0),
            reasoning_tokens=int(raw.get("reasoning_tokens") or 0),
            orchestrator_tokens=int(raw.get("orchestrator_tokens") or 0),
            critic_tokens=int(raw.get("critic_tokens") or 0),
            retry_tokens=int(raw.get("retry_tokens") or 0),
            wall_clock_sec=float(raw.get("wall_clock_sec") or 0.0),
            category=str(raw.get("category") or "offline_rsi_search"),
            usage_source=str(raw.get("usage_source") or "provider_reported"),
        )


def resolve_pricing_with_status(
    model_id: str | None,
    *,
    provider: str | None = None,
    custom_pricing: dict[str, tuple[float, float, float]] | None = None,
) -> tuple[tuple[float, float, float], bool]:
    """Match model_id (longest prefix) against custom or default pricing tables; returns ((in, out, cache), known)."""
    table = {**DEFAULT_PRICING_PER_1M, **(custom_pricing or {})}
    if provider and provider.strip().lower() in ("ollama", "vllm", "dry-run"):
        return (0.0, 0.0, 0.0), True
    m = (model_id or "").strip().lower()
    if "/" in m:
        m = m.split("/", 1)[1]
    if m in table:
        return table[m], True
    # Prefix match (e.g. claude-sonnet-4-20250514 -> claude-sonnet-4)
    best_key = ""
    for key in table:
        if m.startswith(key) and len(key) > len(best_key):
            best_key = key
    if best_key:
        return table[best_key], True
    return (0.0, 0.0, 0.0), False


def resolve_pricing(
    model_id: str | None,
    *,
    provider: str | None = None,
    custom_pricing: dict[str, tuple[float, float, float]] | None = None,
) -> tuple[float, float, float]:
    """Match model_id (longest prefix) against custom or default pricing tables."""
    rates, _ = resolve_pricing_with_status(model_id, provider=provider, custom_pricing=custom_pricing)
    return rates


def compute_cost_usd_with_provenance(
    model_id: str | None,
    usage: TokenUsage,
    *,
    provider: str | None = None,
    custom_pricing: dict[str, tuple[float, float, float]] | None = None,
) -> tuple[float, bool]:
    """Return (cost_usd, pricing_known) so callers can explicitly flag unlisted cloud models."""
    (in_rate, out_rate, cache_rate), known = resolve_pricing_with_status(
        model_id, provider=provider, custom_pricing=custom_pricing
    )
    uncached_in = usage.billable_input_tokens
    cached_in = int(usage.cached_tokens)
    out_and_reason = int(usage.output_tokens) + int(usage.reasoning_tokens)
    aux = int(usage.orchestrator_tokens) + int(usage.critic_tokens) + int(usage.retry_tokens)
    aux_rate = (in_rate + out_rate) / 2.0
    usd = (
        (uncached_in * in_rate)
        + (cached_in * cache_rate)
        + (out_and_reason * out_rate)
        + (aux * aux_rate)
    ) / 1_000_000.0
    return round(usd, 6), known


def compute_cost_usd(
    model_id: str | None,
    usage: TokenUsage,
    *,
    provider: str | None = None,
    custom_pricing: dict[str, tuple[float, float, float]] | None = None,
) -> float:
    """Compute transparent USD cost across uncached input, cached input, output, reasoning, and overhead tokens."""
    usd, _ = compute_cost_usd_with_provenance(
        model_id, usage, provider=provider, custom_pricing=custom_pricing
    )
    return usd


def parse_openai_usage(data: dict[str, Any], *, wall_clock_sec: float = 0.0) -> TokenUsage:
    u = data.get("usage") or {}
    p_det = u.get("prompt_tokens_details") or {}
    c_det = u.get("completion_tokens_details") or {}
    return TokenUsage(
        input_tokens=int(u.get("prompt_tokens") or 0),
        cached_tokens=int(p_det.get("cached_tokens") or 0),
        output_tokens=int(u.get("completion_tokens") or 0),
        reasoning_tokens=int(c_det.get("reasoning_tokens") or 0),
        wall_clock_sec=round(float(wall_clock_sec), 4),
    )


def parse_anthropic_usage(data: dict[str, Any], *, wall_clock_sec: float = 0.0) -> TokenUsage:
    u = data.get("usage") or {}
    cached = int(u.get("cache_read_input_tokens") or 0)
    raw_in = int(u.get("input_tokens") or 0) + cached + int(u.get("cache_creation_input_tokens") or 0)
    return TokenUsage(
        input_tokens=raw_in,
        cached_tokens=cached,
        output_tokens=int(u.get("output_tokens") or 0),
        wall_clock_sec=round(float(wall_clock_sec), 4),
    )


def parse_gemini_usage(data: dict[str, Any], *, wall_clock_sec: float = 0.0) -> TokenUsage:
    u = data.get("usageMetadata") or {}
    return TokenUsage(
        input_tokens=int(u.get("promptTokenCount") or 0),
        cached_tokens=int(u.get("cachedContentTokenCount") or 0),
        output_tokens=int(u.get("candidatesTokenCount") or 0),
        reasoning_tokens=int(u.get("thoughtsTokenCount") or 0),
        wall_clock_sec=round(float(wall_clock_sec), 4),
    )
