"""Command line entry point."""

import typer

app = typer.Typer(
    help="Replay recorded n8n AI Agent decisions against another prompt or model.",
    no_args_is_help=True,
    add_completion=False,
)

EXIT_USAGE = 2


def _stub(name: str) -> None:
    typer.echo(f"{name}: not implemented", err=True)
    raise typer.Exit(EXIT_USAGE)


@app.command()
def snapshot() -> None:
    """Download executions."""
    _stub("snapshot")


@app.command()
def extract() -> None:
    """Rebuild what the model saw and did."""
    _stub("extract")


@app.command()
def inspect() -> None:
    """Show one rebuilt trajectory."""
    _stub("inspect")


@app.command()
def replay() -> None:
    """Ask another model the same questions."""
    _stub("replay")


@app.command()
def report() -> None:
    """Count the changed decisions."""
    _stub("report")


@app.command()
def run() -> None:
    """Snapshot, extract, replay and report in one call."""
    _stub("run")
