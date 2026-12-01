"""The conftest fixtures for real child processes and venvs work on this machine."""

import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.subprocess


def test_child_process_is_a_different_process(require_subprocess):
    result = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert int(result.stdout.strip()) != os.getpid()


def test_sandbox_venv_python_runs_in_the_venv(sandbox_venv):
    assert sandbox_venv.is_file()
    result = subprocess.run(
        [str(sandbox_venv), "-c", "import os, sys; print(os.getpid()); print(sys.prefix)"],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    pid, prefix = result.stdout.strip().splitlines()
    assert int(pid) != os.getpid()
    assert os.path.samefile(prefix, sandbox_venv.parent.parent)
