"""`resurrect()` end to end, with fake install and test steps (no real venv or subprocess)."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from necromancer.cli import main
from necromancer.core.autopsy import run_autopsy
from necromancer.core.config import Settings
from necromancer.core.errors import (
    ResurrectExistsError,
    SandboxCreationError,
    StagingWriteError,
    WorkspaceNotIndexedError,
)
from necromancer.core.llm import FakeEmbedder, FakeProvider
from necromancer.core.resurrect import ResurrectResult, orchestrate, resurrect
from necromancer.core.resurrect.copytree import (
    BACKUP_SUFFIX,
    hash_tree,
    resurrected_path,
    staging_path,
)
from necromancer.core.resurrect.loop import baseline_path
from necromancer.core.resurrect.orchestrate import RESURRECTION_FILENAME
from necromancer.core.resurrect.runner import InstallResult, TestStepResult
from necromancer.core.resurrect.sandbox.venv import (
    TEMP_PREFIX,
    SandboxVenv,
    venv_python,
    venv_scripts_dir,
)
from necromancer.core.workspace import Workspace, WorkspaceMeta
from tests.helpers import REGISTRY_NOW, FakeRegistry, make_indexed_workspace

FAKE_KEY = "gsk_FAKEcanaryKEY0123456789abcdefXYZ"
SUMMARY = "Graveyard is a small Python 2 tool."


def _test_result(outcome: str, passed=None, failed=None, errored=None, output="pytest output"):
    return TestStepResult(
        command=["python", "-m", "pytest"],
        outcome=outcome,
        returncode=0 if outcome == "passed" else 1,
        passed_count=passed,
        failed_count=failed,
        errored_count=errored,
        output=output,
        truncated=False,
        duration_seconds=1.0,
    )


PASSED = _test_result("passed", 3, 0, 0, "3 passed in 0.1s")
FAILED = _test_result("failed", 1, 2, 0, "FAILED test_x.py::test_a - AssertionError\n2 failed")


class FakeSteps:
    """Fake install and test steps. Test calls return `results` in turn (the last repeats).

    `fail_on_test` / `fail_on_install` raise the given exception on that 1-based call.
    """

    def __init__(self, venv_parent: Path, results=(PASSED,), *, fail_on_test=None,
                 fail_on_install=None) -> None:
        self.venv_parent = venv_parent
        self.results = list(results)
        self.fail_on_test = fail_on_test or {}
        self.fail_on_install = fail_on_install or {}
        self.install_dirs: list[Path] = []
        self.test_dirs: list[Path] = []
        self.venv_roots: list[Path] = []

    def install(self, staging: Path, settings: Settings, *, outside_of=()) -> InstallResult:
        self.install_dirs.append(Path(staging))
        if len(self.install_dirs) in self.fail_on_install:
            raise self.fail_on_install[len(self.install_dirs)]
        root = self.venv_parent / f"{TEMP_PREFIX}fake{len(self.install_dirs)}"
        (root / "home").mkdir(parents=True)
        self.venv_roots.append(root)
        venv_dir = root / "venv"
        venv = SandboxVenv(
            root=root, venv_dir=venv_dir, scripts_dir=venv_scripts_dir(venv_dir),
            python=venv_python(venv_dir), home=root / "home",
            interpreter_version="3.12.4", creation_output="",
        )
        return InstallResult(
            venv=venv, interpreter_version="3.12.4", venv_creation_output="",
            command=["pip", "install", "pytest"], status="passed", returncode=0,
            output="pip output", truncated=False, duration_seconds=0.5,
        )

    def run_tests(self, staging: Path, venv: SandboxVenv, settings: Settings) -> TestStepResult:
        self.test_dirs.append(Path(staging))
        call = len(self.test_dirs)
        if call in self.fail_on_test:
            raise self.fail_on_test[call]
        return self.results[min(call, len(self.results)) - 1]


@pytest.fixture
def venv_parent(tmp_path) -> Path:
    path = tmp_path / "temp"
    path.mkdir()
    return path


@pytest.fixture
def ws(tmp_path):
    return make_indexed_workspace(tmp_path / "workspaces")


def _run(ws, steps: FakeSteps, **kwargs) -> ResurrectResult:
    kwargs.setdefault("settings", Settings())
    kwargs.setdefault("provider", FakeProvider(reply=SUMMARY))
    return resurrect(
        ws.path,
        install=steps.install,
        run_tests_fn=steps.run_tests,
        fetch_json=FakeRegistry(),
        embedder=FakeEmbedder(),
        now=REGISTRY_NOW,
        **kwargs,
    )


def _assert_no_leftovers(ws, steps: FakeSteps) -> None:
    assert not staging_path(ws.path).exists()
    assert not baseline_path(ws.path).exists()
    assert not (ws.path / (RESURRECTION_FILENAME + ".tmp")).exists()
    for root in steps.venv_roots:
        assert not root.exists(), f"venv left behind: {root}"


def _plant_previous(ws) -> dict[str, str]:
    old = resurrected_path(ws.path)
    old.mkdir()
    (old / "keep.txt").write_text("previous run\n", encoding="utf-8")
    (old / "sub").mkdir()
    (old / "sub" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    return hash_tree(old)


# --- Full runs ----------------------------------------------------------------


def test_full_run_creates_resurrected_and_report(ws, venv_parent):
    repo_before = hash_tree(ws.repo_dir)
    steps = FakeSteps(venv_parent)
    progress: list[str] = []

    result = _run(ws, steps, on_progress=progress.append)

    final = resurrected_path(ws.path)
    assert result.working_copy == final
    assert result.report.working_copy == final
    assert final.is_dir()
    assert result.report_path == ws.path / RESURRECTION_FILENAME
    text = result.report_path.read_text(encoding="utf-8")
    assert "## Changes" in text and "## Security Notice" in text
    assert result.report.result == "tests pass"
    assert result.report.stop_reason is None
    # Rule-based fixes were applied to the copy, not to repo/.
    assert result.report.rule_changes
    assert 'print "Installing graveyard..."' not in (final / "setup.py").read_text("utf-8")
    assert 'print "Installing graveyard..."' in (ws.repo_dir / "setup.py").read_text("utf-8")
    assert result.report.interpreter_version == "3.12.4"
    assert result.report.llm_calls == 0
    assert "Re-autopsy: scanning the working copy" in progress
    # Every sandbox step ran outside repo/.
    for path in steps.install_dirs + steps.test_dirs:
        assert path.resolve() != ws.repo_dir.resolve()
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


def test_failing_tests_still_produce_working_copy(ws, venv_parent):
    repo_before = hash_tree(ws.repo_dir)
    steps = FakeSteps(venv_parent, results=[FAILED])

    result = _run(ws, steps, use_llm=False)

    assert result.report.result == "stopped early"
    assert result.report.stop_reason == "llm_unavailable_or_capped"
    assert result.report.provider_name == "none"
    assert result.working_copy == resurrected_path(ws.path)
    assert any("tests still failed" in line for line in result.report.not_fixed)
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


# --- resurrected/ already exists -------------------------------------------------


def test_existing_resurrected_without_force_writes_nothing(ws, venv_parent):
    _plant_previous(ws)
    workspace_before = hash_tree(ws.path)
    steps = FakeSteps(venv_parent)

    with pytest.raises(ResurrectExistsError, match="--force"):
        _run(ws, steps)

    assert hash_tree(ws.path) == workspace_before
    assert steps.install_dirs == []


def test_force_replaces_previous_copy(ws, venv_parent):
    _plant_previous(ws)
    repo_before = hash_tree(ws.repo_dir)
    steps = FakeSteps(venv_parent)

    result = _run(ws, steps, force=True)

    final = resurrected_path(ws.path)
    assert result.working_copy == final
    assert not (final / "keep.txt").exists()
    assert (final / "setup.py").is_file()
    assert not final.with_name(final.name + BACKUP_SUFFIX).exists()
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


# --- Errors and interrupts ------------------------------------------------------


@pytest.mark.parametrize(
    "error", [RuntimeError("boom in the test step"), KeyboardInterrupt()],
    ids=["exception", "keyboard-interrupt"],
)
def test_error_mid_loop_keeps_previous_copy_and_cleans_up(ws, venv_parent, error):
    previous = _plant_previous(ws)
    (ws.path / RESURRECTION_FILENAME).write_text("old report\n", encoding="utf-8")
    repo_before = hash_tree(ws.repo_dir)
    # Call 1 is the baseline, call 2 is attempt 1 on the staging copy.
    steps = FakeSteps(venv_parent, fail_on_test={2: error})

    with pytest.raises(type(error)):
        _run(ws, steps, force=True)

    assert len(steps.test_dirs) == 2
    assert hash_tree(resurrected_path(ws.path)) == previous
    assert (ws.path / RESURRECTION_FILENAME).read_text(encoding="utf-8") == "old report\n"
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


def test_interrupt_during_install_cleans_up(ws, venv_parent):
    previous = _plant_previous(ws)
    repo_before = hash_tree(ws.repo_dir)
    steps = FakeSteps(venv_parent, fail_on_install={2: KeyboardInterrupt()})

    with pytest.raises(KeyboardInterrupt):
        _run(ws, steps, force=True)

    assert hash_tree(resurrected_path(ws.path)) == previous
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


def test_missing_workspace_and_missing_repo(tmp_path, venv_parent):
    steps = FakeSteps(venv_parent)
    with pytest.raises(WorkspaceNotIndexedError, match="exhume"):
        resurrect(tmp_path / "nope", settings=Settings(), install=steps.install,
                  run_tests_fn=steps.run_tests)

    ws = Workspace(tmp_path / "w")  # a workspace with metadata but no repo/
    ws.save_meta(WorkspaceMeta(name="ghost/graveyard", source_type="github", reference="x"))
    with pytest.raises(WorkspaceNotIndexedError, match="exhume"):
        resurrect(ws.path, settings=Settings(), install=steps.install,
                  run_tests_fn=steps.run_tests)
    assert not resurrected_path(ws.path).exists()


# --- Secrets and .env files -----------------------------------------------------


def test_secret_never_in_report_and_env_files_listed(ws, venv_parent):
    (ws.repo_dir / ".env").write_text(f"GROQ_API_KEY={FAKE_KEY}\n", encoding="utf-8")
    (ws.repo_dir / "graveyard" / ".env.local").write_text("X=1\n", encoding="utf-8")
    repo_before = hash_tree(ws.repo_dir)
    leaky = _test_result("failed", 0, 1, 0, f"FAILED test_x.py::test_a - key={FAKE_KEY}\n1 failed")
    steps = FakeSteps(venv_parent, results=[leaky])

    result = _run(ws, steps, settings=Settings(groq_api_key=FAKE_KEY), use_llm=False)

    text = result.report_path.read_text(encoding="utf-8")
    assert FAKE_KEY not in text
    assert "[redacted]" in text
    assert set(result.report.skipped_env_files) == {".env", "graveyard/.env.local"}
    assert "not copied to the working copy: .env" in text
    final = resurrected_path(ws.path)
    assert not (final / ".env").exists()
    assert not (final / "graveyard" / ".env.local").exists()
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


# --- Healthy project --------------------------------------------------------------


def _healthy_workspace(tmp_path):
    src = tmp_path / "healthy_src"
    (src / "tests").mkdir(parents=True)
    (src / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (src / "tests" / "test_app.py").write_text(
        "from app import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n", encoding="utf-8"
    )
    ws = make_indexed_workspace(tmp_path / "workspaces", repo=src)
    # A fresh stored autopsy, so resurrect reuses it and makes no LLM request at all.
    run_autopsy(ws.path, provider=FakeProvider(reply=SUMMARY), embedder=FakeEmbedder(),
                fetch_json=FakeRegistry(), settings=Settings())
    return ws


def test_healthy_project_short_circuits(tmp_path, venv_parent):
    ws = _healthy_workspace(tmp_path)
    repo_before = hash_tree(ws.repo_dir)
    provider = FakeProvider(reply="never used")
    steps = FakeSteps(venv_parent)

    result = resurrect(ws.path, settings=Settings(), provider=provider, install=steps.install,
                       run_tests_fn=steps.run_tests, fetch_json=FakeRegistry())

    assert result.working_copy is None
    assert result.report.healthy_short_form is True
    assert result.report.result == "no fixes needed"
    assert not resurrected_path(ws.path).exists()
    assert provider.prompts == []
    assert len(steps.test_dirs) == 1  # the baseline only
    text = result.report_path.read_text(encoding="utf-8")
    assert "## Fix Plan" not in text and "## Test Results" in text
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


def test_empty_plan_failing_baseline_runs_baseline_once(tmp_path, venv_parent):
    ws = _healthy_workspace(tmp_path)
    repo_before = hash_tree(ws.repo_dir)
    steps = FakeSteps(venv_parent, results=[FAILED, PASSED])

    result = resurrect(ws.path, settings=Settings(), use_llm=False, install=steps.install,
                       run_tests_fn=steps.run_tests, fetch_json=FakeRegistry())

    assert len(steps.test_dirs) == 2  # baseline, then attempt 1
    assert result.report.baseline.outcome == "failed"
    assert result.report.result == "tests pass"
    assert result.working_copy == resurrected_path(ws.path)
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


def test_healthy_project_with_existing_copy(tmp_path, venv_parent):
    # The exists check runs before any write (Requirement 3.5), so without --force the
    # healthy path is never reached; with --force the short circuit leaves the copy alone.
    ws = _healthy_workspace(tmp_path)
    previous = _plant_previous(ws)
    repo_before = hash_tree(ws.repo_dir)
    workspace_before = hash_tree(ws.path)
    provider = FakeProvider(reply="never used")
    steps = FakeSteps(venv_parent)

    with pytest.raises(ResurrectExistsError, match="--force"):
        resurrect(ws.path, settings=Settings(), provider=provider, install=steps.install,
                  run_tests_fn=steps.run_tests, fetch_json=FakeRegistry())
    assert hash_tree(ws.path) == workspace_before
    assert steps.test_dirs == []

    result = resurrect(ws.path, settings=Settings(), provider=provider, force=True,
                       install=steps.install, run_tests_fn=steps.run_tests,
                       fetch_json=FakeRegistry())

    assert result.working_copy is None
    assert result.report.healthy_short_form is True
    assert hash_tree(resurrected_path(ws.path)) == previous
    assert provider.prompts == []
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


def test_empty_plan_failing_baseline_reaches_llm(tmp_path, venv_parent):
    ws = _healthy_workspace(tmp_path)
    repo_before = hash_tree(ws.repo_dir)
    provider = FakeProvider(reply='{"edits": []}')
    steps = FakeSteps(venv_parent, results=[FAILED])

    result = resurrect(ws.path, settings=Settings(), provider=provider, max_attempts=2,
                       install=steps.install, run_tests_fn=steps.run_tests,
                       fetch_json=FakeRegistry())

    assert provider.prompts, "the LLM stage was never reached"
    assert result.report.healthy_short_form is False
    assert [record.kind for record in result.report.attempts] == ["rule-based", "llm"]
    assert result.working_copy == resurrected_path(ws.path)
    assert (result.working_copy / "app.py").is_file()
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


def test_nonempty_plan_passing_baseline_still_applies_fixes(ws, venv_parent):
    repo_before = hash_tree(ws.repo_dir)
    steps = FakeSteps(venv_parent, results=[PASSED])

    result = _run(ws, steps, use_llm=False)

    assert result.report.fix_plan.items
    assert result.report.baseline.outcome == "passed"
    assert result.report.healthy_short_form is False
    first = result.report.attempts[0]
    assert first.number == 1 and first.kind == "rule-based"
    assert any(change.source.startswith("rule:") for change in first.changes)
    final = resurrected_path(ws.path)
    assert result.working_copy == final
    assert 'print "Installing graveyard..."' not in (final / "setup.py").read_text("utf-8")
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


# --- Edge cases (Requirement 15) ----------------------------------------------


class InstallFailedSteps(FakeSteps):
    """The pip install step always fails; the test step must never run."""

    def install(self, staging: Path, settings: Settings, *, outside_of=()) -> InstallResult:
        result = super().install(staging, settings, outside_of=outside_of)
        return result.model_copy(update={
            "status": "failed", "returncode": 1,
            "output": "ERROR: No matching distribution found for graveyard-dep",
        })


def test_install_failure_without_llm_is_reported_in_not_fixed(ws, venv_parent):
    repo_before = hash_tree(ws.repo_dir)
    steps = InstallFailedSteps(venv_parent)

    result = _run(ws, steps, use_llm=False)

    assert steps.test_dirs == []
    assert result.report.result == "stopped early"
    assert result.report.final.outcome == "install-failed"
    assert any(
        line.startswith("tests still install-failed")
        and "No matching distribution found" in line
        for line in result.report.not_fixed
    )
    assert any("LLM fix skipped" in line for line in result.report.skipped)
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


def test_staging_write_failure_raises_and_cleans_up(ws, venv_parent, monkeypatch):
    previous = _plant_previous(ws)
    (ws.path / RESURRECTION_FILENAME).write_text("old report\n", encoding="utf-8")
    repo_before = hash_tree(ws.repo_dir)
    steps = FakeSteps(venv_parent)

    def failing_copy(src, dst, on_skip=None):
        Path(dst).mkdir(parents=True)
        (Path(dst) / "partial.py").write_text("x = 1\n", encoding="utf-8")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(orchestrate, "copy_working_tree", failing_copy)

    with pytest.raises(StagingWriteError, match="No space left on device"):
        _run(ws, steps, force=True)

    assert steps.test_dirs == []  # only the baseline scratch copy, never the loop on staging
    assert hash_tree(resurrected_path(ws.path)) == previous
    assert (ws.path / RESURRECTION_FILENAME).read_text(encoding="utf-8") == "old report\n"
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


@pytest.mark.parametrize("call", [1, 2], ids=["baseline", "attempt-1"])
def test_venv_creation_failure_raises_and_cleans_up(ws, venv_parent, call):
    previous = _plant_previous(ws)
    repo_before = hash_tree(ws.repo_dir)
    error = SandboxCreationError("Could not create the sandbox virtual environment: no disk")
    steps = FakeSteps(venv_parent, fail_on_install={call: error})

    with pytest.raises(SandboxCreationError, match="sandbox virtual environment"):
        _run(ws, steps, force=True)

    assert len(steps.install_dirs) == call
    assert hash_tree(resurrected_path(ws.path)) == previous
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


def test_keyboard_interrupt_through_the_cli_is_clean(ws, venv_parent, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    previous = _plant_previous(ws)
    repo_before = hash_tree(ws.repo_dir)
    steps = FakeSteps(venv_parent, fail_on_test={2: KeyboardInterrupt()})

    def core(workspace, **kwargs):
        return resurrect(workspace, install=steps.install, run_tests_fn=steps.run_tests,
                         embedder=FakeEmbedder(), now=REGISTRY_NOW, **kwargs)

    monkeypatch.setattr(main, "get_settings", lambda: Settings())
    monkeypatch.setattr(main, "get_provider", lambda s: FakeProvider(reply=SUMMARY))
    monkeypatch.setattr(main, "get_fetch_json", lambda: FakeRegistry())
    monkeypatch.setattr(main, "core_resurrect", core)

    result = CliRunner().invoke(main.app, ["resurrect", str(ws.path), "--force"])

    # Click turns Ctrl-C into a short "Aborted!" and a SystemExit (130; 1 in older versions).
    assert result.exit_code in (1, 130)
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)
    assert len(steps.test_dirs) == 2
    assert hash_tree(resurrected_path(ws.path)) == previous
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)


def test_environmental_only_stop_is_reported(ws, venv_parent):
    repo_before = hash_tree(ws.repo_dir)
    env_output = (
        "E   requests.exceptions.ConnectionError: Failed to establish a new connection\n"
        "FAILED tests/test_app.py::test_fetch - requests.exceptions.ConnectionError\n"
        "1 failed\n"
    )
    provider = FakeProvider(reply='{"edits": []}')
    steps = FakeSteps(venv_parent, results=[_test_result("failed", 0, 1, 0, env_output)])

    result = _run(ws, steps, provider=provider)

    assert result.report.result == "stopped early"
    assert result.report.stop_reason == "environmental_only"
    # Never sent to the LLM as a defect (the one prompt is the autopsy summary).
    assert result.report.llm_calls == 0
    assert all("ConnectionError" not in str(prompt) for prompt in provider.prompts)
    text = result.report_path.read_text(encoding="utf-8")
    assert "**stopped early**: only environmental failures remain." in text
    skipped = text.split("\n## Skipped\n")[1].split("\n## ")[0]
    assert "environmental failure (needs network or a credential)" in skipped
    assert "ConnectionError" in skipped
    assert hash_tree(ws.repo_dir) == repo_before
    _assert_no_leftovers(ws, steps)
