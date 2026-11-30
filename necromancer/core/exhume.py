"""Exhume: fetch a repository into a workspace, then (optionally) index it."""

import shutil
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel

from necromancer.core.config import Settings, load_settings
from necromancer.core.errors import (
    EmbeddingUnavailableError,
    InvalidReferenceError,
    WorkspaceExistsError,
)
from necromancer.core.index import build_index
from necromancer.core.llm import Embedder, get_embedder
from necromancer.core.sources import SkippedEntry, Source, resolve_source
from necromancer.core.workspace import META_FILENAME, Workspace, WorkspaceMeta

INCOMING_DIRNAME = ".incoming"  # download target; renamed to repo/ only on success

Indexer = Callable[[Workspace, Embedder], int]  # returns the chunk count
Progress = Callable[[str], None]


class ExhumeResult(BaseModel):
    workspace: Path
    meta: WorkspaceMeta
    index_error: str | None = None  # set when the files were fetched but indexing failed
    skipped: list[SkippedEntry] = []  # entries in the source that were not written


def _no_progress(_: str) -> None:
    pass


def exhume(
    reference: str,
    dest: Path | None = None,
    *,
    force: bool = False,
    index: bool = True,
    settings: Settings | None = None,
    source: Source | None = None,
    embedder: Embedder | None = None,
    indexer: Indexer | None = None,
    on_progress: Progress = _no_progress,
) -> ExhumeResult:
    """Download `reference` into a workspace and return where it went.

    The workspace defaults to `<workspaces_dir>/<name>`, for example
    `workspaces/owner__repo`. The reference is validated before anything touches the
    disk. With `force`, an existing workspace is replaced, but only after the new
    download succeeds. If the download fails, a workspace created by this call is
    removed. If indexing fails because the embedding model can't load, the downloaded
    files are kept and `index_error` says why.

    `indexer` defaults to `build_index`, and `embedder` to the configured local model.
    """
    settings = settings or load_settings()
    source = source or resolve_source(reference)
    name = source.workspace_name(reference)
    _check_workspace_name(name, reference)

    ws = Workspace(Path(dest) if dest is not None else settings.workspaces_dir / name)
    created = _prepare_workspace(ws, force)
    incoming = ws.path / INCOMING_DIRNAME
    try:
        if incoming.exists():
            shutil.rmtree(incoming)  # left over from an interrupted run
        on_progress(f"Downloading {reference.strip()}")
        fetched = source.fetch(reference, incoming)
        if ws.repo_dir.exists():
            shutil.rmtree(ws.repo_dir)
        incoming.rename(ws.repo_dir)
        if ws.index_dir.exists():
            shutil.rmtree(ws.index_dir)  # describes the old files
    except BaseException:
        if created:
            shutil.rmtree(ws.path, ignore_errors=True)
        else:
            shutil.rmtree(incoming, ignore_errors=True)
        raise
    on_progress(f"Extracted {fetched.file_count} files into {ws.repo_dir}")
    if fetched.skipped:
        on_progress(
            f"Skipped {len(fetched.skipped)} entries that can't be stored safely here "
            "(symlinks or file names this system doesn't allow)"
        )

    meta = WorkspaceMeta(
        name=fetched.name,
        source_type=fetched.source_type,
        reference=fetched.reference,
        file_count=fetched.file_count,
    )
    ws.save_meta(meta)

    index_error: str | None = None
    if index:
        on_progress("Indexing source files")
        try:
            chunk_count = (indexer or build_index)(ws, embedder or get_embedder(settings))
        except EmbeddingUnavailableError as exc:
            index_error = str(exc)
        else:
            meta = meta.model_copy(update={"indexed": True, "chunk_count": chunk_count})
            ws.save_meta(meta)
            on_progress(f"Indexed {chunk_count} chunks")
    return ExhumeResult(
        workspace=ws.path, meta=meta, index_error=index_error, skipped=fetched.skipped
    )


def _check_workspace_name(name: str, reference: str) -> None:
    # Sources should already guarantee this; check again because the name becomes a path.
    if name in ("", ".", "..") or Path(name).name != name or any(c in name for c in "\\/:"):
        raise InvalidReferenceError(
            f"Can't make a workspace folder name from {reference.strip()!r}."
        )


def _prepare_workspace(ws: Workspace, force: bool) -> bool:
    """Make sure the workspace folder can be used. Returns True if this call created it."""
    path = ws.path
    if not path.exists():
        path.mkdir(parents=True)
        return True
    if not path.is_dir():
        raise WorkspaceExistsError(f"{path} already exists and is not a folder.")
    if not any(path.iterdir()):
        return False
    if not force:
        raise WorkspaceExistsError(
            f"Workspace {path} already exists. Use --force to replace it, "
            "or --dest to choose another folder."
        )
    if not ws.exists():
        raise WorkspaceExistsError(
            f"{path} is not empty and isn't a Necromancer workspace (no {META_FILENAME}). "
            "Refusing to replace it, even with --force. Choose another --dest."
        )
    return False
