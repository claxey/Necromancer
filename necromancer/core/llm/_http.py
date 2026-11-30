"""Helpers shared by the HTTP-based providers."""

from typing import Any

import httpx

from necromancer.core.errors import LLMUnavailableError


def error_text(response: httpx.Response, limit: int = 300) -> str:
    """The API's error message for a failed response, or "".

    Handles Ollama's `{"error": "..."}` and the OpenAI-style
    `{"error": {"message": "..."}}` used by Groq.
    """
    if response.status_code < 400:
        return ""
    try:
        data = response.json()
    except ValueError:
        return response.text.strip()[:limit]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, str):
            return err[:limit]
        if isinstance(err, dict) and isinstance(err.get("message"), str):
            return err["message"][:limit]
    return ""


def json_object(response: httpx.Response, service: str) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError as exc:
        raise LLMUnavailableError(f"Unexpected response from {service}: not JSON.") from exc
    if not isinstance(data, dict):
        raise LLMUnavailableError(f"Unexpected response from {service}: not a JSON object.")
    return data
