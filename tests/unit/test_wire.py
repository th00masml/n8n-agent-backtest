"""One hand-written request for each of S1 to S4, checked against what n8n really sent."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from n8n_agent_backtest.schema import Message, Step, ToolCall, ToolSpec, Trajectory
from n8n_agent_backtest.wire import build_request, canonicalize

FIXTURES = Path(__file__).parents[1] / "fixtures" / "n8n-3.7.6" / "v3-basic"
DRAFT_7 = "http://json-schema.org/draft-07/schema#"

LABEL_SCHEMA = {
    "type": "object",
    "properties": {
        "order_id": {"type": "string", "description": "Order number"},
        "status": {"type": "string"},
    },
    "required": ["order_id", "status"],
    "additionalProperties": False,
    "$schema": DRAFT_7,
}
LOOKUP_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "description": "Record path, for example orders/1042"}
    },
    "required": ["path"],
    "additionalProperties": False,
    "$schema": DRAFT_7,
}
CALCULATOR_SCHEMA = {
    "type": "object",
    "properties": {"input": {"type": "string"}},
    "additionalProperties": False,
    "$schema": DRAFT_7,
}
CALCULATOR_TEXT = (
    "Useful for getting the result of a math expression. The input to this tool should be a "
    "valid mathematical expression that could be executed by a simple calculator."
)


def spec(name, node_name, description, parameters):
    return ToolSpec(
        name=name,
        node_name=node_name,
        description=description,
        parameters=parameters,
        provenance="declared",
    )


TOOLS = [
    spec("Order_label", "Order label", "Builds the printed label of an order.", LABEL_SCHEMA),
    spec(
        "Look_up_order", "Look up order", "Reads one record from the order system.", LOOKUP_SCHEMA
    ),
    spec("Calculator", "Calculator", CALCULATOR_TEXT, CALCULATOR_SCHEMA),
]
WIRE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": t.name,
            "description": t.description,
            "parameters": t.parameters,
            "strict": False,
        },
    }
    for t in TOOLS
]

SYSTEM = (
    "You are the order assistant of Test Shop.\n"
    "Use the tools for order data. Answer in one sentence."
)
ORDER = '[{"id":"1042","status":"shipped","total":42.5}]'


def call(id, name, arguments):
    return Message(role="assistant", tool_calls=[ToolCall(id=id, name=name, arguments=arguments)])


def wire_call(id, name, arguments):
    function = {"name": name, "arguments": arguments}
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"id": id, "type": "function", "function": function}],
    }


def result(id, content):
    return Message(role="tool", content=content, tool_call_id=id)


def wire_result(id, content):
    return {"role": "tool", "content": content, "tool_call_id": id}


# scenario: (user text, messages after it, the same messages as JSON). {r} is the run id.
CASES = {
    "S1": ("Which channels can I use to contact support?", [], []),
    "S2": (
        "What is the status of order 1042?",
        [call("call_{r}_0_0", "Look_up_order", {"path": "orders/1042"})]
        + [result("call_{r}_0_0", ORDER)],
        [wire_call("call_{r}_0_0", "Look_up_order", '{"path":"orders/1042"}')]
        + [wire_result("call_{r}_0_0", ORDER)],
    ),
    "S3": (
        "Look up order 1042, then give me its label.",
        [
            call("call_{r}_0_0", "Look_up_order", {"path": "orders/1042"}),
            result("call_{r}_0_0", ORDER),
            call("call_{r}_1_0", "Order_label", {"order_id": "1042", "status": "shipped"}),
            result("call_{r}_1_0", '[{"response":"#1042 SHIPPED"}]'),
        ],
        [
            wire_call("call_{r}_0_0", "Look_up_order", '{"path":"orders/1042"}'),
            wire_result("call_{r}_0_0", ORDER),
            wire_call("call_{r}_1_0", "Order_label", '{"order_id":"1042","status":"shipped"}'),
            wire_result("call_{r}_1_0", '[{"response":"#1042 SHIPPED"}]'),
        ],
    ),
    # One round with two parallel calls. n8n sends them back as two pairs.
    "S4": (
        "Check order 1042 and tell me what 42.5 times 2 is.",
        [
            call("call_{r}_0_0", "Look_up_order", {"path": "orders/1042"}),
            result("call_{r}_0_0", ORDER),
            call("call_{r}_0_1", "Calculator", {"input": "42.5 * 2"}),
            result("call_{r}_0_1", '[{"response":"85"}]'),
        ],
        [
            wire_call("call_{r}_0_0", "Look_up_order", '{"path":"orders/1042"}'),
            wire_result("call_{r}_0_0", ORDER),
            wire_call("call_{r}_0_1", "Calculator", '{"input":"42.5 * 2"}'),
            wire_result("call_{r}_0_1", '[{"response":"85"}]'),
        ],
    ),
}


def fill(value, run_id):
    """Put the run id into every {r}."""
    text = value.model_dump_json() if isinstance(value, Message) else json.dumps(value)
    text = text.replace("{r}", run_id)
    return Message.model_validate_json(text) if isinstance(value, Message) else json.loads(text)


def case(scenario):
    """Return the step, the hand-written request and the logged request of the last call."""
    logged = json.loads(max((FIXTURES / f"{scenario}-1" / "wire").iterdir()).read_text("utf-8"))
    run_id = logged["messages"][1]["content"].split("]")[0].split(":")[1]
    text, messages, wire_messages = CASES[scenario]
    user = f"[{scenario}:{run_id}] {text}"
    context = [Message(role="system", content=SYSTEM), Message(role="user", content=user)]
    step = Step(
        index=0,
        context=context + [fill(m, run_id) for m in messages],
        expected=Message(role="assistant", content="not part of the request"),
    )
    request = {
        "model": "candidate",
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": user},
            *[fill(m, run_id) for m in wire_messages],
        ],
        "tools": WIRE_TOOLS,
    }
    return step, request, logged


@pytest.mark.parametrize("scenario", CASES)
def test_build_request_gives_the_hand_written_request(scenario):
    step, request, _ = case(scenario)
    assert build_request(step, TOOLS, "candidate") == request


@pytest.mark.parametrize("scenario", CASES)
def test_hand_written_request_equals_what_n8n_sent(scenario):
    _, request, logged = case(scenario)
    assert canonicalize(request) == canonicalize(logged)


def test_step_without_tools_has_no_tools_key():
    step, _, _ = case("S1")
    assert "tools" not in build_request(step, [], "m")


def test_tool_choice_and_overrides_reach_the_body():
    step, _, _ = case("S1")
    step.tool_choice = "required"
    body = build_request(step, TOOLS, "m", {"temperature": 0})
    assert body["tool_choice"] == "required"
    assert body["temperature"] == 0


def test_arguments_keep_characters_as_n8n_sends_them():
    step = Step(
        index=0,
        context=[call("c", "t", {"q": "za\u017c\u00f3\u0142\u0107", "n": [1, 2]})],
        expected=Message(role="assistant"),
    )
    message = build_request(step, [], "m")["messages"][0]
    arguments = message["tool_calls"][0]["function"]["arguments"]
    assert arguments == '{"q":"za\u017c\u00f3\u0142\u0107","n":[1,2]}'


def body(**changes):
    base = {"messages": [wire_call("c", "t", '{"a": 1, "b": 2}')], "tools": WIRE_TOOLS}
    return {**base, **changes}


@pytest.mark.parametrize(
    "same",
    [
        body(model="x", stream=True, temperature=0.3, top_p=1, seed=5),
        body(stream=True, stream_options={"include_usage": True}),
        body(messages=[wire_call("c", "t", '{"b":2,"a":1}')]),
        body(messages=[{**wire_call("c", "t", '{"a":1,"b":2}'), "content": []}]),
        body(messages=[{**wire_call("c", "t", '{"a":1,"b":2}'), "content": ""}]),
    ],
)
def test_canonicalize_ignores(same):
    assert canonicalize(same) == canonicalize(body())


@pytest.mark.parametrize(
    "different",
    [
        body(messages=[wire_call("other", "t", '{"a": 1, "b": 2}')]),
        body(messages=[wire_call("c", "t", '{"a": 1, "b": 3}')]),
        body(messages=[{**wire_call("c", "t", '{"a":1,"b":2}'), "content": "text"}]),
        body(tools=WIRE_TOOLS[::-1]),
        body(tool_choice="required"),
        body(parallel_tool_calls=False),
        body(max_tokens=10),
    ],
)
def test_canonicalize_keeps(different):
    assert canonicalize(different) != canonicalize(body())


def test_developer_is_the_system_role_of_reasoning_models():
    system = body(messages=[{"role": "system", "content": "a"}])
    developer = body(messages=[{"role": "developer", "content": "a"}])
    assert canonicalize(system) == canonicalize(developer)


def test_canonicalize_keeps_arguments_that_are_not_json_and_leaves_its_input_alone():
    broken = body(messages=[wire_call("c", "t", '{"a": ')])
    before = json.dumps(broken)
    function = canonicalize(broken)["messages"][0]["tool_calls"][0]["function"]
    assert function["arguments"] == '{"a": '
    assert json.dumps(broken) == before


def test_canonical_form_has_sorted_keys():
    text = json.dumps(canonicalize(body()))
    assert text == json.dumps(json.loads(text), sort_keys=True)


def test_trajectory_survives_a_json_round_trip():
    step, _, _ = case("S4")
    trajectory = Trajectory(
        execution_id="16",
        workflow_id="w1",
        workflow_version_id=None,
        agent_node="AI Agent",
        agent_type_version=3.1,
        recorded_model="fake-1",
        mode="webhook",
        started_at=datetime(2026, 12, 29, tzinfo=UTC),
        tools=TOOLS,
        steps=[step],
        fidelity="exact",
    )
    assert trajectory.schema_version == 1
    assert Trajectory.model_validate_json(trajectory.model_dump_json()) == trajectory
