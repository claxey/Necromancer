"""The local vector store (Chroma), persisted in `<workspace>/index/`.

Embeddings come from our own `Embedder` and are passed in explicitly, so Chroma's
built-in embedding model is never loaded. Chroma's telemetry is turned off, so
nothing about the index leaves the machine.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from necromancer.core.errors import EmbeddingUnavailableError, WorkspaceNotIndexedError
from necromancer.core.index.chunker import (
    DEFAULT_CHUNK_LINES,
    DEFAULT_OVERLAP_LINES,
    Chunk,
    chunk_file,
)
from necromancer.core.index.files import iter_source_files
from necromancer.core.llm.embeddings import Embedder
from necromancer.core.workspace import Workspace

COLLECTION = "necromancer"
DEFAULT_BATCH_SIZE = 32


class ChunkHit(Chunk):
    score: float  # cosine similarity, 1.0 = identical


@contextmanager
def _client(workspace: Workspace) -> Iterator[Any]:
    """A Chroma client for the workspace, closed afterwards.

    Closing matters on Windows: until then, SQLite keeps the index files locked and
    the folder can't be deleted or rebuilt.
    """
    # Imported here, not at module level, so modules that only need file helpers
    # from `necromancer.core.index` (or the autopsy package) don't load Chroma.
    import chromadb
    from chromadb.config import Settings as ChromaSettings

    client = chromadb.PersistentClient(
        path=str(workspace.index_dir),
        settings=ChromaSettings(anonymized_telemetry=False),
    )
    try:
        yield client
    finally:
        client.close()


def build_index(
    workspace: Workspace,
    embedder: Embedder,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    chunk_lines: int = DEFAULT_CHUNK_LINES,
    overlap_lines: int = DEFAULT_OVERLAP_LINES,
) -> int:
    """(Re)build the index from `workspace.repo_dir` and return the chunk count.

    Any previous index is replaced, so re-running never duplicates chunks. The
    workspace metadata is marked not-indexed while building and indexed at the end,
    so an interrupted build is never mistaken for a complete one.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    _set_indexed(workspace, indexed=False, chunk_count=0)
    total = 0
    with _client(workspace) as client:
        if COLLECTION in {c.name for c in client.list_collections()}:
            client.delete_collection(COLLECTION)
        collection = client.create_collection(
            COLLECTION,
            configuration={"hnsw": {"space": "cosine"}},
            embedding_function=None,
        )
        batch: list[Chunk] = []
        for source_file in iter_source_files(workspace.repo_dir):
            for chunk in chunk_file(source_file.path, source_file.text, chunk_lines, overlap_lines):
                batch.append(chunk)
                if len(batch) == batch_size:
                    _add(collection, embedder, batch)
                    total += len(batch)
                    batch = []
        if batch:
            _add(collection, embedder, batch)
            total += len(batch)
    _set_indexed(workspace, indexed=True, chunk_count=total)
    return total


def _add(collection: Any, embedder: Embedder, chunks: list[Chunk]) -> None:
    vectors = embedder.embed([chunk.embedding_text() for chunk in chunks])
    if len(vectors) != len(chunks):
        raise EmbeddingUnavailableError(
            f"The embedding model returned {len(vectors)} vectors for {len(chunks)} chunks."
        )
    collection.add(
        ids=[chunk.id for chunk in chunks],
        documents=[chunk.text for chunk in chunks],
        metadatas=[
            {"path": chunk.path, "start_line": chunk.start_line, "end_line": chunk.end_line}
            for chunk in chunks
        ],
        embeddings=vectors,
    )


def _set_indexed(workspace: Workspace, *, indexed: bool, chunk_count: int) -> None:
    if not workspace.exists():
        return
    meta = workspace.load_meta()
    if meta.indexed != indexed or meta.chunk_count != chunk_count:
        workspace.save_meta(
            meta.model_copy(update={"indexed": indexed, "chunk_count": chunk_count})
        )


def is_indexed(workspace: Workspace) -> bool:
    """True if a complete index was built for this workspace."""
    return workspace.exists() and workspace.load_meta().indexed and workspace.index_dir.is_dir()


def query_index(
    workspace: Workspace, embedder: Embedder, text: str, k: int = 5
) -> list[ChunkHit]:
    """The `k` chunks most similar to `text`, best first."""
    if not is_indexed(workspace):
        raise WorkspaceNotIndexedError(
            f"{workspace.path} has no index. Run `necromancer exhume <url>` first."
        )
    if k < 1:
        return []
    (query_vector,) = embedder.embed([text])
    with _client(workspace) as client:
        try:
            collection = client.get_collection(COLLECTION, embedding_function=None)
        except Exception as exc:  # Chroma raises different types across versions
            raise WorkspaceNotIndexedError(
                f"The index in {workspace.index_dir} is missing or damaged. "
                "Run `necromancer exhume <url> --force` to rebuild it."
            ) from exc
        count = collection.count()
        if count == 0:
            return []
        result = collection.query(
            query_embeddings=[query_vector],
            n_results=min(k, count),
            include=["documents", "metadatas", "distances"],
        )
    hits: list[ChunkHit] = []
    for chunk_id, document, metadata, distance in zip(
        result["ids"][0],
        result["documents"][0],
        result["metadatas"][0],
        result["distances"][0],
        strict=True,
    ):
        hits.append(
            ChunkHit(
                id=chunk_id,
                path=str(metadata["path"]),
                start_line=int(metadata["start_line"]),
                end_line=int(metadata["end_line"]),
                text=document,
                score=1.0 - float(distance),
            )
        )
    return hits
