import shutil

import chromadb
import pytest

from necromancer.core.errors import EmbeddingUnavailableError, WorkspaceNotIndexedError
from necromancer.core.index import (
    build_index,
    chunk_file,
    is_indexed,
    iter_source_files,
    query_index,
)
from necromancer.core.llm import FakeEmbedder
from necromancer.core.workspace import Workspace, WorkspaceMeta
from tests.helpers import FIXTURE_DIR


def make_workspace(tmp_path, repo=FIXTURE_DIR) -> Workspace:
    ws = Workspace(tmp_path / "ws")
    if repo is None:
        ws.repo_dir.mkdir(parents=True)
    else:
        shutil.copytree(repo, ws.repo_dir)
    ws.save_meta(WorkspaceMeta(name="ghost/graveyard", source_type="github", reference="x"))
    return ws


def expected_chunk_count(ws: Workspace) -> int:
    return sum(len(chunk_file(f.path, f.text)) for f in iter_source_files(ws.repo_dir))


def all_hits(ws: Workspace, embedder):
    return query_index(ws, embedder, "anything", k=10_000)


# ---------- building ----------


def test_build_counts_chunks_and_marks_metadata(tmp_path, fake_embedder):
    ws = make_workspace(tmp_path)
    assert not is_indexed(ws)
    count = build_index(ws, fake_embedder)
    assert count == expected_chunk_count(ws) > 0
    meta = ws.load_meta()
    assert meta.indexed is True
    assert meta.chunk_count == count
    assert is_indexed(ws)


def test_batches_never_exceed_batch_size(tmp_path):
    ws = make_workspace(tmp_path)
    embedder = FakeEmbedder()
    count = build_index(ws, embedder, batch_size=3)
    assert embedder.calls
    assert max(embedder.calls) <= 3
    assert sum(embedder.calls) == count


def test_rebuild_replaces_instead_of_duplicating(tmp_path, fake_embedder):
    ws = make_workspace(tmp_path)
    first = build_index(ws, fake_embedder)
    second = build_index(ws, fake_embedder)
    assert first == second
    hits = all_hits(ws, fake_embedder)
    assert len(hits) == first
    assert len({h.id for h in hits}) == first


def test_rebuild_drops_deleted_files(tmp_path, fake_embedder):
    ws = make_workspace(tmp_path)
    build_index(ws, fake_embedder)
    (ws.repo_dir / "graveyard" / "util.py").unlink()
    build_index(ws, fake_embedder)
    assert "graveyard/util.py" not in {h.path for h in all_hits(ws, fake_embedder)}


def test_empty_repository(tmp_path, fake_embedder):
    ws = make_workspace(tmp_path, repo=None)
    assert build_index(ws, fake_embedder) == 0
    assert is_indexed(ws)
    assert query_index(ws, fake_embedder, "anything") == []


def test_index_folder_can_be_deleted_after_build(tmp_path, fake_embedder):
    # On Windows this fails if Chroma still holds the SQLite files open.
    ws = make_workspace(tmp_path)
    build_index(ws, fake_embedder)
    query_index(ws, fake_embedder, "render")
    shutil.rmtree(ws.index_dir)
    assert not ws.index_dir.exists()


def test_failed_build_leaves_workspace_not_indexed(tmp_path, fake_embedder, failing_embedder):
    ws = make_workspace(tmp_path)
    build_index(ws, fake_embedder)
    with pytest.raises(EmbeddingUnavailableError):
        build_index(ws, failing_embedder)
    assert ws.load_meta().indexed is False
    assert not is_indexed(ws)


def test_wrong_vector_count_is_an_error(tmp_path):
    class ShortEmbedder(FakeEmbedder):
        def embed(self, texts):
            return super().embed(texts)[:-1]

    with pytest.raises(EmbeddingUnavailableError, match="vectors for"):
        build_index(make_workspace(tmp_path), ShortEmbedder())


def test_works_without_workspace_metadata(tmp_path, fake_embedder):
    ws = Workspace(tmp_path / "bare")
    shutil.copytree(FIXTURE_DIR, ws.repo_dir)
    assert build_index(ws, fake_embedder) > 0
    assert not ws.exists()


def test_chroma_telemetry_is_disabled(tmp_path, fake_embedder, monkeypatch):
    seen = []
    real_client = chromadb.PersistentClient

    def spy(*args, **kwargs):
        seen.append(kwargs["settings"].anonymized_telemetry)
        return real_client(*args, **kwargs)

    # store.py imports chromadb inside `_client`, so patch the module itself.
    monkeypatch.setattr(chromadb, "PersistentClient", spy)
    ws = make_workspace(tmp_path)
    build_index(ws, fake_embedder)
    query_index(ws, fake_embedder, "render")
    assert seen == [False, False]


def test_invalid_batch_size(tmp_path, fake_embedder):
    with pytest.raises(ValueError):
        build_index(make_workspace(tmp_path), fake_embedder, batch_size=0)


# ---------- querying ----------


@pytest.mark.parametrize(
    ("query", "expected_path"),
    [
        ("render html table rows from csv", "graveyard/report.py"),
        ("save state pickle cPickle StringIO", "graveyard/util.py"),
        ("left-pad grunt devDependencies", "package.json"),
    ],
)
def test_query_ranks_relevant_file_first(tmp_path, fake_embedder, query, expected_path):
    ws = make_workspace(tmp_path)
    build_index(ws, fake_embedder)
    hits = query_index(ws, fake_embedder, query, k=3)
    assert hits[0].path == expected_path


def test_hits_carry_metadata_and_sorted_scores(tmp_path, fake_embedder):
    ws = make_workspace(tmp_path)
    build_index(ws, fake_embedder)
    hits = query_index(ws, fake_embedder, "render html", k=5)
    assert len(hits) == 5
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True)
    assert all(-1.0 - 1e-6 <= s <= 1.0 + 1e-6 for s in scores)
    for hit in hits:
        lines = (ws.repo_dir / hit.path).read_text(encoding="utf-8").splitlines()
        assert hit.text == "\n".join(lines[hit.start_line - 1 : hit.end_line])
        assert hit.id == f"{hit.path}:{hit.start_line}"


def test_k_larger_than_index(tmp_path, fake_embedder):
    ws = make_workspace(tmp_path)
    count = build_index(ws, fake_embedder)
    assert len(query_index(ws, fake_embedder, "x", k=count + 100)) == count


def test_k_zero(tmp_path, fake_embedder):
    ws = make_workspace(tmp_path)
    build_index(ws, fake_embedder)
    assert query_index(ws, fake_embedder, "x", k=0) == []


def test_query_before_indexing(tmp_path, fake_embedder):
    ws = make_workspace(tmp_path)
    with pytest.raises(WorkspaceNotIndexedError, match="necromancer exhume"):
        query_index(ws, fake_embedder, "x")


def test_query_with_damaged_index(tmp_path, fake_embedder):
    ws = make_workspace(tmp_path)
    build_index(ws, fake_embedder)
    shutil.rmtree(ws.index_dir)
    ws.index_dir.mkdir()  # folder present, collection gone
    with pytest.raises(WorkspaceNotIndexedError, match="--force"):
        query_index(ws, fake_embedder, "x")
