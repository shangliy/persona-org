"""ProviderRegistry: unified multi-provider catalog, YAML config loader, auto-discovery, and heterogeneity-aware selection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..spec import PersonaSpec, load_providers_config, normalize_family
from .base import ProviderAdapter, ProviderError, ProviderSpec, extract_json_object
from .bridges import (
    CallableProvider,
    DryRunProvider,
    LiteLLMProvider,
    SubagentBridgeProvider,
)
from .cli_agents import CLI_PRESETS, CLIAgentProvider
from .http_anthropic import AnthropicProvider
from .http_gemini import GeminiProvider
from .http_openai import OPENAI_COMPAT_PRESETS, OpenAICompatibleProvider


class ProviderRegistry:
    """Manages built-in and user-configured LLM / CLI / Bridge providers."""

    def __init__(self, *, register_defaults: bool = True) -> None:
        self._providers: dict[str, ProviderAdapter] = {}
        self.persona_bindings: dict[str, str] = {}
        if register_defaults:
            self.register_defaults()

    def register_defaults(self) -> None:
        import os

        # Native HTTP APIs
        self.register(AnthropicProvider())
        self.register(GeminiProvider())
        self.register(
            GeminiProvider(
                name="vertex",
                api_key_env="VERTEX_API_KEY",
                base_url=os.environ.get("VERTEX_BASE_URL")
                or "https://aiplatform.googleapis.com/v1/publishers/google",
            )
        )
        for name in OPENAI_COMPAT_PRESETS:
            self.register(OpenAICompatibleProvider(name=name))
        # Local Coding CLIs
        for name in CLI_PRESETS:
            self.register(CLIAgentProvider(name=name))
        # Interactive bridge
        self.register(SubagentBridgeProvider())

    def register(self, provider: ProviderAdapter) -> None:
        self._providers[provider.name] = provider

    def get(self, name: str) -> ProviderAdapter:
        if name not in self._providers:
            raise KeyError(
                f"Unknown provider {name!r}. Registered: {sorted(self._providers.keys())}"
            )
        return self._providers[name]

    def names(self) -> list[str]:
        return sorted(self._providers.keys())

    def load_config(self, path: Path) -> None:
        """Load custom provider definitions and persona_bindings from providers.yaml."""
        cfg = load_providers_config(path)
        for pname, pcfg in (cfg.get("providers") or {}).items():
            if not isinstance(pcfg, dict):
                raise ValueError(f"Provider config for {pname!r} must be a mapping")
            self.register(self._build_from_dict(pname, pcfg))
        for persona_name, prov_name in (cfg.get("persona_bindings") or {}).items():
            self.persona_bindings[str(persona_name)] = str(prov_name)

    @staticmethod
    def _build_from_dict(name: str, cfg: dict[str, Any]) -> ProviderAdapter:
        kind = str(cfg.get("kind") or "openai_compat").strip().lower()
        if kind in ("openai", "openai_compat", "openai-compat"):
            return OpenAICompatibleProvider(
                name=name,
                base_url=cfg.get("base_url"),
                model=cfg.get("model"),
                api_key=cfg.get("api_key"),
                api_key_env=cfg.get("api_key_env"),
                family=cfg.get("family"),
                require_api_key=cfg.get("require_api_key"),
                timeout=int(cfg.get("timeout", 300)),
                temperature=float(cfg.get("temperature", 0.2)),
                json_mode=bool(cfg.get("json_mode", True)),
                extra_headers=cfg.get("extra_headers"),
            )
        if kind == "anthropic":
            return AnthropicProvider(
                name=name,
                model=cfg.get("model"),
                api_key=cfg.get("api_key"),
                api_key_env=str(cfg.get("api_key_env") or "ANTHROPIC_API_KEY"),
                base_url=cfg.get("base_url"),
                max_tokens=int(cfg.get("max_tokens", 8192)),
                temperature=float(cfg.get("temperature", 0.2)),
                timeout=int(cfg.get("timeout", 300)),
            )
        if kind == "gemini":
            return GeminiProvider(
                name=name,
                model=cfg.get("model"),
                api_key=cfg.get("api_key"),
                api_key_env=str(cfg.get("api_key_env") or "GEMINI_API_KEY"),
                base_url=cfg.get("base_url"),
                temperature=float(cfg.get("temperature", 0.2)),
                timeout=int(cfg.get("timeout", 300)),
            )
        if kind == "cli":
            return CLIAgentProvider(
                name=name,
                binary=cfg.get("binary"),
                args=cfg.get("args"),
                read_only_args=cfg.get("read_only_args"),
                family=cfg.get("family"),
                model=cfg.get("model"),
                timeout=int(cfg.get("timeout", 600)),
                env_overrides=cfg.get("env"),
            )
        if kind == "litellm":
            if not cfg.get("model"):
                raise ValueError(f"LiteLLM provider {name!r} requires 'model'")
            return LiteLLMProvider(
                name=name,
                model=str(cfg["model"]),
                family=cfg.get("family"),
                temperature=float(cfg.get("temperature", 0.2)),
                timeout=int(cfg.get("timeout", 300)),
            )
        if kind == "subagent":
            return SubagentBridgeProvider(name=name)
        raise ValueError(f"Unsupported provider kind {kind!r} for {name!r}")

    def build_override(
        self,
        provider_name: str,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key_env: str | None = None,
    ) -> ProviderAdapter:
        """Instantiate or return a provider with optional CLI-level model/base_url overrides."""
        if provider_name == "subagent":
            return self.get("subagent")
        if provider_name == "litellm":
            if not model:
                raise ValueError("Using --provider litellm requires --model <provider/model>")
            return LiteLLMProvider(model=model)
        if provider_name in self._providers and not (model or base_url or api_key_env):
            return self._providers[provider_name]
        if provider_name == "anthropic":
            return AnthropicProvider(model=model, base_url=base_url, api_key_env=api_key_env or "ANTHROPIC_API_KEY")
        if provider_name == "gemini":
            return GeminiProvider(model=model, base_url=base_url, api_key_env=api_key_env or "GEMINI_API_KEY")
        if provider_name in CLI_PRESETS:
            return CLIAgentProvider(name=provider_name, model=model)
        if provider_name in OPENAI_COMPAT_PRESETS or base_url:
            return OpenAICompatibleProvider(
                name=provider_name,
                base_url=base_url,
                model=model,
                api_key_env=api_key_env,
            )
        return self.get(provider_name)

    def detect_available(self) -> list[dict[str, Any]]:
        """Inspect all registered providers and report readiness (API keys / binaries / local endpoints)."""
        rows: list[dict[str, Any]] = []
        for name in self.names():
            p = self._providers[name]
            rows.append(
                {
                    "name": p.name,
                    "family": p.family,
                    "model": p.model,
                    "available": bool(p.is_available()),
                    "kind": type(p).__name__,
                }
            )
        return rows

    def resolve_for_persona(
        self,
        persona: PersonaSpec,
        *,
        disallowed_families: list[str] | None = None,
        explicit_provider: str | None = None,
        provider_map: dict[str, str] | None = None,
        person_model_binding: dict[str, Any] | None = None,
        model: str | None = None,
        base_url: str | None = None,
    ) -> ProviderAdapter:
        """Select a provider respecting explicit args, provider_map, Person.model_binding, providers.yaml, and heterogeneity."""
        disallowed = {normalize_family(f) for f in (disallowed_families or ())}
        raw_allowed = [str(f).strip().lower() for f in persona.model_policy["allowed_families"]]
        allow_any = "any" in raw_allowed
        allowed_norm = {normalize_family(f) for f in raw_allowed}

        pb = person_model_binding or {}
        person_prov = str(pb.get("provider") or "").strip() or None
        person_model = str(pb.get("model") or "").strip() or None

        chosen_name = (
            explicit_provider
            if explicit_provider and explicit_provider != "auto"
            else (provider_map or {}).get(persona.name)
            or person_prov
            or self.persona_bindings.get(persona.name)
        )
        # Only inherit Person's bound model when chosen provider matches person_prov (or person_prov is unset)
        eff_model = model or (
            person_model if (not person_prov or not chosen_name or chosen_name == person_prov) else None
        )
        if chosen_name and chosen_name != "auto":
            prov = self.build_override(chosen_name, model=eff_model, base_url=base_url)
            if prov.name != "subagent":
                fam = normalize_family(prov.family, model=prov.model)
                if fam in disallowed:
                    raise ProviderError(
                        f"Selected provider {prov.name!r} (family={fam!r}) violates distinct_family_from "
                        f"for {persona.name!r} (disallowed: {sorted(disallowed)})"
                    )
                if not allow_any and fam not in allowed_norm:
                    raise ProviderError(
                        f"Selected provider {prov.name!r} (family={fam!r}) not permitted by "
                        f"{persona.name!r}.model_policy.allowed_families={raw_allowed}"
                    )
            return prov

        # Auto selection: prefer CLI agents for write-capable personas, cloud APIs > CLIs > probed local HTTP for read-only
        needs_write = persona.tools.get("mode") in ("workspace_write", "sandbox_exec")
        cli_names = [n for n in ("claude-cli", "codex-cli", "gemini-cli") if n in self._providers]
        cloud_api_names = [
            n
            for n in (
                "anthropic",
                "openai",
                "gemini",
                "deepseek",
                "openrouter",
                "groq",
                "together",
                "siliconflow",
            )
            if n in self._providers
        ]
        local_http_names = [n for n in ("ollama", "vllm") if n in self._providers]
        custom_names = [
            n
            for n in self.names()
            if n not in cli_names and n not in cloud_api_names and n not in local_http_names and n != "subagent"
        ]
        order = (
            (custom_names + cli_names + cloud_api_names + local_http_names)
            if needs_write
            else (custom_names + cloud_api_names + cli_names + local_http_names)
        )

        for name in order:
            prov = self._providers[name]
            if not prov.is_available():
                continue
            cand = self.build_override(name, model=eff_model, base_url=base_url) if eff_model else prov
            fam = normalize_family(cand.family, model=cand.model)
            if fam in disallowed:
                continue
            if not allow_any and fam not in allowed_norm:
                continue
            return cand

        raise ProviderError(
            f"No available provider satisfies {persona.name!r} "
            f"(allowed={raw_allowed}, disallowed={sorted(disallowed)}). "
            "Set an API key (e.g. OPENAI_API_KEY / ANTHROPIC_API_KEY / GEMINI_API_KEY / DEEPSEEK_API_KEY), "
            "install a CLI (claude/codex/gemini), configure providers.yaml, or pass --provider subagent."
        )


__all__ = [
    "AnthropicProvider",
    "CLI_PRESETS",
    "CLIAgentProvider",
    "CallableProvider",
    "DryRunProvider",
    "GeminiProvider",
    "LiteLLMProvider",
    "OPENAI_COMPAT_PRESETS",
    "OpenAICompatibleProvider",
    "ProviderAdapter",
    "ProviderError",
    "ProviderRegistry",
    "ProviderSpec",
    "SubagentBridgeProvider",
    "extract_json_object",
]
