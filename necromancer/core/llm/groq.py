"""Groq backend (default), using its OpenAI-compatible chat completions API.

API reference: https://console.groq.com/docs/api-reference

Groq is a hosted service: prompts sent here leave the user's machine.
"""

from dataclasses import replace
from typing import Any

import httpx
from pydantic import SecretStr

from necromancer.core.errors import LLMUnavailableError
from necromancer.core.llm._http import error_text, json_object
from necromancer.core.llm.base import LLMProvider
from necromancer.core.llm.retry import (
    RETRY_STATUSES,
    RetryPolicy,
    attempts_text,
    parse_retry_after,
    parse_wait_text,
)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"


def groq_retry_after(response: httpx.Response) -> float | None:
    """The wait Groq asks for: the Retry-After header, or else the error text.

    Groq's daily-quota (TPD) 429s carry no usable Retry-After header; the wait is only
    in the message, for example "Please try again in 1h26m28.32s".
    """
    header = parse_retry_after(response)
    if header is not None:
        return header
    return parse_wait_text(error_text(response))

MISSING_KEY_MESSAGE = (
    "GROQ_API_KEY is not set. Copy .env.example to .env and add your key, "
    "or set NECROMANCER_PROVIDER=ollama to work offline."
)
MISSING_MODEL_MESSAGE = (
    "NECROMANCER_GROQ_MODEL is not set. Pick a model ID from "
    "https://console.groq.com/docs/models and add it to .env."
)


class GroqProvider(LLMProvider):
    """Text generation through Groq. The model always comes from configuration."""

    def __init__(
        self,
        api_key: SecretStr | str | None,
        model: str | None,
        *,
        timeout: float = 120.0,
        retry: RetryPolicy | None = None,
        transport: httpx.BaseTransport | None = None,
        base_url: str = GROQ_BASE_URL,
        temperature: float = 0.2,
    ) -> None:
        secret = api_key.get_secret_value() if isinstance(api_key, SecretStr) else api_key
        secret = (secret or "").strip()
        if not secret:
            raise LLMUnavailableError(MISSING_KEY_MESSAGE)
        if not model or not model.strip():
            raise LLMUnavailableError(MISSING_MODEL_MESSAGE)
        self.model = model.strip()
        self.timeout = timeout
        self.temperature = temperature
        self.retry = replace(retry or RetryPolicy(), retry_after=groq_retry_after)
        self._api_key = SecretStr(secret)
        self._last_usage: int | None = None
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"), timeout=timeout, transport=transport
        )

    def __repr__(self) -> str:
        return f"GroqProvider(model={self.model!r})"

    def generate(self, prompt: str, system: str | None = None) -> str:
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "stream": False,
        }
        self._last_usage = None
        data = json_object(self._send(body), "Groq")
        self._last_usage = _total_tokens(data)
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            content = None
        if not isinstance(content, str):
            raise LLMUnavailableError("Unexpected response from Groq: no message content.")
        return content

    def last_usage(self) -> int | None:
        """Total tokens Groq reported for the most recent generate() call, or None."""
        return self._last_usage

    def close(self) -> None:
        self._client.close()

    def _send(self, body: dict[str, Any]) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._api_key.get_secret_value()}"}
        # Exceptions are raised `from None` so httpx objects that carry the request
        # (and its Authorization header) are not attached to the error we show.
        try:
            response = self.retry.call(
                lambda: self._client.post("/chat/completions", json=body, headers=headers)
            )
        except httpx.ConnectError:
            raise LLMUnavailableError(
                "Could not connect to Groq. Check your internet connection, "
                "or set NECROMANCER_PROVIDER=ollama to work offline."
            ) from None
        except httpx.TimeoutException:
            raise LLMUnavailableError(
                f"Groq did not respond within {self.timeout:g}s ({self._tries()}). "
                "Raise NECROMANCER_LLM_TIMEOUT, or try again later."
            ) from None
        except httpx.TransportError as exc:
            message = self._redact(f"Could not reach Groq ({self._tries()}): {exc}")
            raise LLMUnavailableError(message) from None

        status = response.status_code
        if status < 400:
            return response
        detail = self._redact(error_text(response))
        suffix = f": {detail}" if detail else ""
        if status in (401, 403):
            raise LLMUnavailableError(
                f"Groq rejected the API key (HTTP {status}). Check GROQ_API_KEY."
            )
        if status == 404 and "model" in detail.lower():
            raise LLMUnavailableError(
                f"Groq model '{self.model}' was not found. Check NECROMANCER_GROQ_MODEL "
                "against https://console.groq.com/docs/models."
            )
        if status == 429:
            # Keep Groq's own text: it says which limit was hit (per minute or per day).
            raise LLMUnavailableError(
                f"Groq rate limit reached (HTTP 429) after {self._tries()}{suffix}. "
                "Try again later, or lower NECROMANCER_LLM_MAX_INPUT_TOKENS."
            )
        if status in RETRY_STATUSES:
            raise LLMUnavailableError(f"Groq returned HTTP {status} after {self._tries()}{suffix}")
        raise LLMUnavailableError(f"Groq returned HTTP {status}{suffix}")

    def _tries(self) -> str:
        """How many attempts the last request really took, e.g. "1 attempt"."""
        return attempts_text(self.retry.attempts_made)

    def _redact(self, text: str) -> str:
        return text.replace(self._api_key.get_secret_value(), "[redacted]")


def _total_tokens(data: dict[str, Any]) -> int | None:
    """`usage.total_tokens` from a chat completion body, or None if absent or malformed."""
    usage = data.get("usage")
    total = usage.get("total_tokens") if isinstance(usage, dict) else None
    if isinstance(total, int) and not isinstance(total, bool):
        return total
    return None
