"""Generic two-tier Blackboard with declarative slot bindings and pluggable verifier hooks."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import metadata as importlib_metadata
import json
from pathlib import Path
import re
from typing import Any, Callable

from .spec import PersonaSpec, file_sha256, load_portfolio


SlotVerifier = Callable[[Path, Path, Path], dict[str, Any]]
"""Callable(path, work_dir, workspace_root) -> {'sha256': str, 'data': Any, 'text': str}."""


@dataclass(frozen=True)
class SlotDefinition:
    name: str
    scope: str = "work"  # "work" (study/task dir) or "workspace" (org root)
    path: str | None = None
    glob: str | None = None
    fallback_paths: tuple[str, ...] = ()
    format: str = "text"  # text | markdown | json | jsonl
    verifier: str | None = None
    builtin: str | None = None  # "decisions" | "portfolio"
    blind_hidden: bool = False
    accepts_handoff: tuple[str, ...] = ()


DEFAULT_SLOT_DEFINITIONS: dict[str, SlotDefinition] = {
    "portfolio": SlotDefinition(name="portfolio", scope="workspace", path="portfolio.json", format="json", builtin="portfolio"),
    "public_memory": SlotDefinition(name="public_memory", scope="workspace", path=".persona_org/public_memory.jsonl", format="jsonl"),
    "negative_registry": SlotDefinition(name="negative_registry", scope="workspace", path="studies/negative_registry.jsonl", format="jsonl"),
    "frontier_papers": SlotDefinition(name="frontier_papers", scope="work", path="frontier_papers.json", format="json"),
    "frontier_brief": SlotDefinition(name="frontier_brief", scope="work", path="frontier_brief.md", format="markdown"),
    "scoop_scan": SlotDefinition(name="scoop_scan", scope="work", path="scoop_scan.json", format="json"),
    "probe_receipt": SlotDefinition(name="probe_receipt", scope="work", path="probe_receipt.json", format="json"),
    "pitch": SlotDefinition(name="pitch", scope="work", glob="pitch*.md", format="markdown"),
    "manuscript": SlotDefinition(name="manuscript", scope="work", path="paper/main.tex", fallback_paths=("main.tex", "manuscript.md", "README.md"), format="markdown"),
    "experiment_report": SlotDefinition(name="experiment_report", scope="work", glob="out/*report*.txt", fallback_paths=("report.md", "results.json"), format="text"),
    "handoff": SlotDefinition(name="handoff", scope="work", glob="HANDOFF*.md", format="markdown"),
    "claims": SlotDefinition(name="claims", scope="work", path="claims.json", format="json"),
    "diff": SlotDefinition(name="diff", scope="work", path="changes.diff", fallback_paths=("patch.diff",), format="text"),
    "spec": SlotDefinition(name="spec", scope="work", path="SPEC.md", fallback_paths=("DESIGN.md",), format="markdown"),
    "test_report": SlotDefinition(name="test_report", scope="work", path="test_report.txt", fallback_paths=("test_report.json",), format="text"),
    "architecture": SlotDefinition(name="architecture", scope="work", path="ARCHITECTURE.md", fallback_paths=("DESIGN.md",), format="markdown"),
    "brand_kit": SlotDefinition(name="brand_kit", scope="workspace", path="brand_kit.md", fallback_paths=("BRAND.md",), format="markdown"),
    "proof_bank": SlotDefinition(name="proof_bank", scope="workspace", path="proof_bank.md", fallback_paths=("CASE_STUDIES.md",), format="markdown"),
    "audience_profile": SlotDefinition(name="audience_profile", scope="workspace", path="audience_profile.md", fallback_paths=("ICP.md",), format="markdown"),
    "campaign_brief": SlotDefinition(name="campaign_brief", scope="work", path="campaign_brief.md", fallback_paths=("brief.md",), format="markdown"),
    "draft": SlotDefinition(name="draft", scope="work", path="draft.md", fallback_paths=("post.md", "article.md"), format="markdown"),
    "metrics_report": SlotDefinition(name="metrics_report", scope="work", path="metrics_report.md", fallback_paths=("metrics.json", "analytics.md"), format="text"),
    "creative_brief": SlotDefinition(name="creative_brief", scope="work", path="creative_brief.md", fallback_paths=("brief.md",), format="markdown"),
    "script": SlotDefinition(name="script", scope="work", path="script.md", fallback_paths=("draft.md", "episode.md"), format="markdown"),
    "analytics": SlotDefinition(name="analytics", scope="work", path="analytics.md", fallback_paths=("retention.json", "metrics.json"), format="text"),
    "project": SlotDefinition(name="project", scope="work", path="PROJECT.yaml", fallback_paths=(), format="markdown"),
    "frontier_landscape": SlotDefinition(name="frontier_landscape", scope="work", path="frontier_landscape.md", format="markdown"),
    "eval_report": SlotDefinition(name="eval_report", scope="work", path="eval_report.json", fallback_paths=("eval_report.md", "benchmark_report.json"), format="text"),
    "harness_diff": SlotDefinition(name="harness_diff", scope="work", path="harness.diff", fallback_paths=("changes.diff",), format="text"),
    "decisions": SlotDefinition(name="decisions", scope="work", builtin="decisions", format="jsonl"),
}


class SlotVerifierRegistry:
    """Plugin registry for custom cryptographic/domain artifact verifiers."""

    def __init__(self, *, load_entry_points: bool = True) -> None:
        self._verifiers: dict[str, SlotVerifier] = {}
        if load_entry_points:
            self._discover_entry_points()

    def _discover_entry_points(self) -> None:
        try:
            eps = importlib_metadata.entry_points(group="persona_org.verifiers")
        except Exception:
            return
        for ep in eps:
            try:
                fn = ep.load()
                if callable(fn):
                    self._verifiers[ep.name] = fn
            except Exception:
                continue

    def register(self, name: str, fn: SlotVerifier) -> None:
        self._verifiers[name] = fn

    def get(self, name: str | None) -> SlotVerifier | None:
        if not name:
            return None
        return self._verifiers.get(name)

    def names(self) -> list[str]:
        return sorted(self._verifiers.keys())


def _revision_key(path: Path) -> list[Any]:
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", path.name)]


def _check_regular_inside(root: Path, target: Path) -> Path:
    root_res = root.resolve()
    if target.is_symlink():
        raise ValueError(f"Symlink artifact forbidden on blackboard: {target}")
    resolved = target.resolve()
    try:
        resolved.relative_to(root_res)
    except ValueError as exc:
        raise ValueError(f"Blackboard artifact escapes root {root_res}: {target}") from exc
    if resolved != target or not resolved.is_file():
        raise ValueError(f"Missing or non-regular blackboard file: {target}")
    return resolved


def parse_slot_definitions(public_slots: Any) -> dict[str, SlotDefinition]:
    """Parse TEAM.yaml blackboard.public_slots (list of names or dict of declarative bindings)."""
    defs: dict[str, SlotDefinition] = {}
    if isinstance(public_slots, list):
        for name in public_slots:
            if name in DEFAULT_SLOT_DEFINITIONS:
                defs[name] = DEFAULT_SLOT_DEFINITIONS[name]
            else:
                defs[name] = SlotDefinition(name=name, scope="work", path=f"{name}.md", format="markdown")
        return defs

    if isinstance(public_slots, dict):
        for name, cfg in public_slots.items():
            base = DEFAULT_SLOT_DEFINITIONS.get(name)
            if cfg is None:
                defs[name] = base or SlotDefinition(name=name, scope="work", path=f"{name}.md")
            elif isinstance(cfg, str):
                defs[name] = SlotDefinition(name=name, scope="work", path=cfg)
            elif isinstance(cfg, dict):
                fb = cfg.get("fallback_paths") or (base.fallback_paths if base else ())
                raw_ah = cfg.get("accepts_handoff") or ()
                if isinstance(raw_ah, (str, bytes)) or not isinstance(raw_ah, (list, tuple)):
                    raise ValueError(f"Slot {name!r} accepts_handoff must be a list of project IDs, got {raw_ah!r}")
                raw_bh = cfg.get("blind_hidden", False)
                if type(raw_bh) is not bool:
                    raise ValueError(f"Slot {name!r} blind_hidden must be a bool, got {raw_bh!r}")
                defs[name] = SlotDefinition(
                    name=name,
                    scope=str(cfg.get("scope") or (base.scope if base else "work")),
                    path=cfg.get("path") if "path" in cfg else (base.path if base and "glob" not in cfg else None),
                    glob=cfg.get("glob") if "glob" in cfg else (base.glob if base and "path" not in cfg else None),
                    fallback_paths=tuple(fb),
                    format=str(cfg.get("format") or (base.format if base else "text")),
                    verifier=cfg.get("verifier") or (base.verifier if base else None),
                    builtin=cfg.get("builtin") or (base.builtin if base else None),
                    blind_hidden=raw_bh,
                    accepts_handoff=tuple(str(x).strip() for x in raw_ah if str(x).strip()),
                )
            else:
                raise ValueError(f"Invalid slot config for {name!r}: {cfg!r}")
        return defs

    raise ValueError("public_slots must be list or dict")


class BlackboardStore:
    """Two-tier Blackboard: verified read-only public slots + isolated private persona spaces."""

    def __init__(
        self,
        work_dir: Path,
        *,
        workspace_root: Path | None = None,
        state_dirname: str = ".team",
        public_slots: Any = None,
        verifiers: SlotVerifierRegistry | None = None,
    ) -> None:
        self.work_dir = Path(work_dir).resolve()
        self.workspace_root = (workspace_root or self.work_dir).resolve()
        self.team_dir = self.work_dir / state_dirname
        self.bundles_dir = self.team_dir / "bundles"
        self.private_root = self.team_dir / "private"
        self.decisions_path = self.team_dir / "decisions.jsonl"
        self.proposals_path = self.team_dir / "memory_proposals.jsonl"
        self.state_path = self.team_dir / "state.json"
        self.verifiers = verifiers or SlotVerifierRegistry()
        self.slot_defs: dict[str, SlotDefinition] = (
            parse_slot_definitions(public_slots)
            if public_slots is not None
            else dict(DEFAULT_SLOT_DEFINITIONS)
        )

    def ensure_dirs(self, personas: tuple[str, ...] = ()) -> None:
        self.team_dir.mkdir(parents=True, exist_ok=True)
        self.bundles_dir.mkdir(parents=True, exist_ok=True)
        self.private_root.mkdir(parents=True, exist_ok=True)
        for pname in personas:
            (self.private_root / pname).mkdir(parents=True, exist_ok=True)

    def private_dir(self, persona_name: str) -> Path:
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", persona_name):
            raise ValueError(f"Invalid persona name for private space: {persona_name!r}")
        p = self.private_root / persona_name
        p.mkdir(parents=True, exist_ok=True)
        return p

    def resolve_public_slot(self, slot: str) -> Path | None:
        if slot not in self.slot_defs:
            if slot in DEFAULT_SLOT_DEFINITIONS:
                sdef = DEFAULT_SLOT_DEFINITIONS[slot]
            else:
                raise ValueError(f"Unknown public blackboard slot: {slot!r}")
        else:
            sdef = self.slot_defs[slot]

        if sdef.builtin == "decisions":
            p = self.decisions_path
            return _check_regular_inside(self.work_dir, p) if p.exists() or p.is_symlink() else None

        base = self.workspace_root if sdef.scope == "workspace" else self.work_dir

        if sdef.path:
            p = base / sdef.path
            if p.exists() or p.is_symlink():
                return _check_regular_inside(base, p)

        if sdef.glob:
            matches = sorted(base.glob(sdef.glob), key=_revision_key)
            if matches:
                return _check_regular_inside(base, matches[-1])

        for fb in sdef.fallback_paths:
            p = base / fb
            if p.exists() or p.is_symlink():
                return _check_regular_inside(base, p)

        return None

    def read_verified_slot(self, slot: str) -> dict[str, Any] | None:
        path = self.resolve_public_slot(slot)
        if path is None:
            return None
        sdef = self.slot_defs.get(slot) or DEFAULT_SLOT_DEFINITIONS.get(slot) or SlotDefinition(name=slot)

        # 1. Check custom registered verifier (by explicit verifier name or slot name)
        vfn = self.verifiers.get(sdef.verifier) or self.verifiers.get(slot)
        if vfn is not None:
            res = vfn(path, self.work_dir, self.workspace_root)
            return {
                "slot": slot,
                "path": str(path),
                "sha256": str(res["sha256"]),
                "data": res.get("data"),
                "text": str(res["text"]),
            }

        # 2. Built-in structured handlers
        if sdef.builtin == "portfolio":
            parsed = load_portfolio(path)
            return {
                "slot": slot,
                "path": str(path),
                "sha256": file_sha256(path),
                "data": parsed,
                "text": json.dumps(parsed, indent=2, ensure_ascii=False),
            }

        if sdef.builtin == "decisions":
            rows = self.read_decisions()
            return {
                "slot": slot,
                "path": str(path),
                "sha256": file_sha256(path),
                "data": rows,
                "text": "\n".join(json.dumps(r, ensure_ascii=False) for r in rows[-10:]),
            }

        if sdef.format == "json":
            parsed = json.loads(path.read_text(encoding="utf-8"))
            return {
                "slot": slot,
                "path": str(path),
                "sha256": file_sha256(path),
                "data": parsed,
                "text": json.dumps(parsed, indent=2, ensure_ascii=False),
            }

        if sdef.format == "jsonl":
            rows = []
            for line in path.read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if s:
                    rows.append(json.loads(s))
            return {
                "slot": slot,
                "path": str(path),
                "sha256": file_sha256(path),
                "data": rows,
                "text": "\n".join(json.dumps(r, ensure_ascii=False) for r in rows[-30:]),
            }

        raw_text = path.read_text(encoding="utf-8")
        return {
            "slot": slot,
            "path": str(path),
            "sha256": file_sha256(path),
            "data": raw_text,
            "text": raw_text,
        }

    def read_decisions(self) -> list[dict[str, Any]]:
        if not self.decisions_path.exists():
            return []
        _check_regular_inside(self.work_dir, self.decisions_path)
        rows = []
        for line in self.decisions_path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s:
                rows.append(json.loads(s))
        return rows

    def read_public_for_persona(
        self, persona: PersonaSpec, *, requested_slots: list[str] | None = None
    ) -> dict[str, dict[str, Any]]:
        """Enforce persona.context_contract.reads_public allowlist and forbids blocklist."""
        allowed = list(persona.context_contract["reads_public"])
        forbidden = set(persona.context_contract["forbids"])
        slots = allowed if requested_slots is None else list(requested_slots)
        for slot in slots:
            if slot in forbidden:
                raise PermissionError(
                    f"Persona {persona.name!r} is forbidden from reading slot {slot!r}"
                )
            if slot not in allowed:
                raise PermissionError(
                    f"Persona {persona.name!r} is not allowed to read public slot {slot!r}"
                )
        out: dict[str, dict[str, Any]] = {}
        for slot in slots:
            item = self.read_verified_slot(slot)
            if item is not None:
                out[slot] = item
        return out

    def snapshot_empirical_digests(
        self, slots: tuple[str, ...] | None = None
    ) -> dict[str, str]:
        """Hash current artifact slots used for EVIDENCE_REBUTTAL verification."""
        target = slots or tuple(
            s for s in self.slot_defs if s not in ("decisions", "portfolio")
        )
        digests: dict[str, str] = {}
        for slot in target:
            if slot not in self.slot_defs and slot not in DEFAULT_SLOT_DEFINITIONS:
                continue
            item = self.read_verified_slot(slot)
            if item is not None:
                digests[slot] = item["sha256"]
        return digests
