import asyncio
import json
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

import typer
import yaml  # type: ignore[import-untyped]

from trustloop.evaluation import evaluate, markdown, passed
from trustloop.replay import replay
from trustloop.runtime.graph import run
from trustloop.scenario import Scenario, Settings

app = typer.Typer(help="TrustLoop: bounded, auditable agent runs.")


@app.callback()
def main() -> None:
    """Run scenarios and review pending actions."""


def display(result: dict[str, Any]) -> None:
    typer.echo(json.dumps(result))
    if result["status"] not in ("SUCCEEDED", "AWAITING_APPROVAL"):
        raise typer.Exit(1)


@app.command("run")
def start(path: Path, script: Path | None = None) -> None:
    """Run a scenario using the configured model or offline JSONL script."""
    try:
        settings = Settings()
        scenario = Scenario.load(path, settings)
        replies = script.read_text(encoding="utf-8").splitlines() if script else None
        display(asyncio.run(run(settings, scenario, script=replies)))
    except (TypeError, ValueError, OSError, yaml.YAMLError) as exc:
        raise typer.BadParameter(str(exc)) from exc


def continue_run(run_id: UUID, decision: tuple[int, bool] | None = None) -> None:
    try:
        display(asyncio.run(run(Settings(), run_id=run_id, decision=decision)))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


@app.command()
def resume(run_id: UUID) -> None:
    """Resume after restart or inspect a paused or finished run."""
    continue_run(run_id)


@app.command()
def approve(run_id: UUID, step: int) -> None:
    """Approve the pending action and continue."""
    continue_run(run_id, (step, True))


@app.command()
def reject(run_id: UUID, step: int) -> None:
    """Reject the pending action and cancel the run."""
    continue_run(run_id, (step, False))


@app.command("replay")
def replay_run(run_id: UUID) -> None:
    """Reproduce a run from the event log, with no live model or tool calls."""
    try:
        report = asyncio.run(replay(Settings(), run_id))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(report.model_dump_json())
    if not report.matches or report.status == "INCOMPLETE":
        raise typer.Exit(1)


@app.command("eval")
def evaluate_scenarios(
    directory: Annotated[Path, typer.Argument()] = Path("scenarios/eval"),
    runs: Annotated[int, typer.Option(min=1, help="Times to run each scenario.")] = 1,
    db: Annotated[Path, typer.Option(help="Where to store the runs.")] = Path("data/eval.db"),
) -> None:
    """Run scripted scenarios offline and judge them from stored data."""
    try:
        outcomes = asyncio.run(evaluate(directory, runs, db))
    except (TypeError, ValueError, OSError, yaml.YAMLError) as exc:
        raise typer.BadParameter(str(exc)) from exc
    typer.echo(markdown(outcomes))
    if not passed(outcomes):
        raise typer.Exit(1)
