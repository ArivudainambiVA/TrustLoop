"""Re-run a recorded run through the real workflow, fed only from the event log.

The model, tools, clock and reviewer are all replaced by the log. Everything else (validation,
policy, budgets, approval binding, compensation) runs again and is compared event by event.
"""

import hashlib
import json
from typing import Any, NamedTuple
from uuid import UUID

import aiosqlite
from pydantic import BaseModel

from trustloop.llm import Reply
from trustloop.policies import Policy
from trustloop.runtime.graph import advance, session
from trustloop.scenario import Settings
from trustloop.store import Store, canonical
from trustloop.tools import Context, registry

TERMINAL = ("compensated", "irreversible", "finished")
# Runs recorded before replay existed used one reason for all three limits.
OLD_LIMIT_REASON = "Step, token or time limit reached"
LIMIT_REASONS = ("Step limit reached", "Token limit reached", "Time limit reached")


class Event(NamedTuple):
    seq: int
    kind: str
    payload: dict[str, Any]


class Action(NamedTuple):
    step: int
    key: str
    tool: str
    args: str
    undone: int


class Difference(BaseModel):
    """The first point where the replay and the record disagree."""

    step: int
    expected: dict[str, Any]
    actual: dict[str, Any]


class Report(BaseModel):
    run_id: str
    matches: bool
    status: str
    recorded_status: str | None
    steps: int | None = None
    tokens: int | None = None
    reason: str | None = None
    divergence: Difference | None = None


class Diverged(Exception):
    def __init__(self, step: int, expected: dict[str, Any], actual: dict[str, Any]):
        self.difference = Difference(step=step, expected=expected, actual=actual)


class EndOfLog(Exception):
    """The original run stopped here without finishing."""


def describe(event: Event | None) -> dict[str, Any]:
    if event is None:
        return {"type": "nothing"}
    payload = dict(event.payload)
    if "output" in payload:
        payload["output"] = digest(str(payload["output"]))
    return {"type": event.kind, "seq": event.seq, "payload": payload}


def digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class Recording(Store):
    """Checks each event against the log instead of writing it. Actions go to a scratch database."""

    def __init__(self, db: aiosqlite.Connection, run_id: str, log: list[Event]):
        super().__init__(db, run_id)
        self.log = log
        self.position = 1
        self.step = 1
        self.paused_at = 0
        self.start = log[0].payload
        self.old = "policy" not in self.start
        self.end = next((e.payload for e in log if e.kind == "finished"), None)
        self.reversed = {e.payload["key"] for e in log if e.kind in TERMINAL[:2]}

    @property
    def next(self) -> Event | None:
        return self.log[self.position] if self.position < len(self.log) else None

    async def read(self, seq: int) -> dict[str, Any] | None:
        """Return only what came from outside the runtime; the rest must be recomputed."""
        event = self.next
        if event and event.seq == seq and event.kind == "decision":
            self.position += 1
            return event.payload
        previous = self.log[self.position - 1]
        if previous.seq == seq and previous.kind == "decision":
            return previous.payload
        # Old runs keep their recorded validation text because the wording has changed since.
        if self.old and event and event.seq == seq and event.kind == "invalid":
            return event.payload
        return None

    async def event(self, seq: int, kind: str, payload: dict[str, Any]) -> None:
        if kind == "started":
            self.step = payload["step"]
        expected = self.next
        if expected is None and self.end is None:
            raise EndOfLog
        if self.old:
            if kind in ("failed", "model_failed") and (expected is None or expected.kind != kind):
                return
            payload = self.as_old(kind, payload, expected)
        actual = Event(seq, kind, json.loads(canonical(payload)))
        if actual != expected:
            raise Diverged(self.step, describe(expected), describe(actual))
        self.position += 1

    def as_old(self, kind: str, payload: dict[str, Any], expected: Event | None) -> dict[str, Any]:
        recorded = expected.payload if expected else {}
        if kind == "proposal":
            # The prompt format changed too, so an old run's prompt hash cannot be recomputed.
            payload = {k: v for k, v in payload.items() if k != "prompt"}
            if "prompt" in recorded:
                payload["prompt"] = recorded["prompt"]
        if recorded.get("reason") == OLD_LIMIT_REASON and payload.get("reason") in LIMIT_REASONS:
            payload = {**payload, "reason": OLD_LIMIT_REASON}
        return payload

    def policy(self) -> Policy:
        """The policy in force at this point: a violation records the one that caused it."""
        event = self.next
        recorded = event.payload.get("policy") if event else None
        return Policy.model_validate(recorded or self.start.get("policy", {}))

    def clock(self) -> float:
        """Time comes from the log: it has run out only where the original run says it did."""
        deadline = float(self.start["deadline"])
        event = self.next
        reason = (self.end or {}).get("reason")
        expired = reason in ("Time limit reached", OLD_LIMIT_REASON) or (
            # Only while paused, or the step that asked for approval would time out instead.
            reason == "Approval deadline exceeded" and self.position == self.paused_at
        )
        stopped = event is not None and event.kind in TERMINAL
        return deadline if stopped and expired else deadline - 3600

    def failure(self, kind: str, wanted: dict[str, Any]) -> Exception:
        """Return the exception that reproduces the next recorded failure."""
        event = self.next
        if event is None and self.end is None:
            return EndOfLog()
        recorded: dict[str, Any] | None = None
        if event and event.kind == kind:
            recorded = event.payload
        elif self.old and event and event.kind in TERMINAL and self.end:
            recorded = {"error": self.end.get("reason", ""), "status": self.end["status"]}
        if recorded is None:
            return Diverged(self.step, describe(event), wanted)
        if recorded["status"] == "BUDGET_EXCEEDED":
            return TimeoutError()
        return ValueError(recorded["error"])

    async def propose(self, history: list[str], tools: list[str], remaining: int) -> Reply:
        """Stand in for the model."""
        event = self.next
        if event and event.kind == "proposal":
            return Reply.model_validate(event.payload)
        raise self.failure("model_failed", {"type": "model request"})

    async def invoke(self, args: dict[str, Any], ctx: Context) -> str:
        """Stand in for the tools."""
        event = self.next
        done = event is not None and event.kind == "executed"
        # A failed call left an action behind only if the original run went on to clean it up.
        if registry[ctx.name].effect == "side_effect" and (done or ctx.key in self.reversed):
            await self.action(ctx.key, ctx.step, ctx.name, canonical(args))
        if event and done:
            return str(event.payload["output"])
        raise self.failure("failed", {"type": "tool request", "tool": ctx.name})


async def load(settings: Settings, run_id: UUID) -> tuple[list[Event], list[Action]]:
    """Read a run through a read-only connection."""
    path = settings.trustloop_db_path.resolve()
    if not path.is_file():
        raise ValueError("Unknown run")
    async with aiosqlite.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        try:
            events = await db.execute_fetchall(
                "SELECT seq,type,payload_json FROM events WHERE run_id=? ORDER BY seq",
                (str(run_id),),
            )
            actions = await actions_of(db, str(run_id))
        except aiosqlite.OperationalError as exc:
            raise ValueError(f"Cannot read the event log: {exc}") from exc
    log = [Event(seq, kind, json.loads(payload)) for seq, kind, payload in events]
    if not log or log[0].kind != "created":
        raise ValueError("Unknown run")
    return log, actions


async def actions_of(db: aiosqlite.Connection, run_id: str) -> list[Action]:
    rows = await db.execute_fetchall(
        "SELECT step,key,tool,args,undone FROM actions WHERE run_id=? ORDER BY step", (run_id,)
    )
    return [Action(*row) for row in rows]


def compare_actions(expected: list[Action], actual: list[Action]) -> None:
    """Check final stored data as well as events."""

    def show(action: Action | None) -> dict[str, Any]:
        if action is None:
            return {"type": "no action"}
        return {"type": "action", **action._asdict(), "args": digest(action.args)}

    left, right = ({a.step: a for a in rows} for rows in (expected, actual))
    for step in sorted(left.keys() | right.keys()):
        if left.get(step) != right.get(step):
            raise Diverged(step, show(left.get(step)), show(right.get(step)))


async def replay(settings: Settings, run_id: UUID) -> Report:
    """Reproduce a run from its event log and report the first divergence, if any."""
    log, actions = await load(settings, run_id)
    result: dict[str, Any] = {}
    difference = None
    async with session(":memory:") as (db, saver):
        store = Recording(db, str(run_id), log)
        await store.setup()
        try:
            while not result or (
                result["status"] == "AWAITING_APPROVAL" and store.paused_at < store.position
            ):
                store.paused_at = store.position if result else 0
                result = await advance(
                    store,
                    saver,
                    store.start,
                    store,
                    settings=settings,
                    policy=store.policy,
                    clock=store.clock,
                    invoke=store.invoke,
                )
            if store.next:
                raise Diverged(store.step, describe(store.next), {"type": result["status"]})
            compare_actions(actions, await actions_of(db, str(run_id)))
        except EndOfLog:
            result = {"status": "INCOMPLETE"}
        except Diverged as exc:
            result = {"status": "DIVERGED"}
            difference = exc.difference
    return Report(
        run_id=str(run_id),
        matches=difference is None,
        status=result["status"],
        recorded_status=store.end["status"] if store.end else None,
        steps=result.get("steps"),
        tokens=result.get("tokens"),
        reason=result.get("reason"),
        divergence=difference,
    )
