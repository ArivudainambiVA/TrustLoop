# ADR 0003: Local execution and budget semantics

Accepted. Use one local SQLite file with separate checkpoint, event and mock
action tables. Run one process per run at a time. A unique action key and
run/step pair deduplicate retries. Opening a review can be undone by marking
the row reversed; sending a mock email cannot. This is not an exactly-once
guarantee for external providers.

The scenario allowlist limits model proposals. Two validation retries are
allowed per step. A `finish` proposal ends the run and consumes model tokens,
not a tool step. Reaching the step cap stops before another proposal. Token
usage includes prompts and is reported after generation, so a provider may
already have consumed more than the remaining budget; no tool executes on
that reply. The absolute deadline includes time spent awaiting approval.
Paused runs are checked on continuation, not by a background scheduler.
Cleanup is allowed after exhaustion.
