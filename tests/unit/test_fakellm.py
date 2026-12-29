import json
import threading

import httpx
import pytest
from fakellm.server import make_server

SCENARIO = """
replies:
  - tool_calls:
      - {name: Lookup_order, arguments: {path: orders/1042}}
      - {name: Calculator, arguments: {input: "2+2"}}
  - content: "Done."
"""


@pytest.fixture(scope="module")
def fake(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("fakellm")
    scenarios = tmp_path / "scenarios"
    scenarios.mkdir()
    (scenarios / "s4.yaml").write_text(SCENARIO, encoding="utf-8")
    server = make_server("127.0.0.1", 0, scenarios, tmp_path / "wire")
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}") as client:
        yield client, tmp_path / "wire"
    server.shutdown()
    server.server_close()


def ask(client, messages):
    return client.post("/v1/chat/completions", json={"model": "fake-1", "messages": messages})


USER = {"role": "user", "content": "[S4:run-7] Check order 1042"}
ASSISTANT = {"role": "assistant", "content": "", "tool_calls": []}


def test_first_call_returns_scripted_tool_calls(fake):
    client, _ = fake
    body = ask(client, [{"role": "system", "content": "x"}, USER]).json()
    choice = body["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    calls = choice["message"]["tool_calls"]
    assert [c["function"]["name"] for c in calls] == ["Lookup_order", "Calculator"]
    assert json.loads(calls[0]["function"]["arguments"]) == {"path": "orders/1042"}
    assert calls[0]["id"] != calls[1]["id"]
    assert body["model"] == "fake-1"
    assert body["usage"]["total_tokens"] > 0


def test_assistant_message_count_selects_the_reply(fake):
    client, _ = fake
    choice = ask(client, [USER, ASSISTANT]).json()["choices"][0]
    assert choice["finish_reason"] == "stop"
    assert choice["message"]["content"] == "Done."


def test_parallel_calls_split_over_messages_count_as_one_round(fake):
    # n8n sends each parallel call of one turn back as its own assistant and tool pair.
    client, _ = fake
    message = ask(client, [USER]).json()["choices"][0]["message"]
    history = [USER]
    for call in message["tool_calls"]:
        history.append({"role": "assistant", "content": [], "tool_calls": [call]})
        history.append({"role": "tool", "content": "x", "tool_call_id": call["id"]})
    assert ask(client, history).json()["choices"][0]["message"]["content"] == "Done."


def test_only_the_current_turn_counts(fake):
    client, _ = fake
    old = [{"role": "user", "content": "[S1:old] hello"}, ASSISTANT]
    choice = ask(client, [*old, USER]).json()["choices"][0]
    assert choice["finish_reason"] == "tool_calls"


def test_request_bodies_are_logged_by_run_and_call(fake):
    client, wire = fake
    user = {"role": "user", "content": "[S4:log-test] hi"}
    ask(client, [user])
    ask(client, [user, ASSISTANT])
    assert sorted(p.name for p in (wire / "log-test").iterdir()) == ["0.json", "1.json"]
    assert json.loads((wire / "log-test" / "0.json").read_text("utf-8"))["messages"] == [user]


@pytest.mark.parametrize(
    "messages",
    [
        [{"role": "user", "content": "no tag"}],
        [{"role": "user", "content": "[S99:r] unknown scenario"}],
        [USER, ASSISTANT, ASSISTANT],
    ],
)
def test_unscripted_requests_get_400(fake, messages):
    client, _ = fake
    assert ask(client, messages).status_code == 400


def test_models_and_stub_tools(fake):
    client, _ = fake
    assert client.get("/v1/models").json()["data"][0]["id"] == "fake-1"
    order = client.get("/stub/orders/1042").json()
    assert order["id"] == "1042"
    assert client.get("/stub/fail").status_code == 500
    assert client.get("/nope").status_code == 404


def test_streamed_reply_has_the_same_content(fake):
    client, _ = fake
    request = {"model": "fake-1", "stream": True, "stream_options": {"include_usage": True}}
    for history in ([USER], [USER, ASSISTANT]):
        plain = ask(client, history).json()
        response = client.post("/v1/chat/completions", json={**request, "messages": history})
        assert response.headers["content-type"] == "text/event-stream"
        lines = [line.removeprefix("data: ") for line in response.text.split("\n\n") if line]
        assert lines.pop() == "[DONE]"
        chunks = [json.loads(line) for line in lines]
        assert chunks.pop()["usage"] == plain["usage"]
        deltas = [c["choices"][0]["delta"] for c in chunks]
        expected = plain["choices"][0]
        assert "".join(d.get("content") or "" for d in deltas) == (
            expected["message"]["content"] or ""
        )
        calls = [c for d in deltas for c in d.get("tool_calls", [])]
        assert [c["function"] for c in calls] == [
            c["function"] for c in expected["message"].get("tool_calls", [])
        ]
        assert [c["index"] for c in calls] == list(range(len(calls)))
        assert chunks[-1]["choices"][0]["finish_reason"] == expected["finish_reason"]


def test_contrarian_model_changes_single_steps(fake):
    client, wire = fake
    changes = "changes:\n  S4-2/0:\n    content: No.\n"
    (wire.parent / "scenarios" / "contrarian.yaml").write_text(changes, encoding="utf-8")

    def answer(model, run_id):
        user = {"role": "user", "content": f"[S4:{run_id}] hi"}
        body = {"model": model, "messages": [user]}
        return client.post("/v1/chat/completions", json=body).json()["choices"][0]

    assert answer("contrarian", "S4-2-1798555853")["message"]["content"] == "No."
    assert answer("contrarian", "S4-1-1798555853")["finish_reason"] == "tool_calls"
    assert answer("fake-1", "S4-2-1798555853")["finish_reason"] == "tool_calls"
