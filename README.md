# TrustLoop

A deterministic, auditable agent runtime. Every run is bounded by step, time, and token budgets. Side-effecting actions need explicit approval. Every step is recorded, so a failed run can be inspected and replayed.

**Status:** scaffold only. See `docs/ROADMAP.md`.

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
```

Docker:

```powershell
copy .env.example .env
docker compose run --rm app --help
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Architecture decisions](docs/adr/)
- [Benchmarks](docs/BENCHMARKS.md)
- [Failure modes](docs/FAILURE_MODES.md)
- [Roadmap](docs/ROADMAP.md)

## Results

Filled in after evals are run. See [docs/BENCHMARKS.md](docs/BENCHMARKS.md).