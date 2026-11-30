"""The autouse `no_network` fixture must stop real connections but allow mocked HTTP."""

import socket

import httpx
import pytest

from tests.helpers import NetworkBlockedError


def test_dns_lookup_blocked():
    with pytest.raises(NetworkBlockedError):
        socket.getaddrinfo("api.groq.com", 443)


def test_raw_socket_connect_blocked():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(NetworkBlockedError):
            sock.connect(("127.0.0.1", 11434))
    finally:
        sock.close()


@pytest.mark.parametrize(
    "url",
    [
        "https://api.groq.com/openai/v1/models",  # hosted provider (needs DNS)
        "http://127.0.0.1:11434/api/tags",  # local Ollama (IP literal, no DNS)
    ],
)
def test_real_httpx_request_blocked(url):
    with httpx.Client() as client, pytest.raises(NetworkBlockedError):
        client.get(url)


def test_block_is_not_an_oserror():
    # Providers map OSError-like failures to "service unavailable". The block must not
    # look like that, or an accidental network call could pass silently.
    assert not issubclass(NetworkBlockedError, OSError)


def test_mock_transport_still_works():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": True}))
    with httpx.Client(transport=transport) as client:
        assert client.get("https://api.groq.com/anything").json() == {"ok": True}
