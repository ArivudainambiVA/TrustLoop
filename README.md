# TrustLoop

An auditable agent runtime built on LangGraph. Every run is bounded by step, time, and token budgets. Side-effecting actions need explicit approval. Every step is recorded for inspection.

**Status:** M1-M5 local demo. Side effects are SQLite simulations, not real emails or payments. Replay and evaluation are still planned. See `docs/ROADMAP.md`.

## Planned features

- Typed tool contracts: Pydantic models for input and output, with validation errors fed back to the model
- Hard budgets per run: maximum steps, wall-clock time, and cumulative tokens
- Human-in-the-loop gates for side-effecting tools, with approve and reject commands
- Idempotency keys on external calls, plus saga-style compensation when a later step fails
- Prompt-injection defense: untrusted content is isolated, and tool arguments are checked against allowlists
- Append-only event log in SQLite, with deterministic replay of any run
- Evaluation over 20 to 30 scenarios, with task completion rate measured from the final state

## Quick start

```powershell
uv sync --extra dev
uv run trustloop --help
uv run pytest
uv run trustloop run scenarios\refund.yaml --script scenarios\refund.jsonl
```

Review the pending recipient and body. Substitute the returned UUID below and
choose one decision before the scenario deadline:

```powershell
$runId = Read-Host "Run UUID"
uv run trustloop resume $runId
uv run trustloop approve $runId 3
# Or instead of approve:
uv run trustloop reject $runId 3
```

Omit `--script` for an OpenAI-compatible model. Configure `.env` from
`.env.example` and start Ollama separately with the configured model installed.
The endpoint must return JSON content and `usage.total_tokens`. Scripted runs
charge one synthetic token per reply. Only success and waiting for approval
exit with code zero. Keep the local database private; it contains raw proposals,
arguments, results and checkpoints.

Docker:

```powershell
docker compose run --rm app run scenarios/refund.yaml --script scenarios/refund.jsonl
$runId = Read-Host "Run UUID"
docker compose run --rm app approve $runId 3
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Architecture decisions](docs/adr/)
- [Benchmarks](docs/BENCHMARKS.md)
- [Failure modes](docs/FAILURE_MODES.md)
- [Roadmap](docs/ROADMAP.md)

## Results

Filled in after evals are run. See [docs/BENCHMARKS.md](docs/BENCHMARKS.md).