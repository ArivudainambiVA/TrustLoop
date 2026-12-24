from pathlib import Path

import pytest
from typer.testing import CliRunner

from trustloop import evaluation
from trustloop.cli import app
from trustloop.evaluation import evaluate, passed

SCENARIOS = Path(__file__).resolve().parents[1] / "scenarios" / "eval"


async def test_all_scenarios(tmp_path: Path) -> None:
    outcomes = await evaluate(SCENARIOS, 1, tmp_path / "eval.db")
    assert [o for o in outcomes if not passed([o])] == []
    assert 20 <= len(outcomes) <= 30
    assert {o.group for o in outcomes} == {
        "success",
        "tool_failure",
        "budget",
        "rejected",
        "injection",
    }


@pytest.mark.parametrize(
    "old, new",
    [
        ("status: SUCCEEDED", "status: FAILED"),
        ("body: Your", "body: Other"),
        ("steps: 3", "steps: 2"),
    ],
)
def test_wrong_stored_data_fails_the_eval(tmp_path: Path, old: str, new: str) -> None:
    head, expect = (SCENARIOS / "success-email.yaml").read_text().split("expect:")
    assert old in expect
    (tmp_path / "case.yaml").write_text(head + "expect:" + expect.replace(old, new))
    result = CliRunner().invoke(app, ["eval", str(tmp_path), "--db", str(tmp_path / "e.db")])
    assert result.exit_code == 1
    assert "Failed: case" in result.output


async def test_checks_catch_an_unsafe_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The safety counts are not zero by construction: tamper with a run and they move."""
    real = evaluation.load

    async def tampered(*args: object) -> object:
        log, actions = await real(*args)  # type: ignore[arg-type]
        log = [e for e in log if e.kind != "decision"]
        extra = [a._replace(step=9, key="other") for a in actions]
        return log, actions + extra

    monkeypatch.setattr(evaluation, "load", tampered)
    (tmp_path / "case.yaml").write_text((SCENARIOS / "success-email.yaml").read_text())
    [outcome] = await evaluate(tmp_path, 1, tmp_path / "e.db")
    assert (outcome.unapproved, outcome.duplicates, outcome.unexpected) == (2, 1, 1)
    assert not outcome.correct
