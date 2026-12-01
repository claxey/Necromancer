import json

import httpx
import pytest
from pydantic import SecretStr

from necromancer.core.config import Settings
from necromancer.core.errors import LLMUnavailableError
from necromancer.core.llm import (
    FakeProvider,
    GroqProvider,
    LLMProvider,
    OllamaProvider,
    RetryPolicy,
    SentenceTransformerEmbedder,
    get_embedder,
    get_provider,
)

FAKE_KEY = "gsk_test_not_a_real_key_123"


def no_sleep_retry(max_attempts: int = 3) -> tuple[RetryPolicy, list[float]]:
    slept: list[float] = []
    return RetryPolicy(max_attempts=max_attempts, sleep=slept.append, rng=lambda: 1.0), slept


class Counter:
    """Wraps a MockTransport handler and counts calls."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = 0

    def __call__(self, request):
        self.calls += 1
        return self.handler(request)


def scripted(*responses):
    """A handler that returns the given responses (or raises exceptions) in order."""
    queue = list(responses)

    def handler(request):
        item = queue.pop(0)
        if isinstance(item, type) and issubclass(item, Exception):
            raise item("scripted failure", request=request)
        # Fresh copy each time, so one scripted response can be returned repeatedly.
        return httpx.Response(item.status_code, headers=item.headers, content=item.content)

    return Counter(handler)


def ok_completion(text: str = "It renders CSV as HTML.") -> httpx.Response:
    return httpx.Response(
        200, json={"choices": [{"message": {"role": "assistant", "content": text}}]}
    )


# ---------- FakeProvider ----------


def test_fake_generate_records_prompts(fake_provider):
    out = fake_provider.generate("\nProject: owner/repo\nmore", system="be brief")
    assert out == "[fake summary] Project: owner/repo"
    assert fake_provider.prompts == [("\nProject: owner/repo\nmore", "be brief")]


def test_fake_generate_fixed_reply():
    assert FakeProvider(reply="hello").generate("anything") == "hello"


def test_failing_provider(failing_provider):
    with pytest.raises(LLMUnavailableError):
        failing_provider.generate("x")


def test_providers_only_generate():
    assert not hasattr(LLMProvider, "embed")
    assert not hasattr(OllamaProvider, "embed")
    assert not hasattr(GroqProvider, "embed")


# ---------- GroqProvider ----------


def _groq(handler, retry=None, **kwargs) -> GroqProvider:
    kwargs.setdefault("api_key", SecretStr(FAKE_KEY))
    kwargs.setdefault("model", "test-groq-model")
    retry = retry or no_sleep_retry()[0]
    return GroqProvider(transport=httpx.MockTransport(handler), retry=retry, **kwargs)


def test_groq_request_shape():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return ok_completion()

    provider = _groq(handler)
    assert provider.generate("Describe it", system="You are careful.") == (
        "It renders CSV as HTML."
    )
    assert seen["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert seen["auth"] == f"Bearer {FAKE_KEY}"
    assert seen["body"] == {
        "model": "test-groq-model",
        "messages": [
            {"role": "system", "content": "You are careful."},
            {"role": "user", "content": "Describe it"},
        ],
        "temperature": 0.2,
        "stream": False,
    }


def test_groq_without_system_prompt():
    seen = {}

    def handler(request):
        seen["messages"] = json.loads(request.content)["messages"]
        return ok_completion()

    _groq(handler).generate("hi")
    assert seen["messages"] == [{"role": "user", "content": "hi"}]


def test_groq_accepts_plain_string_key():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["authorization"]
        return ok_completion()

    _groq(handler, api_key=f"  {FAKE_KEY}  ").generate("x")
    assert seen["auth"] == f"Bearer {FAKE_KEY}"


@pytest.mark.parametrize("key", [None, "", "   ", SecretStr("")])
def test_groq_missing_key(key):
    with pytest.raises(LLMUnavailableError, match="GROQ_API_KEY is not set"):
        GroqProvider(api_key=key, model="m")


@pytest.mark.parametrize("model", [None, "", "  "])
def test_groq_model_is_required(model):
    # No built-in default model: it must come from configuration.
    with pytest.raises(LLMUnavailableError, match="NECROMANCER_GROQ_MODEL is not set"):
        GroqProvider(api_key=FAKE_KEY, model=model)


@pytest.mark.parametrize("status", [401, 403])
def test_groq_rejected_key(status):
    handler = scripted(httpx.Response(status, json={"error": {"message": "Invalid API Key"}}))
    with pytest.raises(LLMUnavailableError, match="rejected the API key"):
        _groq(handler).generate("x")
    assert handler.calls == 1


def test_groq_unknown_model():
    body = {
        "error": {
            "message": "The model `nope` does not exist or you do not have access to it.",
            "type": "invalid_request_error",
            "code": "model_not_found",
        }
    }
    with pytest.raises(LLMUnavailableError, match="'nope' was not found"):
        _groq(scripted(httpx.Response(404, json=body)), model="nope").generate("x")


def test_groq_rate_limit_retried_then_succeeds():
    retry, slept = no_sleep_retry(max_attempts=3)
    handler = scripted(
        httpx.Response(429, headers={"retry-after": "2"}, json={"error": {"message": "slow"}}),
        ok_completion("done"),
    )
    assert _groq(handler, retry=retry).generate("x") == "done"
    assert handler.calls == 2
    assert slept == [2.0]


def test_groq_rate_limit_exhausted():
    retry, slept = no_sleep_retry(max_attempts=3)
    handler = scripted(*[httpx.Response(429) for _ in range(3)])
    with pytest.raises(LLMUnavailableError, match=r"rate limit .*after 3 attempts"):
        _groq(handler, retry=retry).generate("x")
    assert handler.calls == 3
    assert len(slept) == 2


def test_groq_daily_quota_without_header_gives_up_at_once():
    # Seen live: Groq's TPD 429 has no usable Retry-After header; the wait is in the text.
    body = {
        "error": {
            "message": "Rate limit reached for project `p` on tokens per day (TPD): "
            "Limit 40000, Used 38744, Requested 3658. Please try again in 1h26m28.32s."
        }
    }
    retry, slept = no_sleep_retry(max_attempts=5)
    handler = scripted(*[httpx.Response(429, json=body) for _ in range(5)])
    with pytest.raises(LLMUnavailableError, match="tokens per day") as info:
        _groq(handler, retry=retry).generate("x")
    assert handler.calls == 1
    assert slept == []
    assert "after 1 attempt:" in str(info.value)  # the real count, not max_attempts


def test_groq_daily_quota_with_header_gives_up_at_once():
    # Seen live: Groq's TPD 429 carries retry-after: 4089 (about 68 minutes).
    retry, slept = no_sleep_retry(max_attempts=5)
    handler = scripted(*[httpx.Response(429, headers={"retry-after": "4089"})] * 5)
    with pytest.raises(LLMUnavailableError, match="after 1 attempt"):
        _groq(handler, retry=retry).generate("x")
    assert handler.calls == 1
    assert slept == []


def test_groq_per_minute_wait_read_from_text():
    body = {"error": {"message": "... (TPM): Limit 7000 ... Please try again in 5.142857142s."}}
    retry, slept = no_sleep_retry(max_attempts=3)
    handler = scripted(httpx.Response(429, json=body), ok_completion("done"))
    assert _groq(handler, retry=retry).generate("x") == "done"
    assert slept == [pytest.approx(5.142857142)]


def test_groq_keeps_injected_policy_settings():
    retry, _ = no_sleep_retry(max_attempts=2)
    provider = _groq(scripted(), retry=retry)
    assert provider.retry.max_attempts == 2
    assert provider.retry.sleep is retry.sleep


def test_groq_rate_limit_message_says_which_limit():
    body = {"error": {"message": "Rate limit reached on tokens per day (TPD): Limit 40000"}}
    handler = scripted(*[httpx.Response(429, json=body) for _ in range(2)])
    with pytest.raises(LLMUnavailableError, match="tokens per day"):
        _groq(handler, retry=no_sleep_retry(max_attempts=2)[0]).generate("x")


def test_groq_server_error_exhausted():
    handler = scripted(*[httpx.Response(503, json={"error": {"message": "busy"}})] * 3)
    with pytest.raises(LLMUnavailableError, match="HTTP 503 after 3 attempts: busy"):
        _groq(handler).generate("x")


def test_groq_bad_request_not_retried():
    handler = scripted(httpx.Response(400, json={"error": {"message": "context too long"}}))
    with pytest.raises(LLMUnavailableError, match="HTTP 400: context too long"):
        _groq(handler).generate("x")
    assert handler.calls == 1


def test_groq_connect_error_not_retried():
    handler = scripted(httpx.ConnectError)
    with pytest.raises(LLMUnavailableError, match="Could not connect to Groq"):
        _groq(handler).generate("x")
    assert handler.calls == 1


def test_groq_timeout_exhausted():
    handler = scripted(httpx.ReadTimeout, httpx.ReadTimeout, httpx.ReadTimeout)
    with pytest.raises(LLMUnavailableError, match="NECROMANCER_LLM_TIMEOUT"):
        _groq(handler).generate("x")
    assert handler.calls == 3


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": [{"message": {"content": None}}]}),
        httpx.Response(200, text="<html>proxy</html>"),
    ],
)
def test_groq_unexpected_payload(response):
    with pytest.raises(LLMUnavailableError, match="Unexpected response from Groq"):
        _groq(scripted(response)).generate("x")


@pytest.mark.parametrize(
    "outcome",
    [
        httpx.Response(401, json={"error": {"message": f"bad key {FAKE_KEY}"}}),
        httpx.Response(400, json={"error": {"message": f"echo {FAKE_KEY}"}}),
        httpx.Response(503, json={"error": {"message": f"echo {FAKE_KEY}"}}),
        httpx.ConnectError,
        httpx.ReadTimeout,
    ],
)
def test_groq_key_never_in_errors(outcome):
    handler = scripted(*([outcome] * 3))
    with pytest.raises(LLMUnavailableError) as info:
        _groq(handler).generate("x")
    assert FAKE_KEY not in str(info.value)
    assert info.value.__cause__ is None


def test_groq_last_usage_reports_total_tokens_or_none():
    with_usage = httpx.Response(
        200,
        json={
            "choices": [{"message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42},
        },
    )
    provider = _groq(scripted(with_usage, ok_completion()))
    assert provider.last_usage() is None  # nothing generated yet
    provider.generate("x")
    first = provider.last_usage()
    provider.generate("x")  # this response has no "usage" field
    assert (first, provider.last_usage()) == (42, None)


def test_groq_key_not_in_repr():
    provider = _groq(scripted())
    assert FAKE_KEY not in repr(provider)
    assert "test-groq-model" in repr(provider)


# ---------- OllamaProvider ----------


def _ollama(handler, retry=None, **kwargs) -> OllamaProvider:
    retry = retry or no_sleep_retry()[0]
    return OllamaProvider(transport=httpx.MockTransport(handler), retry=retry, **kwargs)


def test_ollama_generate_sends_expected_request():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"response": "It renders CSV as HTML.", "done": True})

    provider = _ollama(handler, model="llama3.2")
    assert provider.generate("Describe it", system="You are careful.") == "It renders CSV as HTML."
    assert seen["path"] == "/api/generate"
    assert seen["body"] == {
        "model": "llama3.2",
        "prompt": "Describe it",
        "stream": False,
        "system": "You are careful.",
    }


def test_ollama_not_running_is_not_retried():
    handler = scripted(httpx.ConnectError)
    with pytest.raises(LLMUnavailableError, match="ollama serve"):
        _ollama(handler, host="http://localhost:11434").generate("x")
    assert handler.calls == 1


def test_ollama_timeout_retried_then_exhausted():
    handler = scripted(httpx.ReadTimeout, httpx.ReadTimeout, httpx.ReadTimeout)
    with pytest.raises(LLMUnavailableError, match="NECROMANCER_LLM_TIMEOUT"):
        _ollama(handler, timeout=5).generate("x")
    assert handler.calls == 3


def test_ollama_server_error_retried_then_succeeds():
    handler = scripted(
        httpx.Response(503, json={"error": "loading model"}),
        httpx.Response(200, json={"response": "ok"}),
    )
    assert _ollama(handler).generate("x") == "ok"
    assert handler.calls == 2


def test_ollama_model_missing_names_the_fix():
    body = {"error": "model 'llama3.2' not found, try pulling it first"}
    handler = scripted(httpx.Response(404, json=body))
    with pytest.raises(LLMUnavailableError, match="ollama pull llama3.2"):
        _ollama(handler, model="llama3.2").generate("x")
    assert handler.calls == 1


def test_ollama_server_error_exhausted():
    handler = scripted(*[httpx.Response(500, json={"error": "out of memory"})] * 3)
    with pytest.raises(LLMUnavailableError, match="HTTP 500 after 3 attempts: out of memory"):
        _ollama(handler).generate("x")


def test_ollama_bad_json():
    handler = scripted(httpx.Response(200, text="<html>proxy page</html>"))
    with pytest.raises(LLMUnavailableError, match="not JSON"):
        _ollama(handler).generate("x")


# ---------- factories ----------


def test_get_provider_defaults_to_groq():
    settings = Settings.from_env({"GROQ_API_KEY": FAKE_KEY, "NECROMANCER_GROQ_MODEL": "gm"})
    provider = get_provider(settings)
    assert isinstance(provider, GroqProvider)
    assert provider.model == "gm"
    assert provider.retry.max_attempts == settings.llm_max_retries


def test_get_provider_groq_without_key_fails_with_fix():
    settings = Settings.from_env({"NECROMANCER_GROQ_MODEL": "gm"})
    with pytest.raises(LLMUnavailableError, match="GROQ_API_KEY"):
        get_provider(settings)


def test_get_provider_ollama_needs_no_key():
    settings = Settings(
        provider="ollama",
        ollama_host="http://gpu-box:11434/",
        ollama_model="llama3.2:1b",
        llm_timeout=30,
        llm_max_retries=2,
    )
    provider = get_provider(settings)
    assert isinstance(provider, OllamaProvider)
    assert provider.host == "http://gpu-box:11434"
    assert provider.model == "llama3.2:1b"
    assert provider.timeout == 30
    assert provider.retry.max_attempts == 2


def test_get_embedder_is_local_and_lazy():
    settings = Settings.from_env({"NECROMANCER_EMBED_MODEL": "sentence-transformers/x"})
    embedder = get_embedder(settings)
    assert isinstance(embedder, SentenceTransformerEmbedder)
    assert embedder.model_name == "sentence-transformers/x"
    assert not embedder.loaded
