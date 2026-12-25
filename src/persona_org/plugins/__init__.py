"""Optional benchmark adapter plugins (isolated from persona-org declarative core)."""

from .sandbox_harness import (
    HARNESS_VERSION,
    HarnessPolicy,
    run_sandbox_harness,
    sanitize_json_trailing_commas,
)
from .terminal_bench import (
    OfficialReportContaminationError,
    Phase2EntryGateError,
    TerminalBenchAdapter,
    verify_phase2_entry_gate,
)

__all__ = [
    "HARNESS_VERSION",
    "HarnessPolicy",
    "OfficialReportContaminationError",
    "Phase2EntryGateError",
    "TerminalBenchAdapter",
    "run_sandbox_harness",
    "sanitize_json_trailing_commas",
    "verify_phase2_entry_gate",
]
