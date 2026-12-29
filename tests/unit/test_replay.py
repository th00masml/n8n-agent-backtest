import _thread
import gzip
import io
import json
import os
import subprocess
import sys
import threading
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
import yaml
from fakellm.server import Handler, make_server
from typer.testing import CliRunner

from n8n_agent_backtest import replay
from n8n_agent_backtest.cli import app
from n8n_agent_backtest.extract import extract_trajectory

ROOT = Path(__file__).parents[2]
REAL_SLEEP = replay._sleep
FIXTURES = ROOT / "tests" / "fixtures" / "n8n-3.7.6"
SCENARIOS = ROOT / "dev" / "fakellm" / "scenarios"
RUNS = Path(".backtest") / "runs"
BASIC = [f"S{n}-{k}" for n in range(1, 6) for k in (1, 2, 3)]


class RecordingHandler(Handler):
    """The fake model, which also records requests and can fail on demand."""

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        body = json.loads(raw)
        with self.server.lock:
            self.server.requests.append((body, dict(self.headers)))
            count = len(self.server.requests)
        if fault := self.server.fault(body, count):
            fault(self) if callable(fault) else self._send(*fault)
            return
        connection, self.rfile = self.rfile, io.BytesIO(raw)
        super().do_POST()
        self.rfile = connection


def send_raw(handler, chunks, pause=0, **headers):
    handler.send_response(200)
    for name, value in headers.items():
        handler.send_header(name.replace("_", "-"), value)
    handler.send_header("Connection", "close")
    handler.end_headers()
    for chunk in chunks:
        handler.wfile.write(chunk)
        handler.wfile.flush()
        time.sleep(pause)
    handler.close_connection = True


@contextmanager
def serve(tmp_path):
    server = make_server("127.0.0.1", 0, SCENARIOS, tmp_path / "wire")
    server.RequestHandlerClass = RecordingHandler
    server.lock, server.requests, server.fault = threading.Lock(), [], lambda body, count: None
    server.url = f"http://127.0.0.1:{server.server_port}/v1"
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def fake(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(replay, "_sleep", lambda stopped, seconds: None)
    with serve(tmp_path) as server:
        yield server


def store(*names, group="v3-basic", host="host", **changes):
    folder = Path(".backtest") / "trajectories" / host / "w1"
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        text = (FIXTURES / group / name / "execution.json").read_text("utf-8")
        t = extract_trajectory(json.loads(text)).model_copy(update=changes)
        (folder / f"{t.execution_id}.json").write_text(t.model_dump_json(), encoding="utf-8")


def invoke(server, *args, model="fake-1"):
    base = ["replay", "--workflow", "w1", "--model", model, "--base-url", server.url]
    return CliRunner().invoke(app, [*base, *args])


def run_folder():
    (folder,) = RUNS.iterdir()
    return folder


def results(folder=None):
    lines = ((folder or run_folder()) / "results.jsonl").read_text("utf-8").splitlines()
    return [json.loads(line) for line in lines]


def config():
    return json.loads((run_folder() / "config.json").read_text("utf-8"))


def disagreements(lines):
    """A plain version of step agreement. Task 8 has the real one."""
    expected = {
        (path.stem, step["index"]): step["expected"]
        for path in Path(".backtest/trajectories").glob("*/*/*.json")
        for step in json.loads(path.read_text("utf-8"))["steps"]
    }

    def moves(message):
        return sorted((c["name"], json.dumps(c["arguments"])) for c in message["tool_calls"])

    return [
        line
        for line in lines
        if moves(line["message"]) != moves(expected[line["execution_id"], line["step"]])
    ]


# Agreement with the scripts


def test_self_replay_agrees_in_all_30_steps(fake):
    store(*BASIC)
    result = invoke(fake)
    assert result.exit_code == 0, result.output
    assert len(results()) == len(fake.requests) == 30
    assert disagreements(results()) == []


def test_contrarian_model_disagrees_in_7_steps(fake):
    store(*BASIC)
    assert invoke(fake, model="contrarian").exit_code == 0
    assert len(results()) == 30
    changes = yaml.safe_load((SCENARIOS / "contrarian.yaml").read_text("utf-8"))["changes"]
    assert len(disagreements(results())) == len(changes) == 7


# Requests


def test_request_is_the_rebuilt_one_with_temperature_0(fake):
    store("S2-1")
    invoke(fake, "--seed", "7", "--concurrency", "1")
    for number, (body, headers) in enumerate(fake.requests):
        wire = json.loads((FIXTURES / f"v3-basic/S2-1/wire/{number}.json").read_text("utf-8"))
        assert body["tools"] == wire["tools"]
        assert len(body["messages"]) == len(wire["messages"])
        assert (body["model"], body["temperature"], body["seed"]) == ("fake-1", 0, 7)
        assert "stream" not in body
        assert "Authorization" not in headers


def test_system_prompt_is_replaced_in_every_step(fake):
    store("S2-1")
    Path("prompt.txt").write_text("Be brief. Zażółć.\n", encoding="utf-8-sig")
    assert invoke(fake, "--system-prompt", "prompt.txt").exit_code == 0
    assert len(fake.requests) == 2
    for body, _ in fake.requests:
        assert [m["content"] for m in body["messages"] if m["role"] == "system"] == [
            "Be brief. Zażółć."
        ]


def test_system_prompt_is_added_if_there_was_none(fake):
    store("S7-1", group="v3-tools")
    Path("prompt.txt").write_text("Be brief.", encoding="utf-8")
    invoke(fake, "--system-prompt", "prompt.txt")
    assert [body["messages"][0] for body, _ in fake.requests] == [
        {"role": "system", "content": "Be brief."}
    ] * 2


def test_system_prompt_does_not_replace_a_system_message_of_the_history(fake):
    execution = json.loads((FIXTURES / "v3-basic/S1-1/execution.json").read_text("utf-8"))
    (step,) = extract_trajectory(execution).steps
    store("S1-1", steps=[step.model_copy(update={"own_system_text": False})])
    Path("prompt.txt").write_text("Be brief.", encoding="utf-8")
    invoke(fake, "--system-prompt", "prompt.txt")
    sent = [m["content"] for m in fake.requests[0][0]["messages"]]
    assert sent == ["Be brief.", *(m.content for m in step.context)]


def test_system_prompt_keeps_the_instructions_of_the_output_parser(fake):
    store("S12-1", group="v3-parser")
    Path("prompt.txt").write_text("Be brief.", encoding="utf-8")
    invoke(fake, "--system-prompt", "prompt.txt")
    text = fake.requests[0][0]["messages"][0]["content"]
    assert text.startswith("Be brief.\n\nIMPORTANT: For your response")
    assert text.endswith("ready to provide your final answer.")
    assert "Test Shop" not in text


def test_system_prompt_file_problems(fake):
    store("S1-1")
    Path("empty.txt").write_text("\n", encoding="utf-8")
    Path("binary.txt").write_bytes(b"\xff\xfe\x00")
    for name in ("missing.txt", "empty.txt", "binary.txt"):
        assert invoke(fake, "--system-prompt", name).exit_code == 2
    assert not fake.requests and not RUNS.exists()


def test_repeats(fake):
    store("S2-1")
    invoke(fake, "--repeats", "3")
    counts = Counter((r["step"], r["repeat"]) for r in results())
    assert counts == {(step, repeat): 1 for step in (0, 1) for repeat in (0, 1, 2)}


# Which executions


def test_approx_trajectories_only_on_request(fake):
    store("S1-1")
    store("S2-1", fidelity="approx")
    invoke(fake)
    assert len(fake.requests) == 1
    assert invoke(fake, "--include-approx").exit_code == 0
    assert len(fake.requests) == 1 + 3


def test_nothing_to_replay(fake):
    store("S1-1", fidelity="approx")
    result = invoke(fake)
    assert result.exit_code == 3
    assert "--include-approx" in result.output
    assert not RUNS.exists()


def test_unknown_workflow(fake):
    assert invoke(fake).exit_code == 2


def test_same_execution_id_on_two_hosts(fake):
    store("S1-1")
    store("S1-1", host="other")
    invoke(fake)
    assert {r["source"] for r in results()} == {"host/w1", "other/w1"}


def test_max_steps_counts_all_requests(fake):
    store("S2-1")
    result = invoke(fake, "--repeats", "2", "--max-steps", "3")
    assert result.exit_code == 2
    assert "4 requests" in result.output
    assert not fake.requests and not RUNS.exists()
    result = invoke(fake, "--repeats", "2", "--max-steps", "4")
    assert result.exit_code == 0 and "4 requests" in result.output


# Baseline


def test_baseline_replays_the_recorded_prompt(fake):
    store("S2-1")
    Path("prompt.txt").write_text("Be brief.", encoding="utf-8")
    result = invoke(
        fake,
        *("--system-prompt", "prompt.txt", "--baseline-model", "fake-1"),
        *("--baseline-base-url", fake.url, "--baseline-repeats", "2"),
        model="contrarian",
    )
    assert result.exit_code == 0, result.output
    assert Counter(r["side"] for r in results()) == {"candidate": 2, "baseline": 4}
    systems = {(b["model"], b["messages"][0]["content"] == "Be brief.") for b, _ in fake.requests}
    assert systems == {("contrarian", True), ("fake-1", False)}
    assert disagreements([r for r in results() if r["side"] == "baseline"]) == []
    assert config()["baseline_endpoint_host"] == f"127.0.0.1:{fake.server_port}"


@pytest.mark.parametrize(
    "args",
    [
        ("--baseline-model", "m"),
        ("--baseline-base-url", "http://127.0.0.1:1/v1"),
        ("--baseline-repeats", "2"),
    ],
)
def test_incomplete_baseline(fake, args):
    store("S1-1")
    assert invoke(fake, *args).exit_code == 2
    assert not fake.requests


# Keys


def test_key_comes_from_the_environment_and_is_not_stored(fake, monkeypatch):
    store("S1-1", "S2-1")
    monkeypatch.setenv("MY_KEY", "sk-secret")
    fake.fault = lambda body, count: (
        (400, {"error": {"message": "bad key sk-secret"}}) if count == 1 else None
    )
    result = invoke(fake, "--api-key-env", "MY_KEY")
    assert {h["Authorization"] for _, h in fake.requests} == {"Bearer sk-secret"}
    stored = [p.read_text("utf-8") for p in run_folder().rglob("*") if p.is_file()]
    assert stored and not any("sk-secret" in text for text in [*stored, result.output])


def test_key_variable_that_is_not_set(fake):
    store("S1-1")
    result = invoke(fake, "--api-key-env", "NOT_SET")
    assert result.exit_code == 2 and "NOT_SET" in result.output


def test_key_is_not_sent_to_another_baseline_endpoint(fake, monkeypatch, tmp_path):
    store("S1-1")
    monkeypatch.setenv("MY_KEY", "sk-secret")
    monkeypatch.setenv("OTHER_KEY", "sk-other")
    keys = ("--api-key-env", "MY_KEY", "--concurrency", "1")
    baseline = (*keys, "--baseline-model", "base", "--baseline-base-url")

    def sent():
        requests = fake.requests + other.requests
        fake.requests.clear()
        other.requests.clear()
        return {b["model"]: h.get("Authorization") for b, h in requests}

    with serve(tmp_path) as other:
        invoke(fake, *baseline, other.url)
        assert [b["model"] for b, _ in other.requests] == ["base"]
        assert sent() == {"fake-1": "Bearer sk-secret", "base": None}
        invoke(fake, *baseline, other.url, "--baseline-api-key-env", "OTHER_KEY")
        assert sent() == {"fake-1": "Bearer sk-secret", "base": "Bearer sk-other"}
    invoke(fake, *baseline, fake.url + "/")
    assert sent() == {"fake-1": "Bearer sk-secret", "base": "Bearer sk-secret"}


@pytest.mark.parametrize("end", ["\r", "\n", "\r\n"])
def test_line_end_after_the_key_is_dropped(fake, monkeypatch, end):
    store("S1-1")
    monkeypatch.setenv("MY_KEY", "sk-secret" + end)
    assert invoke(fake, "--api-key-env", "MY_KEY").exit_code == 0
    assert fake.requests[0][1]["Authorization"] == "Bearer sk-secret"


@pytest.mark.parametrize("key", ["sk-sécret", "sk-sec\nret", " "])
def test_key_that_cannot_be_sent(fake, monkeypatch, key):
    store("S1-1")
    monkeypatch.setenv("MY_KEY", key)
    result = invoke(fake, "--api-key-env", "MY_KEY")
    assert result.exit_code == 2 and "MY_KEY" in result.output
    assert "sk-" not in result.output and not RUNS.exists()


def test_key_in_a_failed_answer_is_not_stored(fake, monkeypatch):
    store("S1-1")
    monkeypatch.setenv("MY_KEY", "sk-secret")
    answer = {"error": {"message": "bad key sk-secret", "tried": ["sk-secret"]}}
    fake.fault = lambda body, count: (200, answer)
    invoke(fake, "--api-key-env", "MY_KEY")
    assert results()[0]["response"] == {"error": {"message": "bad key ***", "tried": ["***"]}}
    assert "sk-secret" not in (run_folder() / "results.jsonl").read_text("utf-8")


def test_key_that_crosses_the_cut_of_a_long_error(fake, monkeypatch):
    store("S1-1")
    monkeypatch.setenv("MY_KEY", "sk-secret-0123456789")
    fake.fault = lambda body, count: (401, {"error": "x" * 475 + " sk-secret-0123456789"})
    result = invoke(fake, "--api-key-env", "MY_KEY")
    assert "sk-" not in result.output and "sk-" not in results()[0]["error"]


@pytest.mark.parametrize("url", ["ftp://x/v1", "http://me:pw@host/v1", "http://host/v1?key=x"])
def test_base_urls_that_are_refused(fake, url):
    store("S1-1")
    result = CliRunner().invoke(
        app, ["replay", "--workflow", "w1", "--model", "m", "--base-url", url]
    )
    assert result.exit_code == 2
    assert not RUNS.exists()


# Stored files


def test_result_line(fake):
    store("S4-1")
    invoke(fake, "--concurrency", "1")
    first = results()[0]
    assert first["message"]["content"] is None
    assert [c["name"] for c in first["message"]["tool_calls"]] == ["Look_up_order", "Calculator"]
    assert first["message"]["tool_calls"][0]["arguments"] == {"path": "orders/1042"}
    assert first["response"]["choices"][0]["finish_reason"] == "tool_calls"
    assert first["usage"]["input_tokens"] == first["response"]["usage"]["prompt_tokens"]
    assert first["usage"]["estimated"] is False
    assert first["latency_s"] > 0
    assert first["error"] is None


def test_config(fake):
    store("S1-1")
    invoke(fake)
    c = config()
    assert c["run_id"] == run_folder().name
    assert c["arguments"]["model"] == "fake-1"
    assert c["endpoint_host"] == f"127.0.0.1:{fake.server_port}"
    assert c["baseline_endpoint_host"] is None
    assert c["tool_version"]
    assert len(c["git_commit"].removesuffix("-dirty")) == 40
    assert c["started_at"].endswith("Z")
    assert c["without_temperature"] == []


def test_config_counts_what_extract_found(fake):
    store("S1-1", "S2-1")
    store("S3-1", fidelity="approx")
    skips = '{"id": "1", "reason": "redacted", "detail": ""}\n' * 2
    Path(".backtest/trajectories/host/w1/skips.jsonl").write_text(skips, encoding="utf-8")
    invoke(fake)
    assert config()["extraction"] == {"exact": 2, "approx": 1, "skipped": {"redacted": 2}}


def test_run_keeps_the_trajectories_it_used(fake):
    store("S1-1")
    invoke(fake)
    (line,) = (run_folder() / "trajectories.jsonl").read_text("utf-8").splitlines()
    assert json.loads(line)["source"] == "host/w1"
    assert json.loads(line)["trajectory"]["steps"][0]["expected"]["content"]


def reply(message, **choice):
    return 200, {"choices": [{"message": {"role": "assistant", **message}, **choice}]}


def call(arguments):
    return {"id": "a", "type": "function", "function": {"name": "f", "arguments": arguments}}


@pytest.mark.parametrize(
    ("sent", "stored"),
    [('{"a": 1}', {"a": 1}), ("", {}), ({"a": 1}, {"a": 1}), ("{broken", "{broken"), ("3", 3)],
)
def test_arguments_in_every_form(fake, sent, stored):
    store("S1-1")
    fake.fault = lambda body, count: reply({"content": "", "tool_calls": [call(sent)]})
    assert invoke(fake).exit_code == 0
    message = results()[0]["message"]
    assert message == {
        "content": None,
        "tool_calls": [{"id": "a", "name": "f", "arguments": stored}],
    }
    assert results()[0]["usage"] is None


def test_content_parts(fake):
    store("S1-1")
    parts = [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]
    fake.fault = lambda body, count: reply({"content": parts, "tool_calls": None})
    invoke(fake)
    assert results()[0]["message"] == {"content": "ab", "tool_calls": []}


@pytest.mark.parametrize(
    "message",
    [
        {"content": 42},
        {"content": {"a": 1}},
        {"tool_calls": [{"id": "a", "function": {"name": None, "arguments": "{}"}}]},
    ],
)
def test_answer_with_a_wrong_type_is_a_failed_step(fake, message):
    store("S1-1")
    fake.fault = lambda body, count: reply(message)
    invoke(fake)
    assert "unusable answer" in results()[0]["error"] and results()[0]["message"] is None


# Errors


def rejects_temperature(body, count):
    if "temperature" in body:
        return 400, {"error": {"message": "Unsupported parameter: 'temperature'"}}
    return None


def test_endpoint_that_rejects_temperature(fake):
    store("S3-1")
    fake.fault = rejects_temperature
    assert invoke(fake, "--concurrency", "1").exit_code == 0
    assert ["temperature" in b for b, _ in fake.requests] == [True, False, False, False]
    assert config()["without_temperature"] == ["candidate"]
    assert all(r["error"] is None for r in results())


def test_error_about_something_else_keeps_the_temperature(fake):
    store("S2-1", "S3-1")
    error = {"error": {"message": "Invalid schema for function 'temperature'"}}
    fake.fault = lambda body, count: (400, error) if count in (2, 3) else None
    assert invoke(fake, "--concurrency", "1").exit_code == 0
    sent = ["temperature" in body for body, _ in fake.requests]
    assert sent == [True, True, False, True, True, True]
    assert config()["without_temperature"] == []


@pytest.mark.parametrize(
    "error",
    [
        {"message": "Failed to call a function.", "failed_generation": '{"a": "temperature"}'},
        {"message": "Invalid schema for function 'set_temperature'"},
    ],
)
def test_400_that_only_contains_the_word_temperature(fake, error):
    store("S2-1")
    fake.fault = lambda body, count: (400, {"error": error}) if count == 1 else None
    invoke(fake, "--concurrency", "1")
    assert ["temperature" in body for body, _ in fake.requests] == [True, True]


@pytest.mark.parametrize(
    "answer",
    [
        {"error": {"message": "Unsupported value", "param": "temperature"}},
        {"error": "Temperature is not supported"},
        {"detail": [{"loc": ["body", "temperature"], "msg": "Extra inputs are not permitted"}]},
    ],
)
def test_forms_of_the_temperature_error(fake, answer):
    store("S1-1")
    fake.fault = lambda body, count: (400, answer) if "temperature" in body else None
    assert invoke(fake).exit_code == 0
    assert config()["without_temperature"] == ["candidate"]


def test_temperature_of_each_answer_is_stored(fake):
    store("S1-1")
    baseline = ("--baseline-model", "contrarian", "--baseline-base-url", fake.url)
    fake.fault = lambda body, count: (
        rejects_temperature(body, count) if body["model"] == "contrarian" else None
    )
    invoke(fake, *baseline)
    assert {r["side"]: r["temperature"] for r in results()} == {"candidate": 0, "baseline": None}
    assert config()["without_temperature"] == ["baseline"]


def test_other_400_is_not_retried(fake):
    store("S2-1")
    fake.fault = lambda body, count: (400, {"error": "too long"}) if count == 1 else None
    result = invoke(fake, "--concurrency", "1")
    assert len(fake.requests) == 2
    assert result.exit_code == 0
    assert "1 failed" in result.output and "--run-id" in result.output
    failed = next(r for r in results() if r["error"])
    assert "400" in failed["error"] and "too long" in failed["error"]
    assert failed["message"] is None


@pytest.mark.parametrize("status", [429, 500, 503])
def test_retries(fake, status):
    store("S1-1")
    fake.fault = lambda body, count: (status, {}) if count <= 3 else None
    assert invoke(fake).exit_code == 0
    assert len(fake.requests) == 4 and results()[0]["error"] is None


def test_retry_after_is_honoured(fake, monkeypatch):
    pauses = []
    monkeypatch.setattr(replay, "_sleep", lambda stopped, seconds: pauses.append(seconds))
    store("S1-1")

    def busy(handler):
        handler.send_response(429)
        handler.send_header("Retry-After", ["7", "9999"][len(pauses)])
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    fake.fault = lambda body, count: busy if count <= 2 else None
    assert invoke(fake).exit_code == 0
    assert pauses == [7, 120]


def test_lost_connection_is_retried(fake):
    store("S1-1")

    def hang_up(handler):
        handler.close_connection = True

    fake.fault = lambda body, count: hang_up if count == 1 else None
    assert invoke(fake).exit_code == 0
    assert len(fake.requests) == 2 and results()[0]["error"] is None


def test_latency_is_the_time_of_the_last_try(fake):
    store("S2-1")

    def fault(body, count):
        if count == 1:
            time.sleep(1.5)
            return 503, {}
        if count == 3:
            time.sleep(0.3)

    fake.fault = fault
    invoke(fake, "--concurrency", "1")
    first, second = (r["latency_s"] for r in results())
    assert first < 1.5 and 0.3 <= second < 1.5


def test_retries_end_after_three(fake):
    store("S1-1")
    fake.fault = lambda body, count: (503, {})
    assert invoke(fake).exit_code == 2  # nothing succeeded
    assert len(fake.requests) == 4 and "503" in results()[0]["error"]


@pytest.mark.parametrize("status", [401, 402, 404])
def test_wrong_key_or_model_stops_the_run(fake, status):
    store(*BASIC)
    fake.fault = lambda body, count: (status, {"error": "model not found"})
    result = invoke(fake, "--concurrency", "1")
    assert result.exit_code == 2
    assert str(status) in result.output and "model not found" in result.output
    assert len(fake.requests) < 5


def test_endpoint_that_does_not_answer(fake, monkeypatch):
    monkeypatch.setattr(replay, "RETRIES", 1)  # Windows takes two seconds for each try
    store("S1-1")
    result = CliRunner().invoke(
        app,
        ["replay", "--workflow", "w1", "--model", "m", "--base-url", "http://127.0.0.1:1/v1"],
    )
    assert result.exit_code == 2
    assert "127.0.0.1:1" in result.output


def test_timeout_is_a_failed_step(fake, monkeypatch):
    assert replay.TIMEOUT == 120
    monkeypatch.setattr(replay, "TIMEOUT", 1)
    store("S2-1")

    def slow(body, count):
        if count == 1:
            time.sleep(2)

    fake.fault = slow
    assert invoke(fake, "--concurrency", "1").exit_code == 0
    assert [bool(r["error"]) for r in results()] == [True, False]


def test_time_limit_is_for_the_whole_answer(fake, monkeypatch):
    monkeypatch.setattr(replay, "TIMEOUT", 1)
    store("S2-1")
    drip = [b" "] * 25
    fake.fault = lambda body, count: (lambda h: send_raw(h, drip, 0.1)) if count == 1 else None
    invoke(fake, "--concurrency", "1")
    assert "no answer within" in results()[0]["error"] and results()[1]["error"] is None


def test_compressed_answer(fake):
    store("S1-1")
    raw = gzip.compress(json.dumps(reply({"content": "Zażółć"})[1]).encode())
    fake.fault = lambda body, count: lambda h: send_raw(h, [raw], Content_Encoding="gzip")
    invoke(fake)
    assert results()[0]["message"]["content"] == "Zażółć"


@pytest.mark.parametrize("payload", [{}, {"choices": []}, {"error": {"message": "x"}}, [], None])
def test_unusable_answer_is_a_failed_step(fake, payload):
    store("S2-1")
    fake.fault = lambda body, count: (200, payload) if count == 1 else None
    assert invoke(fake, "--concurrency", "1").exit_code == 0
    assert [bool(r["error"]) for r in results()] == [True, False]
    assert results()[0]["response"] == payload


@pytest.mark.parametrize(
    "payload",
    [
        reply({"content": ""}, finish_reason="error", error={"code": 502, "message": "died"})[1],
        reply({"content": ""}, finish_reason="error")[1],
        {**reply({"content": "Hal"})[1], "error": {"code": 502, "message": "died"}},
    ],
)
def test_provider_error_inside_an_answer_is_a_failed_step(fake, payload):
    store("S2-1")
    fake.fault = lambda body, count: (200, payload) if count == 1 else None
    assert "1 failed" in invoke(fake, "--concurrency", "1").output
    assert results()[0]["message"] is None and results()[0]["response"] == payload
    assert "1 requests" in invoke(fake, "--run-id", run_folder().name).output


def test_arguments_that_are_nested_too_deep(fake):
    store("S2-1")
    deep = "[" * 100_000
    fake.fault = lambda body, count: reply({"tool_calls": [call(deep)]}) if count == 1 else None
    assert invoke(fake, "--concurrency", "1").exit_code == 0
    assert results()[0]["message"]["tool_calls"][0]["arguments"] == deep


def test_answer_that_is_nested_too_deep(fake):
    store("S2-1")
    raw = b"[" * 100_000
    fake.fault = lambda body, count: (lambda h: send_raw(h, [raw])) if count == 1 else None
    assert invoke(fake, "--concurrency", "1").exit_code == 0
    assert "unusable answer" in results()[0]["error"]


# Resume


def test_resume_sends_failed_and_missing_steps_only(fake):
    store("S2-1", "S3-1")
    fake.fault = lambda body, count: (400, {}) if count == 2 else None
    invoke(fake, "--concurrency", "1")
    path = run_folder() / "results.jsonl"
    lines = path.read_text("utf-8").splitlines(keepends=True)
    path.write_text("".join(lines[:3]) + lines[3][:40], encoding="utf-8")  # a killed write
    fake.requests.clear()
    fake.fault = lambda body, count: None
    result = invoke(fake, "--run-id", run_folder().name)
    assert result.exit_code == 0, result.output
    assert "3 requests" in result.output and len(fake.requests) == 3
    done = Counter()
    for line in path.read_text("utf-8").splitlines():
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        done[parsed["execution_id"], parsed["step"]] += parsed["error"] is None
    assert len(done) == 5 and set(done.values()) == {1}


def test_resume_tells_all_requests_apart(fake):
    store("S2-1")
    store("S2-1", host="other")
    baseline = ("--baseline-model", "fake-1", "--baseline-base-url", fake.url)
    options = ("--repeats", "2", *baseline, "--baseline-repeats", "2")
    invoke(fake, *options)
    path = run_folder() / "results.jsonl"
    lines = path.read_text("utf-8").splitlines(keepends=True)
    assert len(lines) == 16
    path.write_text("".join(lines[1:]), encoding="utf-8")
    assert "1 requests" in invoke(fake, "--run-id", run_folder().name, *options).output
    keys = ("side", "source", "execution_id", "step", "repeat")
    assert sorted([r[k] for k in keys] for r in results()) == sorted(
        [json.loads(line)[k] for k in keys] for line in lines
    )


def test_max_steps_applies_to_a_resumed_run(fake):
    store("S2-1")
    invoke(fake)
    (run_folder() / "results.jsonl").write_text("", encoding="utf-8")
    fake.requests.clear()
    assert invoke(fake, "--run-id", run_folder().name, "--max-steps", "1").exit_code == 2
    assert not fake.requests


def test_resume_with_another_prompt_text_is_refused(fake):
    store("S1-1")
    Path("prompt.txt").write_text("Be brief.", encoding="utf-8")
    invoke(fake, "--system-prompt", "prompt.txt")
    Path("prompt.txt").write_text("Be long.", encoding="utf-8")
    result = invoke(fake, "--run-id", run_folder().name, "--system-prompt", "prompt.txt")
    assert result.exit_code == 2 and "system_prompt" in result.output


def test_resume_of_a_complete_run_sends_nothing(fake):
    store("S1-1")
    invoke(fake)
    result = invoke(fake, "--run-id", run_folder().name)
    assert result.exit_code == 0 and len(fake.requests) == 1


def test_resume_uses_the_stored_trajectories_and_temperature(fake):
    store("S2-1")
    fake.fault = lambda body, count: (
        rejects_temperature(body, count) or ((400, {}) if count == 3 else None)
    )
    invoke(fake, "--concurrency", "1")
    fake.requests.clear()
    fake.fault = rejects_temperature
    store("S3-1")  # a later extract
    assert invoke(fake, "--run-id", run_folder().name).exit_code == 0
    assert ["temperature" in b for b, _ in fake.requests] == [False]


def test_resume_with_other_settings_is_refused(fake):
    store("S1-1")
    invoke(fake)
    name = run_folder().name
    for args in (["--repeats", "2"], ["--seed", "1"], ["--include-approx"]):
        result = invoke(fake, "--run-id", name, *args)
        assert result.exit_code == 2 and args[0].strip("-").replace("-", "_") in result.output
    assert invoke(fake, "--run-id", name, model="other").exit_code == 2
    assert invoke(fake, "--run-id", name, "--concurrency", "2").exit_code == 0
    assert len(fake.requests) == 1


@pytest.mark.parametrize("name", ["unknown", "../host", ".."])
def test_unknown_run(fake, name):
    store("S1-1")
    assert invoke(fake, "--run-id", name).exit_code == 2
    assert not fake.requests


def test_damaged_trajectory(fake):
    store("S1-1", "S2-1")
    path = Path(".backtest/trajectories/host/w1/7.json")
    path.write_text(path.read_text("utf-8")[:200], encoding="utf-8")
    result = invoke(fake)
    assert result.exit_code == 2 and "7.json" in result.output
    assert not RUNS.exists()


@pytest.mark.parametrize("name", ["config.json", "trajectories.jsonl"])
@pytest.mark.parametrize("text", ["{", "{}"])
def test_damaged_run(fake, name, text):
    store("S1-1")
    invoke(fake)
    (run_folder() / name).write_text(text, encoding="utf-8")
    result = invoke(fake, "--run-id", run_folder().name)
    assert result.exit_code == 2 and name in result.output


def test_file_that_cannot_be_written_during_a_run(fake):
    store("S2-1")

    def block(body, count):
        (run_folder() / "config.json.new").mkdir(exist_ok=True)
        return rejects_temperature(body, count)

    fake.fault = block
    result = invoke(fake, "--concurrency", "1")
    assert result.exit_code == 2
    assert "config.json.new" in result.output and "--run-id" in result.output


def test_two_runs_do_not_share_a_folder(fake):
    store("S1-1")
    invoke(fake)
    invoke(fake)
    assert len(list(RUNS.iterdir())) == 2


def test_killed_run_sends_each_step_once(fake, tmp_path):
    store(*BASIC)
    reached, release = threading.Event(), threading.Event()

    def hang(body, count):
        if count == 8:
            reached.set()
            release.wait(30)

    fake.fault = hang
    arguments = ["replay", "--workflow", "w1", "--model", "fake-1", "--base-url", fake.url]
    command = [sys.executable, "-m", "n8n_agent_backtest.cli", *arguments, "--concurrency", "1"]
    process = subprocess.Popen(command, cwd=tmp_path, stdout=subprocess.PIPE, env=os.environ)
    assert reached.wait(30)
    second = invoke(fake, "--run-id", run_folder().name)
    assert second.exit_code == 2 and "another process" in second.output
    process.kill()
    process.communicate()
    release.set()
    assert len(results()) == 7
    assert invoke(fake, "--run-id", run_folder().name).exit_code == 0
    steps = Counter((r["execution_id"], r["step"]) for r in results())
    assert len(steps) == 30 and set(steps.values()) == {1}
    sent = Counter(json.dumps(body["messages"]) for body, _ in fake.requests)
    # Only the request that was in flight when the process died had to be repeated.
    assert len(sent) == 30 and sum(sent.values()) == 31


def test_interrupt_waits_for_the_requests_in_flight(fake):
    store("S2-1")

    def fault(body, count):
        if count == 2:
            _thread.interrupt_main()
        return lambda h: (time.sleep(0.8), send_raw(h, [json.dumps(ok).encode()]))

    ok = reply({"content": "Yes."})[1]
    fake.fault = fault
    assert invoke(fake, "--concurrency", "2").exit_code == 130
    assert [r["error"] for r in results()] == [None, None]


def test_no_retry_after_an_interrupt(fake, monkeypatch):
    monkeypatch.setattr(replay, "_sleep", REAL_SLEEP)
    store("S2-1")

    def fault(body, count):
        if count == 2:
            _thread.interrupt_main()
        return 503, {}

    fake.fault = fault
    assert invoke(fake, "--concurrency", "2").exit_code == 130
    assert len(fake.requests) == 2


def test_no_retry_after_an_error_that_stops_the_run(fake, monkeypatch):
    monkeypatch.setattr(replay, "_sleep", REAL_SLEEP)
    store("S2-1")
    fake.fault = lambda body, count: (503, {}) if count == 1 else (401, {})
    assert invoke(fake, "--concurrency", "2").exit_code == 2
    assert len(fake.requests) == 2


def test_interrupt_keeps_answers_and_says_how_to_resume(fake, monkeypatch):
    store("S1-1", "S2-1")

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(httpx.Client, "send", interrupt)
    result = invoke(fake, "--concurrency", "1")
    assert result.exit_code == 130
    assert f"--run-id {run_folder().name}" in result.output
