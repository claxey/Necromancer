"""The install step and the test step, built on `sandbox/`.

`run_install` creates a fresh temporary venv (with pip, from the bundled
wheel, offline) and then runs ONE `python -m pip install pytest <declared
dependencies>` process with the install-step environment, the temporary
folder as its working directory, and `sandbox_install_timeout`. The declared
dependencies are `-r <absolute path>` for every top-level `requirements*.txt`
in the staging copy. The project itself is not installed: the test step runs
from the staging copy, so its modules import from the working directory.

`run_tests` runs `python -m pytest -q -p no:cacheprovider` in a separate
process with the test-step environment, the staging copy as its working
directory, and `sandbox_test_timeout`. The final pytest summary line is
parsed for the passed, failed, and errored counts; no plugin is installed.

Both functions match the `InstallFn` and `RunTestsFn` protocols, so the
fix loop can take fakes in tests.
"""

import re
import time
from collections.abc import Iterable
from fnmatch import fnmatchcase
from pathlib import Path
from typing import ClassVar, Literal, Protocol

from pydantic import BaseModel

from necromancer.core.config import Settings
from necromancer.core.resurrect.sandbox.env import build_env
from necromancer.core.resurrect.sandbox.proc import SandboxResult, run_sandboxed
from necromancer.core.resurrect.sandbox.venv import SandboxVenv, create_venv, remove_venv

TestOutcome = Literal["passed", "failed", "timeout", "output-limit", "install-failed", "not-run"]
InstallStatus = Literal["passed", "failed", "timeout", "output-limit"]

PYTEST_ARGS = ("-m", "pytest", "-q", "-p", "no:cacheprovider")
REQUIREMENTS_PATTERN = "requirements*.txt"


class InstallResult(BaseModel):
    """What the install step did. The caller owns `venv` and must remove it."""

    venv: SandboxVenv
    interpreter_version: str  # reported by the venv's python
    venv_creation_output: str  # combined output of `python -m venv`
    command: list[str]  # the pip install argv
    status: InstallStatus
    returncode: int | None  # None if the process was killed or did not start
    output: str  # capped at sandbox_max_output_bytes
    truncated: bool
    duration_seconds: float

    @property
    def ok(self) -> bool:
        return self.status == "passed"

    @property
    def test_outcome(self) -> TestOutcome | None:
        """`install-failed` when the test step must be skipped, else None."""
        return None if self.ok else "install-failed"


class TestStepResult(BaseModel):
    """What the test step did."""

    __test__: ClassVar[bool] = False  # not a pytest test class

    command: list[str]
    outcome: Literal["passed", "failed", "timeout", "output-limit"]
    returncode: int | None
    passed_count: int | None = None  # None when pytest printed no summary line
    failed_count: int | None = None
    errored_count: int | None = None
    output: str  # capped at sandbox_max_output_bytes
    truncated: bool
    duration_seconds: float


class InstallFn(Protocol):
    def __call__(
        self, staging: Path, settings: Settings, *, outside_of: Iterable[Path] = ()
    ) -> InstallResult: ...


class RunTestsFn(Protocol):
    def __call__(self, staging: Path, venv: SandboxVenv, settings: Settings) -> TestStepResult: ...


# --- Summary parsing ---------------------------------------------------------

# "3 passed, 1 failed in 0.12s" or "no tests ran in 0.01s", optionally framed by
# "=" runs; long runs append " (0:01:15)" after the seconds.
_SUMMARY_RE = re.compile(
    r"^=*\s*(?P<body>.+?)\s+in\s+\d+(?:\.\d+)?s(?:\s+\(\d+:\d{2}:\d{2}\))?\s*=*$"
)
_COUNT_RE = re.compile(r"^(?P<n>\d+)\s+(?P<kind>[a-z]+)$")
_KNOWN_KINDS = frozenset({
    "passed", "failed", "error", "errors", "skipped", "deselected",
    "xfailed", "xpassed", "warning", "warnings", "rerun", "reruns",
})


def _parse_summary_line(line: str) -> tuple[int, int, int] | None:
    match = _SUMMARY_RE.match(line.strip())
    if match is None:
        return None
    body = match.group("body").strip()
    if body == "no tests ran":
        return 0, 0, 0
    counts = {"passed": 0, "failed": 0, "error": 0}
    for item in body.split(","):
        part = _COUNT_RE.match(item.strip())
        if part is None or part.group("kind") not in _KNOWN_KINDS:
            return None
        kind = "error" if part.group("kind") == "errors" else part.group("kind")
        if kind in counts:
            counts[kind] += int(part.group("n"))
    return counts["passed"], counts["failed"], counts["error"]


def parse_pytest_summary(output: str) -> tuple[int, int, int] | None:
    """Return (passed, failed, errors) from the last pytest summary line, or None.

    Accepts the framed form (`=== 2 passed, 1 failed in 0.1s ===`), the `-q`
    form (`2 passed, 1 failed in 0.1s`), and `no tests ran`. Other kinds
    (skipped, xfailed, xpassed, deselected, warnings, reruns) are ignored.
    """
    for line in reversed(output.splitlines()):
        counts = _parse_summary_line(line)
        if counts is not None:
            return counts
    return None


# --- Outcome mapping ---------------------------------------------------------


def install_status(result: SandboxResult) -> InstallStatus:
    if result.timed_out:
        return "timeout"
    if result.output_limit_hit:
        return "output-limit"
    return "passed" if result.returncode == 0 else "failed"


def map_test_outcome(
    result: SandboxResult, counts: tuple[int, int, int] | None
) -> Literal["passed", "failed", "timeout", "output-limit"]:
    if result.timed_out:
        return "timeout"
    if result.output_limit_hit:
        return "output-limit"
    if result.returncode == 0 and (counts is None or counts[1:] == (0, 0)):
        return "passed"
    return "failed"


# --- The two steps -----------------------------------------------------------


def requirements_files(staging: Path) -> list[Path]:
    """Top-level `requirements*.txt` files in the staging copy, absolute and sorted."""
    staging = Path(staging).resolve()
    return sorted(
        p for p in staging.iterdir()
        if p.is_file() and fnmatchcase(p.name.lower(), REQUIREMENTS_PATTERN)
    )


def install_command(python: Path, staging: Path) -> list[str]:
    argv = [str(python), "-m", "pip", "install", "pytest"]
    for path in requirements_files(staging):
        argv += ["-r", str(path)]
    return argv


def run_install(
    staging: Path, settings: Settings, *, outside_of: Iterable[Path] = ()
) -> InstallResult:
    """Create the sandbox venv and install pytest and the declared dependencies.

    `SandboxCreationError` from venv creation propagates. A pip timeout,
    output-limit kill, nonzero exit, or start failure is recorded in the
    result, not raised. On an interrupt or unexpected error the venv is
    removed before the exception propagates; otherwise the caller removes it.
    """
    staging = Path(staging).resolve()
    venv = create_venv(
        with_pip=True,
        timeout=settings.sandbox_install_timeout,
        max_output_bytes=settings.sandbox_max_output_bytes,
        outside_of=[staging, staging.parent, *outside_of],
    )
    try:
        argv = install_command(venv.python, staging)
        env = build_env(venv_scripts_dir=venv.scripts_dir, tmp_home=venv.home, test_step=False)
        start = time.monotonic()
        try:
            result = run_sandboxed(
                argv,
                env=env,
                cwd=venv.root,
                timeout=settings.sandbox_install_timeout,
                max_output_bytes=settings.sandbox_max_output_bytes,
            )
        except OSError as exc:
            result = SandboxResult(
                returncode=None,
                output=f"could not start pip: {exc}",
                truncated=False,
                timed_out=False,
                output_limit_hit=False,
                duration_seconds=time.monotonic() - start,
            )
        status = install_status(result)
        return InstallResult(
            venv=venv,
            interpreter_version=venv.interpreter_version,
            venv_creation_output=venv.creation_output,
            command=argv,
            status=status,
            returncode=result.returncode,
            output=result.output,
            truncated=result.truncated,
            duration_seconds=result.duration_seconds,
        )
    except BaseException:
        try:
            remove_venv(venv)
        except OSError:
            pass
        raise


def run_tests(staging: Path, venv: SandboxVenv, settings: Settings) -> TestStepResult:
    """Run pytest in the staging copy with the test-step environment."""
    staging = Path(staging).resolve()
    argv = [str(venv.python), *PYTEST_ARGS]
    env = build_env(venv_scripts_dir=venv.scripts_dir, tmp_home=venv.home, test_step=True)
    result = run_sandboxed(
        argv,
        env=env,
        cwd=staging,
        timeout=settings.sandbox_test_timeout,
        max_output_bytes=settings.sandbox_max_output_bytes,
    )
    counts = parse_pytest_summary(result.output)
    passed, failed, errored = counts if counts is not None else (None, None, None)
    return TestStepResult(
        command=argv,
        outcome=map_test_outcome(result, counts),
        returncode=result.returncode,
        passed_count=passed,
        failed_count=failed,
        errored_count=errored,
        output=result.output,
        truncated=result.truncated,
        duration_seconds=result.duration_seconds,
    )

