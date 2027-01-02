"""Explicit three-way upgrades between compatible local Team contracts."""
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import yaml

from .blackboard import _check_regular_inside
from .durable import writer
from .organization import read, require
from .spec import canonical_sha256, load_team


def _portable(sched):
    # People, executable gates, permissions, credentials and private state stay local.
    path = _check_regular_inside(sched.workspace_root, sched.team.source_path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {"description": raw["description"], "roster": raw["roster"],
            **{"route/" + name: spec for name, spec in raw["task_routes"].items()}}


def _changes(child, parent):
    require(child.team.name == parent.team.name and child.workspace_root != parent.workspace_root,
            "Select a different workspace of the same team")
    path = child.project.team_dir / "lineage.json"
    local, remote = _portable(child), _portable(parent)
    history = json.loads(_check_regular_inside(child.workspace_root, path).read_text()) if path.exists() else []
    base = history[-1]["contract"] if history else local
    keys = set(local) | set(base) | set(remote)
    upstream = {k for k in keys if base.get(k) != remote.get(k)}
    changed = {k for k in keys if base.get(k) != local.get(k)}
    conflicts = {k for k in upstream & changed if local.get(k) != remote.get(k)}
    diff = dict(team=child.team.name, version=canonical_sha256([child.team.name, remote]),
                previous=history[-1]["version"] if history else None,
                upstream=sorted(upstream), local=sorted(changed), conflicts=sorted(conflicts),
                changes={k: {"local": local.get(k), "upstream": remote.get(k)} for k in sorted(upstream)})
    return diff, path, history, remote, local


def compare_team(child, parent):
    return _changes(child, parent)[0]


def _atomic(path, text, validator=None):
    with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as tmp:
        tmp.write(text)
    staged = Path(tmp.name)
    try:
        if validator:
            validator(staged)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def inherit_team(child, parent, version, *, keep=(), take=()):
    """Apply only reviewed fields. Leave old executions and active authorizations alone."""
    with writer(child):
        child.project.reload()
        require(not child.load_state().get("pending_run_ids") and not child.bb.read_decisions()
                and read(child).get("status") not in ("active", "accepted", "offered"),
                "Use a new project for an in-flight or previously executed contract")
        diff, path, history, remote, local = _changes(child, parent)
        require(version == diff["version"], "Upstream version changed")
        require(not set(keep).intersection(take) and set(keep).union(take) == set(diff["conflicts"]),
                "Resolve each conflict with keep or take")
        for key in set(diff["upstream"]) - set(keep):
            if key in remote:
                local[key] = remote[key]
            else:
                local.pop(key, None)
        target = child.team.source_path
        raw = yaml.safe_load(target.read_text(encoding="utf-8"))
        routes = {k[6:]: v for k, v in local.items() if k.startswith("route/")}
        raw.update(description=local["description"], roster=local["roster"], task_routes=routes)
        require(set(raw["roster"]) <= child.personas.keys(), "Install missing local role contracts first")
        config = child.project.project_path
        project = yaml.safe_load(config.read_text(encoding="utf-8"))
        project["goal"].update(status="proposed", confirmed_by=[])
        staged = yaml.safe_dump(raw, sort_keys=False, allow_unicode=True)

        def validate(candidate):
            load_team(candidate, personas=child.personas)
            _atomic(config, yaml.safe_dump(project, sort_keys=False, allow_unicode=True))

        _atomic(target, staged, validate)
        history.append(dict(version=version, contract=remote, kept=list(keep), taken=list(take),
                            applied=canonical_sha256(local)))
        _atomic(path, json.dumps(history, ensure_ascii=False))
        return {**diff, "status": "replan_required"}
