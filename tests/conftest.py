import os
import socket
import subprocess
import sys
import venv
from pathlib import Path

import pytest

from necromancer.core.llm import FakeEmbedder, FakeProvider
from tests.helpers import FIXTURE_DIR, FakeRegistry, NetworkBlockedError, build_fixture_zip

# tests/fixtures holds deliberate Python 2 projects (with their own test_*.py
# files); pytest must not collect or import them.
collect_ignore_glob = ["fixtures/*"]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Block real network access in every test: DNS lookups and socket connects raise.

    httpx.MockTransport never opens sockets, so mocked HTTP tests are unaffected.
    """

    def blocked(*args, **kwargs):
        raise NetworkBlockedError(f"Network access is blocked in tests: {args[1:] or args}")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)


@pytest.fixture
def fake_provider() -> FakeProvider:
    """Deterministic LLM provider; records prompts in `.prompts`."""
    return FakeProvider()


@pytest.fixture
def failing_provider() -> FakeProvider:
    """LLM provider that raises LLMUnavailableError on every call."""
    return FakeProvider(fail=True)


@pytest.fixture
def fake_embedder() -> FakeEmbedder:
    """Deterministic embedder; records batch sizes in `.calls`."""
    return FakeEmbedder()


@pytest.fixture
def failing_embedder() -> FakeEmbedder:
    """Embedder that raises EmbeddingUnavailableError on every call."""
    return FakeEmbedder(fail=True)


@pytest.fixture
def fixture_dir():
    """Path to the read-only fixture repo. Copy it before modifying anything."""
    return FIXTURE_DIR


@pytest.fixture
def fixture_zip() -> bytes:
    """The fixture repo as GitHub-style zip bytes."""
    return build_fixture_zip()


@pytest.fixture
def fake_registry() -> FakeRegistry:
    """Fake PyPI/npm lookups with canned data for the fixture's dependencies."""
    return FakeRegistry()


@pytest.fixture
def offline_registry() -> FakeRegistry:
    """Fake registry that raises NetworkError for every lookup."""
    return FakeRegistry(offline=True)


# --- Real child processes and virtual environments -------------------------
#
# Tests that use these fixtures should be marked `@pytest.mark.subprocess` so
# they can be deselected with `-m "not subprocess"`. When this machine cannot
# start a child process or create a venv, the fixtures skip with a reason
# instead of failing.
#
# The autouse `no_network` fixture above stays on for these tests. It patches
# socket functions in the pytest process only; child processes get unpatched
# sockets, so sandbox tests must not need the network themselves (venv
# creation with with_pip=False is offline).


def _venv_python(env_dir: Path) -> Path:
    if os.name == "nt":
        return env_dir / "Scripts" / "python.exe"
    return env_dir / "bin" / "python"


@pytest.fixture(scope="session")
def require_subprocess() -> None:
    """Skip unless `sys.executable -c "pass"` runs as a child process.

    Session-scoped, so the check (or the skip) happens once per run.
    """
    try:
        result = subprocess.run(
            [sys.executable, "-c", "pass"], capture_output=True, timeout=60, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"cannot start a child process: {exc}")
    if result.returncode != 0:
        pytest.skip(f"cannot start a child process: exit code {result.returncode}")


@pytest.fixture(scope="session")
def sandbox_venv(require_subprocess, tmp_path_factory) -> Path:
    """Path to the python executable of one pip-less venv shared by the session.

    Skips with a reason if the venv cannot be created or its python won't run.
    """
    env_dir = tmp_path_factory.mktemp("sandbox-venv") / "venv"
    try:
        venv.EnvBuilder(with_pip=False, clear=True).create(env_dir)
    except Exception as exc:  # any creation failure is an environment limit, not a bug
        pytest.skip(f"cannot create a virtual environment: {exc}")
    python = _venv_python(env_dir)
    if not python.is_file():
        pytest.skip(f"cannot create a virtual environment: {python} is missing")
    try:
        result = subprocess.run(
            [str(python), "-c", "pass"], capture_output=True, timeout=60, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"cannot create a virtual environment: venv python won't start: {exc}")
    if result.returncode != 0:
        pytest.skip(f"cannot create a virtual environment: venv python exited {result.returncode}")
    return python
