import json
import re
import threading
from pathlib import Path

import demo
import httpx
import pytest
import tickets
import yaml
from fakellm.server import make_server

DEV = Path(__file__).parents[2] / "dev"
TOOLS = {"lookup_order", "lookup_customer", "refund_order", "escalate"}


def load(name):
    return json.loads((DEV / name).read_text(encoding="utf-8"))


def workflow():
    return load("workflows/support_triage.json")


def test_stored_files_are_what_the_script_builds():
    made, shop = tickets.build()
    assert (load("tickets.json"), load("fakellm/shop.json")) == (made, shop)


def test_sixty_different_tickets():
    made, _ = tickets.build()
    assert len({t["id"] for t in made}) == len({t["message"] for t in made}) == 60


def test_every_order_number_in_a_ticket_is_known_except_in_its_own_template():
    made, shop = tickets.build()
    for ticket in made:
        for number in re.findall(r"\b\d{4}\b(?!@)", ticket["message"]):
            assert (number in shop["orders"]) != ticket["id"].startswith("unknown_order")


def test_workflow_has_the_four_tools_and_the_day_of_the_tickets():
    data = workflow()
    assert {n for n, out in data["connections"].items() if "ai_tool" in out} == TOOLS
    agent = next(n for n in data["nodes"] if n["name"] == "AI Agent")
    assert tickets.TODAY.isoformat() in agent["parameters"]["options"]["systemMessage"]


def test_demo_scenario_calls_every_tool():
    text = (DEV / "fakellm" / "scenarios" / "d1.yaml").read_text(encoding="utf-8")
    replies = yaml.safe_load(text)["replies"]
    assert {c["name"] for r in replies for c in r.get("tool_calls", [])} == TOOLS


@pytest.fixture(scope="module")
def shop(tmp_path_factory):
    server = make_server(
        "127.0.0.1", 0, DEV / "fakellm" / "scenarios", tmp_path_factory.mktemp("w")
    )
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}/shop") as client:
        yield client
    server.shutdown()
    server.server_close()


def test_shop_finds_orders_and_customers(shop):
    order = next(iter(load("fakellm/shop.json")["orders"].values()))
    assert shop.get(f"/orders/{order['order_id']}").json() == order
    customer = shop.get(f"/customers/{order['customer_email']}").json()
    assert customer["orders"] == [order["order_id"]]
    escaped = order["customer_email"].replace("@", "%40")
    assert shop.get(f"/customers/{escaped}").json() == customer


def test_shop_answers_unknown_records_without_an_http_error(shop):
    # An HTTP error would end up in the agent as an n8n error text.
    for path in ("/orders/1", "/customers/nobody@example.com"):
        response = shop.get(path)
        assert (response.status_code, response.json()) == (200, {"error": "not found"})


def test_shop_accepts_refunds_and_escalations(shop):
    refund = {"order_id": "1234", "amount": 5, "reason": "damaged"}
    assert shop.post("/refunds", json=refund).json() == {"status": "accepted", **refund}
    case = {"order_id": "1234", "team": "legal"}
    assert shop.post("/escalations", json=case).json() == {"status": "accepted", **case}


@pytest.mark.parametrize(
    ("key", "part"),
    [
        ("", "empty"),
        ("\x16", "right mouse button"),
        ("sk-ant-api03-abc\x16", "right mouse button"),
        ("sk-proj-abc", "sk-ant-"),
    ],
)
def test_a_key_that_cannot_work_is_named_before_any_request(key, part):
    problem = demo.key_problem(key)
    assert part in problem
    assert not key or key not in problem


@pytest.mark.parametrize(("status", "ok"), [(200, True), (401, False)])
def test_the_key_is_checked_with_a_free_request(respx_mock, status, ok):
    answer = httpx.Response(status, json={"error": {"message": "Invalid Anthropic API Key"}})
    route = respx_mock.get("https://api.anthropic.com/v1/models").mock(return_value=answer)
    problem = demo.key_problem("sk-ant-api03-abc")
    assert route.calls.last.request.headers["x-api-key"] == "sk-ant-api03-abc"
    assert (problem is None) == ok
    assert ok or "401" in problem and "Invalid Anthropic API Key" in problem
