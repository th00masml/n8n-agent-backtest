import json
import os
import subprocess
import sys
from copy import deepcopy
from datetime import datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from n8n_agent_backtest.cli import app
from n8n_agent_backtest.extract import Skip, extract_trajectory
from n8n_agent_backtest.extract.prompt import js_json, split_head
from n8n_agent_backtest.extract.tools import Observation, tool_name

FIXTURES = Path(__file__).parents[1] / "fixtures" / "n8n-3.7.6"
LANGCHAIN = "@n8n/n8n-nodes-langchain."


def fixture(name, group="v3-basic"):
    return json.loads((FIXTURES / group / name / "execution.json").read_text("utf-8"))


def runs(execution, node):
    return execution["data"]["resultData"]["runData"][node]


def node(execution, name):
    return next(n for n in execution["workflowData"]["nodes"] if n["name"] == name)


def attach(execution, name, type, connection):
    execution["workflowData"]["nodes"].append(
        {"name": name, "type": LANGCHAIN + type, "typeVersion": 1, "parameters": {}}
    )
    link = {"node": "AI Agent", "type": connection, "index": 0}
    execution["workflowData"]["connections"][name] = {connection: [[link]]}


def reason(execution):
    with pytest.raises(Skip) as skip:
        extract_trajectory(execution)
    return skip.value.reason


# Metadata


def test_trajectory_metadata():
    execution = fixture("S3-1")
    t = extract_trajectory(execution)
    assert (t.execution_id, t.workflow_id) == (execution["id"], execution["workflowId"])
    assert t.workflow_version_id == execution["workflowVersionId"]
    assert (t.agent_node, t.agent_type_version) == ("AI Agent", 3.1)
    assert (t.recorded_model, t.mode) == ("fake-1", "webhook")
    assert t.started_at == datetime.fromisoformat(execution["startedAt"])
    usage = t.steps[0].usage
    assert (usage.input_tokens, usage.output_tokens, usage.estimated) == (33, 15, False)


def test_estimated_usage_is_marked():
    execution = fixture("S1-1")
    record = runs(execution, "OpenAI Chat Model")[0]["data"]["ai_languageModel"][0][0]["json"]
    record["tokenUsageEstimate"] = record.pop("tokenUsage")
    assert extract_trajectory(execution).steps[0].usage.estimated is True


def test_forced_tool_call_applies_to_the_first_step_only():
    t = extract_trajectory(fixture("S7-1", "v3-tools"))
    assert [s.tool_choice for s in t.steps] == ["required", None]


def test_parallel_calls_are_one_expected_message_and_two_context_pairs():
    t = extract_trajectory(fixture("S4-1"))
    assert [c.name for c in t.steps[0].expected.tool_calls] == ["Look_up_order", "Calculator"]
    assert [m.role for m in t.steps[1].context] == ["system", "user"] + ["assistant", "tool"] * 2


# Skips


def test_redacted():
    execution = fixture("S1-1")
    execution["data"]["redactionInfo"] = {"isRedacted": True}
    assert reason(execution) == "redacted"


def test_too_large():
    assert reason({**fixture("S1-1"), "dataTooLargeToDisplay": True, "data": {}}) == "too_large"


def test_no_agent():
    execution = fixture("S1-1")
    node(execution, "AI Agent")["type"] = "n8n-nodes-base.set"
    assert reason(execution) == "no_agent"


def test_several_input_items():
    execution = fixture("S1-1")
    items = runs(execution, "Webhook")[0]["data"]["main"][0]
    items.append(deepcopy(items[0]))
    assert reason(execution) == "multi_item"


def test_agent_that_ran_twice():
    execution = fixture("S1-1")
    runs(execution, "AI Agent").append(deepcopy(runs(execution, "AI Agent")[0]))
    assert reason(execution) == "multi_item"


def test_binary_input():
    execution = fixture("S1-1")
    runs(execution, "Webhook")[0]["data"]["main"][0][0]["binary"] = {"file": {}}
    assert reason(execution) == "binary_input"


def test_sub_agent():
    execution = fixture("S1-1")
    attach(execution, "Helper", "agentTool", "ai_tool")
    assert reason(execution) == "sub_agent"


def test_human_approval():
    execution = fixture("S1-1")
    execution["workflowData"]["nodes"].append(
        {"name": "Ask", "type": "n8n-nodes-base.slackHitlTool", "typeVersion": 1, "parameters": {}}
    )
    link = {"node": "AI Agent", "type": "ai_tool", "index": 0}
    execution["workflowData"]["connections"]["Ask"] = {"ai_tool": [[link]]}
    assert reason(execution) == "hitl"


def test_thinking_blocks():
    execution = fixture("S2-1")
    action = runs(execution, "AI Agent")[0]["metadata"]["subNodeExecutionData"]["actions"][0]
    action["action"]["metadata"]["anthropic"] = {"thinkingContent": "hm"}
    assert reason(execution) == "thinking_blocks"


def test_tool_node_with_several_tools_is_unsupported():
    execution = fixture("S1-1")
    attach(execution, "Server", "mcpClientTool", "ai_tool")
    assert reason(execution) == "unsupported_feature"


def test_missing_model_runs():
    execution = fixture("S1-1")
    del execution["data"]["resultData"]["runData"]["OpenAI Chat Model"]
    assert reason(execution) == "missing_run_data"


def test_tool_result_that_differs_from_the_recorded_prompt_is_never_used():
    execution = fixture("S3-1")
    runs(execution, "Order label")[0]["data"]["ai_tool"][0][0]["json"]["response"] = "edited"
    assert reason(execution) == "missing_run_data"


# Chat memory


def memory_records(execution):
    return [
        run["data"]["ai_memory"][0][0]["json"]["chatHistory"]
        for run in runs(execution, "Simple Memory")
    ]


def test_history_comes_before_the_user_text():
    context = extract_trajectory(fixture("S10-1", "v3-memory")).steps[0].context
    roles = ["system", "user", "assistant", "tool", "assistant", "user"]
    assert [m.role for m in context] == roles
    assert context[3].name == "Look_up_order"
    assert context[-1].content.endswith("And its label?")


def test_history_of_a_call_is_the_last_load_of_the_agent_before_it():
    execution = fixture("S10-1", "v3-memory")
    memory = runs(execution, "Simple Memory")
    first_call = runs(execution, "OpenAI Chat Model")[0]["executionIndex"]

    def load(index, source="AI Agent"):
        run = deepcopy(memory[0])
        run["executionIndex"], run["source"][0]["previousNode"] = index, source
        run["data"]["ai_memory"][0][0]["json"]["chatHistory"][0]["kwargs"]["content"] = "other"
        return run

    expected = extract_trajectory(execution)
    memory[:0] = [load(-1), load(first_call - 0.1, "Another agent")]
    memory.append(load(10_000))
    assert extract_trajectory(execution) == expected


def test_history_that_is_not_in_the_prompt_is_not_used():
    execution = fixture("S10-1", "v3-memory")
    for history in memory_records(execution):
        history[0]["kwargs"]["content"] = "edited"
    assert reason(execution) == "missing_run_data"


def test_orphans_that_n8n_drops_from_a_cut_history():
    execution = fixture("S10-1", "v3-memory")
    orphan = memory_records(execution)[0][2]
    for history in memory_records(execution):
        history.insert(0, deepcopy(orphan))
    context = extract_trajectory(execution).steps[0].context
    assert [m.role for m in context][:3] == ["system", "user", "assistant"]


def test_a_dropped_user_message_is_not_taken_for_an_orphan():
    execution = fixture("S10-1", "v3-memory")
    for history in memory_records(execution):
        history.insert(0, deepcopy(history[0]))
    assert reason(execution) == "missing_run_data"


def test_history_without_a_system_message():
    execution = fixture("S10-1", "v3-memory")
    del node(execution, "AI Agent")["parameters"]["options"]["systemMessage"]
    for run in runs(execution, "OpenAI Chat Model"):
        messages = run["inputOverride"]["ai_languageModel"][0][0]["json"]["messages"]
        messages[0] = messages[0][messages[0].index("Human: ") :]
    context = extract_trajectory(execution).steps[0].context
    assert [m.role for m in context] == ["user", "assistant", "tool", "assistant", "user"]


def test_system_message_of_the_history_is_not_the_text_of_the_agent():
    execution = fixture("S10-1", "v3-memory")
    assert all(s.own_system_text for s in extract_trajectory(execution).steps)
    del node(execution, "AI Agent")["parameters"]["options"]["systemMessage"]
    for history in memory_records(execution):
        summary = deepcopy(history[0])
        summary["id"][-1], summary["kwargs"]["content"] = "SystemMessage", "The customer is Anna."
        history.insert(0, summary)
    for run in runs(execution, "OpenAI Chat Model"):
        messages = run["inputOverride"]["ai_languageModel"][0][0]["json"]["messages"]
        start = messages[0].index("Human: ")
        messages[0] = "System: The customer is Anna.\n" + messages[0][start:]
    steps = extract_trajectory(execution).steps
    assert steps[0].context[0].content == "The customer is Anna."
    assert not any(s.own_system_text for s in steps)


def test_thinking_in_the_history():
    execution = fixture("S10-1", "v3-memory")
    for history in memory_records(execution):
        history[1]["kwargs"]["additional_kwargs"] = {"reasoning_content": "hm"}
    assert reason(execution) == "thinking_blocks"


def test_missing_memory_record():
    execution = fixture("S10-1", "v3-memory")
    del execution["data"]["resultData"]["runData"]["Simple Memory"]
    assert reason(execution) == "missing_run_data"


def test_other_memory_node_is_approx():
    execution = fixture("S10-1", "v3-memory")
    node(execution, "Simple Memory")["type"] = LANGCHAIN + "memoryPostgresChat"
    assert extract_trajectory(execution).fidelity == "approx"


# Agent 2.2 runs its tools inside the node


def test_parallel_calls_of_agent_2_are_one_message():
    context = extract_trajectory(fixture("S11-1", "v2-basic")).steps[2].context
    roles = ["system", "user", "assistant", "tool", "tool", "assistant", "tool"]
    assert [m.role for m in context] == roles
    assert [m.content for m in context[3:5]] == [
        '[{"id":"1042","status":"shipped","total":42.5}]',
        "85",
    ]


@pytest.mark.parametrize("version", [2, 2.1, 2.3])
def test_other_versions_of_agent_2_are_approx(version):
    execution = fixture("S2-1", "v2-basic")
    node(execution, "AI Agent")["typeVersion"] = version
    t = extract_trajectory(execution)
    assert t.fidelity == "approx"
    assert str(version) in t.fidelity_notes[0]


def test_agent_1_is_not_supported():
    execution = fixture("S2-1", "v2-basic")
    node(execution, "AI Agent")["typeVersion"] = 1.9
    assert reason(execution) == "unsupported_agent_version"


def edit_prompt(execution, number, old, new):
    record = runs(execution, "OpenAI Chat Model")[number]["inputOverride"]
    prompts = record["ai_languageModel"][0][0]["json"]["messages"]
    assert old in prompts[0]
    prompts[0] = prompts[0].replace(old, new, 1)


def test_result_that_looks_like_two_results_is_ambiguous():
    execution = fixture("S4-1", "v2-basic")
    edit_prompt(execution, 1, "\nTool: 85", "\nTool: 85\nTool: 86")
    assert reason(execution) == "missing_run_data"
    execution = fixture("S2-1", "v2-basic")
    edit_prompt(execution, 1, "\nTool: [", "\nTool: a\nTool: [")
    result = extract_trajectory(execution).steps[1].context[-1].content
    assert result.startswith("a\nTool: [")


def test_prompt_that_does_not_continue_the_last_one():
    execution = fixture("S2-1", "v2-basic")
    edit_prompt(execution, 1, "Test Shop", "Other Shop")
    assert reason(execution) == "missing_run_data"


def test_agent_2_that_stopped_before_it_recorded_its_calls():
    execution = fixture("S2-1", "v2-basic")
    del runs(execution, "OpenAI Chat Model")[1]
    assert reason(execution) == "missing_run_data"


# Output parser


def parser_fixture():
    return fixture("S12-1", "v3-parser")


def test_final_answer_goes_through_the_parser_tool():
    execution = parser_fixture()
    t = extract_trajectory(execution)
    assert t.tools[-1].name == "format_final_json_response"
    assert t.tools[-1].node_name == "Structured Output Parser"
    assert t.steps[-1].expected.tool_calls[0].arguments == {
        "output": {"answer": "Order 1042 has shipped.", "shipped": True}
    }


def answer_with_text(execution, text):
    answer = runs(execution, "OpenAI Chat Model")[1]["data"]["ai_languageModel"][0][0]["json"]
    generation = answer["response"]["generations"][0][0]
    generation["text"], generation["generationInfo"]["finish_reason"] = text, "stop"


def test_parser_without_a_system_message():
    execution = parser_fixture()
    del node(execution, "AI Agent")["parameters"]["options"]["systemMessage"]
    for number in (0, 1):
        edit_prompt(
            execution,
            number,
            "You are the order assistant of Test Shop.\n"
            "Use the tools for order data. Answer in one sentence.\n\n",
            "",
        )
    context = extract_trajectory(execution).steps[0].context
    assert context[0].content.startswith("IMPORTANT: For your response")


def test_parser_text_helps_to_find_the_boundary():
    execution = parser_fixture()
    for number in (0, 1):
        edit_prompt(execution, number, "What is the status", "Quote:\nHuman: What is the status")
    assert "Quote:\nHuman: " in extract_trajectory(execution).steps[0].context[1].content


def test_missing_parser_record():
    execution = parser_fixture()
    del execution["data"]["resultData"]["runData"]["Structured Output Parser"]
    assert reason(execution) == "missing_run_data"


@pytest.mark.parametrize("change", [{"typeVersion": 1.2}, {"autoFix": True}])
def test_other_forms_of_the_parser_are_approx(change):
    execution = parser_fixture()
    parser = node(execution, "Structured Output Parser")
    parser["typeVersion"] = change.get("typeVersion", 1.3)
    parser["parameters"]["autoFix"] = change.get("autoFix", False)
    assert extract_trajectory(execution).fidelity == "approx"


def test_other_parser_nodes_are_unsupported():
    execution = parser_fixture()
    node(execution, "Structured Output Parser")["type"] = LANGCHAIN + "outputParserItemList"
    assert reason(execution) == "unsupported_feature"


def test_parser_that_is_switched_off_is_ignored():
    execution = parser_fixture()
    node(execution, "AI Agent")["parameters"]["hasOutputParser"] = False
    answer_with_text(execution, "done")
    names = [t.name for t in extract_trajectory(execution).tools]
    assert "format_final_json_response" not in names


# Findings of the task 6 review


def one_call(execution, prompt):
    """Cut an execution to one model call with this prompt."""
    del runs(execution, "OpenAI Chat Model")[1:]
    record = runs(execution, "OpenAI Chat Model")[0]["inputOverride"]["ai_languageModel"]
    record[0][0]["json"]["messages"] = [prompt]
    for name in ("Look up order", "Order label", "Calculator"):
        execution["data"]["resultData"]["runData"].pop(name, None)
    runs(execution, "AI Agent")[0].get("metadata", {}).pop("subNodeExecutionData", None)
    answer = runs(execution, "OpenAI Chat Model")[0]["data"]["ai_languageModel"][0][0]["json"]
    generation = answer["response"]["generations"][0][0]
    generation["text"], generation["generationInfo"]["finish_reason"] = "done", "stop"


def remember(execution, *turns):
    """Replace the recorded chat history with (kind, text) pairs."""
    for run in runs(execution, "Simple Memory"):
        run["data"]["ai_memory"][0][0]["json"]["chatHistory"] = [
            {"id": ["langchain_core", "messages", kind], "kwargs": {"content": text}}
            for kind, text in turns
        ]


EXAMPLE = "Greet politely. Example:\nHuman: hi\nAI: Hello!"


def example_equal_to_the_history(template):
    execution = fixture("S10-1", "v3-memory")
    one_call(execution, f"System: {EXAMPLE}\nHuman: hi\nAI: Hello!\nHuman: Where is my order?")
    remember(execution, ("HumanMessage", "hi"), ("AIMessage", "Hello!"))
    node(execution, "AI Agent")["parameters"]["options"]["systemMessage"] = template
    return execution


def test_example_in_the_system_text_that_equals_the_history():
    context = extract_trajectory(example_equal_to_the_history(EXAMPLE)).steps[0].context
    assert context[0].content == EXAMPLE
    assert context[-1].content == "Where is my order?"
    assert reason(example_equal_to_the_history("={{ $json.p }}")) == "prompt_boundary_ambiguous"


def test_empty_answer_in_the_history_stays_empty_text():
    execution = fixture("S10-1", "v3-memory")
    node(execution, "AI Agent")["typeVersion"] = 2.2
    node(execution, "AI Agent")["parameters"]["options"]["systemMessage"] = "You help."
    one_call(execution, "System: You help.\nHuman: q1\nAI: \nHuman: q2")
    remember(execution, ("HumanMessage", "q1"), ("AIMessage", ""))
    assert extract_trajectory(execution).steps[0].context[2].content == ""


@pytest.mark.parametrize("version", [2.2, 3.1])
@pytest.mark.parametrize("text", ["Here is the answer.", ""])
def test_parser_call_is_found_without_the_finish_reason(version, text):
    execution = parser_fixture()
    if version == 2.2:
        node(execution, "AI Agent")["typeVersion"] = version
        one_call(
            execution,
            runs(execution, "OpenAI Chat Model")[0]["inputOverride"]["ai_languageModel"][0][0][
                "json"
            ]["messages"][0],
        )
        answer = runs(execution, "OpenAI Chat Model")[0]["data"]["ai_languageModel"]
        answer[0][0]["json"]["response"]["generations"][0][0]["text"] = text
    else:
        answer_with_text(execution, text)
    expected = extract_trajectory(execution).steps[-1].expected
    assert [c.name for c in expected.tool_calls] == ["format_final_json_response"]
    assert expected.content == (text or None)


def parser_input(execution, text):
    record = runs(execution, "Structured Output Parser")[0]["inputOverride"]
    record["ai_outputParser"][0][0]["json"]["text"] = text


@pytest.mark.parametrize(
    ("answer", "recorded"),
    [
        ('{"answer": "x"}', '{"output":{"answer":"x"}}'),
        ('{"output": {"answer": "x"}}', '{"output":{"answer":"x"}}'),
        ("not JSON", "not JSON"),
    ],
)
def test_answer_as_plain_text_beside_a_parser(answer, recorded):
    execution = parser_fixture()
    answer_with_text(execution, answer)
    parser_input(execution, recorded)
    expected = extract_trajectory(execution).steps[-1].expected
    assert (expected.content, expected.tool_calls) == (answer, [])


def test_parser_call_beside_other_tools_in_an_earlier_round():
    execution = parser_fixture()
    parser = runs(execution, "Structured Output Parser")
    early = deepcopy(parser[0])
    early["executionIndex"] = runs(execution, "OpenAI Chat Model")[0]["executionIndex"] + 0.5
    parser.insert(0, early)
    assert reason(execution) == "missing_run_data"
    early["source"][0]["previousNode"] = "Another chain"
    assert extract_trajectory(execution).fidelity == "exact"


def test_other_records_of_the_parser_are_not_the_answer():
    execution = parser_fixture()
    expected = extract_trajectory(execution)
    parser = runs(execution, "Structured Output Parser")
    other = deepcopy(parser[0])
    other["inputOverride"]["ai_outputParser"][0][0]["json"] = {"action": "getFormat", "text": "{}"}
    parser.insert(0, other)
    assert extract_trajectory(execution) == expected


def test_deepseek_reasoning_that_agent_2_does_not_record():
    def with_model(name):
        execution = fixture(name, "v2-basic")
        for run in runs(execution, "OpenAI Chat Model"):
            run["metadata"]["tracing"]["gen_ai.request.model"] = "DeepSeek-reasoner"
        return extract_trajectory(execution)

    t = with_model("S2-1")
    assert t.fidelity == "approx"
    assert "reasoning_content" in t.fidelity_notes[0]
    assert with_model("S1-1").fidelity == "exact"  # nothing is sent back without a tool call


def test_tool_run_after_the_last_answer_proves_a_lost_call():
    execution = fixture("S2-1", "v2-basic")
    del runs(execution, "OpenAI Chat Model")[1]
    answer = runs(execution, "OpenAI Chat Model")[0]["data"]["ai_languageModel"][0][0]["json"]
    generation = answer["response"]["generations"][0][0]
    generation["text"], generation["generationInfo"]["finish_reason"] = "Let me check.", "stop"
    assert reason(execution) == "missing_run_data"


@pytest.mark.parametrize("value", [True, "={{ $json.force }}"])
def test_agent_2_has_no_forced_tool_call(value):
    execution = fixture("S2-1", "v2-basic")
    options = node(execution, "AI Agent")["parameters"]["options"]
    options["forceToolCallOnFirstIteration"] = value
    t = extract_trajectory(execution)
    assert t.steps[0].tool_choice is None
    assert t.fidelity == "exact"


def test_content_blocks_in_the_prompt_of_agent_2():
    def with_marker(marker):
        execution = fixture("S2-1", "v2-basic")
        edit_prompt(execution, 1, '\nAI: [{"', f'\nAI: {marker}[{{"')
        return execution

    steps = extract_trajectory(with_marker("[tool_use]")).steps
    assert steps[1].context == extract_trajectory(with_marker("")).steps[1].context
    assert reason(with_marker("[thinking][tool_use]")) == "thinking_blocks"


# Tools without a derivable schema


def noschema():
    return fixture("S13-1", "v3-noschema")


def spec(trajectory, name):
    return next(t for t in trajectory.tools if t.name == name)


def retype(execution, name, type, version=1, /, **parameters):
    tool = node(execution, name)
    tool.update(type=type, typeVersion=version, parameters=parameters)
    return execution


def unknown_tool(execution=None):
    """Turn the called tool into one of a type that no rule covers."""
    return retype(execution or noschema(), "Think about it", "n8n-nodes-acme.memo")


def properties(trajectory, name):
    return spec(trajectory, name).parameters["properties"]


TEXT = {"input": {"type": "string"}}


def test_schema_is_inferred_from_observed_arguments():
    t = extract_trajectory(unknown_tool())
    memo = spec(t, "Think_about_it")
    assert memo.provenance == "inferred"
    assert memo.parameters == {"type": "object", "properties": TEXT, "required": ["input"]}
    assert spec(t, "Calculator").provenance == "declared"
    assert any("Think about it" in note for note in t.fidelity_notes)


def guess(*calls):
    observed = [Observation("think", None, arguments) for arguments in calls]
    return spec(extract_trajectory(unknown_tool(), observed), "Think_about_it").parameters


def test_observed_arguments_of_several_calls_are_merged():
    assert guess({"a": 1, "b": "x"}, {"a": "text"}, {"a": 2, "c": [1]}) == {
        "type": "object",
        "properties": {
            "a": {},
            "b": {"type": "string"},
            "c": {"type": "array", "items": {"type": "number"}},
        },
        "required": ["a"],
    }


def test_guessed_schema_accepts_the_calls_it_comes_from():
    assert guess({"tags": ["a", 1], "none": []})["properties"] == {
        "tags": {"type": "array", "items": {}},
        "none": {"type": "array"},
    }
    items = guess({"items": [{"sku": "A", "note": "x"}, {"sku": "B"}]})["properties"]["items"]
    assert items["items"] == {
        "type": "object",
        "properties": {"sku": {"type": "string"}, "note": {"type": "string"}},
        "required": ["sku"],
    }


def test_unknown_tool_without_a_recorded_call():
    execution = retype(noschema(), "Wikipedia", "n8n-nodes-acme.memo")
    t = extract_trajectory(execution)
    assert spec(t, "Wikipedia").parameters == {"type": "object", "properties": {}}
    assert any("Wikipedia" in n and "no recorded call" in n for n in t.fidelity_notes)


def test_tools_with_one_text_input():
    t = extract_trajectory(noschema())
    assert properties(t, "Wikipedia") == properties(t, "Think_about_it") == TEXT
    assert spec(t, "Think_about_it").description == "Use this tool to think."
    assert t.fidelity == "approx"


@pytest.mark.parametrize(
    ("type", "version", "parameters", "name"),
    [
        ("toolWorkflow", 2.1, {"name": "get_customer"}, "get_customer"),
        ("toolWorkflow", 2.2, {"name": "old"}, "Wikipedia"),
        ("toolVectorStore", 1, {"name": "docs"}, "docs"),
        ("toolVectorStore", 1.1, {"name": "old"}, "Wikipedia"),
        ("vectorStoreQdrant", 1.2, {"mode": "retrieve-as-tool", "toolName": "docs"}, "docs"),
        ("vectorStoreQdrant", 1.3, {"mode": "retrieve-as-tool", "toolName": "x"}, "Wikipedia"),
        ("toolThink", 1, {}, "thinking_tool"),
        ("toolThink", 1.1, {}, "Wikipedia"),
        ("toolSearXng", 1, {}, "searxng-search"),
    ],
)
def test_name_of_an_inferred_tool(type, version, parameters, name):
    execution = retype(noschema(), "Wikipedia", LANGCHAIN + type, version, **parameters)
    assert extract_trajectory(execution).tools[0].name == name


def test_name_that_is_an_expression_is_noted():
    kind = LANGCHAIN + "toolWorkflow"
    execution = retype(noschema(), "Wikipedia", kind, 2.1, name="={{ $json.name }}")
    notes = extract_trajectory(execution).fidelity_notes
    assert any("Wikipedia" in n and "name" in n and "expression" in n for n in notes)


def test_called_tool_with_a_name_of_its_own():
    execution = noschema()
    retype(execution, "Think about it", LANGCHAIN + "toolThink", 1)
    rename_call(execution, "thinking_tool")
    t = extract_trajectory(execution)
    assert t.steps[0].expected.tool_calls[0].name == "thinking_tool"
    assert spec(t, "thinking_tool")


FROM_AI = "={{ $fromAI('question', 'What to ask', 'string') }}"
QUESTION = {"question": {"type": "string", "description": "What to ask"}}


@pytest.mark.parametrize(
    ("type", "parameters", "expected"),
    [
        ("googleGeminiTool", {"text": FROM_AI}, QUESTION),
        (
            "toolWorkflow",
            {"workflowInputs": {"schema": [{"id": "question"}], "value": {"question": FROM_AI}}},
            QUESTION,
        ),
        ("toolWorkflow", {"workflowInputs": {"schema": []}}, TEXT),
        (
            "vectorStoreQdrant",
            {"mode": "retrieve-as-tool", "filter": FROM_AI},
            {
                **QUESTION,
                "input": {"type": "string", "description": "Query to search for. Required"},
            },
        ),
    ],
)
def test_schema_that_the_parameters_declare(type, parameters, expected):
    execution = retype(noschema(), "Wikipedia", LANGCHAIN + type, 2.2, **parameters)
    assert properties(extract_trajectory(execution), "Wikipedia") == expected


def test_vector_store_has_its_tool_description():
    parameters = {"mode": "retrieve-as-tool", "toolDescription": "Finds documents."}
    kind = LANGCHAIN + "vectorStoreQdrant"
    execution = retype(noschema(), "Wikipedia", kind, 1.3, **parameters)
    assert extract_trajectory(execution).tools[0].description == "Finds documents."


@pytest.mark.parametrize("recorded", ["orders/1042", {"path": "orders/1042"}])
def test_arguments_that_agent_2_records_under_query(recorded):
    execution = fixture("S2-1", "v2-basic")
    retype(execution, "Look up order", "n8n-nodes-acme.memo")
    run = runs(execution, "Look up order")[0]
    run["inputOverride"]["ai_tool"][0][0]["json"] = {"query": recorded}
    key = "path" if isinstance(recorded, dict) else "input"
    assert properties(extract_trajectory(execution), "Look_up_order") == {key: {"type": "string"}}


def test_parameter_named_query_of_a_node_used_as_a_tool():
    execution = fixture("S2-1", "v2-basic")
    text = "={{ $fromAI('query', 'Q', 'string') }}"
    retype(execution, "Look up order", LANGCHAIN + "googleGeminiTool", text=text)
    assert list(properties(extract_trajectory(execution), "Look_up_order")) == ["query"]


def rename_call(execution, name):
    action = runs(execution, "AI Agent")[0]["metadata"]["subNodeExecutionData"]["actions"][0]
    action["action"]["metadata"]["toolName"] = name
    edit_prompt(execution, 1, '"name":"Think_about_it"', f'"name":"{name}"')


@pytest.mark.parametrize("type", ["@n8n/mcp-registry.notion", "n8n-nodes-chroma.vectorStoreChroma"])
def test_tools_of_other_packages_that_no_node_explains(type):
    execution = retype(noschema(), "Think about it", type)
    del execution["workflowData"]["connections"]["Wikipedia"]
    rename_call(execution, "notion_search")
    assert reason(execution) == "unsupported_feature"


def test_registry_server_offers_several_tools():
    execution = retype(noschema(), "Wikipedia", "@n8n/mcp-registry.notion")
    assert reason(execution) == "unsupported_feature"


def test_called_tool_that_no_node_explains():
    execution = noschema()
    rename_call(execution, "part_of_a_toolkit")
    assert reason(execution) == "unsupported_feature"


def test_called_name_that_is_not_in_the_tool_list():
    execution = fixture("S2-1")
    action = runs(execution, "AI Agent")[0]["metadata"]["subNodeExecutionData"]["actions"][0]
    action["action"]["metadata"]["toolName"] = "other"
    edit_prompt(execution, 1, '"name":"Look_up_order"', '"name":"other"')
    assert reason(execution) == "unsupported_feature"
    # Agent 2 also records a name that the model invented.
    execution = fixture("S2-1", "v2-basic")
    edit_prompt(execution, 1, '"name":"Look_up_order"', '"name":"other"')
    assert extract_trajectory(execution).steps[0].expected.tool_calls[0].name == "other"


# Grades


def test_unverified_model_node_is_approx():
    execution = fixture("S1-1")
    node(execution, "OpenAI Chat Model")["type"] = LANGCHAIN + "lmChatAnthropic"
    t = extract_trajectory(execution)
    assert t.fidelity == "approx"
    assert "lmChatAnthropic" in t.fidelity_notes[0]


def test_model_option_that_reaches_the_wire_is_approx():
    execution = fixture("S1-1")
    parameters = node(execution, "OpenAI Chat Model")["parameters"]
    parameters["options"] = {"temperature": 0.2}
    assert extract_trajectory(execution).fidelity == "exact"
    parameters["options"] = {"maxTokens": 50}
    assert extract_trajectory(execution).fidelity == "approx"


def test_description_that_is_an_expression_is_approx():
    execution = fixture("S1-1")
    node(execution, "Look up order")["parameters"]["toolDescription"] = "=Reads {{ $json.x }}"
    t = extract_trajectory(execution)
    assert t.fidelity == "approx"
    assert "Look up order" in t.fidelity_notes[0]


def test_schema_keyword_without_a_fixture_is_approx():
    execution = fixture("S1-1")
    node(execution, "Order label")["parameters"]["inputSchema"] = json.dumps(
        {"type": "object", "properties": {"a": {"oneOf": [{"type": "string"}]}}}
    )
    assert extract_trajectory(execution).fidelity == "approx"


def code_tool(execution, schema, **parameters):
    found = node(execution, "Order label")["parameters"]
    found.update({"inputSchema": json.dumps(schema), **parameters})
    return execution


def prop(schema):
    return {"type": "object", "properties": {"x": schema}}


@pytest.mark.parametrize(
    "schema",
    [
        prop({"type": "string", "default": None}),
        prop({"type": "integer", "default": "5"}),
        prop({"type": "string", "minLength": 1, "default": ""}),
        prop({"type": "string", "enum": ["a", "b"], "default": "k"}),
        prop({"type": "integer", "minimum": 5, "default": 1}),
        prop({"type": "object", "properties": {}, "default": {}}),
        prop({"type": "float"}),
        prop({"type": "string", "enum": []}),
        prop({"enum": [1, 1, 2]}),
        prop({"enum": ["a", 1]}),
        prop({"type": "string", "maximum": 10}),
        prop({"type": "string", "pattern": ""}),
        prop({"type": "string", "format": "uuid"}),
        prop({"type": ["string", "null"], "minLength": 2}),
        prop({"type": "number", "const": 4}),
        prop({"type": "number", "multipleOf": 2}),
        prop({"anyOf": []}),
        prop({"anyOf": [{"type": ["string", "null"]}, {"type": "null"}]}),
        prop({"type": ["integer", "null"], "description": "Text"}),
        prop({"type": ["integer"], "description": "Text"}),
        prop({"type": ["integer"]}),
        prop({"type": ["number"], "default": 1}),
        prop({"enum": [1, 2], "default": True}),
        prop({"const": "x", "default": "a"}),
        prop({"anyOf": [{"type": "string"}, {"type": "string"}]}),
        prop({"anyOf": [{"type": "object"}, {"type": "null"}]}),
        prop({"type": "object", "additionalProperties": {"type": "string"}}),
        prop({"type": "object", "additionalProperties": False}),
        prop({"type": "array", "items": [{"type": "string"}]}),
        prop(True),
        {"type": "string"},
        {"type": "object"},
    ],
)
def test_schema_forms_without_a_fixture_are_approx(schema):
    assert extract_trajectory(code_tool(fixture("S1-1"), schema)).fidelity == "approx"


@pytest.mark.parametrize(
    "example", [{"a": {}}, {"a": [1, "x"]}, {"arguments": 1}, {"constructor": 1}, [1]]
)
def test_examples_without_a_fixture_are_approx(example):
    execution = code_tool(
        fixture("S1-1"), {}, schemaType="fromJson", jsonSchemaExample=json.dumps(example)
    )
    assert extract_trajectory(execution).fidelity == "approx"


@pytest.mark.parametrize(
    "call",
    [
        "$fromAI('t', '', 'number', 'abc')",
        "$fromAI('t', '', 'number', NaN)",
        "$fromAI('t', '', 'boolean', 'yes')",
        "$fromAI('t', '', 'boolean', '')",
        "$fromAI('t', '', 'json', '{}')",
        "$fromAI('t', '', 'json', 'text')",
    ],
)
def test_fromai_defaults_that_do_not_fit_the_type_are_approx(call):
    execution = fixture("S1-1")
    node(execution, "Look up order")["parameters"]["url"] = "={{ " + call + " }}"
    assert extract_trajectory(execution).fidelity == "approx"


def test_automatic_description_of_another_node_is_approx():
    execution = fixture("S7-1", "v3-tools")
    node(execution, "Date (UTC)")["parameters"]["descriptionType"] = "auto"
    assert extract_trajectory(execution).fidelity == "approx"


@pytest.mark.parametrize("model", ["gpt-5.1-codex", "gpt-5.2-pro", "gpt-5.4-pro-2026-03-05"])
def test_models_that_always_use_the_responses_api_are_approx(model):
    execution = fixture("S1-1")
    tracing = runs(execution, "OpenAI Chat Model")[0]["metadata"]["tracing"]
    tracing["gen_ai.request.model"] = model
    assert extract_trajectory(execution).fidelity == "approx"


def test_responses_api_switch_is_approx():
    execution = fixture("S1-1")
    node(execution, "OpenAI Chat Model")["parameters"]["responsesApiEnabled"] = True
    assert extract_trajectory(execution).fidelity == "approx"


def test_streaming_is_verified_for_agent_3_only():
    execution = fixture("S2-1", "v3-streaming")
    assert extract_trajectory(execution).fidelity == "exact"
    old = fixture("S2-1", "v2-basic")
    node(old, "Webhook")["parameters"]["responseMode"] = "streaming"
    assert extract_trajectory(old).fidelity == "exact"  # the agent has streaming off
    del node(old, "AI Agent")["parameters"]["options"]["enableStreaming"]
    assert extract_trajectory(old).fidelity == "approx"


@pytest.mark.parametrize(
    "parameters", [{"options": {"responseMode": "streaming"}}, {"availableInChat": True}]
)
def test_chat_trigger_can_stream(parameters):
    execution = fixture("S2-1", "v2-basic")
    node(execution, "Webhook")["parameters"].update(parameters)
    options = node(execution, "AI Agent")["parameters"]["options"]
    assert extract_trajectory(execution).fidelity == "exact"  # the agent has streaming off
    options["enableStreaming"] = "={{ $json.stream }}"
    assert extract_trajectory(execution).fidelity == "approx"


def test_forced_tool_call_from_an_expression_is_not_assumed():
    execution = fixture("S2-1")
    options = node(execution, "AI Agent")["parameters"]["options"]
    options["forceToolCallOnFirstIteration"] = "={{ $json.body.force }}"
    t = extract_trajectory(execution)
    assert t.steps[0].tool_choice is None
    assert t.fidelity == "approx"


# Guards


def test_two_agents_in_one_execution():
    execution = fixture("S1-1")
    second = {**deepcopy(node(execution, "AI Agent")), "name": "Second"}
    execution["workflowData"]["nodes"].append(second)
    data = execution["data"]["resultData"]["runData"]
    data["Second"] = deepcopy(data["AI Agent"])
    assert reason(execution) == "unsupported_feature"


def test_failed_model_call():
    execution = fixture("S2-1")
    runs(execution, "OpenAI Chat Model")[1]["executionStatus"] = "error"
    assert reason(execution) == "missing_run_data"


def test_tool_request_that_n8n_did_not_store():
    execution = fixture("S2-1")
    del runs(execution, "OpenAI Chat Model")[1]
    del execution["data"]["resultData"]["runData"]["Look up order"]
    del runs(execution, "AI Agent")[0]["metadata"]["subNodeExecutionData"]
    assert reason(execution) == "missing_run_data"


def test_tool_run_that_is_missing_from_the_history():
    execution = fixture("S3-1")
    tool = runs(execution, "Look up order")
    tool.append(deepcopy(tool[0]))
    assert reason(execution) == "missing_run_data"


@pytest.mark.parametrize("key", ["google", "deepseek"])
def test_other_thinking_metadata(key):
    execution = fixture("S2-1")
    action = runs(execution, "AI Agent")[0]["metadata"]["subNodeExecutionData"]["actions"][0]
    action["action"]["metadata"][key] = {"x": 1}
    assert reason(execution) == "thinking_blocks"


@pytest.mark.parametrize(
    "change",
    [
        lambda action: action.update(messageLog=[]),
        lambda action: action["messageLog"][0]["kwargs"].update(content=[{"type": "thinking"}]),
        lambda action: action["messageLog"][0]["kwargs"].update(additional_kwargs={"a": 1}),
    ],
)
def test_thinking_in_an_earlier_round(change):
    execution = fixture("S3-1")
    record = runs(execution, "AI Agent")[0]["metadata"]["subNodeExecutionData"]
    change(record["metadata"]["previousRequests"][0]["action"])
    assert reason(execution) == "thinking_blocks"


def test_approval_metadata():
    execution = fixture("S2-1")
    action = runs(execution, "AI Agent")[0]["metadata"]["subNodeExecutionData"]["actions"][0]
    action["action"]["metadata"]["hitl"] = {"toolName": "x"}
    assert reason(execution) == "hitl"


def test_tools_of_another_agent_are_left_out():
    execution = fixture("S1-1")
    attach(execution, "Foreign", "toolCalculator", "ai_tool")
    execution["workflowData"]["connections"]["Foreign"]["ai_tool"][0][0]["node"] = "Other"
    assert "Foreign" not in [t.name for t in extract_trajectory(execution).tools]


def test_long_tool_names_are_cut():
    assert tool_name("a" * 63 + "  b") == "a" * 63
    assert tool_name("Zażółć (x)") == "Za_x_"


# Changing prompt


def shift_clock(execution, texts):
    for run, text in zip(runs(execution, "OpenAI Chat Model"), texts, strict=True):
        json_part = run["inputOverride"]["ai_languageModel"][0][0]["json"]
        json_part["messages"][0] = json_part["messages"][0].replace("Test Shop", text)


def test_each_step_has_the_system_text_of_its_own_call():
    execution = fixture("S3-1")
    shift_clock(execution, ["10:00", "10:01", "10:02"])
    steps = extract_trajectory(execution).steps
    assert [f"10:0{i}" in s.context[0].content for i, s in enumerate(steps)] == [True] * 3
    assert steps[2].context[1] == steps[0].context[1]


def test_changed_prompt_without_an_expression_is_not_trusted():
    execution = fixture("S2-1")
    parameters = node(execution, "AI Agent")["parameters"]
    parameters["options"]["systemMessage"], parameters["text"] = "fixed", "fixed"
    shift_clock(execution, ["10:00", "10:01"])
    assert reason(execution) == "missing_run_data"


def test_unknown_messages_are_not_taken_for_user_text():
    execution = fixture("S2-1")
    request = runs(execution, "OpenAI Chat Model")[1]["inputOverride"]["ai_languageModel"][0][0]
    request["json"]["messages"][0] = request["json"]["messages"][0].replace(
        "\nAI: [", "\nAI: something else\nAI: [", 1
    )
    assert reason(execution) == "missing_run_data"


# System and user text


def test_no_system_message():
    assert split_head("Human: System: a\nHuman: b", None) == (None, "System: a\nHuman: b")


def test_one_boundary_needs_no_template():
    assert split_head("System: a\nHuman: b", None) == ("a", "b")


def test_literal_system_text_decides():
    text = "System: a\nHuman: b\nHuman: c"
    assert split_head(text, "a") == ("a", "b\nHuman: c")
    assert split_head(text, "a\nHuman: b") == ("a\nHuman: b", "c")


def test_fixed_end_of_the_system_template_decides():
    text = "System: Shop X. Be brief.\nHuman: b\nHuman: c"
    assert split_head(text, "=Shop {{ $json.shop }}. Be brief.") == (
        "Shop X. Be brief.",
        "b\nHuman: c",
    )


def test_template_that_fits_several_boundaries_is_ambiguous():
    with pytest.raises(Skip) as skip:
        split_head("System: a\nHuman: b\nHuman: c", "={{ $json.prompt }}")
    assert skip.value.reason == "prompt_boundary_ambiguous"


def test_long_template_is_matched_quickly():
    template = "=" + "\n".join(f"{{{{ $json.f{i} }}}}" for i in range(6)) + "\nEND."
    system = "\n".join(["line"] * 300) + "\nEND."
    assert split_head(f"System: {system}\nHuman: a\nHuman: b", template) == (
        system,
        "a\nHuman: b",
    )


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ({"a": [1, 0.5, None, True]}, '{"a":[1,0.5,null,true]}'),
        (0.00001, "0.00001"),
        (1e-7, "1e-7"),
        (1.5e300, "1.5e+300"),
        (1e21, "1e+21"),
        (2.0, "2"),
        ("za\u017c \u2028\n", '"za\u017c \u2028\\n"'),
        ("\ud83d", '"\\ud83d"'),
    ],
)
def test_js_json_writes_what_json_stringify_writes(value, text):
    assert js_json(value) == text


# Commands


@pytest.fixture
def snapshots(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / ".backtest" / "snapshots" / "host" / "w1"
    folder.mkdir(parents=True)

    def save(*executions):
        for e in executions:
            (folder / f"{e['id']}.json").write_text(json.dumps(e), encoding="utf-8")

    return save


def invoke(*args):
    return CliRunner().invoke(app, list(args))


def test_extract_lists_what_snapshot_skipped(snapshots, tmp_path):
    snapshots(fixture("S2-1"))
    lines = [
        {"id": "1", "outcome": "skipped", "reason": "redacted"},
        {"id": "2", "outcome": "skipped", "reason": "too_large"},
        {"id": "1", "outcome": "stored"},  # revealed later, but the file was deleted
        {"id": "10", "outcome": "stored"},
        {"id": "3", "outcome": "skipped", "reason": "redacted"},
    ]
    index = tmp_path / ".backtest/snapshots/host/w1/index.jsonl"
    index.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    result = invoke("extract", "--workflow", "w1")
    assert "skipped redacted: 1, too_large: 1" in result.output
    path = tmp_path / ".backtest/trajectories/host/w1/skips.jsonl"
    skips = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    assert [(s["id"], s["reason"], s["detail"]) for s in skips] == [
        ("2", "too_large", "skipped by snapshot"),
        ("3", "redacted", "skipped by snapshot"),
    ]
    assert "skipped by snapshot" in invoke("inspect", "3").output


def test_extract_with_a_damaged_index(snapshots, tmp_path):
    snapshots(fixture("S2-1"))
    (tmp_path / ".backtest/snapshots/host/w1/index.jsonl").write_text("{", encoding="utf-8")
    result = invoke("extract", "--workflow", "w1")
    assert result.exit_code == 2 and "index.jsonl" in result.output


def test_extract_writes_trajectories_and_skips(snapshots, tmp_path):
    bad = fixture("S1-2")
    bad["data"]["redactionInfo"] = {"isRedacted": True}
    good = fixture("S2-1")
    snapshots(good, bad)
    result = invoke("extract", "--workflow", "w1")
    assert result.exit_code == 0, result.output
    folder = tmp_path / ".backtest" / "trajectories" / "host" / "w1"
    assert [p.name for p in folder.glob("*.json")] == [f"{good['id']}.json"]
    lines = (folder / "skips.jsonl").read_text("utf-8").splitlines()
    assert [json.loads(line)["reason"] for line in lines] == ["redacted"]
    assert "exact: 1" in result.output and "redacted: 1" in result.output

    invoke("extract", "--workflow", "w1")
    assert len((folder / "skips.jsonl").read_text("utf-8").splitlines()) == 1


def test_extract_exit_codes(snapshots):
    assert invoke("extract", "--workflow", "unknown").exit_code == 2
    snapshots({**fixture("S1-1"), "workflowData": {"nodes": [], "connections": {}}})
    assert invoke("extract", "--workflow", "w1").exit_code == 3


def test_broken_execution_does_not_stop_the_others(snapshots):
    broken = fixture("S1-2")
    broken["data"]["resultData"]["runData"]["OpenAI Chat Model"][0]["data"] = {}
    snapshots(broken, fixture("S1-1"))
    result = invoke("extract", "--workflow", "w1")
    assert result.exit_code == 0, result.output
    assert "missing_run_data: 1" in result.output


def test_inspect_shows_steps_and_skip_reasons(snapshots):
    good, bad = fixture("S4-1"), fixture("S1-1")
    bad["data"]["redactionInfo"] = {"isRedacted": True}
    snapshots(good, bad)
    invoke("extract", "--workflow", "w1")
    result = invoke("inspect", good["id"])
    assert result.exit_code == 0
    assert "Look_up_order" in result.output and "42.5 * 2" in result.output
    assert "exact" in result.output
    result = invoke("inspect", bad["id"])
    assert result.exit_code == 3 and "redacted" in result.output
    assert invoke("inspect", "999").exit_code == 2


def test_bad_files_are_skipped_and_stale_output_is_removed(snapshots, tmp_path):
    good, stale = fixture("S1-1"), fixture("S1-2")
    snapshots(good, stale)
    invoke("extract", "--workflow", "w1")
    folder = tmp_path / ".backtest" / "snapshots" / "host" / "w1"
    (folder / f"{stale['id']}.json").unlink()
    (folder / "1.json").write_text('{"id', encoding="utf-8")
    (folder / "2.json").write_bytes(b"\xff\xfe\xff")
    nested = fixture("S2-1")
    items = runs(nested, "Look up order")[0]["data"]["ai_tool"][0]
    items[0]["json"] = deep = {}
    for _ in range(900):
        deep["a"] = deep = {}
    snapshots(nested)
    result = invoke("extract", "--workflow", "w1")
    assert result.exit_code == 0, result.output
    output = tmp_path / ".backtest" / "trajectories" / "host" / "w1"
    assert [p.stem for p in output.glob("*.json")] == [good["id"]]
    assert "missing_run_data: 3" in result.output


def test_execution_that_becomes_a_skip_loses_its_trajectory(snapshots, tmp_path):
    execution = fixture("S1-1")
    snapshots(execution, fixture("S1-2"))
    invoke("extract", "--workflow", "w1")
    execution["data"]["redactionInfo"] = {"isRedacted": True}
    snapshots(execution)
    invoke("extract", "--workflow", "w1")
    output = tmp_path / ".backtest" / "trajectories" / "host" / "w1"
    assert [p.stem for p in output.glob("*.json")] == [fixture("S1-2")["id"]]


def test_half_an_emoji_does_not_stop_the_others(snapshots):
    execution = fixture("S1-1")
    answer = runs(execution, "OpenAI Chat Model")[0]["data"]["ai_languageModel"][0][0]["json"]
    answer["response"]["generations"][0][0]["text"] = "hi \ud83d"
    snapshots(execution, fixture("S1-2"))
    result = invoke("extract", "--workflow", "w1")
    assert result.exit_code == 0, result.output
    assert "missing_run_data: 1" in result.output


def test_inspect_shows_every_host(snapshots, tmp_path):
    execution = fixture("S1-1")
    snapshots(execution)
    other = tmp_path / ".backtest" / "snapshots" / "other" / "w1"
    other.mkdir(parents=True)
    execution["data"]["redactionInfo"] = {"isRedacted": True}
    (other / f"{execution['id']}.json").write_text(json.dumps(execution), encoding="utf-8")
    invoke("extract", "--workflow", "w1")
    result = invoke("inspect", execution["id"])
    assert result.exit_code == 0
    assert "host/w1" in result.output and "other/w1" in result.output
    assert "redacted" in result.output


def test_inspect_prints_emoji_on_a_console_without_them(snapshots, tmp_path):
    execution = fixture("S1-1")
    answer = runs(execution, "OpenAI Chat Model")[0]["data"]["ai_languageModel"][0][0]["json"]
    answer["response"]["generations"][0][0]["text"] = "Za\u017c \U0001f680 end"
    snapshots(execution)
    invoke("extract", "--workflow", "w1")
    command = [sys.executable, "-m", "n8n_agent_backtest.cli", "inspect", execution["id"]]
    env = {**os.environ, "PYTHONIOENCODING": "cp1250", "PYTHONUTF8": "0"}
    result = subprocess.run(command, capture_output=True, env=env, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "Za\u017c" in result.stdout.decode("cp1250") and b"end" in result.stdout


def without_call(execution, id):
    """Make the model answer at once."""
    execution["id"] = id
    del runs(execution, "OpenAI Chat Model")[1]
    answer = runs(execution, "OpenAI Chat Model")[0]["data"]["ai_languageModel"][0][0]["json"]
    generation = answer["response"]["generations"][0][0]
    generation["text"], generation["generationInfo"]["finish_reason"] = "done", "stop"
    del execution["data"]["resultData"]["runData"]["Think about it"]
    del runs(execution, "AI Agent")[0]["metadata"]["subNodeExecutionData"]
    return execution


def with_argument(execution, id, key):
    """Let the model call the tool with another argument name."""
    text = json.dumps(execution)
    for old, new in (('"input": "The', f'"{key}": "The'), ('\\"input\\":', f'\\"{key}\\":')):
        assert old in text
        text = text.replace(old, new)
    return {**json.loads(text), "id": id}


def extracted(tmp_path, id, host="host"):
    path = tmp_path / ".backtest" / "trajectories" / host / "w1" / f"{id}.json"
    t = json.loads(path.read_text("utf-8"))
    tool = next(tool for tool in t["tools"] if tool["name"] not in KNOWN)
    return tool["parameters"]["properties"], t["fidelity_notes"]


KNOWN = {"Wikipedia", "Calculator", "Order_label", "Look_up_order"}


def test_extract_uses_arguments_from_all_executions(snapshots, tmp_path):
    first, second = unknown_tool(), with_argument(unknown_tool(), "998", "email")
    snapshots(first, second, without_call(unknown_tool(), "999"))
    result = invoke("extract", "--workflow", "w1")
    assert "approx: 3" in result.output, result.output
    seen, notes = extracted(tmp_path, "999")
    assert seen.keys() == {"input", "email"}
    assert not any("other versions" in note for note in notes)


def test_extract_keeps_workflow_versions_apart(snapshots, tmp_path):
    second = with_argument(unknown_tool(), "999", "email")
    second["workflowVersionId"] = "v2"
    snapshots(unknown_tool(), second)
    invoke("extract", "--workflow", "w1")
    assert extracted(tmp_path, "999")[0].keys() == {"email"}
    assert extracted(tmp_path, unknown_tool()["id"])[0].keys() == {"input"}


def test_extract_finds_the_calls_of_a_renamed_tool(snapshots, tmp_path):
    renamed = without_call(unknown_tool(), "999")
    renamed = json.loads(json.dumps(renamed).replace("Think about it", "Reflect on it"))
    renamed["workflowVersionId"] = "v2"
    snapshots(unknown_tool(), renamed)
    invoke("extract", "--workflow", "w1")
    seen, notes = extracted(tmp_path, "999")
    assert seen.keys() == {"input"}
    assert any("other versions" in note for note in notes)


def test_extract_keeps_hosts_apart(snapshots, tmp_path):
    snapshots(unknown_tool())
    other = tmp_path / ".backtest" / "snapshots" / "other" / "w1"
    other.mkdir(parents=True)
    execution = with_argument(unknown_tool(), "999", "email")
    (other / "999.json").write_text(json.dumps(execution), encoding="utf-8")
    invoke("extract", "--workflow", "w1")
    assert extracted(tmp_path, "999", "other")[0].keys() == {"email"}


def test_broken_tool_record_does_not_stop_the_others(snapshots):
    broken = unknown_tool()
    broken["id"] = "999"
    runs(broken, "Think about it")[0]["inputOverride"] = {}
    snapshots(unknown_tool(), broken)
    result = invoke("extract", "--workflow", "w1")
    assert result.exit_code == 0, result.output
    assert "approx: " in result.output
