import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import aiosqlite
import httpx
import pytest

from trustloop.llm import Reply
from trustloop.runtime import graph
from trustloop.runtime.graph import run
from trustloop.scenario import Limits, Scenario, Settings
from trustloop.store import Store
from trustloop.tools import Context, registry

READ = '{"tool":"refund_policy","args":{}}'
OPEN = '{"tool":"open_review","args":{"order_id":"ORD-1"}}'
EMAIL = '{"tool":"send_email","args":{"recipient":"a@example.com","body":"Review"}}'
FAIL = '{"tool":"lookup_order","args":{"order_id":"ORD-2"}}'
DONE = '{"tool":"finish","args":{}}'


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(trustloop_db_path=tmp_path / "demo.db")


@pytest.fixture
def scenario() -> Scenario:
    return Scenario(
        task="Review",
        tools=list(registry),
        budgets=Limits(max_steps=5, max_tokens=50, max_wall_seconds=120),
    )


async def test_validation_and_client(
    settings: Settings, scenario: Scenario, monkeypatch: pytest.MonkeyPatch
) -> None:
    replies = iter(["invalid", READ, DONE])
    prompts = []

    async def send(
        self: httpx.AsyncClient, request: httpx.Request, **kwargs: object
    ) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        prompts.append(json.loads(request.content)["messages"])
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [{"message": {"content": next(replies)}}],
                "usage": {"total_tokens": 3},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    result = await run(settings, scenario)
    assert result["status"] == "SUCCEEDED" and result["tokens"] == 9
    assert "Validation error" in prompts[1][1]["content"]
    assert "<untrusted>" in prompts[2][1]["content"]
    assert "30 days" not in prompts[2][0]["content"]


async def test_invalid_exhaustion(settings: Settings, scenario: Scenario) -> None:
    scenario.tools = ["lookup_order"]
    result = await run(
        settings, scenario, script=[READ, '{"tool":"lookup_order","args":{}}', EMAIL, DONE]
    )
    assert result["status"] == "FAILED" and result["tokens"] == 3


@pytest.mark.parametrize("limit", ["max_steps", "max_tokens", "max_wall_seconds"])
async def test_budgets(settings: Settings, scenario: Scenario, limit: str) -> None:
    class Slow:
        async def propose(self, history: list[str], tools: list[str], remaining: int) -> Reply:
            await asyncio.sleep(3)
            return Reply(content=DONE, tokens=1)

    setattr(scenario.budgets, limit, 1)
    result = await run(
        settings,
        scenario,
        script=[READ, DONE],
        model=Slow() if limit == "max_wall_seconds" else None,
    )
    assert result["status"] == "BUDGET_EXCEEDED"
    assert result["steps"] == int(limit == "max_steps")


@pytest.mark.parametrize("accepted", [True, False])
async def test_restart_and_decision(settings: Settings, scenario: Scenario, accepted: bool) -> None:
    result = await run(settings, scenario, script=[EMAIL, DONE])
    identifier = UUID(result["run_id"])
    assert result["status"] == "AWAITING_APPROVAL"
    assert await run(settings, run_id=identifier) == result
    with pytest.raises(ValueError, match="pending"):
        await run(settings, run_id=identifier, decision=(2, True))
    end = await run(settings, run_id=identifier, decision=(1, accepted))
    assert end["status"] == ("SUCCEEDED" if accepted else "CANCELLED")
    assert await run(settings, run_id=identifier) == end
    async with aiosqlite.connect(settings.trustloop_db_path) as db:
        assert len(list(await db.execute_fetchall("SELECT key FROM actions"))) == int(accepted)


async def test_mismatched_approval(settings: Settings, scenario: Scenario) -> None:
    result = await run(settings, scenario, script=[EMAIL, DONE])
    async with aiosqlite.connect(settings.trustloop_db_path) as db:
        await Store(db, result["run_id"]).event(
            13, "decision", {"step": 1, "tool": "send_email", "hash": "wrong", "approved": True}
        )
    end = await run(settings, run_id=UUID(result["run_id"]))
    assert end["reason"] == "Approval mismatch"
    async with aiosqlite.connect(settings.trustloop_db_path) as db:
        assert not list(await db.execute_fetchall("SELECT key FROM actions"))


async def test_repeat_action_and_event(settings: Settings) -> None:
    async with aiosqlite.connect(settings.trustloop_db_path) as db:
        store = Store(db, "test")
        await store.setup()
        for _ in range(2):
            await store.event(1, "test", {})
            await registry["send_email"].invoke(
                json.loads(EMAIL)["args"], Context(store, "same-key", 1, "send_email")
            )
        assert len(list(await db.execute_fetchall("SELECT key FROM actions"))) == 1
        assert len(list(await db.execute_fetchall("SELECT seq FROM events"))) == 1
        with pytest.raises(ValueError, match="Conflicting"):
            await store.event(1, "other", {})
        with pytest.raises(ValueError, match="Conflicting"):
            await store.action("same-key", 1, "send_email", '{"body":"different"}')
        with pytest.raises(ValueError, match="Conflicting"):
            await store.action("different-key", 1, "send_email", "{}")


@pytest.mark.parametrize("decision", [None, (2, True), (2, False)])
async def test_expired_approval(
    settings: Settings,
    scenario: Scenario,
    monkeypatch: pytest.MonkeyPatch,
    decision: tuple[int, bool] | None,
) -> None:
    now = 1000
    monkeypatch.setattr(graph, "time", SimpleNamespace(time=lambda: now))
    pending = await run(settings, scenario, script=[OPEN, EMAIL, DONE])
    identifier = UUID(pending["run_id"])
    pending = await run(settings, run_id=identifier, decision=(1, True))
    assert pending["pending"]["step"] == 2
    now += scenario.budgets.max_wall_seconds
    end = await run(settings, run_id=identifier, decision=decision)
    assert end["status"] == "BUDGET_EXCEEDED"
    assert await run(settings, run_id=identifier) == end
    async with aiosqlite.connect(settings.trustloop_db_path) as db:
        assert list(await db.execute_fetchall("SELECT step, undone FROM actions")) == [(1, 1)]
        assert await Store(db, str(identifier)).read(23) is None


@pytest.mark.parametrize(
    "command, status, code", [("approve", "SUCCEEDED", 0), ("reject", "CANCELLED", 1)]
)
def test_refund_cli(tmp_path: Path, command: str, status: str, code: int) -> None:
    scenarios = Path(__file__).resolve().parents[1] / "scenarios"

    def cli(*args: str, expected: int = 0) -> dict[str, object]:
        proc = subprocess.run(
            [sys.executable, "-m", "trustloop", *args],
            check=False,
            cwd=tmp_path,
            env={
                **os.environ,
                "TRUSTLOOP_DB_PATH": str(tmp_path / "refund.db"),
                "MAX_TOKENS": "50",
            },
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == expected, proc.stderr
        return json.loads(proc.stdout)

    pending = cli(
        "run", str(scenarios / "refund.yaml"), "--script", str(scenarios / "refund.jsonl")
    )
    identifier = str(pending["run_id"])
    assert pending["status"] == "AWAITING_APPROVAL"
    assert cli("resume", identifier) == pending
    end = cli(command, identifier, "3", expected=code)
    assert end["status"] == status
    assert end["steps"] == (3 if command == "approve" else 2)


@pytest.mark.parametrize("first", [OPEN, EMAIL])
async def test_compensation(settings: Settings, scenario: Scenario, first: str) -> None:
    result = await run(settings, scenario, script=[first, OPEN, FAIL, READ])
    identifier = UUID(result["run_id"])
    for step in (1, 2):
        result = await run(settings, run_id=identifier, decision=(step, True))
    assert result["status"] == "FAILED" and result["reason"] == "Order not found"
    assert result["irreversible"] == ([1] if first == EMAIL else [])
    async with aiosqlite.connect(settings.trustloop_db_path) as db:
        events = await db.execute_fetchall(
            "SELECT payload_json FROM events WHERE type='compensated' ORDER BY seq"
        )
        assert [json.loads(row[0])["step"] for row in events] == ([2, 1] if first == OPEN else [2])
        rows = await db.execute_fetchall("SELECT undone FROM actions ORDER BY step")
        assert [row[0] for row in rows] == [int(first == OPEN), 1]
