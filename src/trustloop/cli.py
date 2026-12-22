import typer

app = typer.Typer(help="TrustLoop: bounded, auditable agent runs.")


@app.callback()
def main() -> None:
    """Run, approve, and replay commands are added from M1 onward."""