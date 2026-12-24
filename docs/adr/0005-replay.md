# ADR 0005: Replay through the real workflow

- **Status:** Accepted
- **Date:** 2026-12-23

## Context

Replay must reproduce a run without live calls and show where it diverges. A second copy of the workflow logic would drift from the real one.

## Decision

- Replay runs the same graph. The model, tools, clock and reviewer are replaced by the event log. Validation, policy, budgets, approval binding and compensation are computed again.
- Each event is compared as it is produced, and replay stops at the first difference. Final stored actions are compared at the end.
- The original database is opened read-only. Replay writes to an in-memory database.
- The log now also records model failures, tool failures, policy denials and a hash of the history shown to the model. The hash exposes a changed tool result, which would otherwise go unnoticed.
- Step, token and time limits now have separate reasons. Replay recomputes steps and tokens. It takes time from the log.
- A run that stopped partway is reported as `INCOMPLETE`.

## Alternatives considered

- **LangGraph's replay:** it calls the model and tools again.
- **A separate replay state machine:** it would test itself rather than the runtime.

## Consequences

- Changing validation wording or the prompt format makes earlier runs diverge. That is a true report, but it can surprise you after a Pydantic upgrade.
- Runs created before this change still resume and replay, with weaker checks: no prompt hash, recorded validation text, and one shared limit reason.
- Replay is a consistency check, not tamper-proofing. Someone who can edit the whole log can make it consistent.
