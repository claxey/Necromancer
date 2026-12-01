"""End-to-end `necromancer resurrect <workspace>` runs on the Python 2 fixtures.

The CLI runs for real through Typer's `CliRunner`. Only the edges are replaced:

- settings: an in-memory `Settings` (the real .env is never read; cwd is a temp folder);
- the LLM: `main.get_provider` returns a `FakeProvider` the test keeps;
- the registry: `main.get_fetch_json` returns `FakeRegistry`;
- the install step: a fake `InstallFn` that runs no pip and hands back a fake
  sandbox venv whose python is this test run's interpreter (it has pytest);
- the test step: a fake `RunTestsFn` that runs the fixture's tests with that
  interpreter's pytest in a child process, in the copy the loop hands it;
- the autopsy summary: the autopsy that resurrect runs (no stored autopsy.json)
  gets its own FakeProvider, so the CLI's provider sees only fix-loop prompts.

The CLI does not expose `install`/`run_tests_fn`/`embedder`, so `main.core_resurrect`
is wrapped to pass them to the real `orchestrate.resurrect`; everything else is the
CLI's own call.
"""

import os
import subprocess
import sys
import tempfile
import time
from functools import partial
from pathlib import Path

import pytest
from typer.testing import CliRunner

from necromancer.cli import main
from necromancer.core.autopsy.report import run_autopsy as real_run_autopsy
from necromancer.core.config import Settings
from necromancer.core.llm import FakeEmbedder, FakeProvider
from necromancer.core.resurrect.copytree import hash_tree, resurrected_path, staging_path
from necromancer.core.resurrect.loop import baseline_path
from necromancer.core.resurrect.orchestrate import RESURRECTION_FILENAME
from necromancer.core.resurrect.orchestrate import resurrect as real_core_resurrect
from necromancer.core.resurrect.runner import (
    PYTEST_ARGS,
    InstallResult,
    TestStepResult,
    parse_pytest_summary,
)
from necromancer.core.resurrect.sandbox.venv import TEMP_PREFIX, SandboxVenv
from tests.helpers import (
    PY2_FAILING_ENV_FILE,
    PY2_FAILING_LINK_NAME,
    REGISTRY_NOW,
    FakeRegistry,
    make_py2_failing_workspace,
    make_py2_rules_only_workspace,
    py2_failing_provider,
)

pytestmark = [pytest.mark.subprocess, pytest.mark.usefixtures("require_subprocess")]

runner = CliRunner()

SUMMARY = "A tiny household ledger written for Python 2."

# Every section of the full report, in the order render.py writes them.
REPORT_SECTIONS = [
    "# 🧟 Resurrection Report:",
    "## Result",
    "## Risk Before and After",
    "## Fix Plan",
    "## Changes",
    "## Test Results",
    "## Attempts",
    "## Test File Changes",
    "## Not Fixed",
    "## Skipped",
    "## Security Notice",
]


class Steps:
    """Fake install step and a real-pytest test step (child process of this interpreter)."""

    def __init__(self, venv_parent: Path) -> None:
        self.venv_parent = venv_parent
        self.venv_roots: list[Path] = []
        self.test_dirs: list[Path] = []
        self.outcomes: list[str] = []

    def install(self, staging: Path, settings: Settings, *, outside_of=()) -> InstallResult:
        root = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=self.venv_parent))
        (root / "home").mkdir()
        self.venv_roots.append(root)
        python = Path(sys.executable)
        venv = SandboxVenv(
            root=root, venv_dir=root / "venv", scripts_dir=python.parent, python=python,
            home=root / "home", interpreter_version="3.test", creation_output="",
        )
        return InstallResult(
            venv=venv, interpreter_version="3.test", venv_creation_output="",
            command=["pip", "install", "pytest"], status="passed", returncode=0,
            output="fake pip: nothing installed", truncated=False, duration_seconds=0.0,
        )

    def run_tests(self, staging: Path, venv: SandboxVenv, settings: Settings) -> TestStepResult:
        staging = Path(staging)
        self.test_dirs.append(staging)
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
        env["PYTHONDONTWRITEBYTECODE"] = "1"  # no __pycache__ in the copy
        argv = [str(venv.python), *PYTEST_ARGS, "-p", "no:hypothesispytest",
                "--rootdir", str(staging)]
        start = time.monotonic()
        proc = subprocess.run(
            argv, cwd=staging, env=env, capture_output=True, text=True,
            timeout=settings.sandbox_test_timeout, check=False,
        )
        output = proc.stdout + proc.stderr
        counts = parse_pytest_summary(output)
        passed, failed, errored = counts if counts is not None else (None, None, None)
        outcome = "passed" if proc.returncode == 0 and not failed and not errored else "failed"
        self.outcomes.append(outcome)
        return TestStepResult(
            command=argv, outcome=outcome, returncode=proc.returncode,
            passed_count=passed, failed_count=failed, errored_count=errored,
            output=output, truncated=False, duration_seconds=time.monotonic() - start,
        )


def _autopsy_with_own_summary(workspace, **kwargs):
    kwargs["provider"] = FakeProvider(reply=SUMMARY)
    return real_run_autopsy(workspace, **kwargs)


class Harness:
    def __init__(self, tmp_path: Path, monkeypatch) -> None:
        self.root = tmp_path / "workspaces"
        venv_parent = tmp_path / "sandbox-temp"
        venv_parent.mkdir()
        self.steps = Steps(venv_parent)
        self.provider: FakeProvider = FakeProvider(reply="unused")
        self.providers_built = 0
        settings = Settings(workspaces_dir=self.root)

        def get_provider(_settings):
            self.providers_built += 1
            return self.provider

        monkeypatch.chdir(tmp_path)  # no real .env in the working directory
        monkeypatch.setattr(main, "get_settings", lambda: settings)
        monkeypatch.setattr(main, "get_provider", get_provider)
        monkeypatch.setattr(main, "get_fetch_json", lambda: FakeRegistry())
        monkeypatch.setattr(main, "core_resurrect", partial(
            real_core_resurrect, install=self.steps.install, run_tests_fn=self.steps.run_tests,
            embedder=FakeEmbedder(), now=REGISTRY_NOW, run_autopsy=_autopsy_with_own_summary,
        ))

    def run(self, ws, *args):
        before = hash_tree(ws.repo_dir)
        result = runner.invoke(main.app, ["resurrect", str(ws.path), *args])
        assert hash_tree(ws.repo_dir) == before, "repo/ changed during the run"
        return result


@pytest.fixture
def harness(tmp_path, monkeypatch) -> Harness:
    return Harness(tmp_path, monkeypatch)


def _report_text(ws) -> str:
    path = ws.path / RESURRECTION_FILENAME
    assert path.is_file()
    return path.read_text(encoding="utf-8")


def _assert_sections_in_order(text: str) -> None:
    positions = []
    for heading in REPORT_SECTIONS:
        prefix = "" if heading.startswith("# ") else "\n"
        assert prefix + heading in text, f"missing section {heading!r}"
        positions.append(text.index(prefix + heading))
    assert positions == sorted(positions)


def _section(text: str, heading: str) -> str:
    start = text.index(f"\n{heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start:] if end == -1 else text[start:end]


def _assert_no_leftovers(ws, steps: Steps) -> None:
    assert not staging_path(ws.path).exists()
    assert not baseline_path(ws.path).exists()
    assert not (ws.path / (RESURRECTION_FILENAME + ".tmp")).exists()
    for root in steps.venv_roots:
        assert not root.exists(), f"sandbox venv left behind: {root}"
    leftovers = [p.name for p in ws.path.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def _assert_ok(result) -> None:
    assert result.exit_code == 0, result.output
    assert "Traceback" not in result.output


def _has_link(repo: Path) -> bool:
    return os.path.lexists(repo / PY2_FAILING_LINK_NAME)


# --- rules-only fixture ---------------------------------------------------------


def test_rules_only_passes_at_attempt_one_without_llm(harness, tmp_path):
    ws = make_py2_rules_only_workspace(harness.root)
    result = harness.run(ws)
    _assert_ok(result)
    out = result.output
    assert "Result: tests pass" in out
    assert "Attempts used: 1" in out
    assert "LLM calls used: 0" in out
    assert "Warning: The tests still fail" not in out
    assert harness.provider.prompts == []  # built, never asked

    # Baseline on the unfixed copy fails (Python 2 syntax); attempt 1 passes.
    assert harness.steps.outcomes == ["failed", "passed"]

    resurrected = resurrected_path(ws.path)
    ledger = (resurrected / "ledger.py").read_text(encoding="utf-8")
    assert "print(" in ledger
    assert "raw_input(" not in ledger and ".iteritems(" not in ledger
    assert "PyYAML==6.0.2" in (resurrected / "requirements.txt").read_text(encoding="utf-8")
    assert "PyYAML==3.10" in (ws.repo_dir / "requirements.txt").read_text(encoding="utf-8")

    text = _report_text(ws)
    _assert_sections_in_order(text)
    assert "**tests pass**" in text
    assert "- **LLM calls:** 0" in text
    _assert_no_leftovers(ws, harness.steps)


# --- failing fixture --------------------------------------------------------------


def test_failing_fixture_passes_at_attempt_two_after_one_llm_edit(harness):
    harness.provider = py2_failing_provider()
    ws = make_py2_failing_workspace(harness.root)
    linked = _has_link(ws.repo_dir)
    result = harness.run(ws)
    _assert_ok(result)
    out = result.output
    assert "Result: tests pass" in out
    assert "Attempts used: 2" in out
    assert "LLM calls used: 1" in out
    assert len(harness.provider.prompts) == 1
    assert harness.providers_built == 1
    assert harness.steps.outcomes == ["failed", "failed", "passed"]

    resurrected = resurrected_path(ws.path)
    ledger = (resurrected / "ledger.py").read_text(encoding="utf-8")
    assert "print(" in ledger
    assert "return total(entries) // len(entries)" in ledger
    assert "return total(entries) / len(entries)" in (ws.repo_dir / "ledger.py").read_text(
        encoding="utf-8")

    # Copy exclusions: .env and the folder link stay out of resurrected/ ...
    assert (ws.repo_dir / PY2_FAILING_ENV_FILE).is_file()
    assert not os.path.lexists(resurrected / PY2_FAILING_ENV_FILE)
    assert not os.path.lexists(resurrected / PY2_FAILING_LINK_NAME)

    # ... and are listed in the report.
    text = _report_text(ws)
    _assert_sections_in_order(text)
    skipped = _section(text, "## Skipped")
    assert f"not copied to the working copy: {PY2_FAILING_ENV_FILE}" in skipped
    if linked:
        assert f"not copied (symbolic link): {PY2_FAILING_LINK_NAME}" in skipped
    assert "not-a-real-secret" not in text
    assert "- **LLM calls:** 1" in text
    _assert_no_leftovers(ws, harness.steps)


def test_failing_fixture_no_llm_ends_failing_with_warning(harness):
    ws = make_py2_failing_workspace(harness.root)
    result = harness.run(ws, "--no-llm")
    _assert_ok(result)
    out = result.output
    assert "Result: tests pass" not in out
    assert "Tests after:  failed" in out
    assert "LLM calls used: 0" in out
    assert "Warning: The tests still fail" in out
    assert "Warning: The LLM was not used" in out
    assert harness.providers_built == 0
    assert harness.steps.outcomes[-1] == "failed"

    resurrected = resurrected_path(ws.path)
    ledger = (resurrected / "ledger.py").read_text(encoding="utf-8")
    assert "print(" in ledger  # the rule fixes are kept
    assert "return total(entries) / len(entries)" in ledger  # no LLM edit
    assert not os.path.lexists(resurrected / PY2_FAILING_ENV_FILE)
    assert not os.path.lexists(resurrected / PY2_FAILING_LINK_NAME)

    text = _report_text(ws)
    _assert_sections_in_order(text)
    assert "test_average_is_whole_units" in _section(text, "## Not Fixed")
    assert f"not copied to the working copy: {PY2_FAILING_ENV_FILE}" in _section(
        text, "## Skipped")
    _assert_no_leftovers(ws, harness.steps)
