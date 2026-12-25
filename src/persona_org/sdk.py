"""High-level Python SDK facade combining TaskScheduler, ProviderRegistry, and SlotVerifierRegistry."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .blackboard import SlotVerifier, SlotVerifierRegistry
from .memory import T3CommitHook
from .providers import ProviderAdapter, ProviderRegistry
from .scheduler import TaskScheduler
from .spec import validate_organization


class PersonaOrg:
    """Ergonomic Python entrypoint for running multi-persona teams across any LLM/CLI provider."""

    def __init__(
        self,
        workspace: str | Path,
        *,
        work_dir: str | Path | None = None,
        team: str | None = None,
        providers_config: str | Path | None = None,
        verifiers: SlotVerifierRegistry | None = None,
        t3_sink_path: Path | None = None,
        t3_commit_hook: T3CommitHook | None = None,
        strict_skills: bool = False,
    ) -> None:
        self.workspace_root = Path(workspace).resolve()
        self.work_dir = Path(work_dir).resolve() if work_dir else self.workspace_root
        self.verifiers = verifiers or SlotVerifierRegistry()
        self.providers = ProviderRegistry()
        cfg_path = (
            Path(providers_config)
            if providers_config
            else self.workspace_root / "providers.yaml"
        )
        if cfg_path.is_file():
            self.providers.load_config(cfg_path)
        self.scheduler = TaskScheduler(
            self.work_dir,
            workspace_root=self.workspace_root,
            team_name=team,
            verifiers=self.verifiers,
            t3_sink_path=t3_sink_path,
            t3_commit_hook=t3_commit_hook,
            strict_skills=strict_skills,
        )

    def register_verifier(self, slot_or_name: str, fn: SlotVerifier) -> None:
        self.verifiers.register(slot_or_name, fn)

    def register_provider(self, provider: ProviderAdapter) -> None:
        self.providers.register(provider)

    def validate(self) -> dict[str, Any]:
        return validate_organization(self.workspace_root, team_name=self.scheduler.team.name)

    def status(self) -> dict[str, Any]:
        return {
            "state": self.scheduler.load_state(),
            "decisions_count": len(self.scheduler.bb.read_decisions()),
            "pending_memory_proposals": len(
                self.scheduler.memory.list_proposals(status="pending")
            ),
        }

    def run_step(
        self,
        task_route: str,
        *,
        prompt: str,
        persona: str | None = None,
        protocol: str | None = None,
        provider: str | ProviderAdapter = "auto",
        model: str | None = None,
        base_url: str | None = None,
        domain: str = "general",
        context_tags: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        spec, _ = self.scheduler._resolve_persona_and_protocol(task_route, persona, protocol)
        if isinstance(provider, str):
            disallowed = self.scheduler._disallowed_families(spec, self.scheduler.load_state())
            prov = self.scheduler.resolve_provider(
                self.providers,
                spec,
                disallowed_families=disallowed,
                explicit_provider=provider,
                model=model,
                base_url=base_url,
            )
        else:
            prov = provider
        return self.scheduler.run_step(
            task_route,
            provider=prov,
            task_prompt=prompt,
            persona_name=spec.name,
            protocol=protocol,
            domain=domain,
            context_tags=context_tags,
        )

    def run_loop(
        self,
        task_route: str,
        *,
        prompt: str,
        max_rounds: int = 3,
        provider: str = "auto",
        provider_map: dict[str, str] | None = None,
        model: str | None = None,
        base_url: str | None = None,
        domain: str = "general",
        context_tags: dict[str, str] | None = None,
        stop_verdicts: set[str] | None = None,
    ) -> dict[str, Any]:
        def _resolver(spec: Any, disallowed: list[str]) -> ProviderAdapter:
            return self.scheduler.resolve_provider(
                self.providers,
                spec,
                disallowed_families=disallowed,
                explicit_provider=provider,
                provider_map=provider_map,
                model=model,
                base_url=base_url,
            )

        return self.scheduler.run_loop(
            task_route,
            provider_resolver=_resolver,
            task_prompt=prompt,
            max_rounds=max_rounds,
            domain=domain,
            context_tags=context_tags,
            stop_verdicts=stop_verdicts,
        )

    def decide(self, decision_id: str, *, action: str, reason: str = "", actor: str = "human") -> dict[str, Any]:
        return self.scheduler.resolve_human_decision(
            decision_id, action=action, reason=reason, actor=actor
        )
