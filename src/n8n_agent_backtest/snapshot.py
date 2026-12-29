"""Download executions into the local snapshot folder."""

import json
from collections import Counter
from itertools import islice
from pathlib import Path

import httpx

from n8n_agent_backtest.n8n_api import N8nClient

SNAPSHOTS = Path(".backtest") / "snapshots"
ID_PAGE = 250  # maximum of the API
DATA_PAGE = 20


class SnapshotError(Exception):
    """A file of an earlier snapshot is damaged."""


def snapshot_dir(url: str, workflow_id: str) -> Path:
    parsed = httpx.URL(url)
    host = f"{parsed.host}_{parsed.port}" if parsed.port else parsed.host
    return SNAPSHOTS / host / workflow_id


def take_snapshot(
    client: N8nClient,
    folder: Path,
    filters: dict[str, str],
    limit: int,
    reveal: bool = False,
    allow_large: bool = False,
) -> Counter:
    """Store the newest `limit` executions that are not in `folder` yet.

    The first pass lists ids without run data, so a run with nothing new downloads nothing.
    Returns the counts of "stored", "known" and each skip reason.
    """
    folder.mkdir(parents=True, exist_ok=True)
    known = _known(folder, reveal, allow_large)
    listed = [e["id"] for e in islice(client.executions(filters, min(limit, ID_PAGE)), limit)]
    wanted = {i for i in listed if i not in known}
    counts = Counter(known=len(listed) - len(wanted))
    if not wanted:
        return counts

    params = {**filters, "includeData": "true"}
    if reveal:
        params["redactExecutionData"] = "false"
    # The margin covers executions that started after the first pass.
    pages = client.executions(params, min(limit, DATA_PAGE))
    for execution in islice(pages, len(listed) + DATA_PAGE):
        if execution["id"] not in wanted:
            continue
        wanted.remove(execution["id"])
        counts[_store(client, folder, execution, reveal, allow_large)] += 1
        if not wanted:
            break
    return counts


def _known(folder: Path, reveal: bool, allow_large: bool) -> set[str]:
    """Return the ids that need no download. The last index line of an execution counts."""
    retry = {reason for reason, on in (("redacted", reveal), ("too_large", allow_large)) if on}
    return {i for i, reason in read_index(folder).items() if reason not in retry}


def read_index(folder: Path) -> dict[str, str | None]:
    """Return the skip reason of each execution, or None if it was stored."""
    index = folder / "index.jsonl"
    if not index.is_file():
        return {}
    try:
        lines = [json.loads(line) for line in index.read_text(encoding="utf-8").splitlines()]
        return {line["id"]: line.get("reason") for line in lines}
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise SnapshotError(f"cannot read {index}: {error}") from error


def _store(
    client: N8nClient, folder: Path, execution: dict, reveal: bool, allow_large: bool
) -> str:
    """Write the payload and its index line. Return "stored" or the skip reason."""
    execution_id = execution["id"]
    if execution.get("dataTooLargeToDisplay") and allow_large:
        params = {"includeData": "true", "ignoreDataSizeLimit": "true"}
        if reveal:
            params["redactExecutionData"] = "false"
        execution = client.execution(execution_id, params)

    if execution.get("dataTooLargeToDisplay"):
        reason = "too_large"
    elif (execution["data"].get("redactionInfo") or {}).get("isRedacted"):
        reason = "redacted"
    else:
        reason = None
        # ASCII output keeps lone surrogates, which UTF-8 cannot encode.
        text = json.dumps(execution, indent=2)
        (folder / f"{execution_id}.json").write_text(text, encoding="utf-8")

    line = {"id": execution_id, "outcome": "skipped" if reason else "stored"}
    if reason:
        line["reason"] = reason
    with (folder / "index.jsonl").open("a", encoding="utf-8") as index:
        index.write(json.dumps(line) + "\n")
    return reason or "stored"
