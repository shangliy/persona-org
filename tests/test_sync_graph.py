import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from persona_org.sync_graph import Node, SyncGraph, Transition


class GraphTest(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path = Path(td.name) / "checkpoint.json"

    def test_conditional_cycle_and_terminal(self):
        seen = []
        def resolve():
            if len(seen) == 6:
                return Transition("done")
            return Node(("review", "advisor", "edit")[len(seen) % 3], str(len(seen)))
        def execute(node):
            seen.append(node.name)
            return Transition("ready")
        result = SyncGraph(self.path).run(resolve, execute)
        self.assertEqual(result.status, "done")
        self.assertEqual(seen, ["review", "advisor", "edit"] * 2)
        self.assertEqual(SyncGraph(self.path).state["completed"], 6)

    def test_restart_after_external_receipt(self):
        receipts = []
        def resolve():
            return Transition("waiting", "approval") if receipts else Node("edit", "run-1")
        def crash(node):
            receipts.append(node.key)
            raise RuntimeError("interruption after receipt")
        with self.assertRaises(RuntimeError):
            SyncGraph(self.path).run(resolve, crash)
        self.assertEqual(json.loads(self.path.read_text())["status"], "running")
        self.assertEqual(SyncGraph(self.path).run(resolve, crash).reason, "approval")
        self.assertEqual(receipts, ["run-1"])

    def test_unfinished_run_is_reconciled(self):
        def fail(_):
            raise RuntimeError("bundle issued before interruption")
        with self.assertRaises(RuntimeError):
            SyncGraph(self.path).run(lambda: Node("dispatch", "A"), fail)
        def resume(node):
            self.assertEqual(node.name, "ingest")
            return Transition("done")
        SyncGraph(self.path).run(lambda: Node("ingest", "pending-1"), resume)

    def test_unchanged_node_does_not_spin(self):
        result = SyncGraph(self.path).run(lambda: Node("gate", "unchanged"),
                                         lambda _: Transition("ready"))
        self.assertEqual(result.status, "waiting")
        self.assertEqual(SyncGraph(self.path).state["completed"], 1)

    def test_retry_survives_restart(self):
        later = time.time() + 3600
        SyncGraph(self.path).park(Transition("retry", "quota", later))
        result = SyncGraph(self.path).run(self.fail, self.fail)
        self.assertEqual(result.retry_at, later)
        SyncGraph(self.path).park(Transition("retry", "expired", time.time() - 1))
        self.assertEqual(SyncGraph(self.path).run(lambda: Transition("done"), self.fail).status, "done")

    def test_stop_before_action(self):
        result = SyncGraph(self.path).run(self.fail, self.fail, lambda: True)
        self.assertEqual(result.reason, "STOP")


if __name__ == "__main__":
    unittest.main()
