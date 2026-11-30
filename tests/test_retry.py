import httpx
import pytest

from necromancer.core.llm.retry import (
    RetryPolicy,
    attempts_text,
    parse_retry_after,
    parse_wait_text,
)


class Script:
    """A fake `send()` that returns or raises the scripted outcomes in order."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def __call__(self) -> httpx.Response:
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, int):
            return httpx.Response(outcome)
        return outcome


def policy(**kwargs) -> tuple[RetryPolicy, list[float]]:
    slept: list[float] = []
    kwargs.setdefault("rng", lambda: 1.0)  # jitter factor 1.0 -> exact backoff
    return RetryPolicy(sleep=slept.append, **kwargs), slept


def _timeout():
    return httpx.ReadTimeout("slow", request=httpx.Request("POST", "https://x/y"))


def test_success_first_try_does_not_sleep():
    retry, slept = policy()
    send = Script(200)
    assert retry.call(send).status_code == 200
    assert send.calls == 1
    assert slept == []


def test_backoff_doubles():
    retry, slept = policy(max_attempts=5, base_delay=1.0)
    send = Script(503, 503, 503, 503, 200)
    assert retry.call(send).status_code == 200
    assert slept == [1.0, 2.0, 4.0, 8.0]


def test_backoff_capped_at_max_delay():
    retry, slept = policy(max_attempts=6, base_delay=1.0, max_delay=5.0)
    retry.call(Script(500, 500, 500, 500, 500, 200))
    assert slept == [1.0, 2.0, 4.0, 5.0, 5.0]


def test_jitter_bounds():
    low, _ = policy(rng=lambda: 0.0, base_delay=4.0)
    high, _ = policy(rng=lambda: 0.999999, base_delay=4.0)
    assert low.delay(1) == 2.0
    assert 3.99 < high.delay(1) <= 4.0


def test_retry_after_raises_delay():
    retry, slept = policy(base_delay=1.0)
    limited = httpx.Response(429, headers={"retry-after": "7"})
    retry.call(Script(limited, 200))
    assert slept == [7.0]


def test_retry_after_equal_to_max_delay_is_honoured():
    retry, slept = policy(max_delay=30.0)
    retry.call(Script(httpx.Response(429, headers={"retry-after": "30"}), 200))
    assert slept == [30.0]


def test_per_minute_retry_after_is_waited_out_in_full():
    # Seen in the user's Groq logs: a tokens-per-minute 429 asking for 52.8 s.
    # It must be waited out, not capped at 30 s (too early) or abandoned.
    retry, slept = policy(max_delay=30.0)
    send = Script(httpx.Response(429, headers={"retry-after": "52.8"}), 200)
    assert retry.call(send).status_code == 200
    assert slept == [52.8]


def test_retry_after_longer_than_max_retry_after_gives_up_at_once():
    # e.g. a daily quota: "try again in 1h46m". Waiting that long isn't reasonable.
    retry, slept = policy()
    send = Script(httpx.Response(429, headers={"retry-after": "6406"}), 200)
    assert retry.call(send).status_code == 429
    assert send.calls == 1
    assert slept == []


@pytest.mark.parametrize(("seconds", "status", "sleeps"), [("90", 200, [90.0]), ("91", 429, [])])
def test_give_up_threshold_boundary(seconds, status, sleeps):
    retry, slept = policy(max_retry_after=90.0)
    send = Script(httpx.Response(429, headers={"retry-after": seconds}), 200)
    assert retry.call(send).status_code == status
    assert slept == sleeps


def test_retry_after_never_lowers_backoff():
    retry, slept = policy(base_delay=4.0)
    retry.call(Script(httpx.Response(429, headers={"retry-after": "1"}), 200))
    assert slept == [4.0]


@pytest.mark.parametrize(("header", "expected"), [("2", 2.0), ("0.5", 0.5), ("abc", None),
                                                   ("Wed, 21 Oct 2025 07:28:00 GMT", None),
                                                   ("-3", None)])
def test_parse_retry_after(header, expected):
    assert parse_retry_after(httpx.Response(429, headers={"retry-after": header})) == expected


def test_parse_retry_after_missing():
    assert parse_retry_after(httpx.Response(429)) is None


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
def test_client_errors_not_retried(status):
    retry, slept = policy()
    send = Script(status)
    assert retry.call(send).status_code == status
    assert send.calls == 1
    assert slept == []


def test_connect_error_not_retried():
    retry, slept = policy()
    send = Script(httpx.ConnectError("refused"))
    with pytest.raises(httpx.ConnectError):
        retry.call(send)
    assert send.calls == 1
    assert slept == []


@pytest.mark.parametrize(
    "exc", [_timeout(), httpx.RemoteProtocolError("connection dropped")]
)
def test_transient_exceptions_retried(exc):
    retry, slept = policy()
    send = Script(exc, 200)
    assert retry.call(send).status_code == 200
    assert send.calls == 2
    assert slept == [1.0]


def test_status_attempts_exhausted_returns_last_response():
    retry, slept = policy(max_attempts=3)
    send = Script(429, 429, 429)
    assert retry.call(send).status_code == 429
    assert send.calls == 3
    assert len(slept) == 2


def test_exception_attempts_exhausted_reraises():
    retry, slept = policy(max_attempts=2)
    send = Script(_timeout(), _timeout())
    with pytest.raises(httpx.TimeoutException):
        retry.call(send)
    assert send.calls == 2
    assert len(slept) == 1


def test_single_attempt_never_sleeps():
    retry, slept = policy(max_attempts=1)
    assert retry.call(Script(503)).status_code == 503
    assert slept == []


def test_invalid_policy():
    with pytest.raises(ValueError):
        RetryPolicy(max_attempts=0)
    with pytest.raises(ValueError):
        RetryPolicy(base_delay=-1)


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("Please try again in 1h26m28.32s. Need more tokens?", 5188.32),  # seen live (TPD)
        ("Please try again in 52.8s. Need more tokens?", 52.8),  # seen live (TPM)
        ("Please try again in 945ms. Need more tokens?", 0.945),  # seen live (TPM)
        ("try again in 1h46m46.559999999s", 6406.56),
        ("Please Try Again In 2m", 120.0),
        ("Rate limit reached on tokens per day (TPD): Limit 40000", None),
        ("", None),
    ],
)
def test_parse_wait_text(text, seconds):
    result = parse_wait_text(text)
    if seconds is None:
        assert result is None
    else:
        assert result == pytest.approx(seconds, abs=0.01)


def test_custom_retry_after_reader_is_used():
    retry, slept = policy(retry_after=lambda response: 5000.0)
    send = Script(429, 200)
    assert retry.call(send).status_code == 429  # reader said "wait 5000 s": give up
    assert send.calls == 1
    assert slept == []


def test_attempts_text():
    assert attempts_text(1) == "1 attempt"
    assert attempts_text(5) == "5 attempts"
