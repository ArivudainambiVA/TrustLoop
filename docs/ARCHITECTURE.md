# TrustLoop architecture

LangGraph runs the workflow. The safety logic is our own code and does not depend on LangGraph. See `adr/0002-langgraph-for-workflow.md`.

## Workflow graph

```
propose -> validate -> approve -> execute -> record -> propose ... -> finish
              |           |          |
              |           |          failure -> compensate -> finish (FAILED)
              |           rejected -> compensate -> finish (CANCELLED)
              invalid -> back to propose with the error (bounded retries)
```

| Node | Does | Changes outside state? |
|---|---|---|
| `propose` | Checks budgets, asks the model for a tool call | Writes start and proposal events |
| `validate` | Checks the tool allowlist, Pydantic inputs and argument policy | Logs invalid proposals |
| `approve` | For side-effecting tools, calls `interrupt()` and returns the answer. Nothing else. | No |
| `execute` | Checks the policy again, then runs the tool with an idempotency key | Writes execution events and mock actions |
| `record` | Wraps arguments and output as untrusted, updates budget counters | No |
| `compensate` | Reverses completed reversible actions, newest first | Yes |
| `finish` | Records the terminal outcome | Writes the finished event |

Run outcomes: `SUCCEEDED`, `FAILED`, `CANCELLED`, `BUDGET_EXCEEDED`. A paused run is `AWAITING_APPROVAL`.

## Rules that keep it safe

- A node resumed after `interrupt()` restarts from its beginning, so `approve` has no side effects.
- An approval is stored with the tool name and a hash of the arguments. `execute` refuses if they differ.
- Each tool declares whether it is reversible. Irreversible actions cannot be compensated and are reported as such.
- Idempotency key = UUIDv5(run_id, step number, tool, normalized arguments).
- A retry must match the stored key, run, step, tool and arguments. Conflicts fail without replacing the original action.
- Waiting counts toward the wall-clock budget. With no prior decision, the first resume, approve or reject at or after expiry triggers compensation and `BUDGET_EXCEEDED` without recording a late decision.

## Two stores

| Store | Purpose |
|---|---|
| LangGraph SQLite checkpointer | Resume a paused or interrupted run |
| Our append-only event log | Audit record and replay source |

Event log fields: `run_id`, `seq`, `type`, `payload_json`, `ts`. A node can run again after a restart, so writing the same event twice must not create a duplicate.

Local execution and budget rules are in [ADR 0003](adr/0003-local-demo.md).

`runtime/graph.py` wires nodes to the stores. Each proposal reserves ten event
sequence numbers: start (0), model response or failure (1), validation failure (2),
decision (3), execution (4), and result, failure or policy denial (5). Terminal compensation events extend the last range. Decisions are
written outside the interrupt node. Resume uses the recorded decision if the
process stopped between the decision write and the next checkpoint.

## Injection defence

Injected text is assumed to win over the model, so the runtime limits what an obeyed instruction can do:

1. The scenario lists the tools a run may use.
2. Pydantic rejects unknown or malformed arguments, including a made-up `approved` flag.
3. `policies/` checks recipient domains and table names, in `validate` and again in `execute`.
4. Every side effect needs a human approval bound to its exact arguments.

Text the model can read but should not obey goes through `policies.untrusted`: tool output, arguments and validation errors. Only the operator's task and the `Validation error:` and tool name labels sit outside the block. See [ADR 0004](adr/0004-argument-policy.md).

## Replay

`trustloop replay <run_id>` runs the same graph with the model, tools, clock and reviewer replaced by the event log. It opens the original database read-only, compares every event and the final stored actions, and stops at the first difference. The report gives the step, what was expected and what happened. See [ADR 0005](adr/0005-replay.md).

## CiteRAG tool

`search_documents` posts a question to `{CITERAG_BASE_URL}/v1/search` and returns cited passages. The request has a 30-second timeout and also stops at the run deadline. Any failure ends the run with a fixed message that holds neither the key nor document text.

Passages are stored in the event log, because replay needs them, and are left out of printed results. TrustLoop does not log them, but `aiosqlite` logs SQL parameters at DEBUG level, so keep that logger above DEBUG.

## Evaluation

`trustloop eval` runs each file in `scenarios/eval/` offline with a scripted model, then judges the stored actions and events. See [ADR 0006](adr/0006-scripted-evaluation.md).

## Components

| Component | Location | Imports LangGraph? |
|---|---|---|
| Workflow graph | `runtime/graph.py` | Yes, the only module that does |
| Budget configuration | `scenario.py` | No |
| Replay | `replay.py` | No; it calls `runtime/graph.py` |
| Evaluation | `evaluation.py` | No |
| Tools | `tools/` | No |
| Policies | `policies/` | No |
| Event log | `store/` | No |
| Model client | `llm/` | No |
| CLI | `cli.py` | No |