"""Create, locate, and remove the temporary sandbox virtual environment.

`create_venv` makes a fresh folder with `tempfile.mkdtemp` (prefix
`necromancer-sandbox-`) under the system temporary directory, so it sits
outside `repo/` and outside the workspace. Inside it go `home/` (the child's
temporary home folder, passed to `sandbox/env.py:build_env`) and `venv/`.

The venv is created by a child process, `<python> -m venv`, started through
`sandbox/proc.py:run_sandboxed` with the install-step environment allowlist
and a timeout, like every other sandbox child process. With `with_pip=True`
(the default, because the install step needs pip) `venv` runs `ensurepip`,
which installs pip from the wheel bundled with Python and needs no network.

If anything fails, or the run is interrupted, the whole folder is removed
before the exception propagates. Failures raise `SandboxCreationError` with a
message that says how to fix the problem.
"""

import sys
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from necromancer.core.errors import SandboxCreationError
from necromancer.core.resurrect.copytree import remove_tree
from necromancer.core.resurrect.sandbox.env import build_env
from necromancer.core.resurrect.sandbox.proc import run_sandboxed

TEMP_PREFIX = "necromancer-sandbox-"
# ensurepip on a slow disk (OneDrive, antivirus scanning) can take a while.
DEFAULT_CREATE_TIMEOUT = 300.0
VERSION_CHECK_TIMEOUT = 60.0
DEFAULT_MAX_OUTPUT_BYTES = 200_000
# How much of the child's output goes into an error message.
ERROR_OUTPUT_TAIL = 2_000

_VERSION_SCRIPT = "import platform; print(platform.python_version())"


@dataclass(frozen=True)
class SandboxVenv:
    root: Path  # the mkdtemp folder; removing it removes everything below
    venv_dir: Path
    scripts_dir: Path  # Scripts on Windows, bin elsewhere
    python: Path
    home: Path  # temporary home folder for sandbox child processes
    interpreter_version: str  # for example "3.12.4", reported by the venv's python
    creation_output: str  # combined output of `python -m venv`, for the report


def _is_windows(platform: str | None) -> bool:
    return (sys.platform if platform is None else platform) == "win32"


def venv_scripts_dir(venv_dir: Path, *, platform: str | None = None) -> Path:
    """Return the venv's executables folder: `Scripts` on Windows, `bin` elsewhere.

    `platform` defaults to `sys.platform`; tests pass `"win32"` or `"linux"`.
    """
    return Path(venv_dir) / ("Scripts" if _is_windows(platform) else "bin")


def venv_python(venv_dir: Path, *, platform: str | None = None) -> Path:
    """Return the venv's interpreter: `Scripts\\python.exe` on Windows, `bin/python` elsewhere."""
    name = "python.exe" if _is_windows(platform) else "python"
    return venv_scripts_dir(venv_dir, platform=platform) / name


def _tail(text: str) -> str:
    text = text.strip()
    if len(text) > ERROR_OUTPUT_TAIL:
        text = "..." + text[-ERROR_OUTPUT_TAIL:]
    return text


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(Path(parent).resolve())
    except ValueError:
        return False
    return True


def _fail(summary: str, fix: str, output: str = "") -> SandboxCreationError:
    message = f"Could not create the sandbox virtual environment: {summary}. {fix}"
    detail = _tail(output)
    if detail:
        message += f"\nOutput:\n{detail}"
    return SandboxCreationError(message)


def create_venv(
    *,
    with_pip: bool = True,
    base_python: Path | str | None = None,
    timeout: float = DEFAULT_CREATE_TIMEOUT,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    outside_of: Iterable[Path] = (),
) -> SandboxVenv:
    """Create a fresh temporary venv and return where everything is.

    `base_python` defaults to `sys.executable`. When Necromancer itself runs
    from a venv, that is a venv's python; `python -m venv` then builds the new
    environment from the base interpreter (`sys._base_executable`), not from
    our venv, so none of our installed packages are visible to the sandbox.

    `outside_of` lists folders (for example the workspace and `repo/`) the
    new folder must not be inside; this guards against a TEMP variable that
    points into the workspace.

    The caller owns the result and must call `remove_venv` (or use
    `sandbox_venv`) when done. On any failure or interrupt the folder is
    removed here before the exception propagates.
    """
    python = str(base_python) if base_python is not None else sys.executable
    if not python:
        raise _fail(
            "the current Python interpreter path is unknown",
            "Run Necromancer with a regular Python 3 installation.",
        )
    try:
        root = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
    except OSError as exc:
        raise _fail(
            f"cannot make a temporary folder ({exc})",
            "Free disk space or point TEMP/TMPDIR at a writable folder.",
        ) from exc

    try:
        return _populate(root, python, with_pip, timeout, max_output_bytes, outside_of)
    except BaseException:
        _remove_quietly(root)
        raise


def _populate(
    root: Path,
    python: str,
    with_pip: bool,
    timeout: float,
    max_output_bytes: int,
    outside_of: Iterable[Path],
) -> SandboxVenv:
    for folder in outside_of:
        if _is_within(root, folder):
            raise _fail(
                f"the temporary folder {root} is inside {folder}",
                "Point TEMP/TMPDIR at a folder outside the workspace.",
            )

    home = root / "home"
    venv_dir = root / "venv"
    try:
        home.mkdir()
    except OSError as exc:
        raise _fail(
            f"cannot write to {root} ({exc})",
            "Free disk space or point TEMP/TMPDIR at a writable folder.",
        ) from exc
    scripts = venv_scripts_dir(venv_dir)
    env = build_env(venv_scripts_dir=scripts, tmp_home=home, test_step=False)

    argv = [python, "-m", "venv"]
    if not with_pip:
        argv.append("--without-pip")
    argv.append(str(venv_dir))
    try:
        result = run_sandboxed(
            argv, env=env, cwd=root, timeout=timeout, max_output_bytes=max_output_bytes
        )
    except OSError as exc:
        raise _fail(
            f"cannot start {python} ({exc})",
            "Check that the Python interpreter exists and that this account may start processes.",
        ) from exc

    if result.timed_out:
        raise _fail(
            f"`python -m venv` did not finish within {timeout:g} seconds",
            "Check that antivirus or a sync tool is not locking the temporary folder, then retry.",
            result.output,
        )
    if result.output_limit_hit:
        raise _fail(
            f"`python -m venv` printed more than {max_output_bytes} bytes",
            "Check the Python installation and retry.",
            result.output,
        )
    if result.returncode != 0:
        fix = "Check that the Python installation includes the venv module"
        fix += " and ensurepip (on Debian or Ubuntu: install python3-venv)." if with_pip else "."
        raise _fail(f"`python -m venv` exited with code {result.returncode}", fix, result.output)

    venv_py = venv_python(venv_dir)
    if not venv_py.is_file():
        raise _fail(
            f"{venv_py} is missing after `python -m venv`",
            "Check that the Python installation includes the venv module and retry.",
            result.output,
        )

    version = _interpreter_version(venv_py, env, root, max_output_bytes)
    return SandboxVenv(
        root=root,
        venv_dir=venv_dir,
        scripts_dir=scripts,
        python=venv_py,
        home=home,
        interpreter_version=version,
        creation_output=result.output,
    )


def _interpreter_version(
    venv_py: Path, env: dict[str, str], cwd: Path, max_output_bytes: int
) -> str:
    """Run the new venv's python once; this also proves it starts."""
    try:
        result = run_sandboxed(
            [str(venv_py), "-c", _VERSION_SCRIPT],
            env=env,
            cwd=cwd,
            timeout=VERSION_CHECK_TIMEOUT,
            max_output_bytes=max_output_bytes,
        )
    except OSError as exc:
        raise _fail(
            f"the new environment's python will not start ({exc})",
            "Check that antivirus is not blocking executables in the temporary folder.",
        ) from exc
    lines = result.output.strip().splitlines()
    if result.returncode != 0 or not lines:
        raise _fail(
            "the new environment's python did not run",
            "Check that antivirus is not blocking executables in the temporary folder.",
            result.output,
        )
    return lines[-1].strip()


def remove_venv(venv: SandboxVenv | Path) -> None:
    """Delete the sandbox folder (the `SandboxVenv.root`, or a path to it).

    Read-only files are made writable and locked files (OneDrive, antivirus)
    are retried, via `copytree.remove_tree`. A missing folder is not an error.
    """
    root = venv.root if isinstance(venv, SandboxVenv) else Path(venv)
    if not root.name.startswith(TEMP_PREFIX):
        # Only folders made by create_venv, so a wrong argument can't delete user data.
        raise ValueError(f"not a sandbox folder: {root}")
    remove_tree(root)


def _remove_quietly(root: Path) -> None:
    # Used on the error path: a cleanup failure must not hide the original error.
    try:
        remove_tree(root)
    except OSError:
        pass


@contextmanager
def sandbox_venv(**kwargs) -> Iterator[SandboxVenv]:
    """`create_venv(**kwargs)`, removed again when the block exits, however it exits."""
    venv = create_venv(**kwargs)
    try:
        yield venv
    except BaseException:
        _remove_quietly(venv.root)
        raise
    remove_venv(venv)
