"""The interface every text-generation backend implements."""

from abc import ABC, abstractmethod

from necromancer.core.errors import LLMUnavailableError


class LLMProvider(ABC):
    """Text generation only. Embeddings use the separate `Embedder` interface.

    Implementations raise `LLMUnavailableError` when the backend can't be used, with a
    message that tells the user how to fix it.
    """

    @abstractmethod
    def generate(self, prompt: str, system: str | None = None) -> str:
        """Return the model's reply to `prompt`, optionally guided by a `system` prompt."""

    def close(self) -> None:  # noqa: B027 - optional hook, no-op by default
        """Release any open connections."""


class UnavailableProvider(LLMProvider):
    """Stands in for a provider that couldn't be built, for example with no API key.

    Every call raises `LLMUnavailableError` with the original reason, so callers that
    fall back gracefully (like the autopsy Summary) report exactly what went wrong.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def __repr__(self) -> str:
        return f"UnavailableProvider(reason={self.reason!r})"

    def generate(self, prompt: str, system: str | None = None) -> str:
        raise LLMUnavailableError(self.reason)
