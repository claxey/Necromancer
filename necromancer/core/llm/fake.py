"""Deterministic stand-ins for tests. No model, no network."""

import hashlib
import math
import re

from necromancer.core.errors import EmbeddingUnavailableError, LLMUnavailableError
from necromancer.core.llm.base import LLMProvider
from necromancer.core.llm.embeddings import Embedder

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


class FakeProvider(LLMProvider):
    """Fake text generation.

    - `generate` returns `reply` if given, otherwise a fixed text that quotes the first
      non-blank line of the prompt. Every call is recorded in `prompts`.
    - With `fail=True`, it raises `LLMUnavailableError`.
    """

    def __init__(self, fail: bool = False, reply: str | None = None) -> None:
        self.fail = fail
        self.reply = reply
        self.prompts: list[tuple[str, str | None]] = []

    def generate(self, prompt: str, system: str | None = None) -> str:
        if self.fail:
            raise LLMUnavailableError("Fake LLM provider is set to fail.")
        self.prompts.append((prompt, system))
        if self.reply is not None:
            return self.reply
        first = next((line.strip() for line in prompt.splitlines() if line.strip()), "")
        return f"[fake summary] {first[:40]}"


class FakeEmbedder(Embedder):
    """Hashes word tokens into a normalized vector.

    Texts that share words get similar vectors, so retrieval tests can check ranking.
    With `fail=True`, it raises `EmbeddingUnavailableError`.
    """

    model_name = "fake-embedder"

    def __init__(self, dim: int = 64, fail: bool = False) -> None:
        if dim < 2:
            raise ValueError("dim must be at least 2")
        self.dim = dim
        self.fail = fail
        self.calls: list[int] = []  # batch size of each embed() call

    def embed(self, texts: list[str]) -> list[list[float]]:
        if self.fail:
            raise EmbeddingUnavailableError("Fake embedder is set to fail.")
        self.calls.append(len(texts))
        return [self._vector(text) for text in texts]

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for token in _TOKEN_RE.findall(text.lower()):
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            vec[value % self.dim] += 1.0 if (value >> 32) & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            # No tokens: a fixed unit vector, because a zero vector has no direction
            # for cosine distance.
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]
