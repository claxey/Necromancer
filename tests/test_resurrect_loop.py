"""The fix loop. Uses fake install/test steps; no real venv or subprocess."""

import json
from pathlib import Path

import pytest

from necromancer.core.config import Settings
from necromancer.core.errors import LLMUnavailableError, SandboxCreationError
from necromancer.core.llm.base import UnavailableProvider
from necromancer.core.llm.fake import FakeProvider
from necromancer.core.resurrect import llm_edit, loop
from necromancer.core.resurrect.copytree import copy_working_tree, hash_tree
from necromancer.core.resurrect.integrity import check_integrity
from necromancer.core.resurrect.loop import (
    BASELINE_DIR_NAME,
    REAUTOPSY_END,
    REAUTOPSY_START,
    AppliedChange,
    AttemptRecord,
    LoopState,
    baseline_path,
    run_baseline,
    run_llm_attempt,
    run_loop,
    run_rule_attempt,
    smoke_test_for,
    snapshot_tests,
    stop_reason,
)
from necromancer.core.resurrect.manifests import BumpChoice
from necromancer.core.resurrect.plan import FixItem, FixPlan
from necromancer.core.resurrect.rules import RuleFixResult
from necromancer.core.resurrect.runner import InstallResult, TestStepResult
from necromancer.core.resurrect.sandbox.classify import is_environmental_failure
from necromancer.core.resurrect.sandbox.venv import (
    TEMP_PREFIX,
    SandboxVenv,
    venv_python,
    venv_scripts_dir,
)
from necromancer.core.resurrect.smoke import SMOKE_TEST_FILENAME

SETTINGS = Settings()

APP = "def add(a, b):\n    return a + b\n"
TEST_APP = "from app import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"


def _make_repo(workspace: Path, *, with_tests: bool) -> Path:
    repo = workspace / "repo"
    repo.mkdir(parents=True)
    (repo / "app.py").write_text(APP, encoding="utf-8")
    (repo / ".env").write_text("SECRET=canary\n", encoding="utf-8")
    if with_tests:
        (repo / "tests").mkdir()
        (repo / "tests" / "test_app.py").write_text(TEST_APP, encoding="utf-8")
    return repo


class FakeSteps:
    """Fake install and test steps that record what they saw in the scratch copy."""

    def __init__(
        self,
        venv_parent: Path,
        *,
        install_status: str = "passed",
        test_result: TestStepResult | None = None,
        install_error: BaseException | None = None,
        test_error: BaseException | None = None,
    ) -> None:
        self.venv_parent = venv_parent
        self.install_status = install_status
        self.test_result = test_result or _test_result("passed", 1, 0, 0)
        self.install_error = install_error
        self.test_error = test_error
        self.install_calls: list[dict] = []
        self.test_calls: list[dict] = []
        self.venv: SandboxVenv | None = None

    def install(self, staging: Path, settings: Settings, *, outside_of=()) -> InstallResult:
        self.install_calls.append({
            "staging": Path(staging),
            "files": sorted(hash_tree(staging)),
            "outside_of": list(outside_of),
        })
        if self.install_error is not None:
            raise self.install_error
        root = self.venv_parent / f"{TEMP_PREFIX}fake{len(self.install_calls)}"
        (root / "home").mkdir(parents=True)
        venv_dir = root / "venv"
        self.venv = SandboxVenv(
            root=root,
            venv_dir=venv_dir,
            scripts_dir=venv_scripts_dir(venv_dir),
            python=venv_python(venv_dir),
            home=root / "home",
            interpreter_version="3.12.4",
            creation_output="",
        )
        return InstallResult(
            venv=self.venv,
            interpreter_version="3.12.4",
            venv_creation_output="",
            command=["pip", "install", "pytest"],
            status=self.install_status,
            returncode=0 if self.install_status == "passed" else 1,
            output=f"pip output ({self.install_status})",
            truncated=False,
            duration_seconds=0.5,
        )

    def run_tests(self, staging: Path, venv: SandboxVenv, settings: Settings) -> TestStepResult:
        self.test_calls.append({"staging": Path(staging), "files": sorted(hash_tree(staging))})
        assert venv == self.venv
        if self.test_error is not None:
            raise self.test_error
        return self.test_result


def _test_result(outcome, passed=None, failed=None, errored=None, output="pytest output"):
    return TestStepResult(
        command=["python", "-m", "pytest"],
        outcome=outcome,
        returncode=0 if outcome == "passed" else None if outcome == "timeout" else 1,
        passed_count=passed,
        failed_count=failed,
        errored_count=errored,
        output=output,
        truncated=False,
        duration_seconds=1.0,
    )


@pytest.fixture
def workspace(tmp_path) -> Path:
    path = tmp_path / "ws"
    path.mkdir()
    return path


@pytest.fixture
def venv_parent(tmp_path) -> Path:
    path = tmp_path / "temp"
    path.mkdir()
    return path


def _run(repo: Path, workspace: Path, steps: FakeSteps, **kwargs):
    return run_baseline(
        repo,
        baseline_path(workspace),
        settings=SETTINGS,
        install=steps.install,
        run_tests_fn=steps.run_tests,
        **kwargs,
    )


def _assert_cleaned(workspace: Path, steps: FakeSteps) -> None:
    assert not baseline_path(workspace).exists()
    if steps.venv is not None:
        assert not steps.venv.root.exists()


# --- Models -------------------------------------------------------------------


def test_applied_change_is_the_llm_edit_model():
    assert AppliedChange is llm_edit.AppliedChange


def test_attempt_record_defaults_and_round_trip():
    record = AttemptRecord(
        number=1,
        kind="rule-based",
        changes=[AppliedChange(file="app.py", source="rule:py2-print", lines_added=1,
                               lines_removed=1)],
        rejected_edits=[],
        install_result="passed",
        test_result="failed",
        duration_seconds=2.5,
        test_output="1 failed in 0.1s",
    )
    assert record.reverted_files == []
    assert record.integrity_violation is None
    assert record.provider_reported_tokens is None
    assert AttemptRecord.model_validate_json(record.model_dump_json()) == record


# --- Baseline -----------------------------------------------------------------


def test_baseline_path_is_in_the_workspace(workspace):
    assert baseline_path(workspace) == workspace / BASELINE_DIR_NAME


def test_baseline_passed(workspace, venv_parent):
    repo = _make_repo(workspace, with_tests=True)
    before = hash_tree(repo)
    steps = FakeSteps(venv_parent, test_result=_test_result("passed", 3, 0, 0))
    messages: list[str] = []

    result = _run(repo, workspace, steps, on_progress=messages.append)

    assert result.summary.outcome == "passed"
    assert (result.summary.passed, result.summary.failed, result.summary.errored) == (3, 0, 0)
    assert result.summary.smoke_test_only is False
    assert result.smoke_test_generated is False
    assert result.install_result == "passed"
    assert result.interpreter_version == "3.12.4"
    assert result.output == "pytest output"
    # Ran on the scratch copy, unfixed, without .env and without a smoke test.
    scratch = baseline_path(workspace)
    assert steps.install_calls[0]["staging"] == scratch
    assert steps.install_calls[0]["files"] == ["app.py", "tests/test_app.py"]
    assert repo in steps.install_calls[0]["outside_of"]
    assert steps.test_calls[0]["staging"] == scratch
    assert messages and all(m.startswith("Baseline") for m in messages)
    _assert_cleaned(workspace, steps)
    assert hash_tree(repo) == before


def test_baseline_failed(workspace, venv_parent):
    repo = _make_repo(workspace, with_tests=True)
    before = hash_tree(repo)
    steps = FakeSteps(venv_parent, test_result=_test_result("failed", 1, 2, 1))

    result = _run(repo, workspace, steps)

    assert result.summary.outcome == "failed"
    assert (result.summary.passed, result.summary.failed, result.summary.errored) == (1, 2, 1)
    _assert_cleaned(workspace, steps)
    assert hash_tree(repo) == before


def test_baseline_install_failed_skips_test_step(workspace, venv_parent):
    repo = _make_repo(workspace, with_tests=True)
    before = hash_tree(repo)
    steps = FakeSteps(venv_parent, install_status="failed")

    result = _run(repo, workspace, steps)

    assert steps.test_calls == []
    assert result.summary.outcome == "install-failed"
    assert result.summary.passed is None and result.summary.failed is None
    assert result.install_result == "failed"
    assert result.output == "pip output (failed)"
    _assert_cleaned(workspace, steps)
    assert hash_tree(repo) == before


def test_baseline_install_timeout_skips_test_step(workspace, venv_parent):
    repo = _make_repo(workspace, with_tests=True)
    steps = FakeSteps(venv_parent, install_status="timeout")

    result = _run(repo, workspace, steps)

    assert steps.test_calls == []
    assert result.summary.outcome == "install-failed"
    assert result.install_result == "timeout"
    _assert_cleaned(workspace, steps)


def test_baseline_test_timeout(workspace, venv_parent):
    repo = _make_repo(workspace, with_tests=True)
    steps = FakeSteps(venv_parent, test_result=_test_result("timeout", output="hung"))

    result = _run(repo, workspace, steps)

    assert result.summary.outcome == "timeout"
    assert result.summary.passed is None
    assert result.output == "hung"
    _assert_cleaned(workspace, steps)


def test_baseline_adds_smoke_test_when_no_usable_tests(workspace, venv_parent):
    repo = _make_repo(workspace, with_tests=False)
    before = hash_tree(repo)
    steps = FakeSteps(venv_parent)

    result = _run(repo, workspace, steps)

    assert steps.install_calls[0]["files"] == ["app.py", SMOKE_TEST_FILENAME]
    assert steps.test_calls[0]["files"] == ["app.py", SMOKE_TEST_FILENAME]
    assert result.smoke_test_generated is True
    assert result.summary.smoke_test_only is True
    _assert_cleaned(workspace, steps)
    assert hash_tree(repo) == before
    assert not (repo / SMOKE_TEST_FILENAME).exists()


def test_baseline_replaces_a_leftover_scratch_copy(workspace, venv_parent):
    repo = _make_repo(workspace, with_tests=True)
    leftover = baseline_path(workspace)
    leftover.mkdir()
    (leftover / "stale.py").write_text("x = 1\n", encoding="utf-8")
    steps = FakeSteps(venv_parent)

    _run(repo, workspace, steps)

    assert "stale.py" not in steps.install_calls[0]["files"]
    _assert_cleaned(workspace, steps)


@pytest.mark.parametrize(
    "error", [RuntimeError("runner crashed"), KeyboardInterrupt()], ids=["error", "interrupt"]
)
def test_baseline_cleans_up_when_test_step_raises(workspace, venv_parent, error):
    repo = _make_repo(workspace, with_tests=False)
    before = hash_tree(repo)
    steps = FakeSteps(venv_parent, test_error=error)

    with pytest.raises(type(error)):
        _run(repo, workspace, steps)

    assert steps.venv is not None
    _assert_cleaned(workspace, steps)
    assert hash_tree(repo) == before


@pytest.mark.parametrize(
    "error",
    [SandboxCreationError("no venv"), KeyboardInterrupt()],
    ids=["sandbox-error", "interrupt"],
)
def test_baseline_cleans_up_when_install_raises(workspace, venv_parent, error):
    repo = _make_repo(workspace, with_tests=True)
    before = hash_tree(repo)
    steps = FakeSteps(venv_parent, install_error=error)

    with pytest.raises(type(error)):
        _run(repo, workspace, steps)

    assert steps.test_calls == []
    _assert_cleaned(workspace, steps)
    assert hash_tree(repo) == before


def test_baseline_refuses_scratch_inside_repo(workspace, venv_parent):
    repo = _make_repo(workspace, with_tests=True)
    before = hash_tree(repo)
    steps = FakeSteps(venv_parent)

    with pytest.raises(ValueError):
        run_baseline(repo, repo / "scratch", settings=SETTINGS,
                     install=steps.install, run_tests_fn=steps.run_tests)
    with pytest.raises(ValueError):
        run_baseline(repo, workspace, settings=SETTINGS,
                     install=steps.install, run_tests_fn=steps.run_tests)

    assert steps.install_calls == []
    assert hash_tree(repo) == before


# --- Attempt 1: rule-based ---------------------------------------------------

PY2_APP = (
    "import ConfigParser\n"
    "\n"
    "\n"
    "def greet(d):\n"
    "    for k, v in d.iteritems():\n"
    "        print k, v\n"
    "    try:\n"
    "        name = raw_input('name? ')\n"
    "    except EOFError, e:\n"
    "        name = ''\n"
    "    return name\n"
)
PY3_APP = (
    "import configparser as ConfigParser\n"
    "\n"
    "\n"
    "def greet(d):\n"
    "    for k, v in d.items():\n"
    "        print(k, v)\n"
    "    try:\n"
    "        name = input('name? ')\n"
    "    except EOFError as e:\n"
    "        name = ''\n"
    "    return name\n"
)
PY2_TEST = (
    "from app import greet\n"
    "\n"
    "\n"
    "def test_greet():\n"
    "    for k, v in {'a': 1}.iteritems():\n"
    "        assert v == 1\n"
    "    print 'done'\n"
)
REQUIREMENTS = "requests==2.0.0  # http\nflask\n"
REQUESTS_BUMP = BumpChoice(
    name="requests", ecosystem="pypi", manifest="requirements.txt",
    outcome="bump", new_version="2.31.0",
)


def _py2_repo(workspace: Path) -> Path:
    repo = workspace / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "app.py").write_text(PY2_APP, encoding="utf-8", newline="\n")
    (repo / "tests" / "test_app.py").write_text(PY2_TEST, encoding="utf-8", newline="\n")
    (repo / "requirements.txt").write_text(REQUIREMENTS, encoding="utf-8", newline="\n")
    # Latin-1 bytes and CRLF endings, to check both are written back as they were.
    (repo / "legacy.py").write_bytes(b"x = 1\r\nprint 'caf\xe9'\r\n")
    (repo / ".venv").mkdir()
    (repo / ".venv" / "skipped.py").write_text("print 'x'\n", encoding="utf-8")
    return repo


def _stage(repo: Path, workspace: Path) -> Path:
    staging = workspace / "resurrected.tmp"
    copy_working_tree(repo, staging)
    return staging


def _attempt(staging: Path, steps: FakeSteps, *, bumps=(), smoke_text=None, **kwargs):
    return run_rule_attempt(
        staging,
        bumps=list(bumps),
        smoke_text=smoke_text,
        settings=SETTINGS,
        install=steps.install,
        run_tests_fn=steps.run_tests,
        **kwargs,
    )


def _sources(changes: list[AppliedChange]) -> list[tuple[str, str, int]]:
    return [(c.file, c.source, c.lines_added) for c in changes]


def test_attempt_one_rules_fix_py2_tree_and_tests_pass(workspace, venv_parent):
    repo = _py2_repo(workspace)
    before = hash_tree(repo)
    staging = _stage(repo, workspace)
    steps = FakeSteps(venv_parent, test_result=_test_result("passed", 1, 0, 0))
    messages: list[str] = []

    result = _attempt(staging, steps, bumps=[REQUESTS_BUMP], on_progress=messages.append)
    record = result.record

    assert (record.number, record.kind) == (1, "rule-based")
    assert record.test_result == "passed" and result.summary.outcome == "passed"
    assert (record.passed_count, record.failed_count, record.errored_count) == (1, 0, 0)
    assert record.install_result == "passed"
    assert record.estimated_input_tokens is None and record.provider_reported_tokens is None
    assert record.rejected_edits == [] and record.integrity_violation is None
    assert record.test_output == "pytest output"
    assert record.duration_seconds >= 0
    assert _sources(record.changes) == [
        ("app.py", "rule:py2-print", 1),
        ("app.py", "rule:py2-except-comma", 1),
        ("app.py", "rule:py2-raw-input", 1),
        ("app.py", "rule:py2-iteritems", 1),
        ("app.py", "rule:py2-removed-module", 1),
        ("legacy.py", "rule:py2-print", 1),
        ("tests/test_app.py", "rule:py2-print", 1),
        ("tests/test_app.py", "rule:py2-iteritems", 1),
        ("requirements.txt", "rule:dependency-bump", 1),  # bumps run after the rules
    ]
    assert all(c.lines_added == c.lines_removed for c in record.changes)
    # Test-file edits are listed separately, and are also part of the record.
    assert _sources(result.test_file_changes) == [
        ("tests/test_app.py", "rule:py2-print", 1),
        ("tests/test_app.py", "rule:py2-iteritems", 1),
    ]
    assert result.smoke_test_generated is False and result.summary.smoke_test_only is False

    assert (staging / "app.py").read_text(encoding="utf-8") == PY3_APP
    assert "print('done')" in (staging / "tests" / "test_app.py").read_text(encoding="utf-8")
    assert (staging / "requirements.txt").read_text(encoding="utf-8") == (
        "requests==2.31.0  # http\nflask\n"
    )
    assert (staging / "legacy.py").read_bytes() == b"x = 1\r\nprint('caf\xe9')\r\n"
    # The install and test steps ran once each, on the fixed staging copy.
    assert [c["staging"] for c in steps.install_calls] == [staging]
    assert [c["staging"] for c in steps.test_calls] == [staging]
    assert messages[0] == "Attempt 1: applying rule-based fixes"
    assert "Attempt 1: test step passed" in messages
    # The venv is kept for later attempts until close().
    assert result.installed is not None and steps.venv.root.exists()
    result.close()
    assert result.installed is None and not steps.venv.root.exists()
    assert hash_tree(repo) == before


def test_attempt_one_runs_with_empty_plan_and_passing_tree(workspace, venv_parent):
    repo = _make_repo(workspace, with_tests=True)
    before = hash_tree(repo)
    staging = _stage(repo, workspace)
    steps = FakeSteps(venv_parent, test_result=_test_result("passed", 1, 0, 0))

    result = _attempt(staging, steps)

    assert result.record.changes == [] and result.test_file_changes == []
    assert len(steps.install_calls) == 1 and len(steps.test_calls) == 1
    assert result.record.test_result == "passed"
    # Nothing to fix: the staging copy is still the repo minus `.env`.
    assert hash_tree(staging) == {k: v for k, v in before.items() if k != ".env"}
    result.close()
    assert hash_tree(repo) == before


def test_attempt_one_skips_non_bump_choices(workspace, venv_parent):
    repo = _py2_repo(workspace)
    staging = _stage(repo, workspace)
    steps = FakeSteps(venv_parent)
    choices = [
        REQUESTS_BUMP.model_copy(update={"outcome": "needs-review", "new_version": None}),
        REQUESTS_BUMP.model_copy(update={"name": "flask"}),  # not pinned: text unchanged
        REQUESTS_BUMP.model_copy(update={"manifest": "../outside/requirements.txt"}),
    ]

    result = _attempt(staging, steps, bumps=choices)

    assert not [c for c in result.record.changes if c.source == "rule:dependency-bump"]
    assert (staging / "requirements.txt").read_text(encoding="utf-8") == REQUIREMENTS
    result.close()


def test_attempt_one_adds_smoke_test_when_no_usable_tests(workspace, venv_parent):
    repo = _make_repo(workspace, with_tests=False)
    before = hash_tree(repo)
    smoke = smoke_test_for(repo)
    assert smoke is not None
    staging = _stage(repo, workspace)
    steps = FakeSteps(venv_parent)

    result = _attempt(staging, steps, smoke_text=smoke)

    assert (staging / SMOKE_TEST_FILENAME).read_text(encoding="utf-8") == smoke
    assert SMOKE_TEST_FILENAME in steps.install_calls[0]["files"]
    assert SMOKE_TEST_FILENAME in steps.test_calls[0]["files"]
    assert result.smoke_test_generated is True and result.summary.smoke_test_only is True
    # Added, not an edit: not in the changes or the test-file changes.
    assert all(c.file != SMOKE_TEST_FILENAME for c in result.record.changes)
    assert result.test_file_changes == []
    result.close()
    assert hash_tree(repo) == before


def test_attempt_one_install_failure_skips_test_step(workspace, venv_parent):
    repo = _py2_repo(workspace)
    staging = _stage(repo, workspace)
    steps = FakeSteps(venv_parent, install_status="failed")

    result = _attempt(staging, steps)

    assert steps.test_calls == []
    assert result.record.install_result == "failed"
    assert result.record.test_result == "install-failed"
    assert result.record.test_output == "pip output (failed)"
    assert result.record.changes  # the rule fixes are kept
    result.close()


def test_attempt_one_removes_venv_when_test_step_raises(workspace, venv_parent):
    repo = _make_repo(workspace, with_tests=True)
    staging = _stage(repo, workspace)
    steps = FakeSteps(venv_parent, test_error=KeyboardInterrupt())

    with pytest.raises(KeyboardInterrupt):
        _attempt(staging, steps)

    assert steps.venv is not None and not steps.venv.root.exists()


def test_attempt_one_integrity_violation_reverts_and_skips_steps(
    workspace, venv_parent, monkeypatch
):
    # The real rules never weaken a test; this stand-in does, to exercise the revert.
    real = loop.apply_rule_fixes

    def weakening(text: str):
        fixed = real(text)
        return fixed._replace(text=fixed.text.replace("        assert v == 1\n", ""))

    monkeypatch.setattr(loop, "apply_rule_fixes", weakening)
    repo = _py2_repo(workspace)
    staging = _stage(repo, workspace)
    original = hash_tree(staging)
    steps = FakeSteps(venv_parent)

    result = _attempt(staging, steps, bumps=[REQUESTS_BUMP])

    assert steps.install_calls == [] and steps.test_calls == []
    assert result.record.test_result == "not-run"
    assert result.record.install_result == "skipped"
    assert "assertion count dropped" in result.record.integrity_violation
    assert result.record.changes == []
    assert result.record.reverted_files == [
        "app.py", "legacy.py", "requirements.txt", "tests/test_app.py",
    ]
    assert hash_tree(staging) == original
    assert result.installed is None


# --- Later attempts: LLM edits ------------------------------------------------

BUGGY_APP = "def add(a, b):\n    return a - b  # bug\n\n\ndef mul(a, b):\n    return a * b\n"
PYPROJECT = (
    '[project]\nname = "demo"\nversion = "0.1.0"\n\n'
    '[tool.pytest.ini_options]\naddopts = "-q"\n'
)
LLM_REQUIREMENTS = "requests==2.0.0\nflask\nsix\n"
FAILING_OUTPUT = (
    "tests/test_app.py:5: in test_add\n    assert add(1, 2) == 3\n"
    "E   assert -1 == 3\nFAILED tests/test_app.py::test_add - assert -1 == 3\n1 failed\n"
)


def _edit(file: str, old: str, new: str) -> dict:
    return {"file": file, "old": old, "new": new}


def _reply(*edits: dict) -> str:
    return json.dumps({"edits": list(edits)})


FIX_APP = _edit("app.py", "return a - b  # bug", "return a + b")
DESELECT = _edit("pyproject.toml", 'addopts = "-q"', 'addopts = "-q -k nothing"')
BUMP_REQUESTS = _edit("requirements.txt", "requests==2.0.0", "requests==2.31.0")


class AppSteps(FakeSteps):
    """The test step passes once `app.py` adds instead of subtracting."""

    def run_tests(self, staging: Path, venv: SandboxVenv, settings: Settings) -> TestStepResult:
        super().run_tests(staging, venv, settings)
        if "return a + b" in (Path(staging) / "app.py").read_text(encoding="utf-8"):
            return _test_result("passed", 1, 0, 0, output="1 passed")
        return _test_result("failed", 0, 1, 0, output=FAILING_OUTPUT)


class ScriptedProvider(FakeProvider):
    """Returns (or raises) the scripted replies in order; records each prompt.

    `tries` simulates retries inside one `generate` call, and `usage` the token
    count the provider reports for its last call.
    """

    def __init__(self, *replies: str | BaseException, tries: int = 1,
                 usage: int | None = None) -> None:
        super().__init__()
        self.replies = list(replies)
        self.tries = tries
        self.usage = usage
        self.internal_requests = 0

    def generate(self, prompt: str, system: str | None = None) -> str:
        self.prompts.append((prompt, system))
        self.internal_requests += self.tries
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


class UsageProvider(ScriptedProvider):
    def last_usage(self) -> int | None:
        return self.usage


def _llm_repo(workspace: Path) -> Path:
    repo = workspace / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "app.py").write_text(BUGGY_APP, encoding="utf-8", newline="\n")
    (repo / "tests" / "test_app.py").write_text(TEST_APP, encoding="utf-8", newline="\n")
    (repo / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8", newline="\n")
    (repo / "requirements.txt").write_text(LLM_REQUIREMENTS, encoding="utf-8", newline="\n")
    return repo


@pytest.fixture
def llm_setup(workspace, venv_parent):
    """Staging copy, fake steps, and the loop state after a failing attempt 1."""
    staging = _stage(_llm_repo(workspace), workspace)
    steps = AppSteps(venv_parent)
    rule = _attempt(staging, steps)
    assert rule.record.test_result == "failed"
    state = LoopState.after_rule_attempt(rule)
    yield staging, steps, state
    state.close()


def _llm(staging: Path, provider, state: LoopState, steps: FakeSteps, **kwargs):
    return run_llm_attempt(
        staging, provider, state, settings=SETTINGS,
        install=steps.install, run_tests_fn=steps.run_tests, **kwargs,
    )


def test_pass_on_attempt_2_after_integrity_revert_and_one_llm_edit(
    workspace, venv_parent, monkeypatch
):
    # Attempt 1: a stand-in rule drops an assertion, so the integrity check reverts it.
    real = loop.apply_rule_fixes

    def weakening(text: str) -> RuleFixResult:
        weakened = text.replace("    assert add(1, 2) == 3\n", "    pass\n")
        if weakened == text:
            return real(text)
        return RuleFixResult(weakened, ["fake-weaken"], {"fake-weaken": 1})

    monkeypatch.setattr(loop, "apply_rule_fixes", weakening)
    staging = _stage(_llm_repo(workspace), workspace)
    original = hash_tree(staging)
    steps = AppSteps(venv_parent)
    rule = _attempt(staging, steps)
    assert rule.record.integrity_violation and rule.record.test_result == "not-run"
    assert rule.record.reverted_files == ["tests/test_app.py"]
    assert hash_tree(staging) == original
    first = rule.record.model_copy(deep=True)

    # Attempt 2: one scripted LLM edit fixes the source and the tests pass.
    state = LoopState.after_rule_attempt(rule)
    provider = ScriptedProvider(_reply(FIX_APP))
    try:
        record = _llm(staging, provider, state, steps)

        assert (record.number, record.kind, record.test_result) == (2, "llm", "passed")
        assert (record.passed_count, record.failed_count) == (1, 0)
        assert [(c.file, c.source) for c in record.changes] == [("app.py", "llm")]
        assert record.rejected_edits == [] and record.integrity_violation is None
        assert record.estimated_input_tokens and record.estimated_input_tokens > 0
        assert record.provider_reported_tokens is None  # FakeProvider reports no usage
        # Attempt 1 skipped the install, so there was no venv to reuse.
        assert record.install_result == "passed" and len(steps.install_calls) == 1
        assert state.llm_calls == 1 and len(provider.prompts) == 1
        assert state.records == [first, record]
        assert "return a + b" in (staging / "app.py").read_text(encoding="utf-8")
    finally:
        state.close()


def test_llm_integrity_violation_reverts_then_source_edit_passes(llm_setup):
    staging, steps, state = llm_setup
    # The pyproject edit is allowed by validate_edit and caught by check_integrity.
    assert llm_edit.validate_edit(llm_edit.Edit(**DESELECT), staging) is None
    weakened = {**snapshot_tests(staging), "pyproject.toml": PYPROJECT.replace(
        '"-q"', '"-q -k nothing"')}
    assert check_integrity(snapshot_tests(staging), weakened)
    before = hash_tree(staging)
    provider = ScriptedProvider(_reply(FIX_APP, DESELECT), _reply(FIX_APP))

    second = _llm(staging, provider, state, steps)

    assert second.number == 2 and second.test_result == "not-run"
    assert "-k nothing" in second.integrity_violation
    assert second.changes == []
    assert second.reverted_files == ["app.py", "pyproject.toml"]
    assert [r.reason for r in second.rejected_edits] == ["integrity_violation"] * 2
    assert hash_tree(staging) == before  # exact bytes restored
    # The test step (and the manifest re-install) never ran.
    assert len(steps.install_calls) == 1 and len(steps.test_calls) == 1

    third = _llm(staging, provider, state, steps)

    assert third.number == 3 and third.test_result == "passed"
    # The rejection was fed into the next prompt.
    third_prompt = provider.prompts[1][0]
    assert "pyproject.toml" in third_prompt and "integrity" not in provider.prompts[0][0]
    assert "removed tests or assertions" in third_prompt
    # app.py is not a manifest: the venv from attempt 1 was reused.
    assert third.install_result == "skipped" and len(steps.install_calls) == 1
    assert [r.number for r in state.records] == [1, 2, 3]
    assert state.llm_calls == 2


def test_rejected_edit_appears_in_next_prompt(llm_setup):
    staging, steps, state = llm_setup
    test_edit = _edit("tests/test_app.py", "assert add(1, 2) == 3", "assert True")
    provider = ScriptedProvider(_reply(test_edit), _reply(FIX_APP))

    second = _llm(staging, provider, state, steps)

    assert [(r.file, r.reason) for r in second.rejected_edits] == [
        ("tests/test_app.py", "test_file")
    ]
    assert second.changes == [] and second.test_result == "not-run"
    assert len(steps.test_calls) == 1  # no applicable edit: no test step

    third = _llm(staging, provider, state, steps)

    assert "test files must not be edited" in provider.prompts[1][0]
    assert "test files must not be edited" not in provider.prompts[0][0]
    assert third.test_result == "passed"


def test_unparseable_response_is_a_failed_attempt(llm_setup):
    staging, steps, state = llm_setup
    before = hash_tree(staging)
    provider = ScriptedProvider("Sure! Change the minus to a plus.", _reply(FIX_APP))

    second = _llm(staging, provider, state, steps)

    assert second.test_result == "not-run" and second.changes == []
    assert [r.reason for r in second.rejected_edits] == ["invalid_response"]
    assert "Invalid response" in second.test_output
    assert state.llm_calls == 1 and state.llm_available
    assert hash_tree(staging) == before

    _llm(staging, provider, state, steps)

    assert "was not valid JSON" in provider.prompts[1][0]


def test_provider_error_is_recorded_and_stops_llm_use(llm_setup):
    staging, steps, state = llm_setup
    first = state.records[0]
    provider = ScriptedProvider(LLMUnavailableError("Groq is down"))

    second = _llm(staging, provider, state, steps)

    assert second.number == 2 and second.test_result == "not-run"
    assert "LLMUnavailableError: Groq is down" in second.test_output
    assert state.llm_error and not state.llm_available
    assert state.llm_calls == 1
    assert state.records == [first, second]
    assert len(steps.install_calls) == 1 and len(steps.test_calls) == 1


def test_one_call_counted_per_generate_and_reported_tokens(llm_setup):
    staging, steps, state = llm_setup
    provider = UsageProvider(_reply(DESELECT), _reply(FIX_APP), tries=3, usage=123)

    second = _llm(staging, provider, state, steps)
    third = _llm(staging, provider, state, steps)

    assert provider.internal_requests == 6  # three tries inside each call
    assert state.llm_calls == 2
    assert second.provider_reported_tokens == 123 == third.provider_reported_tokens
    assert second.estimated_input_tokens > 0 and third.estimated_input_tokens > 0


def test_unexpected_error_is_recorded_and_keeps_earlier_records(llm_setup):
    staging, steps, state = llm_setup
    first = state.records[0]
    before = hash_tree(staging)
    steps.test_error = RuntimeError("runner crashed")
    provider = ScriptedProvider(_reply(FIX_APP))

    second = _llm(staging, provider, state, steps)

    assert second.test_result == "not-run"
    assert "RuntimeError: runner crashed" in second.test_output
    assert second.reverted_files == ["app.py"] and second.changes == []
    assert hash_tree(staging) == before
    assert state.records == [first, second] and state.llm_calls == 1


def test_install_reruns_only_when_a_manifest_changed(llm_setup):
    staging, steps, state = llm_setup
    old_venv = steps.venv
    provider = ScriptedProvider(_reply(BUMP_REQUESTS), _reply(FIX_APP))

    second = _llm(staging, provider, state, steps)

    assert second.install_result == "passed" and len(steps.install_calls) == 2
    assert not old_venv.root.exists()  # the replaced venv was removed
    assert second.test_result == "failed"

    third = _llm(staging, provider, state, steps)

    assert third.install_result == "skipped" and len(steps.install_calls) == 2
    assert third.test_result == "passed"


# --- The outer loop -----------------------------------------------------------

ENV_OUTPUT = (
    "___________________________ test_fetch ___________________________\n"
    "    def test_fetch():\n"
    ">       fetch('https://example.com')\n"
    "E   requests.exceptions.ConnectionError: Failed to establish a new connection\n"
    "FAILED tests/test_app.py::test_fetch - requests.exceptions.ConnectionError\n"
    "1 failed\n"
)
REVIEW_PLAN = FixPlan(items=[FixItem(
    tier="dead-dependency", kind="needs-review", source="dependency",
    dependency_name="nose", manifest="requirements.txt",
    description="nose is a dead dependency",
)])


class EnvSteps(FakeSteps):
    """Every test run fails only because there is no network."""

    def run_tests(self, staging: Path, venv: SandboxVenv, settings: Settings) -> TestStepResult:
        super().run_tests(staging, venv, settings)
        return _test_result("failed", 0, 1, 0, output=ENV_OUTPUT)


def _loop(workspace: Path, venv_parent: Path, provider, *, steps: FakeSteps | None = None,
          plan: FixPlan | None = None, extra_files: dict[str, str] | None = None, **kwargs):
    repo = _llm_repo(workspace)
    for name, text in (extra_files or {}).items():
        (repo / name).write_text(text, encoding="utf-8", newline="\n")
    staging = _stage(repo, workspace)
    steps = steps or AppSteps(venv_parent)
    progress: list[str] = []
    result = run_loop(
        staging, plan or FixPlan(items=[]), repo_dir=repo,
        baseline_dir=baseline_path(workspace), provider=provider, settings=SETTINGS,
        install=steps.install, run_tests_fn=steps.run_tests,
        on_progress=progress.append, **kwargs,
    )
    # Every venv (baseline, attempt 1, re-installs) is gone, as is the baseline copy.
    assert list(venv_parent.iterdir()) == []
    assert not baseline_path(workspace).exists()
    return result, steps, progress


def test_loop_passes_on_attempt_2_with_progress_in_order(workspace, venv_parent):
    provider = ScriptedProvider(_reply(FIX_APP))

    result, _, progress = _loop(workspace, venv_parent, provider)

    assert result.stop_reason == "tests_passed"
    assert [(r.number, r.kind) for r in result.records] == [(1, "rule-based"), (2, "llm")]
    assert result.baseline.summary.outcome == "failed"
    assert (result.final.outcome, result.final.passed) == ("passed", 1)
    assert result.llm_calls == 1 and result.warnings == [] and result.skipped == []
    assert result.test_file_changes == []
    assert progress == [
        "Baseline: running the original tests in a scratch copy",
        "Baseline: install step",
        "Baseline: install step passed",
        "Baseline: test step",
        "Baseline: test step failed",
        "Baseline: finished, tests failed",
        "Attempt 1: applying rule-based fixes",
        "Attempt 1: install step",
        "Attempt 1: install step passed",
        "Attempt 1: test step",
        "Attempt 1: test step failed",
        "Attempt 1: finished, tests failed",
        "Attempt 2: asking the LLM for edits",
        "Attempt 2: test step",
        "Attempt 2: test step passed",
        "Attempt 2: finished, tests passed",
    ]
    assert REAUTOPSY_START not in progress and REAUTOPSY_END not in progress


@pytest.mark.parametrize("limit", [1, 2])
def test_attempt_cap_counts_attempt_one(workspace, venv_parent, limit):
    provider = ScriptedProvider(_reply(BUMP_REQUESTS))  # applies, tests still fail

    result, _, _ = _loop(workspace, venv_parent, provider, max_attempts=limit)

    assert result.stop_reason == "max_attempts"
    assert len(result.records) == limit
    assert result.llm_calls == len(provider.prompts) == limit - 1
    assert result.final.outcome == "failed" and result.warnings == []


@pytest.mark.parametrize("cap", [0, 1])
def test_llm_call_cap_is_checked_before_calling(workspace, venv_parent, cap):
    provider = ScriptedProvider(_reply(BUMP_REQUESTS))

    result, _, _ = _loop(workspace, venv_parent, provider, plan=REVIEW_PLAN,
                         max_llm_calls=cap)

    assert result.stop_reason == "llm_unavailable_or_capped"
    assert result.llm_calls == len(provider.prompts) == cap
    assert len(result.records) == cap + 1
    assert result.warnings and "cap" in result.warnings[0]
    assert any("nose is a dead dependency" in line for line in result.skipped)
    assert any("tests still failed" in line for line in result.skipped)


def test_provider_unavailable_mid_run_stops_without_another_call(workspace, venv_parent):
    provider = ScriptedProvider(_reply(BUMP_REQUESTS), LLMUnavailableError("Groq is down"))

    result, _, _ = _loop(workspace, venv_parent, provider)

    assert result.stop_reason == "llm_unavailable_or_capped"
    assert [r.number for r in result.records] == [1, 2, 3]  # the failed call is kept
    assert result.llm_calls == 2 and provider.replies == []
    assert "Groq is down" in result.warnings[0]
    assert result.final.outcome == "failed"  # attempt 2's run, not attempt 3's not-run


def test_no_llm_makes_no_call(workspace, venv_parent):
    provider = ScriptedProvider(_reply(FIX_APP))

    result, _, _ = _loop(workspace, venv_parent, provider, plan=REVIEW_PLAN, use_llm=False)

    assert result.stop_reason == "llm_unavailable_or_capped"
    assert provider.prompts == [] and result.llm_calls == 0
    assert len(result.records) == 1
    assert "--no-llm" in result.warnings[0]
    assert result.skipped[0].endswith(
        "requirements.txt: nose is a dead dependency (needs-review)")


def test_unavailable_provider_makes_no_call(workspace, venv_parent):
    result, _, _ = _loop(workspace, venv_parent, UnavailableProvider("GROQ_API_KEY is not set"))

    assert result.stop_reason == "llm_unavailable_or_capped"
    assert result.llm_calls == 0 and len(result.records) == 1
    assert "GROQ_API_KEY is not set" in result.warnings[0]


def test_two_empty_llm_attempts_stop(workspace, venv_parent):
    provider = ScriptedProvider(_reply(), "not json", _reply(FIX_APP))

    result, _, _ = _loop(workspace, venv_parent, provider)

    assert result.stop_reason == "no_edits_applied_twice"
    assert [r.number for r in result.records] == [1, 2, 3]
    assert result.llm_calls == 2 and len(provider.replies) == 1


def test_environmental_only_failures_are_not_sent_to_the_llm(workspace, venv_parent):
    assert is_environmental_failure(ENV_OUTPUT)
    provider = ScriptedProvider()

    result, _, _ = _loop(workspace, venv_parent, provider, steps=EnvSteps(venv_parent))

    assert result.stop_reason == "environmental_only"
    assert provider.prompts == [] and result.llm_calls == 0
    assert len(result.records) == 1 and result.warnings == []


def test_venv_removed_when_interrupted(workspace, venv_parent):
    provider = ScriptedProvider(KeyboardInterrupt())
    repo = _llm_repo(workspace)
    staging = _stage(repo, workspace)
    steps = AppSteps(venv_parent)

    with pytest.raises(KeyboardInterrupt):
        run_loop(staging, FixPlan(items=[]), repo_dir=repo,
                 baseline_dir=baseline_path(workspace), provider=provider,
                 settings=SETTINGS, install=steps.install, run_tests_fn=steps.run_tests)

    assert len(steps.install_calls) == 2  # baseline and attempt 1
    assert list(venv_parent.iterdir()) == []


def _record(number: int, kind: str, test_result: str, *, changed: bool = False,
            output: str = FAILING_OUTPUT) -> AttemptRecord:
    change = AppliedChange(file="app.py", source="llm", lines_added=1, lines_removed=1)
    return AttemptRecord(
        number=number, kind=kind, changes=[change] if changed else [], rejected_edits=[],
        install_result="skipped", test_result=test_result, duration_seconds=0.0,
        test_output=output,
    )


ENV_FAIL = _record(1, "rule-based", "failed", output=ENV_OUTPUT)
NOT_RUN = _record(2, "llm", "not-run")


@pytest.mark.parametrize(("records", "options", "expected"), [
    # Passed wins over every other condition.
    ([_record(1, "rule-based", "passed")], {"max_attempts": 1, "use_llm": False},
     "tests_passed"),
    # The attempt limit comes before the LLM check.
    ([ENV_FAIL], {"max_attempts": 1, "use_llm": False}, "max_attempts"),
    # The LLM check comes before the environmental check.
    ([ENV_FAIL], {"use_llm": False}, "llm_unavailable_or_capped"),
    ([ENV_FAIL, NOT_RUN], {"max_llm_calls": 1}, "llm_unavailable_or_capped"),
    # Two empty LLM attempts come before the environmental check.
    ([ENV_FAIL, NOT_RUN, _record(3, "llm", "not-run")], {}, "no_edits_applied_twice"),
    ([ENV_FAIL, _record(2, "llm", "failed", changed=True, output=ENV_OUTPUT)], {},
     "environmental_only"),
    ([_record(1, "rule-based", "failed"), NOT_RUN], {}, None),
])
def test_stop_reason_order(records, options, expected):
    state = LoopState(original_tests={}, records=list(records),
                      llm_calls=sum(r.kind == "llm" for r in records))
    kwargs = {"provider": FakeProvider(), "use_llm": True, "max_attempts": 5,
              "max_llm_calls": 6, **options}

    assert stop_reason(state, **kwargs) == expected


# --- Edge cases (Requirement 15) ----------------------------------------------


class ScriptSteps(FakeSteps):
    """The nth test run returns `results[n - 1]` (the last one repeats)."""

    def __init__(self, venv_parent: Path, results, **kwargs) -> None:
        super().__init__(venv_parent, **kwargs)
        self.results = list(results)

    def run_tests(self, staging: Path, venv: SandboxVenv, settings: Settings) -> TestStepResult:
        super().run_tests(staging, venv, settings)
        return self.results[min(len(self.test_calls), len(self.results)) - 1]


class PipTailSteps(FakeSteps):
    """A failing install whose pip output has a long head and a distinctive tail."""

    def install(self, staging: Path, settings: Settings, *, outside_of=()) -> InstallResult:
        result = super().install(staging, settings, outside_of=outside_of)
        output = "HEAD-MARKER" + "x" * 6000 + "PIP-TAIL"
        return result.model_copy(update={"output": output})


def test_install_failure_with_llm_sends_pip_tail_and_skips_tests(workspace, venv_parent):
    steps = PipTailSteps(venv_parent, install_status="failed")
    provider = ScriptedProvider(_reply(BUMP_REQUESTS))

    result, steps, _ = _loop(workspace, venv_parent, provider, steps=steps, max_attempts=2)

    assert steps.test_calls == []  # neither the baseline, attempt 1, nor attempt 2 ran tests
    assert [r.test_result for r in result.records] == ["install-failed", "install-failed"]
    assert result.records[0].install_result == "failed"
    assert result.final.outcome == "install-failed"
    prompt = provider.prompts[0][0]
    assert "install step" in prompt and "PIP-TAIL" in prompt
    assert "HEAD-MARKER" not in prompt  # only the tail is sent
    assert result.stop_reason == "max_attempts"


def test_install_failure_without_llm_stops(workspace, venv_parent):
    steps = FakeSteps(venv_parent, install_status="failed")
    provider = ScriptedProvider(_reply(FIX_APP))

    result, steps, _ = _loop(workspace, venv_parent, provider, steps=steps, use_llm=False)

    assert result.stop_reason == "llm_unavailable_or_capped"
    assert provider.prompts == [] and steps.test_calls == []
    assert len(result.records) == 1
    assert result.final.outcome == "install-failed"
    assert any("tests still install-failed" in line for line in result.skipped)
    assert "--no-llm" in result.warnings[0]


@pytest.mark.parametrize(
    ("outcome", "phrase"),
    [("timeout", "did not finish within"), ("output-limit", "printed more than")],
)
def test_timeout_and_output_limit_tell_the_llm_only_the_limit_and_tail(
    workspace, venv_parent, outcome, phrase
):
    long_output = "HEAD-MARKER" + "A" * 6000 + "TAIL-MARKER"
    steps = ScriptSteps(venv_parent, [
        _test_result("failed", 0, 1, 0, output=FAILING_OUTPUT),  # baseline
        _test_result(outcome, output=long_output),  # attempt 1
        _test_result("passed", 1, 0, 0, output="1 passed"),  # attempt 2
    ])
    provider = ScriptedProvider(_reply(FIX_APP))

    result, _, _ = _loop(workspace, venv_parent, provider, steps=steps)

    # The run goes on to the next attempt instead of stopping.
    assert [r.test_result for r in result.records] == [outcome, "passed"]
    assert result.stop_reason == "tests_passed"
    prompt = provider.prompts[0][0]
    assert phrase in prompt and "TAIL-MARKER" in prompt
    assert "HEAD-MARKER" not in prompt
    assert "E   assert" not in prompt  # no earlier failure text mixed in


def test_edit_that_breaks_parsing_is_reverted_and_other_edits_kept(llm_setup):
    staging, steps, state = llm_setup
    app_before = (staging / "app.py").read_bytes()
    breaks = _edit("app.py", "return a * b", "return a *")
    provider = ScriptedProvider(_reply(breaks, BUMP_REQUESTS), _reply(FIX_APP))

    second = _llm(staging, provider, state, steps)

    assert (staging / "app.py").read_bytes() == app_before  # byte-exact
    assert "requests==2.31.0" in (staging / "requirements.txt").read_text(encoding="utf-8")
    assert second.reverted_files == ["app.py"]
    assert [(c.file, c.source) for c in second.changes] == [("requirements.txt", "llm")]
    assert [(r.file, r.reason) for r in second.rejected_edits] == [
        ("app.py", llm_edit.REVERTED_REASON)
    ]
    assert second.test_result == "failed"  # the kept edit still ran through the test step

    _llm(staging, provider, state, steps)

    assert llm_edit.REVERTED_MESSAGE in provider.prompts[1][0]


def test_missing_and_duplicated_old_text_are_rejected_and_fed_back(llm_setup):
    staging, steps, state = llm_setup
    before = hash_tree(staging)
    missing = _edit("app.py", "return a // b", "return a + b")
    duplicated = _edit("app.py", "return a", "return b")  # occurs twice in app.py
    provider = ScriptedProvider(_reply(missing, duplicated), _reply(FIX_APP))

    second = _llm(staging, provider, state, steps)

    assert [r.reason for r in second.rejected_edits] == ["old_not_found", "old_not_unique"]
    assert second.changes == [] and second.test_result == "not-run"
    assert len(steps.test_calls) == 1  # attempt 1's run only
    assert hash_tree(staging) == before

    third = _llm(staging, provider, state, steps)

    next_prompt = provider.prompts[1][0]
    assert llm_edit.REJECTION_MESSAGES["old_not_found"] in next_prompt
    assert llm_edit.REJECTION_MESSAGES["old_not_unique"] in next_prompt
    assert third.test_result == "passed"


def test_response_without_edits_counts_as_an_attempt_and_skips_the_test_step(llm_setup):
    staging, steps, state = llm_setup
    provider = ScriptedProvider(_reply())

    second = _llm(staging, provider, state, steps)

    assert second.number == 2 and second.test_result == "not-run"
    assert second.install_result == "skipped" and second.changes == []
    assert "no edits" in second.test_output
    assert state.llm_calls == 1 and len(state.records) == 2
    assert len(steps.install_calls) == 1 and len(steps.test_calls) == 1


def test_provider_failing_after_the_first_call_keeps_rule_fixes_and_lists_skipped_work(
    workspace, venv_parent
):
    provider = ScriptedProvider(_reply(BUMP_REQUESTS), LLMUnavailableError("Groq is down"))

    result, _, _ = _loop(workspace, venv_parent, provider, plan=REVIEW_PLAN,
                         extra_files={"legacy.py": "print 'hi'\n"})

    assert result.stop_reason == "llm_unavailable_or_capped"
    assert result.llm_calls == 2 and provider.replies == []
    # The rule-based fix from attempt 1 is still in the working copy and the record.
    assert (workspace / "resurrected.tmp" / "legacy.py").read_text(encoding="utf-8") == (
        "print('hi')\n"
    )
    assert ("legacy.py", "rule:py2-print") in [
        (c.file, c.source) for c in result.records[0].changes
    ]
    assert "Groq is down" in result.warnings[0]
    assert any("nose is a dead dependency" in line for line in result.skipped)
    assert any("tests still failed" in line for line in result.skipped)
