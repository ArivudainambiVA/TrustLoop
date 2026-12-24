# ADR 0006: Scripted evaluation

- **Status:** Accepted
- **Date:** 2026-12-23

## Context

The evaluation has to run offline and in CI, and its result should not depend on what a model says about its own success.

## Decision

- Each file in `scenarios/eval/` holds a scenario, a scripted model, the reviewer's decisions, the document server's response and the expected stored data.
- `trustloop eval` runs the real graph and SQLite. It then compares stored actions, executed steps and the terminal event with the expected data, and replays the run.
- Injection scripts obey the injection.
- A case can force a crash after a tool has acted, which exercises a real retry.
- Settings are fixed in code, so a local `.env` cannot change the result.

## Alternatives considered

- **A live model:** needed to measure answer quality, but slow, variable and not available in CI.
- **Judging the transcript:** a model can claim success when nothing was stored.

## Consequences

- Results are deterministic. Repeating a case checks for flakiness and does not add statistical evidence.
- The numbers say nothing about how often an LLM would choose the right action.
