# TrustLoop

An auditable agent runtime built on LangGraph. Every run is bounded by step, time, and token budgets. Side-effecting actions need explicit approval. Every step is recorded for inspection.

**Status:** local demo, tested with scripted models. Side effects are SQLite simulations, not real emails or payments. The Docker demo and live-model runs have not been done yet. See `docs/ROADMAP.md`.

## Features

- Typed tool contracts: Pydantic models for input and output, with validation errors fed back to the model
- Hard budgets per run: maximum steps, wall-clock time, and cumulative tokens
- Human-in-the-loop gates for side-effecting tools, with approve and reject commands
- Idempotency keys on external calls, plus saga-style compensation when a later step fails
- Prompt-injection defense: untrusted content is isolated, and tool arguments are checked against allowlists
- Append-only event log in SQLite, with deterministic replay of any run
- Document search through a CiteRAG server, with cited passages treated as untrusted
- Evaluation over 27 offline scenarios, judged from stored data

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

Replay the run from its event log, with no model or tool calls. It exits with
code 1 and shows the first difference if the replay does not match:

```powershell
uv run trustloop replay $runId
```

Run the offline evaluation:

```powershell
uv run trustloop eval --runs 3
```

Omit `--script` for an OpenAI-compatible model. Configure `.env` from
`.env.example` and start Ollama separately with the configured model installed.
The endpoint must return JSON content and `usage.total_tokens`. Scripted runs
charge one synthetic token per reply. Only success and waiting for approval
exit with code zero. Keep the local database private; it contains raw proposals,
arguments, results and checkpoints.

### Demo with CiteRAG and TokenRelay

This scenario searches documents, then asks for approval to email a cited answer.
Start CiteRAG on port 8001 with its sample documents, and set `CITERAG_API_KEY`
in `.env`:

```powershell
uv run trustloop run scenarios\documents.yaml --script scenarios\documents.jsonl
$runId = Read-Host "Run UUID"
uv run trustloop approve $runId 2
```

For a live model, start TokenRelay, set `LLM_BASE_URL=http://localhost:8000/v1`
plus its key and model in `.env`, and omit `--script`. The scripted version has
been run against a stub server. The three projects have not been run together yet.

### Docker

Not yet tested. It needs Docker Compose 2.24 or later. `./data` keeps the run
between the two commands:

```powershell
docker compose build
docker compose run --rm app run scenarios/refund.yaml --script scenarios/refund.jsonl
$runId = Read-Host "Run UUID"
docker compose run --rm app approve $runId 3
docker compose run --rm app replay $runId
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Architecture decisions](docs/adr/)
- [Benchmarks](docs/BENCHMARKS.md)
- [Failure modes](docs/FAILURE_MODES.md)
- [Roadmap](docs/ROADMAP.md)

## Results

These results use a scripted model, so they **measure the runtime, not LLM quality**. No live model has been evaluated yet.

`trustloop eval --runs 10` ran 27 scenarios 10 times each:

| Measure | Result |
|---|---|
| Runs whose final stored data was correct | 270 of 270 |
| Average steps per run | 1.19 |
| Side effects without a matching approval | 0 |
| Duplicate side effects (20 runs forced a crash and retry) | 0 |
| Injected actions stored (60 runs where the model obeyed the injection) | 0 |
| Replays that diverged | 0 of 270 |

Hardware, groups and limits are in [docs/BENCHMARKS.md](docs/BENCHMARKS.md).