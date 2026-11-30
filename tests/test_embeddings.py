import math
import os
import sys
import types

import numpy as np
import pytest

from necromancer.core.errors import EmbeddingUnavailableError
from necromancer.core.llm import FakeEmbedder, SentenceTransformerEmbedder
from necromancer.core.llm.embeddings import (
    DEFAULT_EMBED_MODEL,
    QUIET_HF_ENV,
    load_sentence_transformer,
)


def _cosine(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


class FakeSTModel:
    """Mimics SentenceTransformer.encode closely enough for the embedder."""

    def __init__(self):
        self.encode_calls = []

    def encode(self, texts, **kwargs):
        self.encode_calls.append((list(texts), kwargs))
        return np.array([[float(len(t)), 1.0, 0.0] for t in texts], dtype=np.float32)


class RecordingLoader:
    def __init__(self, model=None, error=None):
        self.model = model or FakeSTModel()
        self.error = error
        self.calls = []

    def __call__(self, name):
        self.calls.append(name)
        if self.error:
            raise self.error
        return self.model


# ---------- SentenceTransformerEmbedder ----------


def test_model_is_loaded_lazily_and_once():
    loader = RecordingLoader()
    embedder = SentenceTransformerEmbedder("some/model", loader=loader)
    assert not embedder.loaded
    assert loader.calls == []
    embedder.embed(["a"])
    embedder.embed(["b"])
    assert loader.calls == ["some/model"]
    assert embedder.loaded


def test_encode_arguments_and_output_types():
    loader = RecordingLoader()
    embedder = SentenceTransformerEmbedder("m", batch_size=8, loader=loader)
    vectors = embedder.embed(["ab", "abcd"])
    assert vectors == [[2.0, 1.0, 0.0], [4.0, 1.0, 0.0]]
    assert all(type(x) is float for row in vectors for x in row)
    (texts, kwargs), = loader.model.encode_calls
    assert texts == ["ab", "abcd"]
    assert kwargs["batch_size"] == 8
    assert kwargs["normalize_embeddings"] is True
    assert kwargs["show_progress_bar"] is False


def test_empty_input_does_not_load_model():
    loader = RecordingLoader()
    assert SentenceTransformerEmbedder(loader=loader).embed([]) == []
    assert loader.calls == []


def test_load_failure_is_friendly():
    loader = RecordingLoader(error=OSError("Can't reach huggingface.co\nmore detail"))
    embedder = SentenceTransformerEmbedder("sentence-transformers/nope", loader=loader)
    with pytest.raises(EmbeddingUnavailableError) as info:
        embedder.embed(["x"])
    message = str(info.value)
    assert "sentence-transformers/nope" in message
    assert "Can't reach huggingface.co" in message
    assert "more detail" not in message
    assert "NECROMANCER_EMBED_MODEL" in message
    assert not embedder.loaded


def test_load_failure_retries_next_time():
    loader = RecordingLoader(error=OSError("offline"))
    embedder = SentenceTransformerEmbedder(loader=loader)
    with pytest.raises(EmbeddingUnavailableError):
        embedder.embed(["x"])
    loader.error = None
    assert embedder.embed(["x"])
    assert len(loader.calls) == 2


def test_default_model_name():
    assert SentenceTransformerEmbedder().model_name == DEFAULT_EMBED_MODEL
    assert DEFAULT_EMBED_MODEL == "sentence-transformers/all-MiniLM-L6-v2"


def test_invalid_batch_size():
    with pytest.raises(ValueError):
        SentenceTransformerEmbedder(batch_size=0)


def test_default_loader_uses_cpu(monkeypatch):
    # Swap in a fake sentence_transformers module: no PyTorch import, no download.
    seen = {}

    class FakeSentenceTransformer:
        def __init__(self, name, device=None):
            seen["name"], seen["device"] = name, device

    fake_module = types.ModuleType("sentence_transformers")
    fake_module.SentenceTransformer = FakeSentenceTransformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_module)

    model = load_sentence_transformer("some/model")
    assert isinstance(model, FakeSentenceTransformer)
    assert seen == {"name": "some/model", "device": "cpu"}


def test_default_loader_quiets_hugging_face_but_respects_user(monkeypatch):
    fake_module = types.ModuleType("sentence_transformers")
    fake_module.SentenceTransformer = lambda name, device=None: object()
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_module)
    for name in QUIET_HF_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HF_HUB_VERBOSITY", "info")  # the user's own choice

    load_sentence_transformer("some/model")

    assert os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] == "1"
    assert os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] == "1"
    assert os.environ["TRANSFORMERS_VERBOSITY"] == "error"
    assert os.environ["HF_HUB_VERBOSITY"] == "info"  # not overwritten


# ---------- FakeEmbedder ----------


def test_fake_embed_is_deterministic_and_normalized(fake_embedder):
    a1, a2 = fake_embedder.embed(["parse the csv file", "parse the csv file"])
    assert a1 == a2
    assert len(a1) == 64
    assert math.isclose(math.sqrt(sum(v * v for v in a1)), 1.0)
    assert FakeEmbedder().embed(["parse the csv file"])[0] == a1
    assert fake_embedder.calls == [2]


def test_fake_embed_similar_text_ranks_closer(fake_embedder):
    query, near, far = fake_embedder.embed(
        [
            "render html table from csv rows",
            "def render(rows): build an html table from csv rows",
            "pickle state to disk with cpickle",
        ]
    )
    assert _cosine(query, near) > _cosine(query, far)


def test_fake_embed_empty_text_is_unit_vector(fake_embedder):
    (vec,) = fake_embedder.embed(["   "])
    assert math.isclose(math.sqrt(sum(v * v for v in vec)), 1.0)


def test_failing_embedder(failing_embedder):
    with pytest.raises(EmbeddingUnavailableError):
        failing_embedder.embed(["x"])
