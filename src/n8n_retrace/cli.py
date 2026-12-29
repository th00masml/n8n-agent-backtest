"""Command line entry point."""

import os
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated

import httpx
import typer

from n8n_retrace.n8n_api import ApiError, N8nClient
from n8n_retrace.snapshot import snapshot_dir, take_snapshot

app = typer.Typer(
    help="Replay recorded n8n AI Agent decisions against another prompt or model.",
    no_args_is_help=True,
    add_completion=False,
)

EXIT_USAGE = 2


def _stub(name: str) -> None:
    typer.echo(f"{name}: not implemented", err=True)
    raise typer.Exit(EXIT_USAGE)


class Status(StrEnum):
    """Statuses of executions that no longer change."""

    success = "success"
    error = "error"
    crashed = "crashed"
    canceled = "canceled"


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(EXIT_USAGE)


def _iso_time(value: str) -> str:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as error:
        raise typer.BadParameter(f"{value!r} is not an ISO 8601 date or time") from error
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _base_url(value: str) -> str:
    try:
        url = httpx.URL(value)
    except httpx.InvalidURL as error:
        raise typer.BadParameter(str(error)) from error
    if url.scheme not in ("http", "https") or not url.host:
        raise typer.BadParameter("give a full URL, for example https://n8n.example.com")
    return value


def _workflow_id(value: str) -> str:
    # The id becomes a folder name.
    if not re.fullmatch(r"[\w-]+", value):
        raise typer.BadParameter("a workflow id has only letters, digits, _ and -")
    return value


@app.command()
def snapshot(
    url: Annotated[str, typer.Option(callback=_base_url, help="Address of the n8n instance.")],
    workflow: Annotated[str, typer.Option(callback=_workflow_id, help="Workflow id.")],
    since: Annotated[
        str | None, typer.Option(parser=_iso_time, metavar="ISO", help="Started after. UTC.")
    ] = None,
    until: Annotated[
        str | None, typer.Option(parser=_iso_time, metavar="ISO", help="Started before. UTC.")
    ] = None,
    status: Annotated[Status, typer.Option(help="Execution status.")] = Status.success,
    limit: Annotated[int, typer.Option(min=1, help="Newest executions to look at.")] = 200,
    reveal: Annotated[
        bool, typer.Option("--reveal", help="Ask for redacted data. Needs execution:reveal.")
    ] = False,
    allow_large: Annotated[
        bool, typer.Option("--allow-large", help="Fetch executions above the size limit.")
    ] = False,
) -> None:
    """Download executions. The API key comes from N8N_API_KEY."""
    api_key = os.environ.get("N8N_API_KEY")
    if not api_key:
        raise _fail("set the environment variable N8N_API_KEY")
    filters = {"workflowId": workflow, "status": status.value}
    if since:
        filters["startedAfter"] = since
    if until:
        filters["startedBefore"] = until
    folder = snapshot_dir(url, workflow)
    try:
        with N8nClient(url, api_key) as client:
            counts = take_snapshot(client, folder, filters, limit, reveal, allow_large)
    except ApiError as error:
        raise _fail(str(error)) from error
    typer.echo(f"stored {counts['stored']}, already known {counts['known']} in {folder}")
    for reason, option in (("redacted", "--reveal"), ("too_large", "--allow-large")):
        if counts[reason]:
            typer.echo(f"skipped, {reason}: {counts[reason]} (see {option})")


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
