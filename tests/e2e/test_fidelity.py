"""Gate 1: requests rebuilt from execution data equal the requests n8n sent."""

import json
from pathlib import Path

import pytest
import yaml

from n8n_retrace.extract import extract_trajectory
from n8n_retrace.wire import build_request, canonicalize

ROOT = Path(__file__).parents[2]
FIXTURES = sorted((ROOT / "tests" / "fixtures").glob("n8n-*/*/*/execution.json"))


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def wire_files(path):
    return sorted((path.parent / "wire").iterdir(), key=lambda p: int(p.stem))


CALLS = [
    pytest.param(path, i, id=f"{path.parent.parent.name}/{path.parent.name}/{i}")
    for path in FIXTURES
    for i in range(len(wire_files(path)))
]


@pytest.mark.parametrize(("path", "i"), CALLS)
def test_rebuilt_request_equals_the_wire_log(path, i):
    trajectory = extract_trajectory(load(path))
    rebuilt = build_request(trajectory.steps[i], trajectory.tools, "any")
    assert canonicalize(rebuilt) == canonicalize(load(wire_files(path)[i]))


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: f"{p.parent.parent.name}/{p.parent.name}")
def test_expected_answers_equal_the_script_of_the_fake_model(path):
    trajectory = extract_trajectory(load(path))
    scenario = path.parent.name.split("-")[0].lower()
    script = yaml.safe_load(
        (ROOT / "dev" / "fakellm" / "scenarios" / f"{scenario}.yaml").read_text("utf-8")
    )["replies"]
    assert [s.index for s in trajectory.steps] == list(range(len(script)))
    for step, reply in zip(trajectory.steps, script, strict=True):
        assert step.expected.content == reply.get("content")
        calls = [{"name": c.name, "arguments": c.arguments} for c in step.expected.tool_calls]
        assert calls == reply.get("tool_calls", [])
    assert trajectory.fidelity == "exact", trajectory.fidelity_notes
