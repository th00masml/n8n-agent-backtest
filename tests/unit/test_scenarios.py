import json
import re
from pathlib import Path

import pytest
import yaml

DEV = Path(__file__).parents[2] / "dev"
CALLS = {"s1": 1, "s2": 2, "s3": 3, "s4": 2, "s5": 2, "s6": 1}


def scenario(name):
    text = (DEV / "fakellm" / "scenarios" / f"{name}.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)


@pytest.mark.parametrize("name", CALLS)
def test_scenario_has_a_user_text_and_the_planned_number_of_calls(name):
    data = scenario(name)
    assert data["user"].strip()
    assert len(data["replies"]) == CALLS[name]
    assert "tool_calls" not in data["replies"][-1]


def test_scripted_tools_exist_in_the_workflow():
    workflow = json.loads((DEV / "workflows" / "agent_v3_basic.json").read_text("utf-8"))
    tools = {
        re.sub(r"[^a-zA-Z0-9_-]+", "_", node)
        for node, outputs in workflow["connections"].items()
        if "ai_tool" in outputs
    }
    called = {
        call["name"]
        for name in CALLS
        for reply in scenario(name)["replies"]
        for call in reply.get("tool_calls", [])
    }
    assert called == tools


def test_s6_has_a_line_that_looks_like_a_role_prefix():
    assert re.search(r"^Human: ", scenario("s6")["user"], re.M)
