"""Resumable overnight daemon with exponential backoff retry, non-blocking HITL queue, webhook, and report generator."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any, Callable
import urllib.request

from .project import BudgetExceededError
from .providers.base import ProviderError
from .scheduler import TaskScheduler


class OvernightDaemon:
    """Crash-safe multi-round runner with checkpoint/resume, backoff retries, HITL approval queue, and morning reports."""

    def __init__(
        self,
        scheduler: TaskScheduler,
        *,
        max_retries: int = 3,
        base_backoff_sec: float = 2.0,
        webhook_url: str | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.scheduler = scheduler
        self.max_retries = max_retries
        self.base_backoff_sec = base_backoff_sec
        self.webhook_url = webhook_url
        self._sleep = sleep_fn
        self.daemon_state_path = self.scheduler.bb.team_dir / "daemon_state.json"
        self.approval_queue_path = self.scheduler.bb.team_dir / "approval_queue.json"

    def _load_daemon_state(self) -> dict[str, Any]:
        if not self.daemon_state_path.exists():
            return {
                "schema_version": 1,
                "completed_rounds": 0,
                "retries_total": 0,
                "status": "IDLE",
                "last_error": None,
                "history": [],
                "updated_at": None,
            }
        return json.loads(self.daemon_state_path.read_text(encoding="utf-8"))

    def _save_daemon_state(self, state: dict[str, Any]) -> None:
        self.scheduler.bb.ensure_dirs(self.scheduler.team.roster)
        state["updated_at"] = datetime.now(timezone.utc).isoformat()
        self.daemon_state_path.write_text(
            json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    def enqueue_approval(self, item: dict[str, Any]) -> list[dict[str, Any]]:
        self.scheduler.bb.ensure_dirs(self.scheduler.team.roster)
        queue: list[dict[str, Any]] = []
        if self.approval_queue_path.exists():
            queue = json.loads(self.approval_queue_path.read_text(encoding="utf-8"))
        entry = {
            **item,
            "queued_at": datetime.now(timezone.utc).isoformat(),
            "status": "pending",
        }
        queue.append(entry)
        self.approval_queue_path.write_text(
            json.dumps(queue, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        if self.webhook_url:
            self._notify_webhook({"event": "hitl_approval_queued", "item": entry})
        return queue

    def list_approval_queue(self) -> list[dict[str, Any]]:
        if not self.approval_queue_path.exists():
            return []
        return json.loads(self.approval_queue_path.read_text(encoding="utf-8"))

    def _notify_webhook(self, payload: dict[str, Any]) -> None:
        if not self.webhook_url:
            return
        try:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                self.webhook_url,
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10):
                pass
        except Exception:
            # Never crash the overnight run because a notification webhook is unreachable
            return

    def run(
        self,
        task_route: str,
        *,
        provider_resolver: Any,
        task_prompt: str,
        max_rounds: int = 5,
        resume: bool = True,
        domain: str = "general",
        context_tags: dict[str, str] | None = None,
        report_path: Path | None = None,
    ) -> dict[str, Any]:
        dstate = self._load_daemon_state() if resume else {
            "schema_version": 1,
            "completed_rounds": 0,
            "retries_total": 0,
            "status": "RUNNING",
            "last_error": None,
            "history": [],
            "updated_at": None,
        }
        dstate["status"] = "RUNNING"
        self._save_daemon_state(dstate)

        start_round = int(dstate.get("completed_rounds") or 0) + 1
        final_status = "MAX_ROUNDS_REACHED"

        for rnd in range(start_round, max_rounds + 1):
            attempt = 0
            while True:
                try:
                    out = self.scheduler.run_loop(
                        task_route,
                        provider_resolver=provider_resolver,
                        task_prompt=f"[Daemon Round {rnd}/{max_rounds}] {task_prompt}",
                        max_rounds=1,
                        domain=domain,
                        context_tags=context_tags,
                    )
                    dstate["history"].extend(out.get("history") or [])
                    dstate["completed_rounds"] = rnd
                    dstate["last_error"] = None
                    st = out["status"]
                    if st == "AWAITING_HUMAN_DECISION":
                        pid = (out.get("state") or {}).get("pending_decision_id")
                        self.enqueue_approval(
                            {
                                "type": "hitl_decision",
                                "decision_id": pid,
                                "round": rnd,
                                "route": task_route,
                            }
                        )
                        final_status = st
                        dstate["status"] = st
                        self._save_daemon_state(dstate)
                        break
                    if st in ("CIRCUIT_BROKEN_PIVOT_REQUIRED", "AWAITING_SUBAGENT_DISPATCH") or st.startswith("STOP_VERDICT:"):
                        final_status = st
                        dstate["status"] = st
                        self._save_daemon_state(dstate)
                        break
                    self._save_daemon_state(dstate)
                    break
                except BudgetExceededError as exc:
                    final_status = "BUDGET_EXCEEDED"
                    dstate["status"] = final_status
                    dstate["last_error"] = str(exc)
                    self._save_daemon_state(dstate)
                    self._notify_webhook({"event": "budget_exceeded", "error": str(exc)})
                    break
                except ProviderError as exc:
                    attempt += 1
                    dstate["retries_total"] = int(dstate.get("retries_total") or 0) + 1
                    dstate["last_error"] = str(exc)
                    if attempt > self.max_retries:
                        final_status = "PROVIDER_RETRY_EXHAUSTED"
                        dstate["status"] = final_status
                        self._save_daemon_state(dstate)
                        break
                    delay = self.base_backoff_sec * (2 ** (attempt - 1))
                    self._save_daemon_state(dstate)
                    self._sleep(delay)

            if final_status != "MAX_ROUNDS_REACHED":
                break

        if final_status == "MAX_ROUNDS_REACHED":
            dstate["status"] = final_status
            self._save_daemon_state(dstate)

        rpath = report_path or (self.scheduler.work_dir / "OVERNIGHT_REPORT.md")
        self.write_report(rpath, daemon_state=dstate)
        return {
            "status": final_status,
            "completed_rounds": dstate["completed_rounds"],
            "retries_total": dstate["retries_total"],
            "history": dstate["history"],
            "approval_queue_count": len(self.list_approval_queue()),
            "report_path": str(rpath),
        }

    def write_report(self, path: Path, *, daemon_state: dict[str, Any] | None = None) -> Path:
        ds = daemon_state or self._load_daemon_state()
        decisions = [
            r for r in self.scheduler.bb.read_decisions() if r.get("record_type") == "DECISION"
        ]
        queue = self.list_approval_queue()
        lines = [
            f"# Overnight Run Report — `{self.scheduler.team.name}`",
            "",
            f"- **Status:** `{ds.get('status')}`",
            f"- **Completed Rounds:** {ds.get('completed_rounds', 0)} | **Transient Retries:** {ds.get('retries_total', 0)}",
            f"- **Updated At:** `{ds.get('updated_at')}`",
        ]
        if self.scheduler.project is not None:
            b = self.scheduler.project.budget_summary()
            cap_str = (
                f"unlimited {b['currency']}"
                if b.get("max_total_usd") is None
                else f"`${b['max_total_usd']:.2f}` {b['currency']}"
            )
            lines.append(
                f"- **Project Budget:** `${b['spent_usd']:.4f}` / {cap_str} "
                f"(All-in tokens: `{b['spent_tokens']:,}` / `{b['max_total_tokens']:,}` | Iterations: `{b['iterations']}/{b['max_iterations']}`)"
            )
            lines.append(
                f"  - Task Inference Spend: `${b.get('inference_usd', 0.0):.4f}` (`{b.get('inference_tokens', 0):,}` tokens) "
                f"| Offline RSI Search Spend: `${b.get('rsi_search_usd', 0.0):.4f}` (`{b.get('rsi_search_tokens', 0):,}` tokens)"
            )
        lines.extend(["", "## Decisions Recorded", ""])
        if not decisions:
            lines.append("_(No decisions recorded yet.)_")
        else:
            for d in decisions[-15:]:
                lines.append(
                    f"- `{d['decision_id']}` | **{d['persona']}** (`{d['protocol']}`, `{d.get('isolation_mode', 'n/a')}`) → **`{d['verdict']}`**"
                )
        lines.extend(["", "## Pending HITL Approval Queue (`porg inbox`)", ""])
        if not queue:
            lines.append("_(No items queued.)_")
        else:
            for q in queue:
                lines.append(f"- `{q.get('type')}`: `{q.get('decision_id') or q.get('summary')}` (queued `{q.get('queued_at')}`)")
        path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
        return path
