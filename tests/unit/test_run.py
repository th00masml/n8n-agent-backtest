import json

import httpx
import pytest
import respx
import typer
from test_replay import BASIC, FIXTURES, fake, results, run_folder  # noqa: F401
from test_snapshot import FakeN8n
from typer.testing import CliRunner

from n8n_agent_backtest.cli import app

API = "https://n8n.test/api/v1/executions"


def recorded(name, group="v3-basic"):
    return json.loads((FIXTURES / group / name / "execution.json").read_text("utf-8"))


@pytest.fixture
def n8n(fake, monkeypatch):  # noqa: F811
    """An n8n with the 15 executions of S1 to S5. Requests to the model are real."""
    monkeypatch.setenv("N8N_API_KEY", "secret-key")
    with respx.mock(assert_all_called=False) as router:
        source = FakeN8n([recorded(name) for name in BASIC])
        router.route(host="127.0.0.1").pass_through()
        source.route = router.get(API).mock(side_effect=source.listing)
        source.model = fake
        yield source


def invoke(n8n, *args, model="contrarian"):
    base = ["run", "--url", "https://n8n.test", "--workflow", "w1"]
    target = ["--model", model, "--base-url", n8n.model.url]
    return CliRunner().invoke(app, [*base, *target, *args])


def report():
    return json.loads((run_folder() / "report.json").read_text("utf-8"))


def test_run_goes_from_n8n_to_the_report(n8n):
    result = invoke(n8n)
    assert result.exit_code == 0, result.output
    stages = ["stored 15", "exact: 15, approx: 0", "30 requests", "step agreement 23 of 30"]
    places = [result.output.index(text) for text in stages]
    assert places == sorted(places)
    assert report()["grades"]["exact"]["candidate"]["metrics"]["step_agreement"]["count"] == 23
    assert {"report.json", "report.md", "report.html"} <= {p.name for p in run_folder().iterdir()}


def test_run_has_every_option_of_its_stages():
    commands = typer.main.get_command(app).commands
    stages = {
        option.name: option
        for name in ("snapshot", "extract", "report", "replay")
        for option in commands[name].params
    }
    own = {option.name: option for option in commands["run"].params}
    assert own.keys() == stages.keys()
    for name, option in own.items():
        other = stages[name]
        assert (option.opts, option.default, option.required, option.help) == (
            other.opts,
            other.default,
            other.required,
            other.help,
        )


def test_options_reach_their_stage(n8n, tmp_path):
    (tmp_path / "prices.yaml").write_text(
        "currency: EUR\nmodels:\n  contrarian: {input: 1, output: 1}\n", encoding="utf-8"
    )
    result = invoke(
        n8n,
        *("--limit", "6", "--since", "2026-01-01", "--repeats", "2"),
        *("--args-compare", "loose", "--prices", "prices.yaml", "--no-content"),
        *("--baseline-model", "fake-1", "--baseline-base-url", n8n.model.url),
    )
    assert result.exit_code == 0, result.output
    assert n8n.requests[0]["startedAfter"] == "2026-01-01T00:00:00Z"
    data = report()
    assert data["extraction"]["exact"] == 6 and data["currency"] == "EUR"
    assert (data["args_compare"], data["run"]["candidate"]["repeats"]) == ("loose", 2)
    assert data["grades"]["exact"]["baseline"]["metrics"]["step_agreement"]["share"] == 1
    assert "argument values are left out" in (run_folder() / "report.html").read_text("utf-8")


def test_fail_under_gives_exit_code_1(n8n):
    assert invoke(n8n, "--fail-under", "0.9").exit_code == 1
    assert report()["grades"]["exact"]


@pytest.mark.parametrize(
    "args",
    [
        ("--api-key-env", "NOT_SET"),
        ("--baseline-model", "fake-1"),
        ("--system-prompt", "missing.txt"),
        ("--prices", "missing.yaml"),
        ("--run-id", "missing"),
    ],
)
def test_wrong_options_stop_before_the_download(n8n, args):
    result = invoke(n8n, *args)
    assert result.exit_code == 2 and args[1] in result.output or "together" in result.output
    assert n8n.requests == [] and n8n.model.requests == []


def test_run_without_the_key_of_n8n(n8n, monkeypatch):
    monkeypatch.delenv("N8N_API_KEY")
    result = invoke(n8n)
    assert result.exit_code == 2 and "N8N_API_KEY" in result.output


@pytest.mark.parametrize("executions", [[], [{"id": "1", "status": "success", "data": {}}]])
def test_nothing_to_replay_gives_exit_code_3(n8n, executions):
    n8n.executions = executions
    assert invoke(n8n).exit_code == 3
    assert n8n.model.requests == []


def test_refused_n8n_key(n8n):
    n8n.route.mock(side_effect=[httpx.Response(401)])
    result = invoke(n8n)
    assert result.exit_code == 2 and "401" in result.output and n8n.model.requests == []


def test_unreachable_model_writes_no_report(n8n):
    n8n.model.url = "http://127.0.0.1:9/v1"
    result = invoke(n8n)
    assert result.exit_code == 2 and "--run-id" in result.output
    assert not (run_folder() / "report.json").exists()


def test_run_continues_a_run(n8n):
    n8n.model.fault = lambda body, count: (400, {}) if count > 20 else None
    first = invoke(n8n)
    assert first.exit_code == 0 and "10 failed" in first.output
    assert "10 questions without an answer" in first.output
    n8n.model.fault = lambda body, count: None
    n8n.executions = [recorded("S6-1"), *n8n.executions]  # a new one does not join the old run
    second = invoke(n8n, "--run-id", run_folder().name)
    assert second.exit_code == 0 and "10 requests" in second.output, second.output
    assert "step agreement 23 of 30" in second.output


@pytest.mark.parametrize("stage", ["snapshots", "trajectories", "runs"])
def test_folder_that_cannot_be_written_gives_exit_code_2(n8n, tmp_path, stage):
    (tmp_path / ".backtest").mkdir()
    (tmp_path / ".backtest" / stage).write_text("a file, not a folder", encoding="utf-8")
    result = invoke(n8n)  # exit code 1 would mean that the model changed
    assert result.exit_code == 2 and "error: " in result.output and stage in result.output


def test_damaged_index_gives_exit_code_2(n8n, tmp_path):
    folder = tmp_path / ".backtest" / "snapshots" / "n8n.test" / "w1"
    folder.mkdir(parents=True)
    (folder / "index.jsonl").write_text('{"id": "1", "outc', encoding="utf-8")
    result = invoke(n8n)
    assert result.exit_code == 2 and "index.jsonl" in result.output
