# Synchronous graph execution

`persona_org.sync_graph.SyncGraph` runs one workflow at a time. Supply a resolver that reads the current project state and returns a node or a stop condition. Dispatch actions use the existing bundle and ingest protocol. A successful effect returns `Transition("ready")` to resolve the next node immediately. Conditional edges can revisit an earlier role after the underlying state advances.

Each node needs a stable key identifying its action, current decision, pending run and artifact version. Repeating a completed key without progress parks the workflow. The caller owns exclusive access to the checkpoint directory and must respect human gates, budgets and family rules.

```python
from persona_org.sync_graph import SyncGraph

graph = SyncGraph(work_dir / "checkpoint.json")
result = graph.run(resolve, execute, stopped)
```

The host should proceed to the next available project when a graph waits. It may sleep on external events after all graphs have yielded. A retry carries an absolute Unix deadline, including across restarts. A running checkpoint means the host must reconcile the ledger and pending bundle before repeating an effect. This does not guarantee exactly-once remote inference.

The module has no timer, provider or service dependencies. The deployment host supplies the event and process lifecycle. Run the standalone tests with `PYTHONPATH=src python tests/test_sync_graph.py`.
