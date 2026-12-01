"""Tests for environmental-failure classification (`resurrect/sandbox/classify.py`)."""

import pytest

from necromancer.core.resurrect.sandbox.classify import is_environmental_failure, split_failures


def pytest_short(test: str, *tail: str) -> str:
    """A pytest `-q --tb=short` run with one failing test."""
    body = "\n".join(tail)
    return (
        "F                                                                        [100%]\n"
        "=================================== FAILURES ===================================\n"
        f"_________________________________ {test} _________________________________\n"
        f"{body}\n"
        "=========================== short test summary info ============================\n"
        f"FAILED tests/test_api.py::{test} - ...\n"
        "1 failed in 0.12s\n"
    )


def unittest_run(kind: str, test: str, *traceback: str) -> str:
    """A `python -m unittest` run with one ERROR or FAIL block."""
    body = "\n".join(traceback)
    return (
        "E\n"
        "======================================================================\n"
        f"{kind}: {test} (test_api.ApiTest.{test})\n"
        "----------------------------------------------------------------------\n"
        "Traceback (most recent call last):\n"
        '  File "C:\\work\\tests\\test_api.py", line 9, in test_fetch\n'
        "    data = client.fetch()\n"
        f"{body}\n"
        "\n"
        "----------------------------------------------------------------------\n"
        "Ran 1 test in 0.003s\n"
        "\n"
        "FAILED (errors=1)\n"
    )


CONNECTION_REFUSED_PYTEST = pytest_short(
    "test_fetch",
    "tests/test_api.py:9: in test_fetch",
    "    sock.connect(('localhost', 8080))",
    "E   ConnectionRefusedError: [WinError 10061] No connection could be made because "
    "the target machine actively refused it",
)

REQUESTS_CONNECTION_ERROR_PYTEST = pytest_short(
    "test_fetch",
    "tests/test_api.py:9: in test_fetch",
    "    requests.get('https://api.github.com/repos/x/y')",
    ".venv/Lib/site-packages/requests/adapters.py:700: in send",
    "    raise ConnectionError(e, request=request)",
    "E   requests.exceptions.ConnectionError: HTTPSConnectionPool(host='api.github.com', "
    "port=443): Max retries exceeded with url: /repos/x/y (Caused by "
    "NewConnectionError('<urllib3.connection.HTTPSConnection object at 0x0000021>: "
    "Failed to establish a new connection: [Errno 11001] getaddrinfo failed'))",
)

URLLIB3_NEW_CONNECTION_PYTEST_LONG = (
    "=================================== FAILURES ===================================\n"
    "__________________________________ test_ping __________________________________\n"
    "\n"
    "    def test_ping():\n"
    ">       conn.request('GET', '/')\n"
    "\n"
    "tests/test_api.py:14: \n"
    "_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _\n"
    "\n"
    "E       urllib3.exceptions.NewConnectionError: <urllib3.connection.HTTPConnection "
    "object at 0x7f>: Failed to establish a new connection: [Errno 111] Connection refused\n"
    "\n"
    ".venv/lib/python3.11/site-packages/urllib3/connection.py:218: NewConnectionError\n"
    "=========================== short test summary info ============================\n"
    "FAILED tests/test_api.py::test_ping - urllib3.exceptions.NewConnectionError: ...\n"
    "1 failed in 0.20s\n"
)

GAIERROR_WINDOWS_UNITTEST = unittest_run(
    "ERROR",
    "test_fetch",
    '  File "C:\\Python311\\Lib\\socket.py", line 962, in getaddrinfo',
    "    for res in _socket.getaddrinfo(host, port, family, type, proto, flags):",
    "socket.gaierror: [Errno 11001] getaddrinfo failed",
)

GAIERROR_LINUX_PYTEST = pytest_short(
    "test_resolve",
    "tests/test_api.py:20: in test_resolve",
    "    socket.getaddrinfo('pypi.org', 443)",
    "/usr/lib/python3.11/socket.py:962: in getaddrinfo",
    "    for res in _socket.getaddrinfo(host, port, family, type, proto, flags):",
    "E   socket.gaierror: [Errno -2] Name or service not known",
)

URLERROR_UNITTEST = unittest_run(
    "ERROR",
    "test_fetch",
    '  File "/usr/lib/python3.11/urllib/request.py", line 1351, in do_open',
    "    raise URLError(err)",
    "urllib.error.URLError: <urlopen error [Errno 111] Connection refused>",
)

PROXY_ERROR_PYTEST = pytest_short(
    "test_fetch",
    "tests/test_api.py:9: in test_fetch",
    "    requests.get('https://example.com')",
    ".venv/Lib/site-packages/requests/adapters.py:694: in send",
    "    raise ProxyError(e, request=request)",
    "E   requests.exceptions.ProxyError: HTTPSConnectionPool(host='example.com', port=443): "
    "Max retries exceeded with url: / (Caused by ProxyError('Cannot connect to proxy.', "
    "NewConnectionError('<urllib3.connection.HTTPSConnection object at 0x01>: Failed to "
    "establish a new connection: [WinError 10061] No connection could be made')))",
)

PROXY_ADDRESS_UNITTEST = unittest_run(
    "ERROR",
    "test_fetch",
    "OSError: Tunnel connection failed: proxy http://127.0.0.1:9 unreachable",
)

GITHUB_TOKEN_PYTEST = pytest_short(
    "test_client",
    "tests/test_api.py:5: in test_client",
    "    token = config['GITHUB_TOKEN']",
    "E   KeyError: 'GITHUB_TOKEN'",
)

OPENAI_KEY_UNITTEST = unittest_run(
    "ERROR",
    "test_fetch",
    '  File "C:\\work\\client.py", line 3, in fetch',
    '    key = os.environ["OPENAI_API_KEY"]',
    '  File "<frozen os>", line 714, in __getitem__',
    "KeyError: 'OPENAI_API_KEY'",
)

OS_ENVIRON_API_KEY_PYTEST = pytest_short(
    "test_settings",
    "tests/test_api.py:3: in test_settings",
    "    key = os.environ['API_KEY']",
    "<frozen os>:714: in __getitem__",
    "    ???",
    "E   KeyError: 'API_KEY'",
)

# Not a key or token name, but the traceback reads it from `os.environ`.
OS_ENVIRON_ANY_NAME_PYTEST = pytest_short(
    "test_db",
    "tests/test_db.py:4: in test_db",
    "    url = os.environ['DATABASE_URL']",
    "<frozen os>:714: in __getitem__",
    "    ???",
    "E   KeyError: 'DATABASE_URL'",
)


@pytest.mark.parametrize(
    "output",
    [
        pytest.param(CONNECTION_REFUSED_PYTEST, id="ConnectionRefusedError"),
        pytest.param(REQUESTS_CONNECTION_ERROR_PYTEST, id="requests-ConnectionError"),
        pytest.param(URLLIB3_NEW_CONNECTION_PYTEST_LONG, id="urllib3-NewConnectionError"),
        pytest.param(GAIERROR_WINDOWS_UNITTEST, id="gaierror-windows"),
        pytest.param(GAIERROR_LINUX_PYTEST, id="gaierror-linux"),
        pytest.param(URLERROR_UNITTEST, id="URLError"),
        pytest.param(PROXY_ERROR_PYTEST, id="ProxyError"),
        pytest.param(PROXY_ADDRESS_UNITTEST, id="unreachable-proxy-address"),
        pytest.param(GITHUB_TOKEN_PYTEST, id="KeyError-GITHUB_TOKEN"),
        pytest.param(OPENAI_KEY_UNITTEST, id="KeyError-OPENAI_API_KEY"),
        pytest.param(OS_ENVIRON_API_KEY_PYTEST, id="os.environ-API_KEY"),
        pytest.param(OS_ENVIRON_ANY_NAME_PYTEST, id="os.environ-any-unset-name"),
        pytest.param(
            "FAILED tests/test_api.py::test_fetch - socket.gaierror: [Errno 11001] "
            "getaddrinfo failed\n1 failed in 0.05s\n",
            id="short-summary-only",
        ),
    ],
)
def test_environmental_patterns(output: str) -> None:
    assert is_environmental_failure(output)


ASSERTION_PYTEST = pytest_short(
    "test_add",
    "tests/test_math.py:4: in test_add",
    "    assert add(1, 2) == 3",
    "E   assert 4 == 3",
    "E    +  where 4 = add(1, 2)",
)

ASSERTION_UNITTEST = unittest_run(
    "FAIL",
    "test_add",
    "AssertionError: 4 != 3",
)

DICT_KEYERROR_PYTEST = pytest_short(
    "test_user",
    "tests/test_user.py:7: in test_user",
    "    return record['name']",
    "E   KeyError: 'name'",
)

SYNTAX_ERROR_PYTEST = (
    "==================================== ERRORS ====================================\n"
    "______________________ ERROR collecting tests/test_api.py ______________________\n"
    ".venv/Lib/site-packages/_pytest/python.py:493: in importtestmodule\n"
    "    mod = import_path(\n"
    "E     File \"C:\\work\\tests\\test_api.py\", line 3\n"
    "E       print 'hello'\n"
    "E       ^^^^^^^^^^^^^\n"
    "E   SyntaxError: Missing parentheses in call to 'print'. Did you mean print(...)?\n"
    "=========================== short test summary info ============================\n"
    "ERROR tests/test_api.py\n"
    "1 error in 0.10s\n"
)

IMPORT_ERROR_UNITTEST = unittest_run(
    "ERROR",
    "test_fetch",
    "ImportError: cannot import name 'urlopen' from 'urllib2' (unknown location)",
)

# The assertion message says "connection"; the failure is still a code failure.
CONNECTION_WORD_IN_ASSERTION_PYTEST = pytest_short(
    "test_pool",
    "tests/test_pool.py:12: in test_pool",
    "    assert pool.size == 2, 'connection pool should hold 2 connections (ConnectionError)'",
    "E   AssertionError: connection pool should hold 2 connections (ConnectionError)",
    "E   assert 3 == 2",
)

# A code bug whose captured log happens to mention a connection error.
CONNECTION_IN_CAPTURED_LOG_PYTEST = pytest_short(
    "test_parse",
    "tests/test_parse.py:8: in test_parse",
    "    parse(b'')",
    "E   TypeError: expected str, got bytes",
    "------------------------------ Captured log call -------------------------------",
    "WARNING  client:client.py:40 retrying after ConnectionError: Connection refused",
    "requests.exceptions.ConnectionError: HTTPSConnectionPool(host='x', port=443)",
)


@pytest.mark.parametrize(
    "output",
    [
        pytest.param(ASSERTION_PYTEST, id="pytest-assert"),
        pytest.param(ASSERTION_UNITTEST, id="unittest-AssertionError"),
        pytest.param(DICT_KEYERROR_PYTEST, id="dict-KeyError-name"),
        pytest.param(SYNTAX_ERROR_PYTEST, id="SyntaxError"),
        pytest.param(IMPORT_ERROR_UNITTEST, id="ImportError"),
        pytest.param(CONNECTION_WORD_IN_ASSERTION_PYTEST, id="connection-in-assert-message"),
        pytest.param(CONNECTION_IN_CAPTURED_LOG_PYTEST, id="connection-in-captured-log"),
        pytest.param("", id="empty"),
        pytest.param("1 passed in 0.01s\n", id="no-failure"),
    ],
)
def test_code_failures_are_not_environmental(output: str) -> None:
    assert not is_environmental_failure(output)


def test_wrapper_exception_after_connection_error_is_a_code_failure() -> None:
    output = unittest_run(
        "ERROR",
        "test_fetch",
        "ConnectionRefusedError: [Errno 111] Connection refused",
        "",
        "During handling of the above exception, another exception occurred:",
        "",
        "Traceback (most recent call last):",
        '  File "/work/client.py", line 12, in fetch',
        "    return handle(err.reason)",
        "AttributeError: 'ConnectionRefusedError' object has no attribute 'reason'",
    )
    assert not is_environmental_failure(output)


def test_mixed_output_is_environmental_only_when_every_failure_is() -> None:
    env_block = (
        "_________________________________ test_fetch _________________________________\n"
        "tests/test_api.py:9: in test_fetch\n"
        "E   socket.gaierror: [Errno 11001] getaddrinfo failed\n"
    )
    code_block = (
        "__________________________________ test_add __________________________________\n"
        "tests/test_math.py:4: in test_add\n"
        "E   assert 4 == 3\n"
    )
    footer = "=========================== short test summary info ============================\n"
    header = "=================================== FAILURES ===================================\n"

    mixed = header + env_block + code_block + footer
    assert not is_environmental_failure(mixed)

    blocks = split_failures(mixed)
    assert len(blocks) == 2
    assert [is_environmental_failure(b) for b in blocks] == [True, False]

    only_env = header + env_block + env_block.replace("test_fetch", "test_other") + footer
    assert is_environmental_failure(only_env)
