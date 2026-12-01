import platform
import tempfile
from pathlib import Path

import pytest

from necromancer.core.errors import SandboxCreationError
from necromancer.core.resurrect.sandbox import venv as sandbox_venv_module
from necromancer.core.resurrect.sandbox.venv import (
    TEMP_PREFIX,
    create_venv,
    remove_venv,
    sandbox_venv,
    venv_python,
    venv_scripts_dir,
)


@pytest.fixture
def temp_root(tmp_path, monkeypatch) -> Path:
    """Make tempfile.mkdtemp create its folders under tmp_path."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def _leftovers(root: Path) -> list[Path]:
    return [p for p in root.iterdir() if p.name.startswith(TEMP_PREFIX)]


# --- Path resolution, both OS branches, no real venv -------------------------


def test_venv_python_windows():
    base = Path("C:/sandbox/venv")
    assert venv_scripts_dir(base, platform="win32") == base / "Scripts"
    assert venv_python(base, platform="win32") == base / "Scripts" / "python.exe"


@pytest.mark.parametrize("plat", ["linux", "darwin"])
def test_venv_python_posix(plat):
    base = Path("/tmp/sandbox/venv")
    assert venv_scripts_dir(base, platform=plat) == base / "bin"
    assert venv_python(base, platform=plat) == base / "bin" / "python"


# --- Failure and interrupt cleanup -------------------------------------------


def test_missing_interpreter_raises_and_cleans_up(temp_root):
    missing = temp_root / "no-such-python.exe"
    with pytest.raises(SandboxCreationError) as info:
        create_venv(base_python=missing, with_pip=False)
    message = str(info.value)
    assert "Could not create the sandbox virtual environment" in message
    assert "Check that the Python interpreter exists" in message
    assert _leftovers(temp_root) == []


def test_interrupt_removes_folder(temp_root, monkeypatch):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(sandbox_venv_module, "run_sandboxed", interrupted)
    with pytest.raises(KeyboardInterrupt):
        create_venv(with_pip=False)
    assert _leftovers(temp_root) == []


def test_folder_inside_forbidden_parent_is_refused(temp_root):
    with pytest.raises(SandboxCreationError, match="outside the workspace"):
        create_venv(with_pip=False, outside_of=[temp_root])
    assert _leftovers(temp_root) == []


def test_remove_venv_refuses_foreign_folder(tmp_path):
    keep = tmp_path / "user-data"
    keep.mkdir()
    with pytest.raises(ValueError):
        remove_venv(keep)
    assert keep.is_dir()


# --- Real venv ---------------------------------------------------------------


@pytest.mark.subprocess
def test_create_real_venv_without_pip(require_subprocess, temp_root):
    try:
        venv = create_venv(with_pip=False, timeout=180)
    except SandboxCreationError as exc:
        if isinstance(exc.__cause__, OSError):
            pytest.skip(f"cannot create a virtual environment: {exc}")
        raise
    try:
        assert venv.root.parent == temp_root
        assert venv.root.name.startswith(TEMP_PREFIX)
        assert venv.python == venv_python(venv.venv_dir)
        assert venv.python.is_file()
        assert venv.home.is_dir()
        assert venv.interpreter_version == platform.python_version()
        assert not (venv.scripts_dir / ("pip.exe" if venv.python.suffix else "pip")).exists()
    finally:
        remove_venv(venv)
    assert not venv.root.exists()


@pytest.mark.subprocess
def test_sandbox_venv_context_removes_on_error(require_subprocess, temp_root):
    with pytest.raises(RuntimeError):
        with sandbox_venv(with_pip=False, timeout=180) as venv:
            assert venv.python.is_file()
            raise RuntimeError("boom")
    assert _leftovers(temp_root) == []
