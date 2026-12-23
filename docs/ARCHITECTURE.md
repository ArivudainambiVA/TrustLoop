# TrustLoop architecture

LangGraph runs the workflow. The safety logic is our own code and does not depend on LangGraph. See `adr/0002-langgraph-for-workflow.md`.

## Workflow graph

```
propose -> validate -> approve -> execute -> record -> propose ... -> finish
              |           |          |
              |           |          failure -> compensate -> finish (FAILED)
              |           rejected -> finish (CANCELLED)
              invalid -> back to propose with the error (bounded retries)
```

| Node | Does | Changes outside state? |
|---|---|---|
| `propose` | Checks budgets, asks the model for a tool call | No |
| `validate` | Pydantic model, then allowlist policy | No |
| `approve` | For side-effecting tools, calls `interrupt()` and returns the answer. Nothing else. | No |
| `execute` | Runs the tool with an idempotency key | Yes, the only node that does |
| `record` | Wraps output as untrusted, updates budget counters | No |
| `compensate` | Reverses completed reversible actions, newest first | Yes |

Run outcomes: `SUCCEEDED`, `FAILED`, `CANCELLED`, `BUDGET_EXCEEDED`. A paused run is `AWAITING_APPROVAL`.

## Rules that keep it safe

- A node resumed after `interrupt()` restarts from its beginning, so `approve` has no side effects.
- An approval is stored with the tool name and a hash of the arguments. `execute` refuses if they differ.
- Each tool declares whether it is reversible. Irreversible actions cannot be compensated and are reported as such.
- Idempotency key = UUIDv5(run_id, step number, tool, normalized arguments).

## Two stores

| Store | Purpose |
|---|---|
| LangGraph SQLite checkpointer | Resume a paused or interrupted run |
| Our append-only event log | Audit record and replay source |

Event log fields: `run_id`, `seq`, `type`, `payload_json`, `ts`. A node can run again after a restart, so writing the same event twice must not create a duplicate.

Planned replay will read our event log and feed recorded model and tool responses back.
M1-M5 currently support resume, not replay. See [ADR 0003](adr/0003-local-demo.md).

`runtime/graph.py` wires nodes to the stores. Each proposal reserves ten event
sequence numbers for start, response, validation failure or decision, execution
and result. Terminal compensation events extend the last range. Decisions are
written outside the interrupt node. Resume uses the recorded decision if the
process stopped between the decision write and the next checkpoint.

## Components

| Component | Location | Imports LangGraph? |
|---|---|---|
| Workflow graph | `runtime/graph.py` | Yes, the only module that does |
| Budget configuration | `scenario.py` | No |
| Replay | Planned | No |
| Tools | `tools/` | No |
| Policies | Planned; initial constraints in tool inputs | No |
| Event log | `store/` | No |
| Model client | `llm/` | No |
| CLI | `cli.py` | No |