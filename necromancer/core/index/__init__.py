"""File selection, chunking, and the local vector store."""

from necromancer.core.index.chunker import Chunk, chunk_file
from necromancer.core.index.files import SourceFile, iter_source_files
from necromancer.core.index.store import ChunkHit, build_index, is_indexed, query_index

__all__ = [
    "Chunk",
    "ChunkHit",
    "SourceFile",
    "build_index",
    "chunk_file",
    "is_indexed",
    "iter_source_files",
    "query_index",
]
