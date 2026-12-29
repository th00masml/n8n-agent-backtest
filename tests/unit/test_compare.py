from collections import Counter
from datetime import UTC, datetime

import pytest

from n8n_agent_backtest.compare import compare, per_tool, summarize
from n8n_agent_backtest.extract.parser import TOOL_NAME
from n8n_agent_backtest.schema import Message, Step, Trajectory, Usage


def call(tool, /, **arguments):
    return {"id": None, "name": tool, "arguments": arguments}


def move(*calls, text=None):
    return {"content": text, "tool_calls": list(calls)}


FINAL = move(text="Done.")


def trajectory(execution_id, *moves, usage=None, fidelity="exact"):
    steps = [
        Step(
            index=i,
            context=[Message(role="user", content="hi")],
            expected=Message(role="assistant", **m),
            usage=usage,
        )
        for i, m in enumerate(moves)
    ]
    return Trajectory(
        execution_id=execution_id,
        workflow_id="w1",
        workflow_version_id=None,
        agent_node="AI Agent",
        agent_type_version=3.1,
        recorded_model="m",
        mode="webhook",
        started_at=datetime(2026, 12, 29, tzinfo=UTC),
        tools=[],
        steps=steps,
        fidelity=fidelity,
    )


def answer(execution_id, step, message, repeat=0, side="candidate", source="h/w1", **changes):
    return {
        "side": side,
        "source": source,
        "execution_id": execution_id,
        "step": step,
        "repeat": repeat,
        "message": message,
        "usage": None,
        "error": None,
        **changes,
    }


def one(expected, got, loose=False):
    """Compare a single answer."""
    (step,) = compare([("h/w1", trajectory("1", expected))], [answer("1", 0, got)], loose=loose)
    return step.answers[0]


def shares(summary):
    names = ("type_match", "tool_match", "argument_match", "step_agreement", "trajectory_agreement")
    return {n: (getattr(summary, n).count, getattr(summary, n).total) for n in names}


# The example of four executions. There are 8 steps, 4 of them with recorded tool calls.
RECORD = [
    ("h/w1", trajectory("1", move(call("look", path="a")), FINAL)),
    ("h/w1", trajectory("2", move(call("look", path="A b"), call("calc", x=1)), FINAL)),
    ("h/w1", trajectory("3", FINAL)),
    ("h/w1", trajectory("4", move(call("look", path="x")), move(call("label", id=1)), FINAL)),
]
ANSWERS = [
    answer("1", 0, move(call("look", path="a"))),  # agrees
    answer("1", 1, move(text="Other words.")),  # agrees
    answer("2", 0, move(call("calc", x=1.0), call("look", path=" a B"))),  # agrees if loose
    answer("2", 1, FINAL),  # agrees
    answer("3", 0, move(call("look", path="a"))),  # another type
    answer("4", 0, move(call("look", path="x"))),  # agrees
    answer("4", 1, move(call("calc", x=1))),  # another tool
    answer("4", 2, FINAL),  # agrees
]


def test_example_strict():
    summary = summarize(compare(RECORD, ANSWERS))
    assert shares(summary) == {
        "type_match": (7, 8),  # all but 3/0
        "tool_match": (3, 4),  # recorded tool calls 1/0, 2/0, 4/0 and 4/1, the last one differs
        "argument_match": (2, 3),  # the three with the same tools, 2/0 differs
        "step_agreement": (5, 8),
        "trajectory_agreement": (1, 4),  # execution 1
    }
    assert summary.first_divergence == {0: 2, 1: 1}  # 2/0, 3/0 and 4/1
    assert list(summarize(compare(RECORD[::-1], ANSWERS)).first_divergence) == [0, 1]
    assert summary.step_agreement.executions == 4
    assert summary.step_agreement.interval is None
    assert (summary.steps, summary.unstable, summary.missing) == (8, 0, 0)


def test_example_loose():
    summary = summarize(compare(RECORD, ANSWERS, loose=True))
    assert shares(summary) == {
        "type_match": (7, 8),
        "tool_match": (3, 4),
        "argument_match": (3, 3),
        "step_agreement": (6, 8),
        "trajectory_agreement": (2, 4),
    }
    assert summary.first_divergence == {0: 1, 1: 1}


def test_order_of_the_answers_does_not_matter():
    assert summarize(compare(RECORD, ANSWERS[::-1])) == summarize(compare(RECORD, ANSWERS))


def test_noise_floor_uses_the_answers_of_the_baseline():
    baseline = [answer("3", 0, FINAL, side="baseline")]
    for results in (ANSWERS + baseline, baseline + ANSWERS):
        for side, count in (("candidate", 0), ("baseline", 1)):
            summary = summarize(compare(RECORD[2:3], results, side=side))
            assert shares(summary)["step_agreement"] == (count, 1)


# One step


@pytest.mark.parametrize(
    ("recorded", "got", "strict", "loose"),
    [
        ({"n": 1}, {"n": 1.0}, True, True),
        ({"n": 10**20}, {"n": 1e20}, True, True),
        ({"n": 1}, {"n": True}, False, False),
        ({"n": 1}, {"n": "1"}, False, False),
        ({"n": 0}, {"n": -0.0}, True, True),
        # JavaScript has rounded the recorded number.
        ({"n": 1234567890123456800}, {"n": 1234567890123456789}, True, True),
        ({"n": 2**53 - 1}, {"n": 2**53 - 2}, False, False),
        ({"n": 1}, {"n": 10**400}, False, False),
        ({"a": "x\u00b2"}, {"a": "x2"}, False, False),
        ({"x\u00b2": 1}, {"x2": 1}, False, False),
        ({"a": "STRASSE"}, {"a": "stra\u00dfe"}, False, True),
        ({"n": 1}, {"n": float("inf")}, False, False),
        ({"a": 1, "b": {"c": 2, "d": 3}}, {"b": {"d": 3, "c": 2}, "a": 1}, True, True),
        ({"a": [1, 2]}, {"a": [2, 1]}, False, False),
        ({"a": "\u00e9"}, {"a": "e\u0301"}, True, True),
        ({"\u00e9": 1}, {"e\u0301": 1}, True, True),
        ({"a": ["Zażółć "]}, {"a": ["ZAŻÓŁĆ"]}, False, True),
        ({"a": "x  y"}, {"a": "x y"}, False, False),
        ({"a": 1}, {"A": 1}, False, False),
        ({"a": None}, {}, False, False),
        ({"a": 1}, {"a": 1, "b": 2}, False, False),
        ({}, {}, True, True),
    ],
)
def test_arguments(recorded, got, strict, loose):
    expected = move({"id": "x", "name": "t", "arguments": recorded})
    candidate = move({"id": "y", "name": "t", "arguments": got})
    assert one(expected, candidate).argument_match is strict
    assert one(expected, candidate, loose=True).argument_match is loose


@pytest.mark.parametrize("arguments", ["{broken", 3, None, [1]])
def test_arguments_that_are_no_object(arguments):
    result = one(move(call("t")), move({"id": None, "name": "t", "arguments": arguments}))
    assert (result.type_match, result.tool_match, result.argument_match) == (True, True, False)


def test_deeply_nested_arguments():
    deep = []
    for _ in range(2000):
        deep = [deep]
    assert not one(move(call("t", a=1)), move(call("t", a=deep))).agrees


def test_calls_are_compared_without_their_order_but_with_their_number():
    a, b = call("t", x=1), call("t", x=2)
    assert one(move(a, b), move(b, a)).agrees
    for got in (move(a), move(a, a), move(a, b, b)):
        result = one(move(a, b), got)
        assert result.tool_match and not result.argument_match and not result.agrees


def test_more_or_fewer_tools():
    for got in (move(call("a")), move(call("a"), call("b"), call("c"))):
        result = one(move(call("a"), call("b")), got)
        assert (result.type_match, result.tool_match, result.argument_match) == (True, False, None)


def test_final_answer_has_no_tool_or_argument_match():
    result = one(FINAL, move(text="Something else."))
    assert (result.type_match, result.tool_match, result.argument_match) == (True, None, None)
    assert result.agrees


def test_answer_instead_of_a_call_is_no_tool_match():
    result = one(move(call("t")), FINAL)
    assert (result.type_match, result.tool_match, result.argument_match) == (False, False, None)


def test_text_beside_a_call_is_ignored():
    assert one(move(call("t")), move(call("t"), text="I will look.")).agrees
    assert not one(FINAL, move(call("t"), text="I will look.")).agrees


@pytest.mark.parametrize("text", [None, " \n"])
def test_empty_answer_agrees_with_nothing(text):
    assert not one(FINAL, move(text=text)).agrees
    assert not one(move(call("t")), move(text=text)).agrees
    assert not one(move(text="\n\n"), move(text=text)).agrees


PARSED = move(call(TOOL_NAME, output={"text": "Shipped."}))


def test_final_answer_through_the_output_parser():
    # Its arguments are the text of the answer. This tool does not score texts.
    result = one(PARSED, move(call(TOOL_NAME, output={"text": "It is shipped."})))
    assert result.agrees and result.argument_match is None
    # n8n ends with the parser call and drops the other one.
    assert one(PARSED, move(call(TOOL_NAME, output={}), call("t"))).agrees


def test_parser_call_is_a_final_answer_and_not_a_tool_call():
    for recorded, got in ((PARSED, move(call("t"))), (move(call("t")), PARSED)):
        result = one(recorded, got)
        assert (result.type_match, result.tool_match, result.agrees) == (False, False, False)


def test_plain_answer_of_an_agent_with_a_parser():
    # The candidate does not use the tool that the prompt demands.
    result = one(PARSED, FINAL)
    assert (result.type_match, result.tool_match, result.agrees) == (True, False, False)
    # The recorded model did not use it, the candidate does.
    assert one(FINAL, PARSED).agrees


def test_other_text_through_the_parser_is_not_unstable():
    record = [("h/w1", trajectory("1", PARSED))]
    texts = [move(call(TOOL_NAME, output={"text": t})) for t in ("a", "b")]
    answers = [answer("1", 0, text, repeat=n) for n, text in enumerate(texts)]
    assert not compare(record, answers, repeats=2)[0].unstable


# Repeats and missing answers


def test_repeats_count_one_by_one_and_mark_unstable_steps():
    record = [("h/w1", trajectory("1", move(call("t", x=1)), FINAL))]
    answers = [
        answer("1", 0, move(call("t", x=1)), repeat=0),
        answer("1", 0, move(call("t", x=2)), repeat=1),
        answer("1", 1, FINAL, repeat=0),
        answer("1", 1, move(text="Other words."), repeat=1),
    ]
    steps = compare(record, answers, repeats=2)
    assert [s.unstable for s in steps] == [True, False]
    summary = summarize(steps)
    assert shares(summary)["step_agreement"] == (3, 4)
    assert shares(summary)["trajectory_agreement"] == (1, 2)
    assert summary.first_divergence == {0: 1}
    assert (summary.steps, summary.unstable) == (2, 1)


def test_two_different_wrong_moves_are_unstable():
    record = [("h/w1", trajectory("1", FINAL))]
    answers = [answer("1", 0, move(call("t", x=n)), repeat=n) for n in (0, 1)]
    (step,) = compare(record, answers, repeats=2)
    assert step.unstable
    same = [answer("1", 0, move(call("t", x=x)), repeat=n) for n, x in ((0, 1), (1, 1.0))]
    assert not compare(record, same, repeats=2)[0].unstable


def test_missing_and_failed_answers():
    failed = answer("1", 1, None, error="HTTP 500")
    record = [RECORD[0], RECORD[2]]
    summary = summarize(compare(record, [ANSWERS[0], failed, ANSWERS[4]]))
    assert summary.missing == 1
    assert shares(summary)["step_agreement"] == (1, 2)
    # Execution 1 is not complete, so nobody knows if it follows the record.
    assert shares(summary)["trajectory_agreement"] == (0, 1)
    assert summary.first_divergence == {0: 1}


def test_later_success_replaces_an_error():
    failed = answer("3", 0, None, error="HTTP 500")
    summary = summarize(compare(RECORD[2:3], [failed, answer("3", 0, FINAL)]))
    assert (summary.missing, summary.step_agreement.count) == (0, 1)


def test_same_execution_id_on_two_hosts():
    record = [("a/w1", trajectory("1", FINAL)), ("b/w1", trajectory("1", FINAL))]
    answers = [
        answer("1", 0, FINAL, source="a/w1"),
        answer("1", 0, move(call("t")), source="b/w1"),
    ]
    summary = summarize(compare(record, answers))
    assert shares(summary)["trajectory_agreement"] == (1, 2)
    assert summary.step_agreement.executions == 2


def test_no_answers_at_all():
    summary = summarize(compare(RECORD, []))
    assert summary.step_agreement.value is None and summary.missing == 8
    assert summarize([]).steps == 0


def test_grade_of_each_step():
    record = [("h/w1", trajectory(g, FINAL, fidelity=g)) for g in ("exact", "approx")]
    assert Counter(s.fidelity for s in compare(record, [])) == {"exact": 1, "approx": 1}


def test_first_divergence_is_the_first_of_several():
    wrong = move(call("t"))
    record = [("h/w1", trajectory("1", FINAL, FINAL, FINAL))]
    answers = [answer("1", 0, FINAL), answer("1", 1, wrong), answer("1", 2, wrong)]
    assert summarize(compare(record, answers)).first_divergence == {1: 1}


def test_repeats_of_one_execution_stay_together_in_the_interval():
    record = [("h/w1", trajectory(str(n), FINAL)) for n in range(10)]
    answers = [
        answer(str(n), 0, FINAL if n % 2 else move(call("t")), repeat=k)
        for n in range(10)
        for k in range(3)
    ]
    agreement = summarize(compare(record, answers, repeats=3)).trajectory_agreement
    assert (agreement.total, agreement.executions) == (30, 10)
    assert agreement.interval == (0.2, 0.8)


# Tools


def test_example_per_tool():
    rows = {t.name: t for t in per_tool(compare(RECORD, ANSWERS))}
    # Answers to recorded calls, called again, same calls, called without a record.
    assert {
        name: (t.called.total, t.called.count, t.same_calls.count, t.extra)
        for name, t in rows.items()
    } == {
        "calc": (1, 1, 1, 1),  # recorded in 2/0, extra in 4/1
        "label": (1, 0, 0, 0),
        "look": (3, 3, 2, 1),  # 2/0 has other arguments, 3/0 is extra
    }
    assert list(rows) == sorted(rows)


def test_number_of_calls_per_tool():
    a, b = call("t", x=1), call("t", x=2)
    record = [("h/w1", trajectory("1", move(a, b)))]
    (row,) = per_tool(compare(record, [answer("1", 0, move(a))]))
    assert (row.called.count, row.same_calls.count, row.same_calls.total) == (1, 0, 1)


def test_parser_in_the_list_of_tools():
    record = [("h/w1", trajectory("1", PARSED))]
    (row,) = per_tool(compare(record, [answer("1", 0, PARSED)]))
    # The arguments are the text of the answer, so nobody knows if the calls are equal.
    assert (row.name, row.called.count, row.same_calls.total) == (TOOL_NAME, 1, 0)


# Cost


def tokens(i, o, estimated=False):
    return {"input_tokens": i, "output_tokens": o, "estimated": estimated}


def test_cost_covers_answers_with_usage_on_both_sides():
    usage = Usage(input_tokens=100, output_tokens=10, estimated=False)
    record = [
        ("h/w1", trajectory("1", FINAL, FINAL, usage=usage)),
        ("h/w1", trajectory("2", FINAL)),
    ]
    answers = [
        answer("1", 0, FINAL, usage=tokens(90, 20)),
        answer("1", 0, FINAL, repeat=1, usage=tokens(91, 21)),
        answer("1", 1, FINAL),  # the server sent no usage
        answer("2", 0, FINAL, usage=tokens(5, 5)),  # the record has none
    ]
    cost = summarize(compare(record, answers, repeats=2)).cost
    assert (cost.answers, cost.left_out, cost.estimated) == (2, 2, 0)
    assert (cost.recorded_input, cost.recorded_output) == (200, 20)
    assert (cost.input, cost.output) == (181, 41)


def test_estimated_usage_is_counted():
    usage = Usage(input_tokens=100, output_tokens=10, estimated=True)
    record = [("h/w1", trajectory("1", FINAL, usage=usage))]
    cost = summarize(compare(record, [answer("1", 0, FINAL, usage=tokens(1, 1))])).cost
    assert cost.estimated == 1


def test_intervals_from_10_executions():
    record = [("h/w1", trajectory(str(n), FINAL, FINAL)) for n in range(10)]
    answers = [
        answer(str(n), step, FINAL if n % 2 else move(call("t")))
        for n in range(10)
        for step in (0, 1)
    ]
    summary = summarize(compare(record, answers))
    assert summary.step_agreement.interval == (0.2, 0.8)
    assert summary.trajectory_agreement.interval == (0.2, 0.8)
    assert summary.tool_match.interval is None
