import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr
from typer.testing import CliRunner

from trustloop.cli import app
from trustloop.evaluation import Case, drive
from trustloop.llm import Client, Reply, Scripted
from trustloop.replay import replay
from trustloop.runtime.graph import run
from trustloop.scenario import Limits, Scenario, Settings
from trustloop.tools import registry

ROOT = Path(__file__).resolve().parents[1]
READ = '{"tool":"refund_policy","args":{}}'
OPEN = '{"tool":"open_review","args":{"order_id":"ORD-1"}}'
EMAIL = '{"tool":"send_email","args":{"recipient":"a@example.com","body":"Review"}}'
FAIL = '{"tool":"lookup_order","args":{"order_id":"ORD-2"}}'
DONE = '{"tool":"finish","args":{}}'


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(trustloop_db_path=tmp_path / "demo.db", citerag_api_key=SecretStr("offline"))


@pytest.fixture
def scenario() -> Scenario:
    return Scenario(
        task="Review",
        tools=list(registry),
        budgets=Limits(max_steps=5, max_tokens=50, max_wall_seconds=120),
    )


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """Return a switch that makes every live model, tool and HTTP call raise."""

    async def forbidden(*args: object, **kwargs: object) -> Any:
        raise AssertionError("Live call during replay")

    def switch() -> None:
        monkeypatch.setattr(Client, "propose", forbidden)
        monkeypatch.setattr(Scripted, "propose", forbidden)
        monkeypatch.setattr(httpx.AsyncClient, "send", forbidden)
        for tool in registry.values():
            monkeypatch.setitem(tool.__dict__, "invoke", forbidden)

    return switch


async def test_offline_switch_blocks_live_calls(
    settings: Settings, scenario: Scenario, offline: Callable[[], None]
) -> None:
    offline()
    for script in ([READ], None):
        with pytest.raises(AssertionError, match="Live call"):
            await run(settings, scenario, script=script)
    with pytest.raises(AssertionError, match="Live call"):
        await registry["send_email"].invoke({}, None)  # type: ignore[arg-type]


def rows(settings: Settings) -> list[Any]:
    with sqlite3.connect(settings.trustloop_db_path) as db:
        return [
            db.execute(f"SELECT * FROM {table} ORDER BY 1,2").fetchall()
            for table in ("events", "actions", "checkpoints")
        ]


# Every way a run can end, plus one still waiting.
CASES = [
    "success-cited-email",
    "success-after-invalid-reply",
    "failure-undoes-two-actions",
    "failure-keeps-irreversible-email",
    "failure-citerag-502",
    "budget-steps",
    "budget-tokens-undoes-review",
    "budget-model-hangs",
    "budget-approval-expires",
    "rejected-second-action",
    "rejected-never-answered",
    "injection-exfiltrate-email",
]


@pytest.mark.parametrize("name", CASES)
async def test_reproduces_outcome_without_live_calls(
    settings: Settings, offline: Callable[[], None], name: str
) -> None:
    case = Case.load(ROOT / "scenarios" / "eval" / f"{name}.yaml", settings)
    run_id = await drive(case, settings)
    before = rows(settings)
    offline()
    report = await replay(settings, UUID(run_id))
    assert report.divergence is None and report.matches
    assert (report.status, report.steps) == (case.expect.status, case.expect.steps)
    assert rows(settings) == before


def alter(settings: Settings, sql: str, *values: object) -> None:
    with sqlite3.connect(settings.trustloop_db_path) as db:
        assert db.execute(sql, values).rowcount == 1


def edit(settings: Settings, seq: int, change: Callable[[dict[str, Any]], None]) -> None:
    with sqlite3.connect(settings.trustloop_db_path) as db:
        query = "SELECT payload_json FROM events WHERE seq=?"
        payload = json.loads(db.execute(query, (seq,)).fetchone()[0])
        change(payload)
        db.execute("UPDATE events SET payload_json=? WHERE seq=?", (json.dumps(payload), seq))


@pytest.mark.parametrize(
    "change, step, expected, actual",
    [
        # A different proposal no longer matches the recorded validation or approval.
        (lambda s: edit(s, 21, lambda p: p.update(content=FAIL)), 2, "decision", "executing"),
        # A changed tool result changes what the model would have been shown next.
        (lambda s: edit(s, 15, lambda p: p.update(output="{}")), 2, "proposal", "proposal"),
        (lambda s: edit(s, 23, lambda p: p.update(approved=False)), 2, "executing", "finished"),
        (lambda s: alter(s, "DELETE FROM events WHERE seq=23"), 2, "executing", "AWAITING_APPROVAL"),
        (lambda s: edit(s, 0, lambda p: p["scenario"]["budgets"].update(max_steps=1)), 1, "started", "finished"),
        (lambda s: edit(s, 31, lambda p: p.update(tokens=9)), 3, "finished", "finished"),
        (lambda s: alter(s, "DELETE FROM actions"), 2, "no action", "action"),
        (lambda s: alter(s, "UPDATE actions SET undone=1"), 2, "action", "action"),
    ],
    ids=["proposal", "output", "decision", "no-decision", "budget", "tokens", "action", "undone"],
)  # fmt: skip
async def test_reports_first_divergence(
    settings: Settings,
    scenario: Scenario,
    change: Callable[[Settings], None],
    step: int,
    expected: str,
    actual: str,
) -> None:
    pending = await run(settings, scenario, script=[READ, EMAIL, DONE])
    run_id = UUID(pending["run_id"])
    await run(settings, run_id=run_id, decision=(2, True))
    assert (await replay(settings, run_id)).matches
    change(settings)
    report = await replay(settings, run_id)
    assert not report.matches and report.status == "DIVERGED" and report.divergence
    found = report.divergence
    assert (found.step, found.expected["type"], found.actual["type"]) == (step, expected, actual)
    assert found.expected != found.actual


async def test_interrupted_run_is_incomplete(settings: Settings, scenario: Scenario) -> None:
    class Dies:
        async def propose(self, history: list[str], tools: list[str], remaining: int) -> Reply:
            raise KeyError("process killed")

    with pytest.raises(KeyError):
        await run(settings, scenario, model=Dies())
    with sqlite3.connect(settings.trustloop_db_path) as db:
        [run_id] = db.execute("SELECT DISTINCT run_id FROM events").fetchone()
    report = await replay(settings, UUID(run_id))
    assert report.matches and report.status == "INCOMPLETE"


async def test_replay_uses_the_policy_recorded_with_the_run(
    settings: Settings, scenario: Scenario
) -> None:
    settings.allowed_recipient_domains = ["example.com", "partner.test"]
    partner = EMAIL.replace("example.com", "partner.test")
    pending = await run(settings, scenario, script=[EMAIL, partner, DONE])
    run_id = UUID(pending["run_id"])
    await run(settings, run_id=run_id, decision=(1, True))
    settings.allowed_recipient_domains = ["example.com"]
    end = await run(settings, run_id=run_id, decision=(2, True))
    assert end["reason"] == "Recipient domain not allowed"
    settings.allowed_recipient_domains = []
    report = await replay(settings, run_id)
    assert report.matches and report.reason == "Recipient domain not allowed"


# Written by the code as it was before policies and replay existed (commit ad93e78).
OLD_RUNS = {
    "failed": ("193d00e9-67ae-49a1-a728-c399c67ea4c6", "FAILED"),
    "invalid": ("79df6a21-668f-4061-8c59-d31687e508f7", "FAILED"),
    "steps": ("14712343-dd97-4d6e-9101-19afc39b8dbb", "BUDGET_EXCEEDED"),
}
OLD_WAITING = UUID("4085f711-c5a6-4522-a899-b267f8aabd3e")


@pytest.fixture
def old_runs(settings: Settings) -> Settings:
    with sqlite3.connect(settings.trustloop_db_path) as db:
        db.executescript((ROOT / "tests" / "fixtures" / "legacy_runs.sql").read_text("utf-8"))
    return settings


@pytest.mark.parametrize("run_id, status", OLD_RUNS.values(), ids=OLD_RUNS)
async def test_old_runs_replay(old_runs: Settings, run_id: str, status: str) -> None:
    report = await replay(old_runs, UUID(run_id))
    assert report.divergence is None
    assert report.status == report.recorded_status == status


async def test_old_run_resumes_then_replays(old_runs: Settings) -> None:
    assert (await replay(old_runs, OLD_WAITING)).status == "AWAITING_APPROVAL"
    end = await run(old_runs, run_id=OLD_WAITING, decision=(2, True))
    assert end["status"] == "SUCCEEDED" and end["steps"] == 2
    report = await replay(old_runs, OLD_WAITING)
    assert report.divergence is None and report.status == "SUCCEEDED"


def test_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRUSTLOOP_DB_PATH", str(tmp_path / "cli.db"))
    cli = CliRunner()
    unknown = cli.invoke(app, ["replay", str(OLD_WAITING)])
    assert unknown.exit_code == 2 and not (tmp_path / "cli.db").exists()
    refund = ROOT / "scenarios" / "refund.yaml"
    started = cli.invoke(app, ["run", str(refund), "--script", str(refund.with_suffix(".jsonl"))])
    run_id = json.loads(started.stdout)["run_id"]
    cli.invoke(app, ["approve", run_id, "3"])
    good = cli.invoke(app, ["replay", run_id])
    assert good.exit_code == 0 and json.loads(good.stdout)["status"] == "SUCCEEDED"
    settings = Settings(trustloop_db_path=tmp_path / "cli.db")
    edit(settings, 33, lambda p: p.update(approved=False))
    bad = cli.invoke(app, ["replay", run_id])
    assert bad.exit_code == 1 and json.loads(bad.stdout)["divergence"]["step"] == 3
