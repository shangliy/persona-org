"""Synchronous, checkpointed execution of a cyclic workflow.

A resolver derives the next node from authoritative project state. An effect
must use durable run IDs for replay. A checkpoint alone cannot guarantee
exactly-once delivery across an external process boundary.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Callable, Literal

Status = Literal["ready", "waiting", "done", "retry", "running"]


@dataclass(frozen=True)
class Transition:
    status: Status
    reason: str = ""
    retry_at: float | None = None

    def __post_init__(self):
        if self.status not in ("ready", "waiting", "done", "retry", "running"):
            raise ValueError(self.status)
        if (self.status == "retry") != (self.retry_at is not None):
            raise ValueError("Only retry transitions require a deadline")


@dataclass(frozen=True)
class Node:
    name: str
    key: str
    data: dict = field(default_factory=dict)


class SyncGraph:
    """Single writer. Re-resolve after every effect, including interrupted ones."""

    def __init__(self, checkpoint: Path):
        self.path = checkpoint
        self.state = json.loads(checkpoint.read_text()) if checkpoint.exists() else {}

    def commit(self, **changes):
        state = {**self.state, **changes, "updated": time.time()}
        with tempfile.NamedTemporaryFile("w", dir=self.path.parent, delete=False) as tmp:
            json.dump(state, tmp, ensure_ascii=False, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp.name, self.path)
        self.state = state

    def park(self, result: Transition) -> Transition:
        self.commit(**asdict(result))
        return result

    def run(self, resolve: Callable[[], Node | Transition],
            execute: Callable[[Node], Transition],
            stopped: Callable[[], bool] = lambda: False) -> Transition:
        deadline = self.state.get("retry_at")
        if deadline and deadline > time.time():
            return Transition("retry", self.state["reason"], deadline)
        while not stopped():
            node = resolve()
            if isinstance(node, Transition):
                if node.status not in ("done", "waiting", "retry"):
                    raise ValueError("Resolver must return a node or a stop condition")
                return self.park(node)
            if self.state.get("status") == "ready" and self.state.get("key") == node.key:
                return self.park(Transition("waiting", "重复节点没有状态变化，已停止重复执行"))
            self.commit(node=node.name, key=node.key, status="running", reason="", retry_at=None)
            result = execute(node)
            if result.status == "running":
                raise ValueError("An effect cannot return running")
            self.commit(**asdict(result), completed=self.state.get("completed", 0) + 1)
            if result.status != "ready":
                return result
        return self.park(Transition("waiting", "STOP"))
