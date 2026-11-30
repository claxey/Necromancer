"""Local text embeddings for the code index. These always run on this machine."""

import os
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from necromancer.core.errors import EmbeddingUnavailableError

DEFAULT_EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


class Embedder(ABC):
    """Turns texts into vectors. Implementations raise `EmbeddingUnavailableError`."""

    model_name: str

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one vector per input text, in the same order."""


# Hugging Face libraries print setup chatter (a Windows symlink warning, an
# "unauthenticated requests" notice, a weight-loading progress bar) that isn't
# actionable for Necromancer users. These are read when the libraries are imported, so
# they're set just before the import below. `setdefault` keeps any value the user set.
QUIET_HF_ENV = {
    "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
    "HF_HUB_DISABLE_PROGRESS_BARS": "1",
    "HF_HUB_VERBOSITY": "error",
    "TRANSFORMERS_VERBOSITY": "error",
}


def load_sentence_transformer(model_name: str) -> Any:
    for name, value in QUIET_HF_ENV.items():
        os.environ.setdefault(name, value)
    # Imported here, not at module level: sentence-transformers pulls in PyTorch,
    # which takes seconds to import. Commands that don't embed stay fast.
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(model_name, device="cpu")


class SentenceTransformerEmbedder(Embedder):
    """A small sentence-transformers model on CPU, loaded on first use.

    The model downloads once from Hugging Face, then is read from the local cache.
    `loader` is injectable so tests never download or load real weights.
    """

    def __init__(
        self,
        model_name: str = DEFAULT_EMBED_MODEL,
        batch_size: int = 32,
        loader: Callable[[str], Any] | None = None,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        self.model_name = model_name
        self.batch_size = batch_size
        self._loader = loader or load_sentence_transformer
        self._model: Any = None

    def __repr__(self) -> str:
        return f"SentenceTransformerEmbedder(model_name={self.model_name!r})"

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = self._load().encode(
            list(texts),
            batch_size=self.batch_size,
            normalize_embeddings=True,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        return [[float(x) for x in row] for row in vectors]

    def _load(self) -> Any:
        if self._model is None:
            try:
                self._model = self._loader(self.model_name)
            except Exception as exc:  # any load failure becomes one friendly error
                reason = str(exc).strip().splitlines()[0][:200] if str(exc).strip() else ""
                detail = f" ({type(exc).__name__}: {reason})" if reason else ""
                raise EmbeddingUnavailableError(
                    f"Could not load the embedding model '{self.model_name}'{detail}. "
                    "It downloads once from Hugging Face on first use, so check your "
                    "connection, or set NECROMANCER_EMBED_MODEL to a model you have cached."
                ) from exc
        return self._model
