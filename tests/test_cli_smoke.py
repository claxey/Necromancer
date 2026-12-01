from typer.testing import CliRunner

from necromancer.cli.main import app

runner = CliRunner()


def test_help_lists_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "exhume" in result.output
    assert "autopsy" in result.output


def test_resurrect_help_lists_options():
    result = runner.invoke(app, ["resurrect", "--help"], env={"COLUMNS": "200"})
    assert result.exit_code == 0
    for option in ("--max-attempts", "--max-llm-calls", "--no-llm", "--force"):
        assert option in result.output
