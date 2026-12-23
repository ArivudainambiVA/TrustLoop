# ADR 0001: Runtime and storage choices

- **Status:** Accepted, except the workflow engine and Temporal choices, which ADR 0002 supersedes
- **Date:** 2026-12-22

## Context

The runtime has to recover from crashes, survive a failed step without losing the audit trail, and make every run replayable. Those requirements decide how state is stored and where the workflow logic lives.

## Decision

- **Own state machine in plain Python**, with transitions only in `runtime/state.py`. The logic stays visible and easy to test.
- **Append-only event log in SQLite.** Current state is derived from the log, so crash recovery and replay use the same data.
- **Pydantic v2** for every tool's input and output contract.
- **Typer** for the CLI.
- **Temporal kept as an optional extra.** It adds durable execution, but also a server to run. Only adopt it if the project needs that.

## Alternatives considered

- **Temporal as the core:** strong durability and retries, but it hides the state logic that this project is meant to demonstrate, and it needs a server.
- **LangGraph or PydanticAI as the core:** quick to build on, but the reviewer then sees the framework rather than the design.
- **Postgres event store:** more production-like, but SQLite is enough for a single-node demo. Move to Postgres only if that becomes a requirement.

## Consequences

- Replay depends on recording every model response and tool result. Missing a field in the log breaks replay, so the log schema needs tests.
- Writing the state machine ourselves means more tests to write, and that is the point of the project.