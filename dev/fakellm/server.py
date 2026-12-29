"""Scripted OpenAI-compatible model server for tests. It also serves stub tool endpoints.

The reply depends on the request alone. The last user message starts with a tag such as
`[S3:run-id]`. The tag names the scenario, and the number of assistant rounds after that user
message selects the reply. n8n splits parallel tool calls of one round into several assistant
messages, so messages whose tool call ids share a round count once. The model name `contrarian`
gives the same replies except for the steps in `scenarios/contrarian.yaml`.
"""

import argparse
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import yaml

MODELS = ["fake-1", "contrarian"]
SHOP = Path(__file__).parent / "shop.json"  # written by dev/tickets.py
TAG = re.compile(r"\[(\w+):([\w.-]+)\]")


class Unscripted(Exception):
    """The request matches no scripted reply."""


def _text(message: dict) -> str:
    content = message.get("content") or ""
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content)
    return content


def _round(message: dict, position: int) -> str | int:
    """Identify the round of an assistant message. Ids look like call_<run-id>_<round>_<k>."""
    calls = message.get("tool_calls")
    return calls[0]["id"].rpartition("_")[0] if calls else position


def locate(messages: list[dict]) -> tuple[str, str, int]:
    """Return scenario name, run id and call number for a request."""
    users = [i for i, m in enumerate(messages) if m["role"] == "user"]
    match = TAG.match(_text(messages[users[-1]])) if users else None
    if not match:
        raise Unscripted("the last user message has no [scenario:run-id] tag")
    rounds = {
        _round(message, i)
        for i, message in enumerate(messages)
        if i > users[-1] and message["role"] == "assistant"
    }
    return match[1].lower(), match[2], len(rounds)


def build_reply(body: dict, scenarios: Path) -> dict:
    name, run_id, call = locate(body["messages"])
    path = scenarios / f"{name}.yaml"
    if not path.is_file():
        raise Unscripted(f"unknown scenario {name}")
    replies = yaml.safe_load(path.read_text(encoding="utf-8"))["replies"]
    if call >= len(replies):
        raise Unscripted(f"scenario {name} has no reply for call {call}")
    reply = replies[call]
    if body.get("model") == "contrarian":
        # A run id such as S2-1-1798555853 starts with the scenario and the run number.
        step = f"{'-'.join(run_id.split('-')[:2])}/{call}"
        text = (scenarios / "contrarian.yaml").read_text(encoding="utf-8")
        reply = yaml.safe_load(text)["changes"].get(step, reply)

    message = {"role": "assistant", "content": reply.get("content")}
    if "tool_calls" in reply:
        message["tool_calls"] = [
            {
                "id": f"call_{run_id}_{call}_{k}",
                "type": "function",
                "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])},
            }
            for k, c in enumerate(reply["tool_calls"])
        ]
    prompt_tokens = len(json.dumps(body["messages"]).split())
    completion_tokens = len(json.dumps(message).split())
    return {
        "id": f"chatcmpl-{run_id}-{call}",
        "object": "chat.completion",
        "created": 0,
        "model": body.get("model"),
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "tool_calls" if "tool_calls" in reply else "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def stream_chunks(reply: dict) -> list[dict]:
    """Cut a reply into the chunks of a streamed answer. The last one has the usage."""
    choice, message = reply["choices"][0], reply["choices"][0]["message"]
    words = re.findall(r"\S*\s*", message["content"] or "")
    deltas = [{"role": "assistant", "content": ""}, *({"content": w} for w in words if w)]
    for index, call in enumerate(message.get("tool_calls", [])):
        deltas.append({"tool_calls": [{"index": index, **call}]})
    base = {k: reply[k] for k in ("id", "created", "model")} | {"object": "chat.completion.chunk"}
    chunks = [
        {**base, "choices": [{"index": 0, "delta": d, "finish_reason": None}]} for d in deltas
    ]
    end = {"index": 0, "delta": {}, "finish_reason": choice["finish_reason"]}
    return [*chunks, {**base, "choices": [end]}, {**base, "choices": [], "usage": reply["usage"]}]


def log_request(body: dict, wire: Path) -> None:
    try:
        _, run_id, call = locate(body["messages"])
    except Unscripted:
        return
    target = wire / run_id / f"{call}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        if self.path == "/v1/models":
            data = [{"id": m, "object": "model", "owned_by": "fakellm"} for m in MODELS]
            self._send(200, {"object": "list", "data": data})
        elif match := re.fullmatch(r"/stub/orders/(\w+)", self.path):
            self._send(200, {"id": match[1], "status": "shipped", "total": 42.5})
        elif match := re.fullmatch(r"/shop/(orders|customers)/([^/]+)", self.path):
            records = json.loads(SHOP.read_text(encoding="utf-8"))[match[1]]
            self._send(200, records.get(unquote(match[2]), {"error": "not found"}))
        elif self.path == "/stub/fail":
            self._send(500, {"error": "stub failure"})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path in ("/shop/refunds", "/shop/escalations"):
            self._send(200, {"status": "accepted", **body})
            return
        if self.path != "/v1/chat/completions":
            self._send(404, {"error": {"message": "not found"}})
            return
        log_request(body, self.server.wire)
        try:
            reply = build_reply(body, self.server.scenarios)
        except Unscripted as error:
            self._send(400, {"error": {"message": str(error), "type": "invalid_request_error"}})
            return
        if body.get("stream"):
            events = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in stream_chunks(reply))
            self._send_raw(200, "text/event-stream", f"{events}data: [DONE]\n\n".encode())
        else:
            self._send(200, reply)

    def _send(self, status: int, payload: dict) -> None:
        self._send_raw(status, "application/json", json.dumps(payload).encode())

    def _send_raw(self, status: int, content_type: str, raw: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args) -> None:
        pass


def make_server(host: str, port: int, scenarios: Path, wire: Path) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), Handler)
    server.scenarios, server.wire = scenarios, wire
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--scenarios", type=Path, default=Path(__file__).parent / "scenarios")
    parser.add_argument("--wire", type=Path, required=True)
    args = parser.parse_args()
    make_server("0.0.0.0", args.port, args.scenarios, args.wire).serve_forever()
