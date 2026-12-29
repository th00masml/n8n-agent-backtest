from typer.testing import CliRunner

from n8n_agent_backtest.cli import app

COMMANDS = ["snapshot", "extract", "inspect", "replay", "report", "run"]


def test_help_lists_six_commands():
    result = CliRunner().invoke(app, ["--help"])
    assert result.exit_code == 0
    for name in COMMANDS:
        assert name in result.output
