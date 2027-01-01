"""Built-in multi-persona organization templates packaged with persona-org."""

from __future__ import annotations

from pathlib import Path
import shutil
from typing import Any

import yaml


TEMPLATES_ROOT = Path(__file__).resolve().parent

TEMPLATE_CATEGORIES: dict[str, str] = {
    "paper-iteration": "research-paper",
    "research-team": "research-paper",
    "auto-research": "auto-research",
    "software-dev": "coding-software",
    "code-review": "coding-software",
    "gtm-brand": "gtm-brand",
    "content-creator": "content-creator",
    "rsi-library-dev": "rsi-benchmark",
}

DEFAULT_GOAL_CONFIRMERS: dict[str, list[str]] = {
    "paper-iteration": ["professor", "reviewer"],
    "research-team": ["advisor", "referee"],
    "auto-research": ["research_scientist", "pareto_judge"],
    "software-dev": ["architect", "blind_reviewer"],
    "code-review": ["architect", "blind_reviewer"],
    "gtm-brand": ["brand_strategist", "skeptical_buyer"],
    "content-creator": ["creative_director", "cold_audience"],
    "rsi-library-dev": ["principal_architect", "benchmark_critic"],
}


def list_templates() -> list[str]:
    return sorted(
        p.name
        for p in TEMPLATES_ROOT.iterdir()
        if p.is_dir() and not p.name.startswith("_")
    )


def describe_templates() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name in list_templates():
        tfile = TEMPLATES_ROOT / name / "teams" / name / "TEAM.yaml"
        desc = ""
        roster: list[str] = []
        routes: list[str] = []
        if tfile.is_file():
            data = yaml.safe_load(tfile.read_text(encoding="utf-8")) or {}
            desc = str(data.get("description") or "")
            roster = list(data.get("roster") or [])
            routes = sorted((data.get("task_routes") or {}).keys())
        rows.append(
            {
                "template": name,
                "category": TEMPLATE_CATEGORIES.get(name, "general"),
                "roster": roster,
                "routes": routes,
                "description": desc,
            }
        )
    return rows


def scaffold_workspace(
    template_name: str,
    dest: Path,
    *,
    force: bool = False,
) -> dict[str, Any]:
    src = TEMPLATES_ROOT / template_name
    if not src.is_dir():
        raise ValueError(
            f"Unknown template {template_name!r}. Available: {list_templates()}"
        )
    dest = Path(dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    skipped: list[str] = []

    for item in sorted(src.rglob("*")):
        if item.is_dir() or item.name == "__pycache__":
            continue
        rel = item.relative_to(src)
        target = dest / rel
        if target.exists() and not force:
            skipped.append(str(rel))
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
        created.append(str(rel))

    return {
        "status": "initialized",
        "template": template_name,
        "category": TEMPLATE_CATEGORIES.get(template_name, "general"),
        "dest": str(dest),
        "created_files": created,
        "skipped_files": skipped,
    }


def scaffold_project(
    *,
    dest: Path,
    project_id: str,
    name: str,
    goal_statement: str,
    template: str | None = None,
    domain: str | None = None,
    target_benchmark: str = "",
    target_metric: str = "",
    acceptance_criteria: list[str] | None = None,
    max_total_usd: float = 25.0,
    max_per_run_usd: float = 2.0,
    max_iterations: int = 20,
    tags: dict[str, str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Auto-generate a complete persona-org workspace + validated PROJECT.yaml from a plain-language goal."""
    from ..project import generate_project_yaml, infer_template_for_goal, load_project

    inferred_tmpl, inferred_domain = infer_template_for_goal(goal_statement, domain_hint=domain)
    chosen_tmpl = template or inferred_tmpl
    chosen_domain = domain or inferred_domain

    ws_res = scaffold_workspace(chosen_tmpl, dest, force=force)
    confirmers = DEFAULT_GOAL_CONFIRMERS.get(chosen_tmpl) or []
    proj_dict = generate_project_yaml(
        project_id=project_id,
        name=name,
        goal_statement=goal_statement,
        template=chosen_tmpl,
        domain=chosen_domain,
        required_confirmers=confirmers,
        target_benchmark=target_benchmark,
        target_metric=target_metric,
        acceptance_criteria=acceptance_criteria,
        max_total_usd=max_total_usd,
        max_per_run_usd=max_per_run_usd,
        max_iterations=max_iterations,
        tags=tags,
    )
    proj_path = Path(dest).resolve() / "PROJECT.yaml"
    if proj_path.exists() and not force:
        raise FileExistsError(f"PROJECT.yaml already exists at {proj_path}; pass --force to overwrite")
    proj_path.write_text(
        yaml.safe_dump(proj_dict, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    spec = load_project(proj_path)
    return {
        "status": "project_generated",
        "project_id": spec.project_id,
        "template": chosen_tmpl,
        "domain": chosen_domain,
        "project_path": str(proj_path),
        "project_sha256": spec.sha256,
        "goal_status": spec.goal["status"],
        "required_confirmers": spec.goal["required_confirmers"],
        "workspace_files_created": ws_res["created_files"],
    }
