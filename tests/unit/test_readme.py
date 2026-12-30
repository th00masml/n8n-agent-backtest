"""The README and the CLI must agree. scripts/check_readme.py runs the commands for real."""

import re
import shlex
import sys
import tomllib
from pathlib import Path

import typer

from n8n_agent_backtest.cli import app

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import readme_art  # noqa: E402
from check_readme import commands, fill  # noqa: E402

README = (ROOT / "README.md").read_text("utf-8")
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]


def test_quickstart_has_five_commands_in_order_and_then_run():
    section = README.split("## Quickstart")[1].split("\n## ")[0]
    names = [shlex.split(line)[1] for line in commands(section)]
    assert names == ["snapshot", "extract", "inspect", "replay", "report", "run"]


def test_readme_uses_only_options_that_exist():
    known = typer.main.get_command(app).commands
    lines = commands(README)
    assert any(line.startswith("n8n-agent-backtest run ") for line in lines)
    for line in lines:
        _, name, *rest = shlex.split(line)
        options = {opt for param in known[name].params for opt in param.opts}
        required = {p.opts[0] for p in known[name].params if p.required and p.opts[0][0] == "-"}
        used = {word for word in rest if word.startswith("--")}
        assert required <= used <= options, line


def test_options_in_the_text_and_in_the_docker_lines_exist():
    known = typer.main.get_command(app).commands
    ours = {opt for command in known.values() for param in command.params for opt in param.opts}
    others = {"--help", "--rm", "--user", "--add-host", "--build"}  # docker
    assert set(re.findall(r"(?<![\w-])--[a-z][\w-]*", README)) <= ours | others
    docker = re.findall(r"^docker run .*? n8n-agent-backtest (?!--help)(.+)$", README, re.MULTILINE)
    assert len(docker) == 2  # one for each kind of shell
    for line in docker:
        name, *rest = shlex.split(line)
        options = {opt for param in known[name].params for opt in param.opts}
        assert {word for word in rest if word.startswith("--")} <= options, line
    assert README.count("-e N8N_API_KEY") == len(docker)


def test_every_placeholder_is_filled():
    values = {
        name: "x"
        for name in ("N8N_URL", "WORKFLOW_ID", "EXECUTION_ID", "RUN_ID", "MODEL", "MODEL_URL")
        + ("RECORDED_MODEL", "RECORDED_MODEL_URL")
    }
    for line in commands(README):
        assert not re.search(r"\b[A-Z][A-Z0-9]*(_[A-Z0-9]+)+\b", fill(line, values)), line


def test_a_longer_placeholder_is_not_cut():
    assert fill("a MODEL MODEL_URL", {"MODEL": "m", "MODEL_URL": "u"}) == "a m u"


def test_docs_follow_the_writing_rules():
    for path in (ROOT / "README.md", *(ROOT / "docs").glob("*.md")):
        text = path.read_text("utf-8")
        assert "\u2014" not in text, path
        assert not re.search("[\U0001f300-\U0001faff\u2600-\u27bf]", text), path


def test_links_work_outside_the_repository():
    # PyPI shows the README without the files beside it.
    targets = re.findall(r"\]\(([^)]+)\)", README)
    ours = [t for t in targets if "th00masml/n8n-agent-backtest/" in t]
    assert len(ours) == len(targets) > 5
    for target in ours:
        path = re.fullmatch(
            r"https://\S+?/n8n-agent-backtest/(?:(?:blob|tree)/)?v([^/]+)/(.+)", target
        )
        assert path and path[1] == VERSION and (ROOT / path[2]).exists(), target


def test_each_picture_exists_and_has_an_alt_text():
    images = re.findall(r"<img [^>]*>", README)
    ours = [i for i in images if "raw.githubusercontent.com" in i]
    assert len(ours) == 13
    for image in images:
        assert re.search(r' alt="[^"]*"', image), image
    for image in ours:
        path = re.search(r'src="https://raw\.\S+?/n8n-agent-backtest/v([^/]+)/([^"]+)"', image)
        assert path and path[1] == VERSION and (ROOT / path[2]).is_file(), image


def test_the_pictures_are_what_the_script_draws():
    pictures = readme_art.build()
    assert {path.name for path in readme_art.OUT.iterdir()} == set(pictures)
    for name, content in pictures.items():
        assert (readme_art.OUT / name).read_bytes() == content.encode(), name


def test_the_alt_texts_have_the_numbers_of_the_cards():
    for name, content in readme_art.build().items():
        if name.startswith("card-"):
            desc = re.search("<desc>(.*)</desc>", content)[1]
            assert f'{name}" width=' in README and f'alt="{desc}"' in README, name
