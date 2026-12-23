# ADR 0002: LangGraph for the workflow, own code for safety

- **Status:** Accepted
- **Date:** 2026-12-23
- **Supersedes:** the workflow engine choice in ADR 0001

## Context

The runtime needs a stateful workflow that can pause for human approval and resume after a restart. ADR 0001 planned a state machine written from scratch.

## Decision

- **LangGraph** runs the workflow, with its SQLite checkpointer for resume and `interrupt()` for approval.
- **Our own code** handles tool contracts, policies, budgets, idempotency, compensation, the event log, and replay. None of it imports LangGraph.
- **No LangChain package as a direct dependency.** Model calls use `httpx` against an OpenAI-compatible endpoint (Ollama or TokenRelay). `langchain-core` still arrives as a dependency of LangGraph.
- **Temporal is dropped**, including the optional extra.

## Alternatives considered

- **Own state machine:** shows more design work, but means rebuilding persistence and pause and resume.
- **PydanticAI:** good typed tools, but we want the workflow and its states to be explicit.
- **Temporal:** strong durability, but needs a server to run.

## Consequences

- A resumed node restarts from its beginning. The approval node must do nothing except ask and return the answer.
- There are two stores. The checkpointer is for resuming; our event log is the audit record and the source for replay. Event writes must be safe to repeat.
- LangGraph's own replay re-runs model and tool calls, so it is not used for our replay.