"""Ollama backend (optional, offline), using its local HTTP API.

API reference: https://github.com/ollama/ollama/blob/main/docs/api.md

Everything stays on the user's machine (or on the configured Ollama host).
"""

from typing import Any

import httpx

from necromancer.core.errors import LLMUnavailableError
from necromancer.core.llm._http import error_text, json_object
from necromancer.core.llm.base import LLMProvider
from necromancer.core.llm.retry import RETRY_STATUSES, RetryPolicy, attempts_text


class OllamaProvider(LLMProvider):
    """Text generation through a local Ollama server."""

    def __init__(
        self,
        host: str = "http://localhost:11434",
        model: str = "llama3.2",
        *,
        timeout: float = 120.0,
        retry: RetryPolicy | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.host = host.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.retry = retry or RetryPolicy()
        self._client = httpx.Client(base_url=self.host, timeout=timeout, transport=transport)

    def __repr__(self) -> str:
        return f"OllamaProvider(host={self.host!r}, model={self.model!r})"

    def generate(self, prompt: str, system: str | None = None) -> str:
        body: dict[str, Any] = {"model": self.model, "prompt": prompt, "stream": False}
        if system:
            body["system"] = system
        data = json_object(self._send("/api/generate", body), "Ollama")
        reply = data.get("response")
        if not isinstance(reply, str):
            raise LLMUnavailableError("Unexpected response from Ollama: no 'response' field.")
        return reply

    def close(self) -> None:
        self._client.close()

    def _tries(self) -> str:
        """How many attempts the last request really took, e.g. "1 attempt"."""
        return attempts_text(self.retry.attempts_made)

    def _send(self, path: str, body: dict[str, Any]) -> httpx.Response:
        try:
            response = self.retry.call(lambda: self._client.post(path, json=body))
        except httpx.ConnectError as exc:
            raise LLMUnavailableError(
                f"Ollama is not running at {self.host}. Start it with `ollama serve`, "
                "or set NECROMANCER_PROVIDER=groq."
            ) from exc
        except httpx.TimeoutException as exc:
            raise LLMUnavailableError(
                f"Ollama at {self.host} did not respond within {self.timeout:g}s "
                f"({self._tries()}). "
                "Raise NECROMANCER_LLM_TIMEOUT or use a smaller model."
            ) from exc
        except httpx.TransportError as exc:
            raise LLMUnavailableError(
                f"Could not reach Ollama at {self.host} ({self._tries()}): {exc}"
            ) from exc

        status = response.status_code
        if status < 400:
            return response
        detail = error_text(response)
        suffix = f": {detail}" if detail else ""
        if status == 404 and "not found" in detail.lower():
            raise LLMUnavailableError(
                f"Model '{self.model}' is not installed in Ollama. "
                f"Run `ollama pull {self.model}`."
            )
        if status in RETRY_STATUSES:
            raise LLMUnavailableError(
                f"Ollama returned HTTP {status} after {self._tries()}{suffix}"
            )
        raise LLMUnavailableError(f"Ollama returned HTTP {status}{suffix}")
