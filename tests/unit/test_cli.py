import pytest
from typer.testing import CliRunner

from n8n_retrace.cli import app

COMMANDS = ["snapshot", "extract", "inspect", "replay", "report", "run"]


def test_help_lists_six_commands():
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in COMMANDS:
        assert name in result.output


@pytest.mark.parametrize(
    "name", [c for c in COMMANDS if c not in ("snapshot", "extract", "inspect")]
)
def test_stub_exits_with_code_2(name):
    result = CliRunner().invoke(app, [name])
    assert result.exit_code == 2
    assert "not implemented" in result.output
