"""persona-org: Declarative multi-agent persona organization with isolated blackboards, HITL gates, and multi-provider adapters."""

from .billing import (
    DEFAULT_PRICING_PER_1M,
    TokenUsage,
    compute_cost_usd,
    parse_anthropic_usage,
    parse_gemini_usage,
    parse_openai_usage,
)
from .blackboard import (
    BlackboardStore,
    DEFAULT_SLOT_DEFINITIONS,
    SlotDefinition,
    SlotVerifierRegistry,
)
from .context import ContextAssembler, ContextBudgetExceeded, estimate_tokens
from .daemon import OvernightDaemon
from .dx import (
    approve_inbox_items,
    build_goal_prompt,
    collect_inbox,
    find_workspace_root,
    install_agent_skill,
    quick_new_project,
    run_doctor,
)
from .mcp_server import PersonaMCPServer
from .memory import MemoryManager
from .project import (
    BudgetExceededError,
    GoalNotConfirmedError,
    ProjectRuntime,
    ProjectSpec,
    generate_project_yaml,
    infer_template_for_goal,
    load_project,
)
from .protocols import ProseOnlyRebuttalError, ProtocolEngine
from .providers import (
    AnthropicProvider,
    CLIAgentProvider,
    CallableProvider,
    DryRunProvider,
    GeminiProvider,
    LiteLLMProvider,
    OpenAICompatibleProvider,
    ProviderAdapter,
    ProviderError,
    ProviderRegistry,
    SubagentBridgeProvider,
)
from .rsi_archive import (
    GraderTamperError,
    HeldOutFirewall,
    HeldOutLeakageError,
    ParetoArchive,
    audit_harness_diff,
    create_split_manifest,
    verify_split_manifest,
)
from .scheduler import TaskScheduler
from .sdk import PersonaOrg
from .spec import (
    PersonaSpec,
    TeamSpec,
    discover_teams,
    load_memory_file,
    load_persona,
    load_portfolio,
    load_providers_config,
    load_team,
    normalize_family,
    validate_organization,
)
from .templates import describe_templates, list_templates, scaffold_project, scaffold_workspace

__version__ = "0.1.0"

__all__ = [
    "AnthropicProvider",
    "BlackboardStore",
    "BudgetExceededError",
    "CLIAgentProvider",
    "CallableProvider",
    "ContextAssembler",
    "ContextBudgetExceeded",
    "DEFAULT_PRICING_PER_1M",
    "DEFAULT_SLOT_DEFINITIONS",
    "DryRunProvider",
    "GeminiProvider",
    "GoalNotConfirmedError",
    "GraderTamperError",
    "HeldOutFirewall",
    "HeldOutLeakageError",
    "LiteLLMProvider",
    "MemoryManager",
    "OpenAICompatibleProvider",
    "OvernightDaemon",
    "ParetoArchive",
    "PersonaMCPServer",
    "PersonaOrg",
    "PersonaSpec",
    "ProjectRuntime",
    "ProjectSpec",
    "ProseOnlyRebuttalError",
    "ProtocolEngine",
    "ProviderAdapter",
    "ProviderError",
    "ProviderRegistry",
    "SlotDefinition",
    "SlotVerifierRegistry",
    "SubagentBridgeProvider",
    "TaskScheduler",
    "TeamSpec",
    "TokenUsage",
    "__version__",
    "approve_inbox_items",
    "audit_harness_diff",
    "build_goal_prompt",
    "collect_inbox",
    "compute_cost_usd",
    "create_split_manifest",
    "describe_templates",
    "discover_teams",
    "estimate_tokens",
    "find_workspace_root",
    "generate_project_yaml",
    "infer_template_for_goal",
    "install_agent_skill",
    "list_templates",
    "load_memory_file",
    "load_persona",
    "load_portfolio",
    "load_project",
    "load_providers_config",
    "load_team",
    "normalize_family",
    "parse_anthropic_usage",
    "parse_gemini_usage",
    "parse_openai_usage",
    "quick_new_project",
    "run_doctor",
    "scaffold_project",
    "scaffold_workspace",
    "validate_organization",
    "verify_split_manifest",
]
