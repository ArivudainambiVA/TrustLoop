# TrustLoop architecture

## Run lifecycle

```
PENDING
  -> RUNNING --------------------------> SUCCEEDED
     |  ^
     |  | approval recorded
     v  |
  AWAITING_APPROVAL   (side-effecting step waiting for a human)

RUNNING -> FAILED               step failed after retries; compensations run
RUNNING -> BUDGET_EXCEEDED      steps, wall-clock time, or tokens exhausted
any     -> CANCELLED            operator cancelled the run
```

All transitions are written to the event log. The current state is derived from the log.

## Step loop

```
for each step (checked against the budget first):
  1. Model proposes a tool call (untrusted output)
  2. Validate arguments: Pydantic model, then the allowlist policy
       invalid -> return the validation error to the model as the observation (bounded retries)
  3. If effect == side_effect:
       no approval event for this step -> AWAITING_APPROVAL, stop here
  4. Compute idempotency key = UUIDv5(run_id, seq, tool, normalized args)
  5. Log "step_started"
  6. Execute tool, passing the idempotency key
  7. Wrap output in <untrusted> and log "step_finished"
  8. Update budget counters
```

## Failure and compensation

If step N fails after retries, the runtime runs the compensation for each completed side-effecting step, in reverse order. Every compensation is logged, and the run ends in `FAILED`.

## Event log

| Field | Purpose |
|---|---|
| `run_id` | Groups events into one run |
| `seq` | Monotonic step order |
| `type` | `run_started`, `step_started`, `tool_result`, `approval`, `compensation`, `state_changed`, and others |
| `payload_json` | Prompt, tool call, observation, or state, as JSON |
| `ts` | Timestamp |

Replay reads this table. In replay mode, recorded model responses and tool results are used, and nothing is called live.

## Components

| Component | Location | Responsibility |
|---|---|---|
| State machine | `runtime/state.py` | The only place state transitions happen |
| Tools | `tools/` | Tool registry, Pydantic contracts, effect labels |
| Policies | `policies/` | Argument allowlists (domains, recipients, table names) |
| Budgets | `runtime/budget.py` | Step, time, and token limits |
| Event log | `store/` | SQLite schema, append-only writes |
| Replay | `runtime/replay.py` | Re-run from the log with recorded responses |
| CLI | `cli.py` | `run`, `approve`, `replay`, `inspect` |