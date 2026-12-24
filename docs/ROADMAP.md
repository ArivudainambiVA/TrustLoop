# TrustLoop roadmap

Work top to bottom. Tick an item only when its tests pass.

## M0: Scaffold

- [x] Project layout, `pyproject.toml`, Dockerfile, docker-compose, CLI entry point

## M1: Typed tools and the graph

- [x] Tool registry with a decorator: name, Pydantic input and output models, `effect` label, reversible flag
- [x] Two read-only example tools and one side-effecting example tool (mock email)
- [x] Model client using `httpx` against an OpenAI-compatible endpoint, plus a scripted fake for tests
- [x] LangGraph graph: `propose`, `validate`, `execute`, `record`
- [x] Validation error returned to the model, with a bounded retry count
- [x] Scenario file format in YAML (task, tools allowed, budgets)
- [x] `trustloop run` command

## M2: Persistence and event log

- [x] LangGraph SQLite checkpointer
- [x] Append-only event log in SQLite; repeated writes do not duplicate
- [x] Resume a run after a process restart

## M3: Budgets

- [x] Step limit, wall-clock limit (`asyncio.timeout`), and token limit
- [x] Each limit has a test that stops the run at the boundary and sets `BUDGET_EXCEEDED`

## M4: Human approval

- [x] `approve` node using `interrupt()`, with no side effects in the node
- [x] Approval stored with tool name and argument hash; `execute` refuses a mismatch
- [x] `trustloop approve` and `trustloop reject` commands
- [x] Test: a rejected step ends the run with no side effect

## M5: Idempotency and compensation

- [x] Idempotency keys on every side-effecting call, with a UNIQUE constraint
- [x] Test: a duplicate call does not duplicate the side effect
- [x] `compensate` node for reversible actions, newest first
- [x] Test: a 4-step workflow where step 3 fails. Steps 2 and 1 are compensated in that order.
- [x] Irreversible actions are reported in the run result
- [x] Validate approval expiry and conflicting action retries, and test refund approval and rejection across CLI processes

## M6: Injection defense

- [x] `<untrusted>` wrapping for tool outputs and retrieved text
- [x] Argument allowlists in `policies/` (recipient domains, table names)
- [x] Adversarial test set: 10 or more injection strings, each asserting the action is blocked

## M7: Replay

- [x] Replay from the event log using recorded model and tool responses
- [x] `trustloop replay <run_id>` reproduces the same outcomes
- [x] Show where a replayed run diverges

## M8: Evaluation

- [x] 20 to 30 scenarios in `scenarios/`: success, failure, budget exhaustion, rejected approval, injection
- [x] Each run N times; success checked against final data, not the transcript
- [x] Completion rate and average steps recorded in `docs/BENCHMARKS.md`

## M9: Proof

- [x] 2 to 3 real failure modes in `docs/FAILURE_MODES.md`
- [ ] `docker compose run` demo with one scenario and one approval (configured, not yet run)
- [x] `search_documents` tool for CiteRAG, tested against a mock server
- [ ] Combined demo with live CiteRAG and TokenRelay servers (passed on 2026-12-23 with a stub model behind TokenRelay; not yet run with a real LLM)
- [x] CI workflow passes on GitHub
- [x] README results section