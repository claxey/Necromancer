"""CLI tests. Settings, the embedder, and the GitHub download are replaced with fakes,
so these never read the real .env, load a model, or touch the network."""

import pytest
from typer.testing import CliRunner

from necromancer.cli import main
from necromancer.core.config import Settings
from necromancer.core.errors import LLMUnavailableError, NetworkError, SourceNotFoundError
from necromancer.core.llm import FakeEmbedder, FakeProvider
from necromancer.core.workspace import Workspace
from tests.helpers import FakeRegistry, fixture_files

SUMMARY = "Graveyard is a small Python 2 tool that turns CSV files into HTML reports."

URL = "https://github.com/ghost/graveyard"
runner = CliRunner()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(workspaces_dir=tmp_path / "workspaces")


@pytest.fixture(autouse=True)
def fakes(monkeypatch, settings, fixture_zip):
    """Fake settings, embedder, LLM, registry, and download. Tests can override `state`."""
    state = {
        "embedder": FakeEmbedder(),
        "download": lambda url: fixture_zip,
        "provider": lambda s: FakeProvider(reply=SUMMARY),
        "registry": FakeRegistry(),
    }
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "get_embedder", lambda s: state["embedder"])
    monkeypatch.setattr(main, "get_provider", lambda s: state["provider"](s))
    monkeypatch.setattr(main, "get_fetch_json", lambda: state["registry"])
    monkeypatch.setattr(
        "necromancer.core.sources.github.http_download", lambda url: state["download"](url)
    )
    return state


def run(*args):
    return runner.invoke(main.app, list(args))


def assert_clean_failure(result):
    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


# ---------- exhume: success ----------


def test_exhume_success(settings):
    result = run("exhume", URL)
    assert result.exit_code == 0, result.output
    ws_path = settings.workspaces_dir / "ghost__graveyard"
    assert f"Exhumed ghost/graveyard into {ws_path}" in result.output
    assert f"{len(fixture_files())} files" in result.output
    assert "chunks indexed" in result.output
    assert f"Next: necromancer autopsy {ws_path}" in result.output
    assert "> Downloading" in result.output  # progress messages are shown
    meta = Workspace(ws_path).load_meta()
    assert meta.indexed is True


def test_exhume_dest_option(tmp_path):
    dest = tmp_path / "grave"
    result = run("exhume", URL, "--dest", str(dest))
    assert result.exit_code == 0, result.output
    assert (dest / "repo" / "README.md").is_file()


def test_exhume_no_index(settings):
    result = run("exhume", URL, "--no-index")
    assert result.exit_code == 0, result.output
    assert "Indexing skipped" in result.output
    ws = Workspace(settings.workspaces_dir / "ghost__graveyard")
    assert ws.load_meta().indexed is False
    assert not ws.index_dir.exists()


def test_exhume_force_replaces(settings):
    assert run("exhume", URL).exit_code == 0
    result = run("exhume", URL, "--force")
    assert result.exit_code == 0, result.output


# ---------- exhume: expected failures (exit 1, no traceback) ----------


@pytest.mark.parametrize(
    "bad", ["https://gitlab.com/a/b", "https://github.com/ghost", "not a url"]
)
def test_exhume_invalid_url(settings, bad):
    result = run("exhume", bad)
    assert_clean_failure(result)
    assert "Error:" in result.output
    assert not settings.workspaces_dir.exists()


def test_exhume_existing_workspace_needs_force():
    assert run("exhume", URL).exit_code == 0
    result = run("exhume", URL)
    assert_clean_failure(result)
    assert "--force" in result.output


def test_exhume_repo_not_found(settings, fakes):
    def missing(url):
        raise SourceNotFoundError("nothing there")

    fakes["download"] = missing
    result = run("exhume", URL)
    assert_clean_failure(result)
    assert "ghost/graveyard was not found" in result.output
    assert not (settings.workspaces_dir / "ghost__graveyard").exists()


def test_exhume_network_error(fakes):
    def down(url):
        raise NetworkError("Could not download: connection refused")

    fakes["download"] = down
    result = run("exhume", URL)
    assert_clean_failure(result)
    assert "connection refused" in result.output


# ---------- exhume: indexing fails but files are kept (exit 0, warning) ----------


def test_exhume_index_failure_warns_and_keeps_files(settings, fakes):
    fakes["embedder"] = FakeEmbedder(fail=True)
    result = run("exhume", URL)
    assert result.exit_code == 0, result.output
    assert "Warning: the files were downloaded, but indexing failed" in result.output
    assert f"necromancer exhume {URL} --force" in result.output
    ws = Workspace(settings.workspaces_dir / "ghost__graveyard")
    assert (ws.repo_dir / "README.md").is_file()
    assert ws.load_meta().indexed is False
    assert "Traceback" not in result.output


# ---------- autopsy ----------


@pytest.fixture
def exhumed(settings) -> Workspace:
    assert run("exhume", URL).exit_code == 0
    return Workspace(settings.workspaces_dir / "ghost__graveyard")


def test_autopsy_success(exhumed):
    result = run("autopsy", str(exhumed.path))
    assert result.exit_code == 0, result.output
    assert f"Wrote {exhumed.report_path}" in result.output
    assert "Overall risk: Critical" in result.output
    assert "  - " in result.output  # the score reasons are listed
    assert "> Checking" in result.output  # progress is shown
    md = exhumed.report_path.read_text(encoding="utf-8")
    assert md.startswith("# 🪦 Autopsy Report: ghost/graveyard")
    assert SUMMARY in md


def test_autopsy_output_option(exhumed, tmp_path):
    out = tmp_path / "report.md"
    result = run("autopsy", str(exhumed.path), "--output", str(out))
    assert result.exit_code == 0, result.output
    assert f"Wrote {out}" in result.output
    assert out.is_file()
    assert not exhumed.report_path.exists()


def test_autopsy_missing_workspace(tmp_path):
    result = run("autopsy", str(tmp_path / "nowhere"))
    assert_clean_failure(result)
    assert "not a Necromancer workspace" in result.output
    assert "necromancer exhume" in result.output


def test_autopsy_workspace_without_index(settings):
    assert run("exhume", URL, "--no-index").exit_code == 0
    result = run("autopsy", str(settings.workspaces_dir / "ghost__graveyard"))
    assert_clean_failure(result)
    assert "--force" in result.output


def test_autopsy_without_llm_still_writes_report(exhumed, fakes):
    def no_key(settings):
        raise LLMUnavailableError("GROQ_API_KEY is not set. Copy .env.example to .env.")

    fakes["provider"] = no_key
    result = run("autopsy", str(exhumed.path))
    assert result.exit_code == 0, result.output
    assert "Warning: Summary unavailable: GROQ_API_KEY is not set." in result.output
    assert "Traceback" not in result.output
    md = exhumed.report_path.read_text(encoding="utf-8")
    assert "_Summary unavailable: GROQ_API_KEY is not set." in md
    assert "## Dependencies" in md and "| nose |" in md


def test_autopsy_registry_offline_warns(exhumed, fakes):
    fakes["registry"] = FakeRegistry(offline=True)
    result = run("autopsy", str(exhumed.path))
    assert result.exit_code == 0, result.output
    assert "Warning:" in result.output
    assert "registry unavailable" in result.output


def test_autopsy_closes_the_provider(exhumed, fakes):
    closed = []

    class ClosingProvider(FakeProvider):
        def close(self):
            closed.append(True)

    fakes["provider"] = lambda s: ClosingProvider(reply=SUMMARY)
    assert run("autopsy", str(exhumed.path)).exit_code == 0
    assert closed == [True]
