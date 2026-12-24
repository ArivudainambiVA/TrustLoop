import asyncio
import hashlib
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any, TypedDict
from uuid import UUID, uuid4, uuid5

import aiosqlite
import httpx
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict, ValidationError

from trustloop.llm import Client, Model, Reply, Scripted
from trustloop.policies import Policy, PolicyViolation, untrusted
from trustloop.scenario import Scenario, Settings
from trustloop.store import Store, canonical
from trustloop.tools import Context, registry

Clock = Callable[[], float]
Invoke = Callable[[dict[str, Any], Context], Awaitable[str]]


async def invoke_tool(args: dict[str, Any], ctx: Context) -> str:
    """Run a registered tool and return its validated output as JSON."""
    return (await registry[ctx.name].invoke(args, ctx)).model_dump_json()


class Call(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    tool: str
    args: dict[str, Any]

    def binding(self, step: int) -> dict[str, Any]:
        digest = hashlib.sha256(canonical(self.args).encode()).hexdigest()
        return {"step": step, "tool": self.tool, "hash": digest}


class State(TypedDict, total=False):
    history: list[str]
    steps: int
    tokens: int
    errors: int
    proposal: str
    call: dict[str, Any]
    approved: bool
    output: str
    private: bool
    status: str
    reason: str
    irreversible: list[int]


def sequence(state: Mapping[str, Any]) -> int:
    # Reserve ordered slots per proposal, including invalid proposals.
    return len(state["history"]) * 10


def failure(reason: str, status: str = "FAILED") -> State:
    return {"status": status, "reason": reason}


def workflow(
    store: Store,
    scenario: Scenario,
    model: Model,
    deadline: float,
    saver: AsyncSqliteSaver,
    settings: Settings,
    policy: Callable[[], Policy],
    clock: Clock,
    invoke: Invoke,
    transport: httpx.AsyncBaseTransport | None,
) -> CompiledStateGraph[State, None, State, State]:
    limits = scenario.budgets

    async def propose(state: State) -> State:
        seq = sequence(state)
        remaining = limits.max_tokens - state["tokens"]
        # Distinct reasons let replay recompute steps and tokens, and read time from the log.
        if state["steps"] >= limits.max_steps:
            return failure("Step limit reached", "BUDGET_EXCEEDED")
        if remaining <= 0:
            return failure("Token limit reached", "BUDGET_EXCEEDED")
        if clock() >= deadline:
            return failure("Time limit reached", "BUDGET_EXCEEDED")
        await store.event(seq, "started", {"step": state["steps"] + 1})
        cached = await store.read(seq + 1)
        if cached and "error" in cached:
            return failure(cached["error"], cached["status"])
        if cached:
            reply = Reply.model_validate(cached)
        else:
            try:
                async with asyncio.timeout(deadline - clock()):
                    reply = await model.propose(state["history"], scenario.tools, remaining)
            except TimeoutError:
                failed = failure("Model deadline exceeded", "BUDGET_EXCEEDED")
            except (ValueError, httpx.HTTPError) as exc:
                failed = failure(str(exc))
            else:
                failed = {}
            if failed:
                await store.event(
                    seq + 1,
                    "model_failed",
                    {"error": failed["reason"], "status": failed["status"]},
                )
                return failed
            prompt = hashlib.sha256(canonical(state["history"]).encode()).hexdigest()
            await store.event(seq + 1, "proposal", {**reply.model_dump(), "prompt": prompt})
        update: State = {"tokens": state["tokens"] + reply.tokens, "proposal": reply.content}
        if reply.tokens >= remaining:
            update.update(failure("Token limit reached", "BUDGET_EXCEEDED"))
        return update

    async def validate(state: State) -> State:
        if clock() >= deadline:
            return failure("Time limit reached", "BUDGET_EXCEEDED")
        seq = sequence(state) + 2
        rules = policy()
        recorded = await store.read(seq)
        try:
            if recorded:
                raise ValueError(recorded["error"])
            call = Call.model_validate_json(state["proposal"])
            if call.tool == "finish" and not call.args:
                return {"status": "SUCCEEDED"}
            if call.tool not in scenario.tools:
                raise ValueError("Tool not allowed")
            call.args = registry[call.tool].inputs.model_validate(call.args).model_dump()
            rules.check(call.args)
        except ValueError as exc:
            error = (
                str(exc.errors(include_input=False, include_url=False))
                if isinstance(exc, ValidationError)
                else str(exc)
            )
            payload: dict[str, Any] = {"error": error}
            if isinstance(exc, PolicyViolation):
                payload["policy"] = rules.model_dump()
            await store.event(seq, "invalid", recorded or payload)
            if state["errors"] >= 2:
                return failure("Validation retries exhausted: " + error)
            return {
                "history": [*state["history"], "Validation error: " + untrusted(error)],
                "errors": state["errors"] + 1,
                "call": {},
            }
        return {"call": call.model_dump(), "errors": 0}

    def route(state: State) -> str:
        if state.get("status"):
            return "finish" if state["status"] == "SUCCEEDED" else "compensate"
        if not state["call"]:
            return "propose"
        return "approve" if registry[state["call"]["tool"]].effect == "side_effect" else "execute"

    def approve(state: State) -> State:
        answer = interrupt({"step": state["steps"] + 1, **state["call"]})
        if answer == "expired":
            return failure("Approval deadline exceeded", "BUDGET_EXCEEDED")
        if answer is not True:
            return failure("Approval rejected", "CANCELLED")
        return {"approved": True}

    async def execute(state: State) -> State:
        call = Call.model_validate(state["call"])
        step = state["steps"] + 1
        tool = registry[call.tool]
        seq = sequence(state)
        if tool.effect == "side_effect":
            decision = await store.read(seq + 3)
            if not state.get("approved") or decision != {**call.binding(step), "approved": True}:
                return failure("Approval mismatch")
        if clock() >= deadline:
            return failure("Time limit reached", "BUDGET_EXCEEDED")
        key = str(uuid5(UUID(store.run_id), canonical([step, call.tool, call.args])))
        await store.event(seq + 4, "executing", {"key": key, **call.model_dump()})
        cached = await store.read(seq + 5)
        if cached and "error" in cached:
            return failure(cached["error"], cached["status"])
        if cached:
            return {"output": str(cached["output"]), "private": tool.private}
        kind, extra = "failed", {}
        rules = policy()
        try:
            rules.check(call.args)
            async with asyncio.timeout(deadline - clock()):
                output = await invoke(
                    call.args, Context(store, key, step, call.tool, settings, transport)
                )
        except PolicyViolation as exc:
            failed = failure(str(exc))
            kind, extra = "denied", {"policy": rules.model_dump()}
        except TimeoutError:
            failed = failure("Tool deadline exceeded", "BUDGET_EXCEEDED")
        except (ValueError, RuntimeError, httpx.HTTPError, aiosqlite.Error) as exc:
            failed = failure(str(exc))
        else:
            await store.event(seq + 5, "executed", {"output": output})
            return {"output": output, "private": tool.private}
        await store.event(
            seq + 5, kind, {"error": failed["reason"], "status": failed["status"], **extra}
        )
        return failed

    def record(state: State) -> State:
        # The arguments may repeat injected text, so they are wrapped with the output.
        body = canonical({"args": state["call"]["args"], "output": state["output"]})
        return {
            "steps": state["steps"] + 1,
            "history": [*state["history"], state["call"]["tool"] + " -> " + untrusted(body)],
            "approved": False,
        }

    async def compensate(state: State) -> State:
        actions = await store.db.execute_fetchall(
            "SELECT key,step,tool FROM actions WHERE run_id=? ORDER BY step DESC", (store.run_id,)
        )
        irreversible = []
        for i, (key, step, name) in enumerate(actions):
            if registry[name].reversible:
                await store.undo(key)
                kind = "compensated"
            else:
                irreversible.append(step)
                kind = "irreversible"
            await store.event(sequence(state) + 6 + i, kind, {"step": step, "key": key})
        return {"irreversible": irreversible}

    async def finish(state: State) -> State:
        await store.event(
            sequence(state) + 7 + state["steps"],
            "finished",
            {
                k: v
                for k, v in state.items()
                if k in ("status", "steps", "tokens", "reason", "irreversible")
            },
        )
        return {}

    graph = StateGraph(State)
    graph.add_node("propose", propose)
    graph.add_node("validate", validate)
    graph.add_node("approve", approve)
    graph.add_node("execute", execute)
    graph.add_node("record", record)
    graph.add_node("compensate", compensate)
    graph.add_node("finish", finish)
    graph.add_edge(START, "propose")
    graph.add_conditional_edges(
        "propose", lambda s: "compensate" if s.get("status") else "validate"
    )
    graph.add_conditional_edges("validate", route)
    graph.add_conditional_edges("approve", lambda s: "compensate" if s.get("status") else "execute")
    graph.add_conditional_edges("execute", lambda s: "compensate" if s.get("status") else "record")
    graph.add_edge("record", "propose")
    graph.add_edge("compensate", "finish")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=saver)


@asynccontextmanager
async def session(path: str) -> AsyncIterator[tuple[aiosqlite.Connection, AsyncSqliteSaver]]:
    """Open the event database and the checkpointer at the same path."""
    async with aiosqlite.connect(path) as db, AsyncSqliteSaver.from_conn_string(path) as saver:
        yield db, saver


async def run(
    settings: Settings,
    scenario: Scenario | None = None,
    *,
    run_id: UUID | None = None,
    decision: tuple[int, bool] | None = None,
    script: list[str] | None = None,
    model: Model | None = None,
    clock: Clock | None = None,
    invoke: Invoke = invoke_tool,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Start a run, or continue an existing one, until it pauses or ends."""
    clock = clock or time.time
    path = settings.trustloop_db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    async with session(str(path)) as (db, saver):
        store = Store(db, str(run_id or uuid4()))
        await store.setup()
        start: dict[str, Any]
        if run_id is None:
            if scenario is None or set(scenario.tools) - registry.keys():
                raise ValueError("Missing scenario or unknown tools")
            start = {
                "scenario": scenario.model_dump(),
                "script": script,
                "deadline": clock() + scenario.budgets.max_wall_seconds,
                "policy": settings.policy.model_dump(),
            }
            await store.event(0, "created", start)
        else:
            saved = await store.read(0)
            if saved is None:
                raise ValueError("Unknown run")
            start = saved
        if model is None:
            script = start["script"]
            model = Scripted(script) if script is not None else Client(settings)
        # A resumed run may be tightened by current settings but never loosened by them.
        rules = Policy.model_validate(start.get("policy", {})).narrowed(settings.policy)
        return await advance(
            store,
            saver,
            start,
            model,
            settings=settings,
            decision=decision,
            policy=lambda: rules,
            clock=clock,
            invoke=invoke,
            transport=transport,
        )


async def advance(
    store: Store,
    saver: AsyncSqliteSaver,
    start: dict[str, Any],
    model: Model,
    *,
    settings: Settings,
    policy: Callable[[], Policy],
    clock: Clock,
    invoke: Invoke,
    decision: tuple[int, bool] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Drive a created run forward until it pauses for approval or ends."""
    scenario = Scenario.model_validate(start["scenario"])
    graph = workflow(
        store,
        scenario,
        model,
        start["deadline"],
        saver,
        settings,
        policy,
        clock,
        invoke,
        transport,
    )
    config: RunnableConfig = {
        "configurable": {"thread_id": store.run_id},
        "recursion_limit": 20 * scenario.budgets.max_steps + 10,
    }
    snapshot = await graph.aget_state(config)
    request: State | Command[bool | str] | None = None
    if not snapshot.values:
        request = {"history": [scenario.task], "steps": 0, "tokens": 0, "errors": 0}
    if decision is not None and (
        not snapshot.interrupts or snapshot.values["steps"] + 1 != decision[0]
    ):
        raise ValueError("No pending approval for this step")
    if snapshot.interrupts:
        seq = sequence(snapshot.values) + 3
        expired = clock() >= start["deadline"]
        if decision is not None and not expired:
            call = Call.model_validate(snapshot.values["call"])
            await store.event(
                seq, "decision", {**call.binding(decision[0]), "approved": decision[1]}
            )
        recorded = await store.read(seq)
        if recorded is not None:
            request = Command(resume=recorded["approved"])
        elif expired:
            request = Command(resume="expired")
    if request is not None or (snapshot.next and not snapshot.interrupts):
        await graph.ainvoke(request, config, durability="sync")
        snapshot = await graph.aget_state(config)
    result = {
        "run_id": store.run_id,
        **{
            k: v
            for k, v in snapshot.values.items()
            if k in ("status", "steps", "tokens", "reason", "irreversible", "output")
        },
    }
    if snapshot.values.get("private"):
        result["output"] = "[private: kept in the event log only]"
    if snapshot.interrupts:
        result.update(status="AWAITING_APPROVAL", pending=snapshot.interrupts[0].value)
    return result
