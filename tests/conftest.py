import socket

import pytest

from necromancer.core.llm import FakeEmbedder, FakeProvider
from tests.helpers import FIXTURE_DIR, FakeRegistry, NetworkBlockedError, build_fixture_zip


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
