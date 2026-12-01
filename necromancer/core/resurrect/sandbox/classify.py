"""Decide whether failing test output was caused by the sandbox, not the code.

The test step runs with no network (proxies point at the closed port
`127.0.0.1:9`) and without the parent's environment variables, so tests that
call out to a server or read an API key fail for reasons no code edit can fix.
Those failures are "environmental" (Requirement 15): they are never sent to the
LLM as defects and do not count toward the stop rule.

Documented pattern set. A failure is environmental when its exception lines
show one of:

- a connection error: `ConnectionError` and its built-in subclasses
  (`ConnectionRefusedError`, `ConnectionResetError`, `ConnectionAbortedError`),
  `requests.exceptions.ConnectionError`, urllib3 `NewConnectionError`,
  `MaxRetryError`, `NameResolutionError`, httpx/httpcore `ConnectError` and
  `ConnectTimeout`, aiohttp `ClientConnectorError`, or a message such as
  "Connection refused", "Failed to establish a new connection",
  "Network is unreachable";
- a name-resolution failure: `socket.gaierror`, "getaddrinfo failed" (Windows),
  "Name or service not known" / "Temporary failure in name resolution" (Linux),
  "nodename nor servname provided" (macOS);
- `urllib.error.URLError` or a "<urlopen error ...>" message;
- a proxy error: `ProxyError`, "Cannot connect to proxy",
  "Tunnel connection failed", or the sandbox proxy address `127.0.0.1:9`;
- an unset variable: `KeyError: 'NAME'` where NAME looks like a key, token,
  secret, password, or credential variable (upper case, for example
  `GITHUB_TOKEN`, `OPENAI_API_KEY`, `SECRET_KEY`), or a `KeyError` for any
  name that the same traceback reads as `os.environ['NAME']`.

To keep code bugs flowing to the LLM, matching is deliberately narrow:

- Only exception lines are examined (`Type: message` at the start of a line,
  pytest `E   ` lines, pytest `path:NN: Type` lines, and pytest short-summary
  `FAILED id - Type: message` lines). Source lines, log lines, and pytest
  `Captured stdout/stderr/log` sections are ignored, so the word "connection"
  appearing elsewhere does not count.
- A failure is environmental only if every exception line in it is
  environmental. An `AssertionError`, a pytest `assert` line, `pytest.fail`
  (`Failed`), or any other exception type (for example a `TypeError` raised
  while handling a `ConnectionError`) makes it a code failure.
- Credential names are matched case-sensitively, so a dict lookup such as
  `KeyError: 'name'` or `KeyError: 'token'` is a code failure.

Mixed output: `is_environmental_failure` splits the output into one block per
failing test (pytest long or short tracebacks, else unittest `ERROR:`/`FAIL:`
blocks, else pytest short-summary lines; the whole text is one block when
none of these is found) and returns True only when there is at least one block
and every block is environmental. Callers that want per-test results can call
`split_failures` and classify each block; a block passed back in classifies the
same way.
"""

import re

# Exception types (last dotted component) that always mean "no network here".
_NETWORK_TYPES = frozenset(
    {
        "ConnectionError",
        "ConnectionRefusedError",
        "ConnectionResetError",
        "ConnectionAbortedError",
        "NewConnectionError",
        "MaxRetryError",
        "NameResolutionError",
        "ProxyError",
        "URLError",
        "gaierror",
        "ConnectError",
        "ConnectTimeout",
        "ClientConnectorError",
    }
)

# Exception types that mean the test itself judged the code wrong.
_CODE_FAILURE_TYPES = frozenset({"AssertionError", "Failed"})

# Messages that mean "no network here", whatever the exception type.
_NETWORK_MESSAGE = re.compile(
    r"getaddrinfo failed"
    r"|Name or service not known"
    r"|nodename nor servname"
    r"|Temporary failure in name resolution"
    r"|No address associated with hostname"
    r"|Connection refused"
    r"|Failed to establish a new connection"
    r"|Network is unreachable"
    r"|urlopen error"
    r"|Cannot connect to proxy"
    r"|Tunnel connection failed"
    r"|127\.0\.0\.1:9(?!\d)",
    re.IGNORECASE,
)

# An upper-case variable name that holds a key, token, or credential.
_CREDENTIAL_NAME = re.compile(
    r"(?:[A-Z0-9]+_)*"
    r"(?:API_?KEY|KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS?|AUTH)"
    r"(?:_ID)?"
)

# `os.environ['NAME']` or `os.environ["NAME"]` anywhere in a traceback line.
_OS_ENVIRON = re.compile(r"""os\.environ\[\s*(['"])(?P<name>[^'"\r\n]+)\1\s*\]""")

_TYPE = (
    r"(?:[A-Za-z_]\w*\.)*"
    r"(?:[A-Za-z_]\w*(?:Error|Exception|Exit|Interrupt)|Failed|gaierror)"
    r"|socket\.(?:herror|error|timeout)"
)

# One exception line, with the optional pytest prefixes:
#   `E   pkg.Error: msg`, `path/x.py:12: pkg.Error`, `FAILED id - pkg.Error: msg`.
_EXCEPTION_LINE = re.compile(
    r"^(?:E\s+)?"
    r"(?:(?:FAILED|ERROR) .+? - )?"
    r"(?:\S+:\d+: )?"
    rf"(?P<type>{_TYPE})"
    r"(?::\s?(?P<msg>.*))?$"
)

# pytest's rendering of a failed plain `assert` (`E       assert 1 == 2`),
# and the same in a short-summary line (`FAILED id - assert 1 == 2`).
_ASSERT_LINE = re.compile(r"^(?:E\s+assert\b|(?:FAILED|ERROR) .+? - assert\b)")

_PYTEST_HEADER = re.compile(r"^_{3,} .+ _{3,}$")
_PYTEST_CAPTURED = re.compile(r"^-{3,} Captured .+ -{3,}$")
# A test id follows; unittest's closing `FAILED (errors=1)` does not match.
_PYTEST_SUMMARY = re.compile(r"^(?:FAILED|ERROR) [^\s(]")
_UNITTEST_HEADER = re.compile(r"^(?:ERROR|FAIL): \S")
_SECTION_RULE = re.compile(r"^={3,}")  # pytest `=== x ===`, unittest `=====`
_UNITTEST_RAN = re.compile(r"^Ran \d+ tests? in ")


def split_failures(test_output: str) -> list[str]:
    """Split test output into one text block per failing test.

    Uses pytest long/short traceback sections when present, else unittest
    `ERROR:`/`FAIL:` blocks, else pytest short-summary lines. Returns an
    empty list when none is found. Each block keeps its header line.
    """
    lines = test_output.splitlines()
    for split in (_pytest_sections, _unittest_blocks, _summary_lines):
        blocks = split(lines)
        if blocks:
            return ["\n".join(block) for block in blocks]
    return []


def is_environmental_failure(test_output: str) -> bool:
    """Return True when every failure in `test_output` is environmental.

    See the module docstring for the pattern set and the mixed-output rule.
    Empty output, or output with no recognizable exception, returns False.
    """
    blocks = split_failures(test_output)
    if not blocks:
        if not test_output.strip():
            return False
        blocks = [test_output]
    return all(_block_is_environmental(block.splitlines()) for block in blocks)


def _pytest_sections(lines: list[str]) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] | None = None
    in_captured = False
    for line in lines:
        if _PYTEST_HEADER.match(line):
            current = [line]
            blocks.append(current)
            in_captured = False
        elif current is None:
            continue
        elif _SECTION_RULE.match(line):
            current = None
        elif _PYTEST_CAPTURED.match(line):
            in_captured = True
        elif not in_captured:
            current.append(line)
    return blocks


def _summary_lines(lines: list[str]) -> list[list[str]]:
    return [[line] for line in lines if _PYTEST_SUMMARY.match(line)]


def _unittest_blocks(lines: list[str]) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for line in lines:
        if _UNITTEST_HEADER.match(line):
            current = [line]
            blocks.append(current)
        elif current is None:
            continue
        elif _SECTION_RULE.match(line) or _UNITTEST_RAN.match(line):
            current = None
        else:
            current.append(line)
    return blocks


def _block_is_environmental(lines: list[str]) -> bool:
    exceptions: list[tuple[str, str]] = []
    environ_names: set[str] = set()
    for line in lines:
        if _ASSERT_LINE.match(line):
            return False
        environ_names.update(m.group("name") for m in _OS_ENVIRON.finditer(line))
        match = _EXCEPTION_LINE.match(line)
        if match:
            short_type = match.group("type").rsplit(".", 1)[-1]
            msg = (match.group("msg") or "").strip()
            if short_type == "KeyError" and not msg:
                # pytest's `path:NN: KeyError` repeats the type without the key;
                # the `E   KeyError: 'NAME'` line carries the evidence.
                continue
            exceptions.append((short_type, msg))
    if not exceptions:
        return False
    return all(_exception_is_environmental(t, m, environ_names) for t, m in exceptions)


def _exception_is_environmental(short_type: str, msg: str, environ_names: set[str]) -> bool:
    if short_type in _CODE_FAILURE_TYPES:
        return False
    if short_type == "KeyError":
        key = _quoted_key(msg)
        return key is not None and (
            _CREDENTIAL_NAME.fullmatch(key) is not None or key in environ_names
        )
    return short_type in _NETWORK_TYPES or _NETWORK_MESSAGE.search(msg) is not None


def _quoted_key(msg: str) -> str | None:
    """Return NAME from a KeyError message `'NAME'` or `"NAME"`, else None."""
    match = re.fullmatch(r"""(['"])(?P<key>[^'"]*)\1""", msg)
    return match.group("key") if match else None
