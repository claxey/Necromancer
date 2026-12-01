"""run_sandboxed: exit codes, merged output, exact env, timeout, output cap, tree kill."""

import json
import os
import signal
import sys
import time
from pathlib import Path

import pytest

from necromancer.core.resurrect.sandbox.env import build_env
from necromancer.core.resurrect.sandbox.proc import SandboxResult, run_sandboxed

pytestmark = pytest.mark.subprocess

PY = sys.executable


def _pid_alive(pid: int) -> bool:
    """True if a process with this pid is still running."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        process_query_limited_information = 0x1000
        still_active = 259
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if not handle:
            return False  # no such process (or already fully gone)
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_until_dead(pid: int, grace: float = 3.0) -> bool:
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    return not _pid_alive(pid)


def _env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return build_env(venv_scripts_dir=Path(PY).parent, tmp_home=home, test_step=False)


def _run(tmp_path: Path, code: str, *, timeout: float = 30, max_output_bytes: int = 100_000):
    return run_sandboxed(
        [PY, "-c", code],
        env=_env(tmp_path),
        cwd=tmp_path,
        timeout=timeout,
        max_output_bytes=max_output_bytes,
    )


# --- argument checks (no child process) --------------------------------------


def test_missing_cwd_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        run_sandboxed(
            [PY, "-c", "pass"], env={}, cwd=tmp_path / "nope", timeout=5, max_output_bytes=100
        )


@pytest.mark.parametrize(
    ("argv", "timeout", "cap"),
    [([], 5, 100), ([PY], 0, 100), ([PY], 5, 0)],
)
def test_bad_arguments_are_rejected(tmp_path, argv, timeout, cap):
    with pytest.raises(ValueError):
        run_sandboxed(argv, env={}, cwd=tmp_path, timeout=timeout, max_output_bytes=cap)


# --- real child processes ----------------------------------------------------


def test_normal_exit_passes_through_code_and_output(require_subprocess, tmp_path):
    result = _run(tmp_path, "print('hello from child')")
    assert isinstance(result, SandboxResult)
    assert result.returncode == 0
    assert "hello from child" in result.output
    assert not (result.timed_out or result.output_limit_hit or result.truncated)
    assert result.duration_seconds >= 0


def test_nonzero_exit_code_is_kept(require_subprocess, tmp_path):
    result = _run(tmp_path, "import sys; print('bye'); sys.exit(7)")
    assert result.returncode == 7
    assert "bye" in result.output
    assert not result.timed_out


def test_stderr_is_merged_into_output(require_subprocess, tmp_path):
    code = "import sys; print('to-out', flush=True); print('to-err', file=sys.stderr)"
    result = _run(tmp_path, code)
    assert "to-out" in result.output
    assert "to-err" in result.output


def test_runs_in_given_cwd(require_subprocess, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    result = run_sandboxed(
        [PY, "-c", "import os; print(os.getcwd())"],
        env=_env(tmp_path),
        cwd=work,
        timeout=30,
        max_output_bytes=10_000,
    )
    assert Path(result.output.strip()).resolve() == work.resolve()


def test_child_gets_exactly_the_given_env(require_subprocess, tmp_path, monkeypatch):
    monkeypatch.setenv("NECRO_PROC_TEST_MARKER", "parent-only-value")
    env = _env(tmp_path)
    result = run_sandboxed(
        [PY, "-c", "import json, os; print(json.dumps(dict(os.environ)))"],
        env=env,
        cwd=tmp_path,
        timeout=30,
        max_output_bytes=100_000,
    )
    assert result.returncode == 0, result.output
    child_env = json.loads(result.output.strip().splitlines()[-1])
    # The Windows venv launcher adds this one variable for the real interpreter.
    child_env.pop("__PYVENV_LAUNCHER__", None)
    assert {k.upper() for k in child_env} == {k.upper() for k in env}
    assert "NECRO_PROC_TEST_MARKER" not in child_env
    assert "parent-only-value" not in result.output


def test_timeout_kills_a_sleeping_child(require_subprocess, tmp_path):
    started = time.monotonic()
    code = "import time; print('sleeping', flush=True); time.sleep(60)"
    result = _run(tmp_path, code, timeout=1.5)
    elapsed = time.monotonic() - started
    assert result.timed_out
    assert not result.output_limit_hit
    assert result.returncode is None
    assert "sleeping" in result.output
    assert elapsed < 10


def test_output_cap_stops_an_endless_printer(require_subprocess, tmp_path):
    code = "import sys\nwhile True:\n    sys.stdout.write('x' * 1000)\n"
    started = time.monotonic()
    result = _run(tmp_path, code, timeout=30, max_output_bytes=10_000)
    elapsed = time.monotonic() - started
    assert result.output_limit_hit
    assert result.truncated
    assert not result.timed_out
    assert result.returncode is None
    assert result.output == "x" * 10_000
    assert elapsed < 10


def test_timeout_kills_both_child_and_grandchild(require_subprocess, tmp_path):
    pid_file = tmp_path / "pids.json"
    child = (
        "import json, os, pathlib, subprocess, sys, time\n"
        "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"pathlib.Path({str(pid_file)!r}).write_text("
        "json.dumps({'child': os.getpid(), 'grandchild': g.pid}))\n"
        "print('spawned', flush=True)\n"
        "time.sleep(60)\n"
    )
    begin = time.monotonic()
    result = _run(tmp_path, child, timeout=4)
    assert result.timed_out
    assert result.returncode is None
    assert time.monotonic() - begin < 15
    assert pid_file.exists(), f"grandchild never started; test proves nothing: {result.output}"
    pids = json.loads(pid_file.read_text())
    try:
        assert _wait_until_dead(pids["grandchild"]), "grandchild survived the timeout"
        assert _wait_until_dead(pids["child"]), "child survived the timeout"
    finally:
        for pid in pids.values():
            if _pid_alive(pid):  # do not leak a 60 s sleeper if the assertion failed
                try:
                    os.kill(pid, signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)
                except OSError:
                    pass
