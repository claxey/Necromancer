import os
import tempfile
from pathlib import Path

import pytest

from necromancer.core.config import Settings
from necromancer.core.errors import SandboxCreationError
from necromancer.core.resurrect import runner
from necromancer.core.resurrect.runner import (
    InstallFn,
    InstallResult,
    RunTestsFn,
    TestStepResult,
    install_status,
    map_test_outcome,
    parse_pytest_summary,
    run_install,
    run_tests,
)
from necromancer.core.resurrect.sandbox.env import TEST_STEP_VARS
from necromancer.core.resurrect.sandbox.proc import SandboxResult
from necromancer.core.resurrect.sandbox.venv import (
    TEMP_PREFIX,
    SandboxVenv,
    create_venv,
    remove_venv,
    venv_python,
    venv_scripts_dir,
)

SETTINGS = Settings(
    sandbox_install_timeout=111.0, sandbox_test_timeout=22.0, sandbox_max_output_bytes=5000
)


def _result(
    returncode: int | None = 0,
    output: str = "",
    *,
    timed_out: bool = False,
    output_limit_hit: bool = False,
) -> SandboxResult:
    return SandboxResult(
        returncode=returncode,
        output=output,
        truncated=output_limit_hit,
        timed_out=timed_out,
        output_limit_hit=output_limit_hit,
        duration_seconds=0.5,
    )


# --- Summary parsing ---------------------------------------------------------


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("....\n========== 4 passed in 0.12s ==========\n", (4, 0, 0)),
        ("..F\n2 passed, 1 failed in 0.10s\n", (2, 1, 0)),
        ("= 1 failed, 2 passed, 3 errors in 1.50s =", (2, 1, 3)),
        ("==== 1 error in 0.20s ====", (0, 0, 1)),
        ("===== no tests ran in 0.01s =====", (0, 0, 0)),
        ("no tests ran in 0.01s", (0, 0, 0)),
        ("3 passed, 1 skipped, 2 xfailed, 1 xpassed, 4 warnings in 0.3s", (3, 0, 0)),
        ("5 passed, 2 deselected in 75.01s (0:01:15)", (5, 0, 0)),
        # Only the last summary line counts.
        ("1 failed in 0.1s\nlater output\n= 2 passed in 0.2s =\ntrailing", (2, 0, 0)),
    ],
)
def test_parse_pytest_summary(output, expected):
    assert parse_pytest_summary(output) == expected


@pytest.mark.parametrize(
    "output",
    ["", "Traceback (most recent call last):\n  ImportError: no module", "collected in 3s"],
)
def test_parse_pytest_summary_without_summary(output):
    assert parse_pytest_summary(output) is None


# --- Outcome mapping ---------------------------------------------------------


def test_map_test_outcome():
    assert map_test_outcome(_result(0), (3, 0, 0)) == "passed"
    assert map_test_outcome(_result(0), None) == "passed"
    assert map_test_outcome(_result(1), (2, 1, 0)) == "failed"
    assert map_test_outcome(_result(2), (0, 0, 1)) == "failed"
    assert map_test_outcome(_result(5), (0, 0, 0)) == "failed"  # no tests collected
    assert map_test_outcome(_result(None, timed_out=True), None) == "timeout"
    assert map_test_outcome(_result(None, output_limit_hit=True), None) == "output-limit"


def test_install_status():
    assert install_status(_result(0)) == "passed"
    assert install_status(_result(1)) == "failed"
    assert install_status(_result(None, timed_out=True)) == "timeout"
    assert install_status(_result(None, output_limit_hit=True)) == "output-limit"


# --- Mocked processes --------------------------------------------------------


@pytest.fixture
def fake_venv(tmp_path) -> SandboxVenv:
    root = tmp_path / (TEMP_PREFIX + "fake")
    venv_dir = root / "venv"
    home = root / "home"
    home.mkdir(parents=True)
    return SandboxVenv(
        root=root,
        venv_dir=venv_dir,
        scripts_dir=venv_scripts_dir(venv_dir),
        python=venv_python(venv_dir),
        home=home,
        interpreter_version="3.12.4",
        creation_output="venv created",
    )


@pytest.fixture
def staging(tmp_path) -> Path:
    path = tmp_path / "resurrected.tmp"
    path.mkdir()
    (path / "requirements.txt").write_text("requests==2.0\n", encoding="utf-8")
    (path / "requirements-dev.txt").write_text("six\n", encoding="utf-8")
    (path / "setup.py").write_text("", encoding="utf-8")
    nested = path / "docs"
    nested.mkdir()
    (nested / "requirements.txt").write_text("sphinx\n", encoding="utf-8")
    return path


class _Recorder:
    def __init__(self, result: SandboxResult) -> None:
        self.result = result
        self.calls: list[dict] = []

    def __call__(self, argv, *, env, cwd, timeout, max_output_bytes):
        self.calls.append(
            {"argv": argv, "env": env, "cwd": cwd, "timeout": timeout, "cap": max_output_bytes}
        )
        return self.result


def _patch_install(monkeypatch, fake_venv, result: SandboxResult) -> tuple[_Recorder, dict]:
    created: dict = {}

    def fake_create_venv(**kwargs):
        created.update(kwargs)
        return fake_venv

    recorder = _Recorder(result)
    monkeypatch.setattr(runner, "create_venv", fake_create_venv)
    monkeypatch.setattr(runner, "run_sandboxed", recorder)
    return recorder, created


def test_run_install_command_and_settings(monkeypatch, fake_venv, staging):
    recorder, created = _patch_install(monkeypatch, fake_venv, _result(0, "Successfully installed"))
    result = run_install(staging, SETTINGS)

    assert created["with_pip"] is True
    assert created["timeout"] == 111.0
    assert Path(staging).resolve() in created["outside_of"]
    assert len(recorder.calls) == 1
    call = recorder.calls[0]
    root = staging.resolve()
    assert call["argv"] == [
        str(fake_venv.python), "-m", "pip", "install", "pytest",
        "-r", str(root / "requirements-dev.txt"),
        "-r", str(root / "requirements.txt"),
    ]
    assert all(Path(a).is_absolute() for a in call["argv"][6::2])
    assert not any(a.endswith("setup.py") or a == "." for a in call["argv"])
    assert call["cwd"] == fake_venv.root
    assert call["timeout"] == 111.0
    assert call["cap"] == 5000
    assert not set(TEST_STEP_VARS) & set(call["env"])
    assert call["env"]["PATH"].startswith(str(fake_venv.scripts_dir))

    assert result.ok
    assert result.status == "passed"
    assert result.test_outcome is None
    assert result.venv == fake_venv
    assert result.interpreter_version == "3.12.4"
    assert result.venv_creation_output == "venv created"
    assert result.command == call["argv"]
    assert result.returncode == 0
    assert result.output == "Successfully installed"


def test_run_install_without_requirements_installs_only_pytest(monkeypatch, fake_venv, tmp_path):
    recorder, _ = _patch_install(monkeypatch, fake_venv, _result(0))
    run_install(tmp_path, SETTINGS)
    assert recorder.calls[0]["argv"] == [str(fake_venv.python), "-m", "pip", "install", "pytest"]


@pytest.mark.parametrize(
    ("result", "status"),
    [
        (_result(1, "ERROR: No matching distribution"), "failed"),
        (_result(None, timed_out=True), "timeout"),
        (_result(None, output_limit_hit=True), "output-limit"),
    ],
)
def test_run_install_failure_is_recorded(monkeypatch, fake_venv, staging, result, status):
    # runner.py has no combined install+tests function on purpose: the fix loop
    # (tasks 13.2/13.3) re-runs the install step only when a manifest changed, so
    # skipping the test step is the loop's job. This is the contract it relies on:
    # any install failure gives ok=False and test_outcome="install-failed".
    _patch_install(monkeypatch, fake_venv, result)
    install = run_install(staging, SETTINGS)
    assert install.status == status
    assert not install.ok
    assert install.test_outcome == "install-failed"
    assert install.venv.root.exists()  # the caller removes it


def test_run_install_start_failure_is_recorded(monkeypatch, fake_venv, staging):
    def cannot_start(*args, **kwargs):
        raise OSError("access denied")

    monkeypatch.setattr(runner, "create_venv", lambda **kwargs: fake_venv)
    monkeypatch.setattr(runner, "run_sandboxed", cannot_start)
    install = run_install(staging, SETTINGS)
    assert install.status == "failed"
    assert install.returncode is None
    assert "could not start pip" in install.output
    assert not install.ok
    assert install.test_outcome == "install-failed"


def test_run_install_interrupt_removes_venv(monkeypatch, fake_venv, staging):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(runner, "create_venv", lambda **kwargs: fake_venv)
    monkeypatch.setattr(runner, "run_sandboxed", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_install(staging, SETTINGS)
    assert not fake_venv.root.exists()


def test_run_tests_command_cwd_env_timeout(monkeypatch, fake_venv, staging):
    recorder = _Recorder(_result(1, "..F\n= 2 passed, 1 failed in 0.1s ="))
    monkeypatch.setattr(runner, "run_sandboxed", recorder)
    result = run_tests(staging, fake_venv, SETTINGS)

    call = recorder.calls[0]
    assert call["argv"] == [str(fake_venv.python), "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    assert call["cwd"] == staging.resolve()
    assert call["timeout"] == 22.0
    assert call["cap"] == 5000
    for name, value in TEST_STEP_VARS.items():
        assert call["env"][name] == value

    assert result.outcome == "failed"
    assert (result.passed_count, result.failed_count, result.errored_count) == (2, 1, 0)
    assert result.command == call["argv"]


def test_run_tests_timeout_has_no_counts(monkeypatch, fake_venv, staging):
    monkeypatch.setattr(runner, "run_sandboxed", _Recorder(_result(None, "..", timed_out=True)))
    result = run_tests(staging, fake_venv, SETTINGS)
    assert result.outcome == "timeout"
    assert result.passed_count is None


def test_run_tests_output_limit_keeps_output(monkeypatch, fake_venv, staging):
    # A summary line in the kept output must not turn an output-limit kill into a pass.
    recorder = _Recorder(_result(None, "spam\n1 passed in 0.1s", output_limit_hit=True))
    monkeypatch.setattr(runner, "run_sandboxed", recorder)
    result = run_tests(staging, fake_venv, SETTINGS)
    assert result.outcome == "output-limit"
    assert result.truncated
    assert result.returncode is None
    assert result.output.startswith("spam")


# Requirement 8.7 names HTTP_PROXY, HTTPS_PROXY, ALL_PROXY, NO_PROXY, and
# PIP_NO_INDEX. The design adds the lowercase proxy spellings with the same
# values (some HTTP libraries read only those); nothing else may differ.
REQ_8_7_DIFF = {
    "HTTP_PROXY": "http://127.0.0.1:9",
    "HTTPS_PROXY": "http://127.0.0.1:9",
    "ALL_PROXY": "http://127.0.0.1:9",
    "NO_PROXY": "",
    "PIP_NO_INDEX": "1",
    "http_proxy": "http://127.0.0.1:9",
    "https_proxy": "http://127.0.0.1:9",
    "all_proxy": "http://127.0.0.1:9",
    "no_proxy": "",
}


def test_install_and_test_envs_differ_only_as_requirement_8_7_says(
    monkeypatch, fake_venv, staging
):
    install_rec, _ = _patch_install(monkeypatch, fake_venv, _result(0))
    run_install(staging, SETTINGS)
    test_rec = _Recorder(_result(0, "1 passed in 0.1s"))
    monkeypatch.setattr(runner, "run_sandboxed", test_rec)
    run_tests(staging, fake_venv, SETTINGS)

    install_env = install_rec.calls[0]["env"]
    test_env = test_rec.calls[0]["env"]
    # The install step sets none of these, in either casing.
    named = {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "PIP_NO_INDEX"}
    assert not {k.upper() for k in install_env} & named
    # The test step is the install step plus exactly these keys and values.
    assert set(test_env) - set(install_env) == set(REQ_8_7_DIFF)
    assert set(install_env) <= set(test_env)
    assert {k: test_env[k] for k in REQ_8_7_DIFF} == REQ_8_7_DIFF
    assert {k: v for k, v in test_env.items() if k not in REQ_8_7_DIFF} == install_env


# --- Fakes satisfy the protocols ---------------------------------------------


def test_fake_runners_satisfy_protocols(fake_venv, staging):
    def fake_install(staging, settings, *, outside_of=()) -> InstallResult:
        return InstallResult(
            venv=fake_venv, interpreter_version="3.12.4", venv_creation_output="",
            command=["pip"], status="passed", returncode=0, output="", truncated=False,
            duration_seconds=0.0,
        )

    def fake_tests(staging, venv, settings) -> TestStepResult:
        return TestStepResult(
            command=["pytest"], outcome="passed", returncode=0, passed_count=1,
            failed_count=0, errored_count=0, output="1 passed in 0.1s", truncated=False,
            duration_seconds=0.0,
        )

    install: InstallFn = fake_install
    tests: RunTestsFn = fake_tests
    real_install: InstallFn = run_install
    real_tests: RunTestsFn = run_tests
    assert callable(real_install) and callable(real_tests)
    outcome = tests(staging, install(staging, SETTINGS).venv, SETTINGS)
    assert outcome.outcome == "passed"


# --- Real venv with pip (offline: ensurepip uses the bundled wheel) ----------


@pytest.mark.subprocess
def test_create_venv_with_pip_offline(require_subprocess, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    try:
        venv = create_venv(with_pip=True, timeout=300)
    except SandboxCreationError as exc:
        if isinstance(exc.__cause__, OSError):
            pytest.skip(f"cannot create a virtual environment: {exc}")
        raise
    try:
        pip = venv.scripts_dir / ("pip.exe" if os.name == "nt" else "pip")
        assert pip.is_file()
    finally:
        remove_venv(venv)
    assert not venv.root.exists()


# --- Real pip install: needs the network, opt-in only ------------------------


@pytest.mark.subprocess
@pytest.mark.skipif(
    os.environ.get("NECROMANCER_ONLINE_TESTS") != "1",
    reason="real pip install needs the network; set NECROMANCER_ONLINE_TESTS=1",
)
def test_real_install_and_test_step(require_subprocess, tmp_path):
    staging = tmp_path / "resurrected.tmp"
    staging.mkdir()
    (staging / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    install = run_install(staging, Settings())
    try:
        assert install.status == "passed", install.output
        result = run_tests(staging, install.venv, Settings())
        assert result.outcome == "passed", result.output
        assert result.passed_count == 1
    finally:
        remove_venv(install.venv)
