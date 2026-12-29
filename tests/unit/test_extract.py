import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from n8n_retrace.cli import app
from n8n_retrace.extract import Skip, extract_trajectory
from n8n_retrace.extract.prompt import js_json, split_head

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


def test_old_agent_version():
    execution = fixture("S1-1")
    node(execution, "AI Agent")["typeVersion"] = 2.2
    assert reason(execution) == "unsupported_agent_version"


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


@pytest.mark.parametrize(
    ("type", "connection"),
    [("memoryBufferWindow", "ai_memory"), ("toolWikipedia", "ai_tool")],
)
def test_unsupported_sub_nodes(type, connection):
    execution = fixture("S1-1")
    attach(execution, "Extra", type, connection)
    assert reason(execution) == "unsupported_feature"


def test_output_parser_is_unsupported():
    execution = fixture("S1-1")
    node(execution, "AI Agent")["parameters"]["hasOutputParser"] = True
    assert reason(execution) == "unsupported_feature"


def test_missing_model_runs():
    execution = fixture("S1-1")
    del execution["data"]["resultData"]["runData"]["OpenAI Chat Model"]
    assert reason(execution) == "missing_run_data"


def test_tool_result_that_differs_from_the_recorded_prompt_is_never_used():
    execution = fixture("S3-1")
    runs(execution, "Order label")[0]["data"]["ai_tool"][0][0]["json"]["response"] = "edited"
    assert reason(execution) == "missing_run_data"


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
    folder = tmp_path / ".retrace" / "snapshots" / "host" / "w1"
    folder.mkdir(parents=True)

    def save(*executions):
        for e in executions:
            (folder / f"{e['id']}.json").write_text(json.dumps(e), encoding="utf-8")

    return save


def invoke(*args):
    return CliRunner().invoke(app, list(args))


def test_extract_writes_trajectories_and_skips(snapshots, tmp_path):
    bad = fixture("S1-2")
    bad["data"]["redactionInfo"] = {"isRedacted": True}
    good = fixture("S2-1")
    snapshots(good, bad)
    result = invoke("extract", "--workflow", "w1")
    assert result.exit_code == 0, result.output
    folder = tmp_path / ".retrace" / "trajectories" / "host" / "w1"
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
