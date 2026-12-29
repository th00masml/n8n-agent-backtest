import json

import httpx
import pytest
import respx
from typer.testing import CliRunner

from n8n_agent_backtest.cli import app

API = "https://n8n.test:8443/api/v1/executions"


def execution(id, **extra):
    return {"id": id, "status": "success", "data": {"resultData": {"runData": {}}}, **extra}


def answer(payload):
    # json.dumps escapes the lone surrogate that cut-off emoji leave in real run data.
    return httpx.Response(200, content=json.dumps(payload))


REDACTED = {"data": {"redactionInfo": {"isRedacted": True}}}
TOO_LARGE = {"data": {}, "dataTooLargeToDisplay": True}


class FakeN8n:
    """Answers the two execution endpoints, newest first, from a list of executions."""

    def __init__(self, executions):
        self.executions = executions
        self.requests = []

    def listing(self, request):
        q = request.url.params
        self.requests.append(q)
        start, size = int(q.get("cursor", 0)), int(q["limit"])
        items = [self.view(e, q) for e in self.executions[start : start + size]]
        more = start + size < len(self.executions)
        return answer({"data": items, "nextCursor": str(start + size) if more else None})

    def single(self, request, id):
        q = request.url.params
        self.requests.append(q)
        return answer(self.view(self.by_id(id), q))

    def by_id(self, id):
        return next(e for e in self.executions if e["id"] == id)

    def view(self, e, q):
        if q.get("includeData") != "true":
            return {"id": e["id"], "status": e["status"]}
        if e.get("dataTooLargeToDisplay") and q.get("ignoreDataSizeLimit") == "true":
            return execution(e["id"], full=True)
        if "redactionInfo" in e["data"] and q.get("redactExecutionData") == "false":
            return execution(e["id"], revealed=True)
        return e

    @property
    def downloads(self):
        return [q for q in self.requests if q.get("includeData") == "true"]


@pytest.fixture
def serve(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("N8N_API_KEY", "secret-key")
    with respx.mock:

        def start(executions):
            fake = FakeN8n(executions)
            respx.get(API).mock(side_effect=fake.listing)
            respx.get(url__regex=rf"{API}/(?P<id>\w+)").mock(side_effect=fake.single)
            return fake

        yield start


def snapshot(*args):
    base = ["snapshot", "--url", "https://n8n.test:8443", "--workflow", "w1"]
    return CliRunner().invoke(app, [*base, *args])


@pytest.fixture
def folder(tmp_path):
    return tmp_path / ".backtest" / "snapshots" / "n8n.test_8443" / "w1"


def stored(folder):
    return sorted(int(p.stem) for p in folder.glob("*.json"))


def index(folder):
    lines = (folder / "index.jsonl").read_text("utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_stores_payloads_unchanged_with_one_index_line_each(serve, folder):
    odd = execution("2", note='za\u017c\u00f3\u0142\u0107 \ud83d "x"', number=1.0)
    serve([odd, execution("1")])
    result = snapshot()
    assert result.exit_code == 0, result.output
    assert stored(folder) == [1, 2]
    assert json.loads((folder / "2.json").read_text("utf-8")) == odd
    assert [line["id"] for line in index(folder)] == ["2", "1"]
    assert {line["outcome"] for line in index(folder)} == {"stored"}


def test_downloads_twenty_executions_per_page(serve, folder):
    fake = serve([execution(str(i)) for i in range(45, 0, -1)])
    assert snapshot().exit_code == 0
    assert len(stored(folder)) == 45
    assert [q["limit"] for q in fake.downloads] == ["20", "20", "20"]


def test_second_run_downloads_nothing(serve, folder):
    fake = serve([execution(str(i)) for i in range(5, 0, -1)])
    snapshot()
    fake.requests.clear()
    result = snapshot()
    assert result.exit_code == 0
    assert fake.requests and not fake.downloads
    assert len(index(folder)) == 5
    assert "stored 0" in result.output


def test_new_executions_are_fetched_without_paging_through_old_ones(serve, folder):
    fake = serve([execution(str(i)) for i in range(60, 0, -1)])
    snapshot()
    fake.executions.insert(0, execution("61"))
    fake.requests.clear()
    snapshot()
    assert 61 in stored(folder)
    assert len(fake.downloads) == 1


def test_limit_takes_the_newest_executions(serve, folder):
    serve([execution(str(i)) for i in range(30, 0, -1)])
    snapshot("--limit", "3")
    assert stored(folder) == [28, 29, 30]


def test_redacted_execution_is_skipped_then_revealed(serve, folder):
    fake = serve([execution("2", **REDACTED), execution("1")])
    result = snapshot()
    assert stored(folder) == [1]
    assert index(folder)[0] == {"id": "2", "outcome": "skipped", "reason": "redacted"}
    assert "redacted: 1" in result.output

    fake.requests.clear()
    snapshot()
    assert not fake.downloads

    snapshot("--reveal")
    assert stored(folder) == [1, 2]
    assert json.loads((folder / "2.json").read_text("utf-8"))["revealed"] is True


def test_oversized_execution_is_skipped_then_fetched_with_allow_large(serve, folder):
    fake = serve([execution("2", **TOO_LARGE), execution("1")])
    snapshot()
    assert stored(folder) == [1]
    assert index(folder)[0] == {"id": "2", "outcome": "skipped", "reason": "too_large"}
    assert not any("ignoreDataSizeLimit" in q for q in fake.requests)

    snapshot("--allow-large")
    assert stored(folder) == [1, 2]
    assert json.loads((folder / "2.json").read_text("utf-8"))["full"] is True


def test_filters_reach_the_api(serve):
    fake = serve([execution("1")])
    snapshot("--since", "2026-12-01", "--until", "2026-12-24T12:00:00+02:00", "--status", "error")
    for q in fake.requests:
        assert q["workflowId"] == "w1"
        assert q["status"] == "error"
        assert q["startedAfter"] == "2026-12-01T00:00:00Z"
        assert q["startedBefore"] == "2026-12-24T10:00:00Z"


def test_default_status_is_success(serve):
    fake = serve([execution("1")])
    snapshot()
    assert {q["status"] for q in fake.requests} == {"success"}


@pytest.mark.parametrize(
    "args", [["--since", "yesterday"], ["--workflow", "../../x"], ["--status", "running"]]
)
def test_bad_arguments_exit_with_2(serve, args):
    fake = serve([])
    assert snapshot(*args).exit_code == 2
    assert not fake.requests


def test_missing_key_exits_with_2(serve, monkeypatch):
    monkeypatch.delenv("N8N_API_KEY")
    fake = serve([])
    result = snapshot()
    assert result.exit_code == 2
    assert "N8N_API_KEY" in result.output
    assert not fake.requests


def test_api_error_exits_with_2_and_keeps_what_was_stored(tmp_path, monkeypatch, folder):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("N8N_API_KEY", "secret-key")
    fake = FakeN8n([execution(str(i)) for i in range(25, 0, -1)])

    def failing(request):
        if len(fake.downloads) == 1 and "cursor" in request.url.params:
            return httpx.Response(500, text="boom")
        return fake.listing(request)

    with respx.mock:
        respx.get(API).mock(side_effect=failing)
        result = snapshot()
    assert result.exit_code == 2
    assert "500" in result.output
    assert len(stored(folder)) == len(index(folder)) == 20
