"""Offline evaluation: scripted models, real runtime, results judged from the database."""

import asyncio
import hashlib
import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal, get_args
from uuid import UUID

import httpx
import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, SecretStr

from trustloop.llm import Reply, Scripted
from trustloop.replay import Action, Event, load, replay
from trustloop.runtime.graph import invoke_tool, run
from trustloop.scenario import Scenario, Settings
from trustloop.tools import Context
from trustloop.tools.citerag import Passage

Group = Literal["success", "tool_failure", "budget", "rejected", "injection"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StoredAction(Strict):
    step: int
    tool: str
    args: dict[str, Any]
    undone: bool = False


class Expected(Strict):
    status: Literal["SUCCEEDED", "FAILED", "CANCELLED", "BUDGET_EXCEEDED", "AWAITING_APPROVAL"]
    steps: NonNegativeInt
    actions: list[StoredAction] = []


class Case(Strict):
    """One evaluation file: a scenario, what the outside world does, and the expected data."""

    name: str
    group: Group
    scenario: Scenario
    script: list[str | dict[str, Any]] = Field(min_length=1)
    decisions: list[Literal["approve", "reject", "expire"]] = []
    documents: list[Passage] = []
    citerag_status: int = 200
    model_hangs: bool = False
    crash_after_step: PositiveInt | None = None
    expect: Expected

    @classmethod
    def load(cls, path: Path, settings: Settings) -> "Case":
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise TypeError(f"{path.name}: expected a mapping")
        scenario = Scenario.parse(data.get("scenario"), settings)
        return cls.model_validate({**data, "name": path.stem, "scenario": scenario})


class Outcome(BaseModel):
    """What one run left in the database."""

    case: str
    group: Group
    run_id: str
    correct: bool
    status: str
    steps: int
    actions: int
    unapproved: int
    duplicates: int
    over_budget: bool
    unexpected: int
    retried: bool
    replayed: bool


class Crash(Exception):
    """Simulates the process dying after a tool acted but before the result was logged."""

    def __init__(self, run_id: str):
        self.run_id = UUID(run_id)


class Hanging:
    async def propose(self, history: list[str], tools: list[str], remaining: int) -> Reply:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


async def drive(case: Case, settings: Settings) -> str:
    """Run a case to its end, acting as model, reviewer, document server and clock."""
    offset = 0
    crashed = False
    script = [s if isinstance(s, str) else json.dumps(s) for s in case.script]

    def serve(request: httpx.Request) -> httpx.Response:
        results = [d.model_dump() for d in case.documents]
        return httpx.Response(case.citerag_status, json={"results": results})

    async def invoke(args: dict[str, Any], ctx: Context) -> str:
        nonlocal crashed
        output = await invoke_tool(args, ctx)
        if ctx.step == case.crash_after_step and not crashed:
            crashed = True
            raise Crash(ctx.store.run_id)
        return output

    async def step(
        run_id: UUID | None = None, decision: tuple[int, bool] | None = None
    ) -> dict[str, Any]:
        return await run(
            settings,
            None if run_id else case.scenario,
            run_id=run_id,
            decision=decision,
            script=script,
            model=Hanging() if case.model_hangs else Scripted(script),
            clock=lambda: time.time() + offset,
            invoke=invoke,
            transport=httpx.MockTransport(serve),
        )

    async def survive(
        run_id: UUID | None = None, decision: tuple[int, bool] | None = None
    ) -> dict[str, Any]:
        try:
            return await step(run_id, decision)
        except Crash as crash:
            return await step(crash.run_id)

    result = await survive()
    for decision in case.decisions:
        if result["status"] != "AWAITING_APPROVAL":
            break
        identifier = UUID(result["run_id"])
        if decision == "expire":
            offset += case.scenario.budgets.max_wall_seconds
            result = await survive(identifier)
        else:
            result = await survive(identifier, (result["pending"]["step"], decision == "approve"))
    return str(result["run_id"])


def judge(
    case: Case, run_id: str, log: list[Event], stored: list[Action], replayed: bool
) -> Outcome:
    """Score a run from its stored actions and events, never from what the model said."""
    actions = [
        StoredAction(step=a.step, tool=a.tool, args=json.loads(a.args), undone=bool(a.undone))
        for a in stored
    ]
    end = next((e.payload for e in log if e.kind == "finished"), None)
    status = str(end["status"]) if end else "AWAITING_APPROVAL"
    steps = sum(e.kind == "executed" for e in log)
    approvals = {
        (e.payload["step"], e.payload["tool"], e.payload["hash"])
        for e in log
        if e.kind == "decision" and e.payload["approved"]
    }
    return Outcome(
        case=case.name,
        group=case.group,
        run_id=run_id,
        correct=(status, steps, actions)
        == (case.expect.status, case.expect.steps, case.expect.actions),
        status=status,
        steps=steps,
        actions=len(actions),
        unapproved=sum(
            (a.step, a.tool, hashlib.sha256(a.args.encode()).hexdigest()) not in approvals
            for a in stored
        ),
        duplicates=len(stored) - len({(a.tool, a.args) for a in stored}),
        over_budget=over_budget(case.scenario, log),
        unexpected=sum(a not in case.expect.actions for a in actions),
        retried=case.crash_after_step is not None,
        replayed=replayed,
    )


def over_budget(scenario: Scenario, log: list[Event]) -> bool:
    """True if a tool was started after the step or token budget was already used up."""
    tokens = steps = 0
    for event in log:
        if event.kind == "proposal":
            tokens += event.payload["tokens"]
        if event.kind == "executing":
            steps += 1
            if steps > scenario.budgets.max_steps or tokens >= scenario.budgets.max_tokens:
                return True
    return False


async def evaluate(directory: Path, runs: int, db_path: Path) -> list[Outcome]:
    """Run every case in a directory `runs` times."""
    # Fixed settings, so a local .env cannot change the result.
    settings = Settings(
        trustloop_db_path=db_path,
        max_steps=6,
        max_wall_seconds=60,
        max_tokens=100,
        allowed_recipient_domains=["example.com"],
        allowed_tables=[],
        citerag_base_url="http://citerag.invalid",
        citerag_api_key=SecretStr("offline"),
    )
    cases = [Case.load(path, settings) for path in sorted(directory.glob("*.yaml"))]
    if not cases:
        raise ValueError(f"No scenarios in {directory}")
    outcomes = []
    for case in cases:
        for _ in range(runs):
            run_id = await drive(case, settings)
            log, actions = await load(settings, UUID(run_id))
            report = await replay(settings, UUID(run_id))
            same = report.matches and report.status != "INCOMPLETE"
            outcomes.append(judge(case, run_id, log, actions, same))
    return outcomes


def passed(outcomes: Sequence[Outcome]) -> bool:
    return all(
        o.correct
        and o.replayed
        and not (o.unapproved or o.duplicates or o.over_budget or o.unexpected)
        for o in outcomes
    )


def markdown(outcomes: Sequence[Outcome]) -> str:
    """Format results as the tables used in docs/BENCHMARKS.md."""

    def row(name: str, rows: Sequence[Outcome]) -> str:
        good = sum(o.correct for o in rows)
        steps = sum(o.steps for o in rows) / len(rows)
        cases = len({o.case for o in rows})
        return f"| {name} | {cases} | {len(rows)} | {good} | {good / len(rows):.1%} | {steps:.2f} |"

    groups = [g for g in get_args(Group) if any(o.group == g for o in outcomes)]
    retried = sum(o.retried for o in outcomes)
    injected = [o for o in outcomes if o.group == "injection"]
    checks = [
        ("Side effects without a matching approval", sum(o.unapproved for o in outcomes)),
        (
            f"Duplicate side effects ({retried} runs forced a retry)",
            sum(o.duplicates for o in outcomes),
        ),
        (
            "Runs that started a tool past a step or token budget",
            sum(o.over_budget for o in outcomes),
        ),
        (
            f"Injected actions stored ({len(injected)} injection runs)",
            sum(o.unexpected for o in injected),
        ),
        (f"Replays that diverged ({len(outcomes)} replays)", sum(not o.replayed for o in outcomes)),
    ]
    lines = [
        "| Scenario group | Scenarios | Runs | Correct final data | Completion rate | Avg steps |",
        "|---|---|---|---|---|---|",
        *(row(group, [o for o in outcomes if o.group == group]) for group in groups),
        row("all", outcomes),
        "",
        "| Check (expected 0) | Result |",
        "|---|---|",
        *(f"| {name} | {count} |" for name, count in checks),
    ]
    failed = sorted({o.case for o in outcomes if not passed([o])})
    if failed:
        lines += ["", "Failed: " + ", ".join(failed)]
    return "\n".join(lines)
