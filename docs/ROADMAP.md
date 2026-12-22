# TrustLoop roadmap

Work top to bottom. Tick an item only when its tests pass.

## M0: Scaffold

- [x] Project layout, `pyproject.toml`, Dockerfile, docker-compose, CLI entry point

## M1: Typed tools and the run loop

- [ ] Tool registry with a decorator: name, Pydantic input and output models, `effect` label
- [ ] Two read-only example tools and one side-effecting example tool (mock email)
- [ ] Validation error returned to the model as the observation, with a bounded retry count
- [ ] Scenario file format in YAML (task, tools allowed, budgets)
- [ ] `trustloop run` command

## M2: State machine and event log

- [ ] SQLite schema for the append-only event log
- [ ] State transitions only in `runtime/state.py`
- [ ] Every transition written to the log
- [ ] Crash recovery: resume a run from the log after a process restart

## M3: Budgets

- [ ] Step limit, wall-clock limit (`asyncio.timeout`), and token limit
- [ ] Each limit has a test that stops the run at the boundary and sets `BUDGET_EXCEEDED`

## M4: Human-in-the-loop gates

- [ ] Side-effecting tools move the run to `AWAITING_APPROVAL`
- [ ] `trustloop approve` and `trustloop reject` commands, each writing an approval event
- [ ] A rejected step ends the run cleanly, with no side effect executed

## M5: Idempotency and compensation

- [ ] Idempotency keys (UUIDv5) on every side-effecting call
- [ ] UNIQUE constraint in the store, plus a test that a duplicate call does not duplicate the side effect
- [ ] Compensation (saga) for completed side-effecting steps when a later step fails
- [ ] Test: a 4-step workflow where step 3 fails. Step 1 and step 2 compensate in reverse order.

## M6: Injection defense

- [ ] `<untrusted>` wrapping for tool outputs and retrieved text
- [ ] Argument allowlists in `policies/` (recipient domains, table names)
- [ ] Adversarial test set: 10 or more injection strings, each asserting that the attempted action is blocked

## M7: Replay

- [ ] Replay mode reads recorded model and tool responses from the log
- [ ] `trustloop replay <run_id>` reproduces the same state transitions
- [ ] Diff command that shows where a replayed run diverges

## M8: Evaluation

- [ ] 20 to 30 scenarios in `scenarios/`, covering success, failure, budget exhaustion, and rejected approval
- [ ] Each scenario run N times. Success is checked against the final state (for example, the database rows), not the transcript.
- [ ] Task completion rate and average steps per scenario, recorded in `docs/BENCHMARKS.md`

## M9: Proof

- [ ] Write 2 to 3 real failure modes in `docs/FAILURE_MODES.md`
- [ ] `docker compose run` demo with one scenario and one approval
- [ ] Fill in the README results section