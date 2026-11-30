"""Text generation providers (Groq default, Ollama optional) and local embeddings."""

from necromancer.core.config import Settings, load_settings
from necromancer.core.llm.base import LLMProvider, UnavailableProvider
from necromancer.core.llm.embeddings import Embedder, SentenceTransformerEmbedder
from necromancer.core.llm.fake import FakeEmbedder, FakeProvider
from necromancer.core.llm.groq import GroqProvider
from necromancer.core.llm.ollama import OllamaProvider
from necromancer.core.llm.retry import RetryPolicy

__all__ = [
    "Embedder",
    "FakeEmbedder",
    "FakeProvider",
    "GroqProvider",
    "LLMProvider",
    "OllamaProvider",
    "RetryPolicy",
    "SentenceTransformerEmbedder",
    "UnavailableProvider",
    "get_embedder",
    "get_provider",
]


def get_provider(settings: Settings | None = None) -> LLMProvider:
    """The configured text-generation provider. Makes no network calls.

    Raises `LLMUnavailableError` if Groq is selected without a key or model.
    """
    settings = settings or load_settings()
    retry = RetryPolicy(max_attempts=settings.llm_max_retries)
    if settings.provider == "ollama":
        return OllamaProvider(
            host=settings.ollama_host,
            model=settings.ollama_model,
            timeout=settings.llm_timeout,
            retry=retry,
        )
    return GroqProvider(
        api_key=settings.groq_api_key,
        model=settings.groq_model,
        timeout=settings.llm_timeout,
        retry=retry,
    )


def get_embedder(settings: Settings | None = None) -> Embedder:
    """The local embedder. The model is loaded on first use, not here."""
    settings = settings or load_settings()
    return SentenceTransformerEmbedder(settings.embed_model)
