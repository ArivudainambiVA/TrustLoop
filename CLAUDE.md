# TrustLoop: project rules

Bounded, auditable, replayable agent runtime. It runs multi-step agent workflows with typed tools, hard execution budgets, human approval for side effects, idempotent actions, and step-level replay.

## Commands

- Setup: `uv sync --extra dev`
- Test: `uv run pytest`
- Lint and type-check: `uv run ruff check . && uv run mypy src`
- Run a scenario (from M1): `uv run trustloop run scenarios/refund.yaml`
- Approve a pending step (from M4): `uv run trustloop approve <run_id> <step>`
- Replay a run (from M7): `uv run trustloop replay <run_id>`
- Run the scripted evaluation (from M8): `uv run trustloop eval --runs 3`

## Architecture rules

- LangGraph runs the workflow. Only `src/trustloop/runtime/graph.py` imports it; tools, policies, budgets, the event log, and replay stay independent.
- LLM output never changes state directly. It only proposes a tool call.
- A node resumed after `interrupt()` restarts from its beginning. The `approve` node must have no side effects.
- An approval covers one tool name and argument hash. `execute` refuses anything else.
- The LangGraph checkpointer is for resuming. Our event log is the audit record.
- Append-only event log. Before and after every step, write an event (`run_id`, `seq`, `type`, `payload_json`, `ts`) to SQLite. Repeating a write must not create a duplicate.
- Tools are registered with a decorator. Each tool declares Pydantic input and output models, an `effect` of `read_only` or `side_effect`, and whether it is reversible.
- Side-effecting tools cannot execute without an approval event for that step.
- Budgets (steps, wall-clock time, tokens) are checked before each step. Wall-clock limits use `asyncio.timeout`.
- Idempotency keys: UUIDv5 derived from `run_id`, step sequence, tool name, and normalized arguments. A UNIQUE constraint enforces them in the store.
- On failure, run compensations (saga) for completed side-effecting steps, in reverse order. Each compensation is also logged.
- Untrusted content (tool outputs, retrieved documents) is wrapped in `<untrusted>` blocks. It never goes into the system prompt. Tool arguments are validated against allowlists in `policies/`.
- Replay mode never calls a live LLM or live tool. It reads recorded responses from the event log.

## Guardrails

- Never log raw tool arguments that could contain personal data at INFO level.
- Mock side-effecting tools (email, payments, database writes) must honor idempotency keys, so duplicate-call tests are meaningful.

## Definition of done

- `pytest` passes, and `ruff` and `mypy` are clean.
- The relevant doc is updated (`ARCHITECTURE.md`, `BENCHMARKS.md`, or an ADR).
- The item is ticked in `docs/ROADMAP.md`.