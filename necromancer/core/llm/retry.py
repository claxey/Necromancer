"""Retry with exponential backoff for rate-limit and transient HTTP errors."""

import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

# 429 = rate limited; 5xx = transient server trouble.
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

# Timeouts and dropped connections are worth retrying. A refused connection
# (httpx.ConnectError) is not: the service isn't there, and waiting won't fix it.
RETRY_EXCEPTIONS: tuple[type[Exception], ...] = (
    httpx.TimeoutException,
    httpx.RemoteProtocolError,
)


def parse_retry_after(response: httpx.Response) -> float | None:
    """Seconds from a `Retry-After` header, or None if absent or not a number."""
    raw = response.headers.get("retry-after")
    if raw is None:
        return None
    try:
        seconds = float(raw.strip())
    except ValueError:
        return None  # HTTP-date form is not supported; fall back to backoff
    return seconds if seconds >= 0 else None


_DURATION = re.compile(r"try again in\s+((?:[\d.]+(?:ms|h|m|s))+)", re.IGNORECASE)
_DURATION_PART = re.compile(r"([\d.]+)(ms|h|m|s)")
_UNIT_SECONDS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}


def parse_wait_text(text: str) -> float | None:
    """Seconds from text like "Please try again in 1h26m28.32s" (or "945ms"), or None."""
    match = _DURATION.search(text)
    if not match:
        return None
    try:
        return sum(
            float(number) * _UNIT_SECONDS[unit.lower()]
            for number, unit in _DURATION_PART.findall(match.group(1))
        )
    except ValueError:
        return None


def attempts_text(n: int) -> str:
    return f"{n} attempt" if n == 1 else f"{n} attempts"


@dataclass
class RetryPolicy:
    """Calls `send()` up to `max_attempts` times.

    Delay before retry n (1-based): min(max_delay, base_delay * 2**(n-1)) scaled by a
    random factor in [0.5, 1.0]. A `Retry-After` header raises the delay to at least
    that value, so a per-minute rate limit asking for 52 s is waited out in full.
    If `Retry-After` is longer than `max_retry_after` (for example a daily quota asking
    for hours), the response is returned at once, because waiting that long isn't
    reasonable and retrying sooner can't succeed. `sleep` and `rng` are injectable.
    """

    max_attempts: int = 5
    base_delay: float = 1.0
    max_delay: float = 30.0  # cap for our own exponential backoff
    max_retry_after: float = 90.0  # longest server-requested wait we'll honour
    sleep: Callable[[float], None] = time.sleep
    rng: Callable[[], float] = random.random
    # Reads the server's requested wait from a response. Providers can swap in a reader
    # that also understands their error text (Groq puts daily-quota waits only there).
    retry_after: Callable[[httpx.Response], float | None] = parse_retry_after
    # How many times the last `call` actually sent the request, for honest error messages.
    attempts_made: int = field(default=0, init=False, compare=False)

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.base_delay < 0 or self.max_delay < 0 or self.max_retry_after < 0:
            raise ValueError("delays must not be negative")

    def delay(self, retry_number: int, retry_after: float | None = None) -> float:
        backoff = min(self.max_delay, self.base_delay * 2 ** (retry_number - 1))
        wait = backoff * (0.5 + self.rng() / 2)
        if retry_after is not None:
            wait = max(wait, min(retry_after, self.max_retry_after))
        return wait

    def call(self, send: Callable[[], httpx.Response]) -> httpx.Response:
        """Return the first non-retryable response, or the last response once attempts
        run out. Re-raises a retryable exception if it happens on the last attempt.
        Non-retryable exceptions propagate immediately."""
        self.attempts_made = 0
        for attempt in range(1, self.max_attempts + 1):
            last = attempt == self.max_attempts
            self.attempts_made = attempt
            try:
                response = send()
            except RETRY_EXCEPTIONS:
                if last:
                    raise
                self.sleep(self.delay(attempt))
                continue
            if response.status_code in RETRY_STATUSES and not last:
                retry_after = self.retry_after(response)
                if retry_after is not None and retry_after > self.max_retry_after:
                    # The server wants a longer wait than we're willing to make (for
                    # example a daily quota). Retrying sooner can't succeed.
                    return response
                self.sleep(self.delay(attempt, retry_after))
                continue
            return response
        raise AssertionError("unreachable")  # pragma: no cover
