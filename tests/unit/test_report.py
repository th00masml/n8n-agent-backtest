import json
import re
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from n8n_agent_backtest.cli import app

FIXTURES = Path(__file__).parents[1] / "fixtures" / "report"
RUN = Path(".backtest") / "runs" / "demo"


@pytest.fixture(autouse=True)
def run(tmp_path, monkeypatch):
    """The fixture run: S1 to S5 three times, S12 (output parser) and S13 (approx) once.

    The candidate is the contrarian model. The baseline has two repeats.
    """
    monkeypatch.chdir(tmp_path)
    shutil.copytree(FIXTURES / "run", RUN)


def invoke(*args):
    return CliRunner().invoke(app, ["report", "demo", *args])


def report():
    return json.loads((RUN / "report.json").read_text("utf-8"))


def html():
    return (RUN / "report.html").read_text("utf-8")


def edit_config(**changes):
    path = RUN / "config.json"
    config = json.loads(path.read_text("utf-8"))
    arguments = changes.pop("arguments", {})
    config = {**config, **changes, "arguments": {**config["arguments"], **arguments}}
    path.write_text(json.dumps(config), encoding="utf-8")


def edit_results(change):
    """Apply `change` to each result. It returns the new result, or None to drop it."""
    path = RUN / "results.jsonl"
    lines = [change(json.loads(line)) for line in path.read_text("utf-8").splitlines()]
    text = "".join(json.dumps(line) + "\n" for line in lines if line)
    path.write_text(text, encoding="utf-8")


def without_baseline():
    edit_config(arguments={"baseline_model": None, "baseline_repeats": None})
    edit_results(lambda r: r if r["side"] == "candidate" else None)


# report.json


@pytest.mark.parametrize("name", ["report.json", "report.md", "report.html"])
def test_report_equals_the_stored_copy(name):
    result = invoke("--prices", str(FIXTURES / "prices.yaml"))
    assert result.exit_code == 0, result.output
    assert (RUN / name).read_text("utf-8") == (FIXTURES / name).read_text("utf-8")


def test_grades_are_separate():
    invoke()
    grades = report()["grades"]
    assert grades["exact"]["candidate"]["metrics"]["step_agreement"]["executions"] == 16
    assert grades["approx"]["candidate"]["metrics"]["step_agreement"]["executions"] == 1


def test_loose_arguments():
    def shout(r):
        for c in (r["message"] or {}).get("tool_calls", []):
            c["arguments"] = {k: str(v).upper() for k, v in c["arguments"].items()}
        return r

    edit_results(shout)

    def same_arguments():
        return report()["grades"]["exact"]["baseline"]["metrics"]["argument_match"]["share"]

    invoke()
    assert same_arguments() < 1 and report()["args_compare"] == "strict"
    invoke("--args-compare", "loose")
    assert same_arguments() == 1 and report()["args_compare"] == "loose"


def test_report_json_has_no_content():
    invoke()
    text = (RUN / "report.json").read_text("utf-8")
    assert "orders/1024" not in text and "order number" not in text


def test_two_reports_are_equal():
    invoke()
    first = {p.name: p.read_bytes() for p in RUN.glob("report.*")}
    invoke()
    assert len(first) == 3
    assert first == {p.name: p.read_bytes() for p in RUN.glob("report.*")}


# Markdown and console


def test_markdown_has_one_table():
    invoke()
    text = (RUN / "report.md").read_text("utf-8")
    assert len(re.findall(r"^\|[ :|-]+\|$", text, re.M)) == 1
    s = report()["grades"]["exact"]["candidate"]["metrics"]["step_agreement"]
    assert f"{s['count']} of {s['total']} ({100 * s['share']:.1f}%, 95% interval" in text


def test_counts_alone_below_10_executions():
    invoke()
    row = next(
        line
        for line in (RUN / "report.md").read_text("utf-8").splitlines()
        if line.startswith("| approx | Step agreement")
    )
    assert re.search(r"\d of \d", row) and "%" not in row


def test_noise_floor_that_was_not_measured():
    without_baseline()
    result = invoke()
    assert "noise floor: not measured" in result.output
    assert "noise floor: not measured" in (RUN / "report.md").read_text("utf-8")
    assert "noise floor: not measured" in html()
    assert report()["run"]["baseline"] is None
    assert report()["grades"]["exact"]["baseline"] is None


def test_baseline_without_answers_is_not_measured():
    edit_results(lambda r: r if r["side"] == "candidate" else None)
    result = invoke()
    assert "noise floor: not measured" in result.output and "exact, baseline: 64" in result.output
    assert "noise floor: not measured" in html() and "noise floor: no" not in html().replace(
        "noise floor: not measured", ""
    )
    assert "| exact | Step agreement | 25 of 32" in (RUN / "report.md").read_text("utf-8")
    assert (RUN / "report.md").read_text("utf-8").count("| not measured |") == 10


def test_console_shows_the_measured_noise_floor():
    assert "exact: step agreement 25 of 32 (78.1%, 95% interval 65.5% to 90.0%), " in (
        output := invoke().output
    )
    assert "noise floor: 64 of 64 (100.0%" in output


def edit_trajectories(change):
    path = RUN / "trajectories.jsonl"
    lines = [change(json.loads(line)) for line in path.read_text("utf-8").splitlines()]
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def test_noise_floor_covers_only_the_record_of_the_baseline_model():
    def older(line):
        if int(line["trajectory"]["execution_id"]) < 10 and "5678" in line["source"]:
            line["trajectory"]["recorded_model"] = "old-model"
        return line

    edit_trajectories(older)  # S1, three executions with one step
    result = invoke()
    exact = report()["grades"]["exact"]
    assert exact["baseline"]["metrics"]["step_agreement"]["total"] == 64 - 3 * 2
    assert exact["candidate"]["metrics"]["step_agreement"]["total"] == 32
    assert "old-model" in result.output and "noise floor" in result.output.split("note:")[1]


def test_baseline_that_is_not_the_recorded_model():
    edit_config(arguments={"baseline_model": "vendor/fake-1"})
    assert "note: the baseline vendor/fake-1 has another name" in invoke().output
    assert report()["grades"]["exact"]["baseline"]["metrics"]["step_agreement"]["total"] == 64


def test_default_number_of_baseline_repeats():
    edit_config(arguments={"baseline_repeats": None})
    invoke()
    assert report()["run"]["baseline"]["repeats"] == 1
    assert report()["grades"]["exact"]["baseline"]["metrics"]["step_agreement"]["total"] == 32


def test_notes_about_the_temperature():
    edit_config(without_temperature=["candidate"])
    output = invoke().output
    assert "note: candidate: the endpoint does not accept a temperature" in output
    assert "note: baseline" not in output
    edit_config(without_temperature=["baseline"])
    assert "note: baseline: the endpoint does not accept a temperature" in invoke().output


def test_replaced_system_prompt():
    edit_config(system_prompt="Be brief.")
    invoke()
    assert "system prompt replaced" in (RUN / "report.md").read_text("utf-8")
    assert "<td>replaced</td>" in html() and "Be brief." not in html()


def test_only_executions_with_an_answer_are_replayed():
    kept = []

    def first_five(r):
        if r["side"] == "candidate" and len(kept) < 5:
            kept.append(r["execution_id"])
            return r

    edit_results(first_five)
    result = invoke()
    assert report()["grades"]["exact"]["candidate"]["executions"] == len(set(kept))
    assert report()["grades"]["approx"]["candidate"]["executions"] == 0
    assert "--run-id demo" in result.output


def test_missing_answers_are_reported():
    edit_results(lambda r: {**r, "error": "HTTP 500", "message": None} if r["step"] == 1 else r)
    result = invoke()
    missing = report()["grades"]["exact"]["candidate"]["missing"]
    assert missing > 0
    for text in (result.output, (RUN / "report.md").read_text("utf-8"), html()):
        assert f"{missing} " in text and "without an answer" in text


def test_run_from_before_the_counts_of_extract():
    path = RUN / "config.json"
    config = json.loads(path.read_text("utf-8"))
    del config["extraction"]
    path.write_text(json.dumps(config), encoding="utf-8")
    assert invoke().exit_code == 0
    assert report()["extraction"] is None and "not recorded" in html()


# HTML


def test_html_sections_are_in_order():
    invoke()
    assert re.findall(r"<h2>(.*?)</h2>", html()) == [
        "Run",
        "Executions",
        "Agreement",
        "Agreement per tool",
        "First divergence",
        "Cost",
        "Changed steps",
    ]


def test_html_loads_nothing():
    invoke()
    page = html()
    assert "default-src 'none'" in page
    assert not re.search(r"<(script|link|img|iframe|object|embed|base)\b", page)
    assert not re.search(r"\b(src|href|action)\s*=|url\(|@import", page)


def test_changed_steps_are_side_by_side():
    invoke()
    changed = html().split("<h2>Changed steps</h2>")[1]
    assert "orders/1042" in changed and "orders/1024" in changed
    assert "Please give me your order number." in changed
    steps = {(c["execution_id"], c["step"]) for c in report()["changed_steps"]}
    assert len(steps) == changed.count('class="step"') == 7


def test_reason_of_each_change():
    invoke()
    reasons = sorted(c["reason"] for c in report()["changed_steps"])
    assert reasons == sorted(["type"] * 3 + ["tools"] * 2 + ["arguments"] * 2)


def test_equal_repeats_are_shown_once():
    edit_config(arguments={"repeats": 2})
    path = RUN / "results.jsonl"
    lines = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    again = [{**r, "repeat": 1} for r in lines if r["side"] == "candidate"]
    path.write_text("".join(json.dumps(r) + "\n" for r in lines + again), encoding="utf-8")
    invoke()
    assert len(report()["changed_steps"]) == 14
    changed = html().split("<h2>Changed steps</h2>")[1]
    assert changed.count('class="step"') == changed.count("repeats 0, 1") == 7


def test_different_texts_of_the_repeats_are_all_shown():
    edit_config(arguments={"repeats": 3})
    path = RUN / "results.jsonl"
    lines = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    base = next(
        r for r in lines if (r["side"], r["execution_id"], r["step"]) == ("candidate", "10", 0)
    )
    texts = ["Which order?", "I refunded it.", "Which order?"]
    more = [
        {**base, "repeat": n, "message": {"content": text, "tool_calls": []}}
        for n, text in enumerate(texts)
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in more), encoding="utf-8")
    invoke()
    changed = html().split("<h2>Changed steps</h2>")[1]
    assert changed.count("Which order?") == changed.count("I refunded it.") == 1
    assert "repeats 0, 2" in changed and "repeats 1<" in changed
    invoke("--no-content")  # without the texts, the three answers look the same
    assert "repeats 0, 1, 2" in html()


def unstable_row():
    return re.search(r"Unstable steps</th><td>(.*?)</td><td>(.*?)</td>", html()).groups()


def test_unstable_steps_need_repeats():
    invoke()
    assert unstable_row() == ("not measured", "0 of 32")
    changed = []

    def one_other_move(r):
        if r["side"] == "baseline" and r["repeat"] == 1 and not changed:
            changed.append(r)
            r["message"] = {"content": None, "tool_calls": []}
        return r

    edit_results(one_other_move)
    edit_config(arguments={"model": "fake-1", "repeats": 2})
    edit_results(lambda r: {**r, "side": "candidate"} if r["side"] == "baseline" else None)
    invoke()
    assert unstable_row() == ("1 of 32", "not measured")
    assert "unstable: the repeats differ" in html()


def test_arguments_of_the_parser_are_not_compared():
    invoke()
    row = next(
        t
        for t in report()["grades"]["exact"]["candidate"]["tools"]
        if t["name"] == "format_final_json_response"
    )
    assert (row["called"]["count"], row["same_calls"]["total"]) == (1, 0)
    assert re.search(r"format_final_json_response</th><td>1 of 1</td><td>not compared</td>", html())


def test_other_final_answers_are_shown():
    def reword(r):
        if r["side"] == "candidate" and r["message"]["content"]:
            r["message"]["content"] = "In other <b>words</b>."
        return r

    edit_results(reword)
    invoke()
    assert "In other &lt;b&gt;words&lt;/b&gt;." in html() and "<b>words" not in html()
    assert "Final answers with another text: " in html() and html().count('class="final"') > 10


def test_no_content():
    edit_results(lambda r: {**r, "message": {**r["message"], "content": "SECRET-TEXT"}})
    invoke("--no-content")
    page = html()
    assert "SECRET-TEXT" not in page
    for text in ("orders/10", "order number", "channels", "42.5"):
        assert text not in page
    assert page.count('class="step"') == 7 and "Look_up_order" in page and "path" in page
    assert "Texts and argument values are left out" in page
    # Three changes are between a text and a call.
    assert page.count("text, left out") == 3 and "no text and no call" not in page


def test_no_content_hides_arguments_that_are_no_json():
    call = {"id": None, "name": "t", "arguments": '{"mail": "a@b.example'}
    message = {"content": None, "tool_calls": [call]}
    edit_results(lambda r: {**r, "message": message})
    invoke("--no-content")
    assert "a@b.example" not in html() and "no JSON object" in html()


def test_odd_characters_and_arguments():
    deep = []
    for _ in range(600):
        deep = [deep]
    odd = [{"id": None, "name": "x\ud83d", "arguments": a} for a in ("{broken", None, {"a": deep})]
    message = {"content": "\ud83d", "tool_calls": odd}
    edit_results(lambda r: {**r, "message": message} if r["side"] == "candidate" else r)
    assert invoke().exit_code == 0
    assert "{broken" in html()
    assert invoke("--no-content").exit_code == 0


# Prices


PRICES = """
currency: EUR
models:
  fake-1: {input: 1.0, output: 10}
  contrarian: {input: 0.5, output: 2}
"""


def test_prices():
    Path("prices.yaml").write_text(PRICES, encoding="utf-8")
    assert invoke("--prices", "prices.yaml").exit_code == 0
    cost = report()["grades"]["exact"]["candidate"]["cost"]
    recorded = (cost["recorded_input"] * 1.0 + cost["recorded_output"] * 10) / 1_000_000
    new = (cost["input"] * 0.5 + cost["output"] * 2) / 1_000_000
    assert cost["recorded_price"] == pytest.approx(recorded)
    assert cost["price"] == pytest.approx(new)
    baseline = report()["grades"]["exact"]["baseline"]["cost"]
    assert baseline["price"] == pytest.approx(baseline["recorded_price"])
    assert report()["currency"] == "EUR" and "EUR" in html()


def test_no_price_without_token_counts():
    edit_results(lambda r: {**r, "usage": None})
    invoke("--prices", str(FIXTURES / "prices.yaml"))
    cost = report()["grades"]["exact"]["candidate"]["cost"]
    assert cost["price"] is None and cost["recorded_price"] is None
    assert "0.000000" not in html()


def test_model_without_a_price():
    Path("prices.yaml").write_text("models:\n  fake-1: {input: 1, output: 1}\n", encoding="utf-8")
    result = invoke("--prices", "prices.yaml")
    assert result.exit_code == 0 and "no price for contrarian" in result.output
    cost = report()["grades"]["exact"]["candidate"]["cost"]
    assert cost["price"] is None and cost["recorded_price"] > 0


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[1]",
        "models: {fake-1: 3}",
        "models: {fake-1: {input: 1}}",
        "models: {fake-1: {input: -1, output: 1}}",
        "models: {fake-1: {input: .nan, output: 1}}",
        "fake-1: {input: 1, output: 1}",
        "{",
        "models: {2026-13-45: {input: 1, output: 1}}",
        "currency: 2026-02-30",
    ],
)
def test_bad_prices(text):
    Path("prices.yaml").write_text(text, encoding="utf-8")
    result = invoke("--prices", "prices.yaml")
    assert result.exit_code == 2 and "prices.yaml" in result.output
    assert not (RUN / "report.json").exists()


def test_prices_file_that_is_missing():
    assert invoke("--prices", "none.yaml").exit_code == 2


# Exit codes


def test_fail_under():
    invoke()
    share = report()["grades"]["exact"]["candidate"]["metrics"]["step_agreement"]["share"]
    assert invoke("--fail-under", str(share)).exit_code == 0
    result = invoke("--fail-under", str(share + 0.001))
    assert result.exit_code == 1 and "exact" in result.output
    assert (RUN / "report.html").exists()


def test_fail_under_looks_at_each_grade():
    def fail_approx(r):
        wrong = r["side"] == "candidate" and r["execution_id"] == approx_id
        return {**r, "message": {"content": None, "tool_calls": []}} if wrong else r

    lines = (RUN / "trajectories.jsonl").read_text("utf-8").splitlines()
    found = [json.loads(line)["trajectory"] for line in lines]
    (approx_id,) = [t["execution_id"] for t in found if t["fidelity"] == "approx"]
    edit_results(fail_approx)
    result = invoke("--fail-under", "0.5")
    assert result.exit_code == 1 and "approx" in result.output


def test_missing_answers_count_against_fail_under():
    agreeing = {"side": "candidate", "execution_id": "7", "step": 0}
    edit_results(lambda r: r if agreeing.items() <= r.items() else None)
    invoke()
    s = report()["grades"]["exact"]["candidate"]["metrics"]["step_agreement"]
    assert s["share"] == 1
    result = invoke("--fail-under", "0.5")
    assert result.exit_code == 1
    assert "exact 1 of 32, 31 of them without an answer" in result.output


@pytest.mark.parametrize("value", ["-0.1", "1.1", "90"])
def test_fail_under_is_a_share(value):
    assert invoke("--fail-under", value).exit_code == 2


def test_run_without_answers():
    (RUN / "results.jsonl").unlink()
    result = invoke()
    assert result.exit_code == 2 and "no answers" in result.output


@pytest.mark.parametrize("name", ["other", "../runs/demo"])
def test_unknown_run(name):
    assert CliRunner().invoke(app, ["report", name]).exit_code == 2


@pytest.mark.parametrize("key", ["without_temperature", "endpoint_host", "run_id", "repeats"])
def test_config_without_a_key(key):
    path = RUN / "config.json"
    config = json.loads(path.read_text("utf-8"))
    del (config["arguments"] if key == "repeats" else config)[key]
    path.write_text(json.dumps(config), encoding="utf-8")
    result = invoke()
    assert result.exit_code == 2 and "config.json" in result.output and key in result.output


@pytest.mark.parametrize("line", [b"{}", b"1", b"null"])
def test_line_that_is_no_result(line):
    with (RUN / "results.jsonl").open("ab") as file:
        file.write(line + b"\n")
    result = invoke()
    assert result.exit_code == 2 and "results.jsonl" in result.output


@pytest.mark.parametrize("line", [b"\xff\xfe", b"\0\0\0", b'{"side": "cand'])
def test_line_that_was_cut_off_is_ignored(line):
    with (RUN / "results.jsonl").open("ab") as file:
        file.write(line)
    assert invoke().exit_code == 0


def test_damaged_run():
    (RUN / "config.json").write_text("{}", encoding="utf-8")
    result = invoke()
    assert result.exit_code == 2 and "config.json" in result.output


def test_a_tool_that_only_the_candidate_called_has_a_row():
    call = {"id": None, "name": "New_tool", "arguments": "{}"}
    message = {"content": None, "tool_calls": [call]}
    edit_results(lambda r: {**r, "message": message} if r["side"] == "candidate" else r)
    invoke()
    rows = {t["name"]: t for t in report()["grades"]["exact"]["candidate"]["tools"]}
    assert (rows["New_tool"]["called"]["total"], rows["New_tool"]["extra"]) == (0, 32)
    assert ">New_tool</th><td>no cases</td><td>no cases</td>" in html()


def test_new_token_counts_stand_in_the_new_columns():
    edit_results(lambda r: {**r, "usage": {"input_tokens": 1000, "output_tokens": 7}})
    invoke()
    row = re.search(r">candidate</th>(.*?)</tr>", html()).group(1)
    assert re.findall(r">([^<>]+)</td>", row) == ["32 of 32", "1614", "32000", "444", "224"]


def test_a_model_name_does_not_break_the_markdown_table():
    edit_config(arguments={"model": "a|b\nc"})
    invoke()
    assert r"Candidate: a\|b c, system prompt" in (RUN / "report.md").read_text("utf-8")
