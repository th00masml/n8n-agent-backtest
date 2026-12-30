"""The local page. The tests talk to its server over HTTP, as the browser does."""

import json
import re
import threading
import time
from functools import partial

import httpx
import pytest
import respx
from test_replay import BASIC, RUNS, fake, results, run_folder  # noqa: F401
from test_run import recorded
from test_snapshot import FakeN8n
from typer.testing import CliRunner

from n8n_agent_backtest import ui
from n8n_agent_backtest.cli import app

API = "https://n8n.test/api/v1"
# The default of 5 seconds is short for a busy computer.
get = partial(httpx.get, timeout=60)
AGENT = {"type": "@n8n/n8n-nodes-langchain.agent"}
WORKFLOWS = [
    {"id": "w1", "name": "Support triage", "nodes": [AGENT]},
    {"id": "w2", "name": "Invoice import", "nodes": [{"type": "n8n-nodes-base.webhook"}]},
]


class Page:
    """Does what the script of the page does."""

    def __init__(self, server):
        self.server, self.url = server, f"http://127.0.0.1:{server.server_port}"
        self.http = httpx.Client(base_url=self.url, headers={"X-Token": server.token}, timeout=60)

    def post(self, path, **body):
        return self.http.post(f"/api/{path}", json=body)

    def ok(self, path, **body):
        response = self.post(path, **body)
        assert response.status_code == 200, response.text
        return response.json()

    def error(self, path, **body):
        response = self.post(path, **body)
        assert response.status_code == 400, response.text
        return response.json()["error"]

    def wait(self):
        end = time.monotonic() + 60
        while time.monotonic() < end:
            status = self.ok("status")
            if status["state"] != "running":
                return status
            time.sleep(0.02)
        raise AssertionError("the run does not end")

    def loaded(self, limit=50):
        self.ok("connect", url="https://n8n.test", key="n8n-secret")
        return self.ok("load", workflow="w1", limit=limit)


@pytest.fixture
def page(fake):  # noqa: F811
    with respx.mock(assert_all_called=False) as router:
        router.route(host="127.0.0.1").pass_through()
        router.route(host="localhost").pass_through()
        source = FakeN8n([recorded(name) for name in BASIC])
        router.get(f"{API}/executions").mock(side_effect=source.listing)
        workflows = router.get(f"{API}/workflows").respond(json={"data": WORKFLOWS})
        server = ui.make_server(0)
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        page = Page(server)
        page.fake, page.n8n, page.workflows = fake, source, workflows
        yield page
        server.session.close()
        server.shutdown()
        server.server_close()


def change(page, **other):
    return {
        "model": "contrarian",
        "base_url": page.fake.url,
        "key": "model-secret",
        "repeats": 1,
        "prompt": None,
        "baseline": None,
        "include_approx": False,
        "prices": None,
        "confirmed": False,
        **other,
    }


# Who may talk to the server


def test_page_and_script_are_served_with_a_strict_policy(page):
    for path, kind in (("/", "text/html"), ("/app.js", "text/javascript")):
        answer = get(page.url + path)
        assert answer.status_code == 200 and answer.headers["content-type"].startswith(kind)
        assert "default-src 'none'" in answer.headers["content-security-policy"]
        assert page.server.token not in answer.text


def test_api_needs_the_token(page):
    for headers in ({}, {"X-Token": "wrong"}):
        assert (
            httpx.post(f"{page.url}/api/status", json={}, headers=headers, timeout=60).status_code
            == 403
        )


def test_other_host_names_are_refused(page):
    # A web site can point its own name at 127.0.0.1.
    for path in ("/", "/app.js"):
        assert get(page.url + path, headers={"Host": "evil.test"}).status_code == 403
    assert page.http.post("/api/status", json={}, headers={"Host": "evil.test"}).status_code == 403


def test_server_listens_on_this_computer_only(page):
    assert page.server.server_address[0] == "127.0.0.1"


def test_unknown_paths_and_broken_bodies(page):
    assert page.http.get("/other").status_code == 404
    assert page.post("other").status_code == 404
    assert page.http.post("/api/connect", content=b"{").status_code == 400
    assert page.http.post("/api/connect", content=b"[]").status_code == 400
    assert "url" in page.error("connect")


# Connect


def test_connect_lists_the_workflows(page):
    answer = page.ok("connect", url="https://n8n.test", key=" n8n-secret\n")
    assert answer["workflows"] == [
        {"id": "w1", "name": "Support triage", "agent": True},
        {"id": "w2", "name": "Invoice import", "agent": False},
    ]
    assert page.workflows.calls[0].request.headers["X-N8N-API-KEY"] == "n8n-secret"


def test_connect_reads_all_pages(page):
    page.workflows.side_effect = [
        httpx.Response(200, json={"data": WORKFLOWS[:1], "nextCursor": "c"}),
        httpx.Response(200, json={"data": WORKFLOWS[1:], "nextCursor": None}),
    ]
    assert len(page.ok("connect", url="https://n8n.test", key="k")["workflows"]) == 2


def test_key_without_the_workflow_scope_still_works(page):
    page.workflows.respond(403, json={"message": "Forbidden"})
    assert page.ok("connect", url="https://n8n.test", key="k") == {"workflows": None}
    assert page.ok("load", workflow="w1", limit=5)["exact"] == 5


@pytest.mark.parametrize(
    "url, key, words",
    [
        ("https://n8n.test", " ", "key is missing"),
        ("n8n.test", "k", "full URL"),
        ("https://n8n.test", "kęy", "characters"),
    ],
)
def test_connect_explains_mistakes(page, url, key, words):
    assert words in page.error("connect", url=url, key=key)


def test_connect_explains_a_refused_key(page):
    page.workflows.respond(401, json={"message": "unauthorized"})
    assert "refused the key" in page.error("connect", url="https://n8n.test", key="k")
    page.workflows.side_effect = httpx.ConnectError("no route")
    assert "no route" in page.error("connect", url="https://n8n.test", key="k")


# Choose


def test_load_counts_what_can_be_replayed(page):
    answer = page.loaded()
    assert (answer["exact"], answer["approx"], answer["skipped"]) == (15, 0, {})
    assert answer["recorded_models"] == ["fake-1"]


def test_load_uses_the_newest_executions_only(page):
    page.loaded()
    assert page.loaded(limit=4)["exact"] == 4
    newest = sorted((e["id"] for e in page.n8n.executions), key=int)[-4:]
    page.ok("start", **change(page))
    page.wait()
    assert {r["execution_id"] for r in results()} == set(newest)


def test_load_before_connect_and_wrong_values(page):
    assert "Connect" in page.error("load", workflow="w1", limit=5)
    page.ok("connect", url="https://n8n.test", key="k")
    assert "workflow id" in page.error("load", workflow="../x", limit=5)
    assert "limit" in page.error("load", workflow="w1", limit=0)


def test_load_names_the_skipped_executions(page):
    page.n8n.executions = [{"id": "1", "status": "success", "data": {}}]
    answer = page.loaded()
    assert (answer["exact"], answer["skipped"]) == (0, {"missing_run_data": 1})
    assert "Nothing" in page.error("plan", **change(page))


# Change


def test_plan_counts_requests_and_sends_nothing(page):
    page.loaded()
    base = {"model": "fake-1", "base_url": page.fake.url, "key": ""}
    plan = page.ok("plan", **change(page, repeats=3, baseline=base))
    assert (plan["steps"], plan["requests"], plan["cost"]) == (30, 180, None)
    assert plan["hosts"] == [page.fake.url.split("/")[2]]
    assert plan["needs_confirmation"] is False
    assert page.fake.requests == [] and not RUNS.exists()


def test_plan_estimates_the_cost_from_the_recorded_tokens(page):
    page.loaded()
    prices = {"contrarian": {"input": 1, "output": 2}, "fake-1": {"input": 10, "output": 20}}
    one = page.ok("plan", **change(page, prices=prices))["cost"]
    base = {"model": "fake-1", "base_url": page.fake.url, "key": ""}
    assert one > 0
    assert page.ok("plan", **change(page, prices=prices, baseline=base))["cost"] == pytest.approx(
        11 * one
    )
    del prices["fake-1"]
    assert page.ok("plan", **change(page, prices=prices, baseline=base))["cost"] is None


@pytest.mark.parametrize(
    "other, words",
    [
        ({"model": " "}, "model"),
        ({"base_url": "localhost"}, "full URL"),
        ({"base_url": "https://user:pw@host/v1"}, "address only"),
        ({"prompt": "  "}, "prompt is empty"),
        ({"repeats": 0}, "repeats"),
        ({"key": "a\nb"}, "characters"),
        ({"prices": {"contrarian": {"input": -1, "output": 1}}}, "price"),
    ],
)
def test_plan_explains_mistakes(page, other, words):
    page.loaded()
    assert words in page.error("plan", **change(page, **other))


def test_many_requests_need_a_confirmation(page):
    page.loaded()
    many = change(page, repeats=17)
    assert page.ok("plan", **many)["needs_confirmation"] is True
    assert "510" in page.error("start", **many)
    assert page.fake.requests == [] and not RUNS.exists()


# Result


def test_result_has_the_numbers_of_the_command(page):
    page.loaded()
    base = {"model": "fake-1", "base_url": page.fake.url, "key": ""}
    page.ok("start", **change(page, baseline=base))
    status = page.wait()
    assert (status["state"], status["done"], status["total"]) == ("done", 60, 60)
    result = status["result"]
    data = json.loads((run_folder() / "report.json").read_text("utf-8"))
    count = data["grades"]["exact"]["candidate"]["metrics"]["step_agreement"]["count"]
    assert (result["changed"], result["answers"]) == (7, 30) and count == 23
    (grade,) = result["grades"]
    assert grade["candidate"]["agreement"].startswith("23 of 30 (76.7%, 95% interval")
    assert grade["baseline"]["agreement"].startswith("30 of 30 (100.0%")
    assert sum(group["count"] for group in result["groups"]) == 7
    case = result["groups"][0]["cases"][0]
    assert case["execution_id"] and case["recorded"] and case["answer"]


def test_groups_name_the_change(page):
    title = ui.group_title
    assert title([], ["refund"]) == "Called refund where the record answered"
    assert title(["refund"], []) == "Answered where the record called refund"
    assert title(["a"], ["b", "c"]) == "Called b, c where the record called a"
    assert title(["a"], ["a"]) == "Called a with other arguments"
    assert title([], []) == "Another form of the final answer"


def test_prompt_is_sent_and_stored(page):
    page.loaded(limit=1)
    page.ok("start", **change(page, model="fake-1", prompt="Be brief."))
    page.wait()
    assert page.fake.requests[0][0]["messages"][0]["content"] == "Be brief."
    config = json.loads((run_folder() / "config.json").read_text("utf-8"))
    assert config["system_prompt"] == "Be brief."


def test_keys_go_to_their_server_and_never_to_a_file(page, tmp_path):
    page.loaded(limit=1)
    page.ok("start", **change(page))
    page.wait()
    assert page.fake.requests[0][1]["Authorization"] == "Bearer model-secret"
    for path in (tmp_path / ".backtest").rglob("*"):
        if path.is_file():
            text = path.read_bytes()
            assert b"model-secret" not in text and b"n8n-secret" not in text, path


def test_baseline_gets_the_same_key_only_at_the_same_address(page):
    page.loaded(limit=1)
    other = page.fake.url.replace("127.0.0.1", "localhost")
    for url, key, sent in (
        (page.fake.url, "", "Bearer model-secret"),
        (other, "", None),
        (other, "second", "Bearer second"),
    ):
        page.fake.requests.clear()
        base = {"model": "fake-1", "base_url": url, "key": key}
        page.ok("start", **change(page, baseline=base))
        page.wait()
        found = {body["model"]: h.get("Authorization") for body, h in page.fake.requests}
        assert found == {"contrarian": "Bearer model-secret", "fake-1": sent}


def test_report_opens_with_the_token_only(page):
    page.loaded(limit=1)
    page.ok("start", **change(page))
    run_id = page.wait()["run_id"]
    path = f"{page.url}/report/{run_id}"
    assert get(path).status_code == 403
    answer = get(path, params={"token": page.server.token})
    assert answer.text == (run_folder() / "report.html").read_text("utf-8")
    assert "script-src" not in answer.headers["content-security-policy"]
    wrong = get(f"{page.url}/report/..%2f..", params={"token": page.server.token})
    assert wrong.status_code == 404


def test_stop_and_continue(page):
    page.loaded()
    reached, go_on = threading.Event(), threading.Event()

    def slow(body, count):
        if count == 5:
            reached.set()
        if count >= 5:
            go_on.wait(30)

    page.fake.fault = slow
    page.ok("start", **change(page))
    assert reached.wait(30)
    assert "running" in page.error("start", **change(page))
    page.ok("stop")
    go_on.set()
    status = page.wait()
    assert status["state"] == "stopped" and 0 < status["done"] < 30
    page.ok("resume")
    status = page.wait()
    assert (status["state"], status["done"]) == ("done", 30)
    assert len(list(RUNS.iterdir())) == 1
    answered = [r for r in results() if r["error"] is None]
    assert len(answered) == 30


def test_refused_model_key_is_explained_and_can_be_corrected(page):
    page.loaded(limit=2)
    page.fake.fault = lambda body, count: (401, {"error": {"message": "bad key"}})
    page.ok("start", **change(page))
    status = page.wait()
    assert status["state"] == "failed" and "check the API key" in status["error"]
    assert "--run-id" not in status["error"]
    page.fake.fault = lambda body, count: None
    page.ok("start", **change(page))
    assert page.wait()["state"] == "done"


def test_failed_answers_are_named_and_asked_again(page):
    page.loaded(limit=2)
    page.fake.fault = lambda body, count: (400, {}) if count == 1 else None
    page.ok("start", **change(page))
    status = page.wait()
    assert status["state"] == "done" and status["failed"] == 1
    page.ok("resume")
    status = page.wait()
    assert status["state"] == "done" and status["failed"] == 0


def test_no_answer_at_all_is_a_failure(page):
    page.loaded(limit=1)
    page.fake.fault = lambda body, count: (400, {})
    page.ok("start", **change(page))
    status = page.wait()
    assert status["state"] == "failed" and "The last error: HTTP 400" in status["error"]


def test_stop_and_resume_without_a_run(page):
    assert page.ok("status") == {"state": "idle"}
    assert "no run" in page.error("stop") and "no run" in page.error("resume")


# The command


def test_command_prints_the_address_and_opens_the_browser(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    opened = []
    monkeypatch.setattr(ui.webbrowser, "open", opened.append)
    monkeypatch.setattr(
        ui.Server, "serve_forever", lambda self: (_ for _ in ()).throw(KeyboardInterrupt)
    )
    result = CliRunner().invoke(app, ["ui", "--port", "0"])
    assert result.exit_code == 0, result.output
    address = re.search(r"http://127\.0\.0\.1:\d+/#[\w-]{20,}", result.output)[0]
    assert opened == [address] and str(tmp_path) in result.output
    assert CliRunner().invoke(app, ["ui", "--port", "0", "--no-browser"]).exit_code == 0
    assert len(opened) == 1


def test_port_in_use_is_an_error(page):
    result = CliRunner().invoke(app, ["ui", "--no-browser", "--port", str(page.server.server_port)])
    assert result.exit_code == 2 and "--port" in result.output


def test_page_and_script_agree():
    html, script = ui.read_asset("page.html"), ui.read_asset("app.js")
    ids = set(re.findall(r'\bid="([\w-]+)"', html))
    assert set(re.findall(r'\$\("([\w-]+)"\)', script)) <= ids
    assert set(re.findall(r'for="([\w-]+)"', html)) <= ids
    assert "innerHTML" not in script  # texts of models and workflows go in as text only
    assert not re.search(r"https?://(?!api\.|localhost)", html + script)
