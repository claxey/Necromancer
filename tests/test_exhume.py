from pathlib import Path

import pytest

from necromancer.core.config import Settings
from necromancer.core.errors import (
    EmbeddingUnavailableError,
    InvalidReferenceError,
    NetworkError,
    SourceNotFoundError,
    UnsafeArchiveError,
    WorkspaceExistsError,
)
from necromancer.core.exhume import INCOMING_DIRNAME, exhume
from necromancer.core.index import is_indexed, query_index
from necromancer.core.llm import FakeEmbedder
from necromancer.core.sources import FetchResult, GitHubSource, SkippedEntry, Source
from necromancer.core.workspace import Workspace
from tests.helpers import FIXTURE_DIR, fixture_files

URL = "https://github.com/ghost/graveyard"


@pytest.fixture(autouse=True)
def fake_default_embedder(monkeypatch):
    """Exhume indexes by default; use the fake embedder instead of the real model."""
    monkeypatch.setattr("necromancer.core.exhume.get_embedder", lambda settings: FakeEmbedder())


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(workspaces_dir=tmp_path / "workspaces")


@pytest.fixture
def github(fixture_zip) -> GitHubSource:
    """GitHubSource that serves the fixture repo instead of downloading."""
    return GitHubSource(download=lambda url: fixture_zip)


class RecordingIndexer:
    def __init__(self, chunks: int = 7, error: Exception | None = None):
        self.chunks = chunks
        self.error = error
        self.calls: list[tuple[Path, object]] = []

    def __call__(self, ws: Workspace, embedder) -> int:
        assert ws.repo_dir.is_dir()  # files are in place before indexing
        self.calls.append((ws.path, embedder))
        if self.error:
            raise self.error
        return self.chunks


class BrokenSource(Source):
    """Writes some files, then fails, to check cleanup."""

    source_type = "broken"
    example = "broken:<x>"

    def __init__(self, error: Exception | None = None, name: str = "broken"):
        self.error = error or NetworkError("connection reset")
        self.name = name

    @classmethod
    def can_handle(cls, reference: str) -> bool:
        return reference.startswith("broken:")

    def workspace_name(self, reference: str) -> str:
        return self.name

    def fetch(self, reference: str, dest: Path) -> FetchResult:
        dest.mkdir(parents=True)
        (dest / "partial.py").write_text("x = 1\n", encoding="utf-8")
        raise self.error


# ---------- success ----------


def test_default_workspace_layout_and_metadata(settings, github):
    messages: list[str] = []
    result = exhume(URL, settings=settings, source=github, on_progress=messages.append)

    ws_path = settings.workspaces_dir / "ghost__graveyard"
    assert result.workspace == ws_path
    ws = Workspace(ws_path)
    for rel in fixture_files():
        assert (ws.repo_dir / rel).read_bytes() == (FIXTURE_DIR / rel).read_bytes()
    assert not (ws_path / INCOMING_DIRNAME).exists()

    meta = ws.load_meta()
    assert meta == result.meta
    assert meta.name == "ghost/graveyard"
    assert meta.source_type == "github"
    assert meta.reference == URL
    assert meta.file_count == len(fixture_files())
    assert meta.indexed is True
    assert meta.chunk_count > 0
    assert result.index_error is None
    assert result.skipped == []
    assert messages[0] == f"Downloading {URL}"
    assert messages[1].startswith(f"Extracted {len(fixture_files())} files")
    assert messages[2:] == ["Indexing source files", f"Indexed {meta.chunk_count} chunks"]


def test_dest_override(tmp_path, settings, github):
    dest = tmp_path / "elsewhere" / "grave"
    result = exhume(URL, dest, settings=settings, source=github)
    assert result.workspace == dest
    assert (dest / "repo" / "README.md").is_file()
    assert not settings.workspaces_dir.exists()


def test_existing_empty_folder_is_used(tmp_path, settings, github):
    dest = tmp_path / "empty"
    dest.mkdir()
    exhume(URL, dest, settings=settings, source=github)
    assert (dest / "necromancer.json").is_file()


def test_resolves_source_from_registry(settings, monkeypatch, fixture_zip):
    # With no injected source, exhume picks GitHubSource from the registry.
    monkeypatch.setattr(
        "necromancer.core.sources.github.http_download", lambda url: fixture_zip
    )
    result = exhume(URL, settings=settings)
    assert result.meta.source_type == "github"


# ---------- validation before touching the disk ----------


@pytest.mark.parametrize(
    "bad", ["https://github.com/ghost", "https://gitlab.com/a/b", "not a url", ""]
)
def test_invalid_reference_creates_nothing(settings, bad):
    with pytest.raises(InvalidReferenceError):
        exhume(bad, settings=settings)
    assert not settings.workspaces_dir.exists()


@pytest.mark.parametrize("name", ["..", ".", "", "a/b", "a\\b", "C:x"])
def test_unsafe_workspace_name_rejected(settings, name):
    with pytest.raises(InvalidReferenceError, match="workspace folder name"):
        exhume("broken:x", settings=settings, source=BrokenSource(name=name))
    assert not settings.workspaces_dir.exists()


# ---------- existing workspaces and --force ----------


def test_refuses_non_empty_workspace_without_force(settings, github):
    exhume(URL, settings=settings, source=github)
    ws = Workspace(settings.workspaces_dir / "ghost__graveyard")
    marker = ws.repo_dir / "README.md"
    before = marker.read_bytes()
    with pytest.raises(WorkspaceExistsError, match="--force"):
        exhume(URL, settings=settings, source=github)
    assert marker.read_bytes() == before


def test_force_replaces_repo_and_index(settings, github):
    exhume(URL, settings=settings, source=github)
    ws = Workspace(settings.workspaces_dir / "ghost__graveyard")
    (ws.repo_dir / "stale.py").write_text("old\n", encoding="utf-8")
    (ws.index_dir / "old.bin").write_bytes(b"old")

    # Rebuilding in the same process also checks that the first build released its
    # files: on Windows, an open Chroma client would block deleting the index folder.
    result = exhume(URL, settings=settings, source=github, force=True)
    assert not (ws.repo_dir / "stale.py").exists()
    assert (ws.repo_dir / "README.md").is_file()
    assert not (ws.index_dir / "old.bin").exists()
    assert is_indexed(ws)
    assert result.meta.file_count == len(fixture_files())


def test_force_without_index_removes_old_index(settings, github):
    exhume(URL, settings=settings, source=github)
    ws = Workspace(settings.workspaces_dir / "ghost__graveyard")
    result = exhume(URL, settings=settings, source=github, force=True, index=False)
    assert not ws.index_dir.exists()
    assert result.meta.indexed is False
    assert not is_indexed(ws)


def test_force_keeps_old_copy_if_download_fails(settings, github):
    exhume(URL, settings=settings, source=github)
    ws = Workspace(settings.workspaces_dir / "ghost__graveyard")
    failing = GitHubSource(download=lambda url: (_ for _ in ()).throw(NetworkError("down")))
    with pytest.raises(NetworkError):
        exhume(URL, settings=settings, source=failing, force=True)
    assert (ws.repo_dir / "README.md").is_file()
    assert ws.exists()
    assert not (ws.path / INCOMING_DIRNAME).exists()


def test_force_refuses_folder_that_is_not_a_workspace(tmp_path, settings, github):
    dest = tmp_path / "my_documents"
    dest.mkdir()
    (dest / "repo").mkdir()
    (dest / "repo" / "thesis.docx").write_bytes(b"precious")
    with pytest.raises(WorkspaceExistsError, match="isn't a Necromancer workspace"):
        exhume(URL, dest, settings=settings, source=github, force=True)
    assert (dest / "repo" / "thesis.docx").read_bytes() == b"precious"


def test_dest_is_a_file(tmp_path, settings, github):
    dest = tmp_path / "file.txt"
    dest.write_text("x", encoding="utf-8")
    with pytest.raises(WorkspaceExistsError, match="not a folder"):
        exhume(URL, dest, settings=settings, source=github)


def test_leftover_incoming_folder_is_cleared(tmp_path, settings, github):
    dest = tmp_path / "ws"
    exhume(URL, dest, settings=settings, source=github)
    (dest / INCOMING_DIRNAME).mkdir()
    (dest / INCOMING_DIRNAME / "junk.txt").write_text("junk", encoding="utf-8")
    exhume(URL, dest, settings=settings, source=github, force=True)
    assert not (dest / INCOMING_DIRNAME).exists()
    assert not (dest / "repo" / "junk.txt").exists()


# ---------- cleanup on failure ----------


@pytest.mark.parametrize(
    "error",
    [NetworkError("reset"), SourceNotFoundError("gone"), UnsafeArchiveError("bad entry")],
)
def test_failed_fetch_removes_new_workspace(settings, error):
    with pytest.raises(type(error)):
        exhume("broken:x", settings=settings, source=BrokenSource(error))
    assert not (settings.workspaces_dir / "broken").exists()


def test_failed_fetch_keeps_pre_existing_empty_folder(tmp_path, settings):
    dest = tmp_path / "mine"
    dest.mkdir()
    with pytest.raises(NetworkError):
        exhume("broken:x", dest, settings=settings, source=BrokenSource())
    assert dest.is_dir()
    assert list(dest.iterdir()) == []


def test_unsafe_archive_removes_workspace(settings):
    source = GitHubSource(download=lambda url: b"not a zip")
    with pytest.raises(UnsafeArchiveError):
        exhume(URL, settings=settings, source=source)
    assert not (settings.workspaces_dir / "ghost__graveyard").exists()


# ---------- indexing hook ----------


def test_indexer_runs_and_updates_metadata(settings, github, fake_embedder):
    indexer = RecordingIndexer(chunks=42)
    messages: list[str] = []
    result = exhume(
        URL,
        settings=settings,
        source=github,
        embedder=fake_embedder,
        indexer=indexer,
        on_progress=messages.append,
    )
    assert indexer.calls == [(result.workspace, fake_embedder)]
    assert result.meta.indexed is True
    assert result.meta.chunk_count == 42
    assert Workspace(result.workspace).load_meta().chunk_count == 42
    assert "Indexing source files" in messages


def test_index_false_skips_indexer(settings, github, fake_embedder):
    indexer = RecordingIndexer()
    result = exhume(URL, settings=settings, source=github, index=False, indexer=indexer)
    assert indexer.calls == []
    assert result.meta.indexed is False


def test_embedding_failure_keeps_files(settings, github, fake_embedder):
    indexer = RecordingIndexer(error=EmbeddingUnavailableError("model download failed"))
    result = exhume(
        URL, settings=settings, source=github, embedder=fake_embedder, indexer=indexer
    )
    assert result.index_error == "model download failed"
    assert result.meta.indexed is False
    ws = Workspace(result.workspace)
    assert ws.load_meta().indexed is False
    assert (ws.repo_dir / "README.md").is_file()


def test_full_exhume_builds_a_queryable_index(settings, github, fake_embedder):
    result = exhume(URL, settings=settings, source=github, embedder=fake_embedder)
    ws = Workspace(result.workspace)
    assert is_indexed(ws)
    hits = query_index(ws, fake_embedder, "render html table rows from csv", k=3)
    assert hits[0].path == "graveyard/report.py"
    assert len(query_index(ws, fake_embedder, "x", k=10_000)) == result.meta.chunk_count


def test_real_indexer_embedding_failure_keeps_files(settings, github, failing_embedder):
    messages: list[str] = []
    result = exhume(
        URL, settings=settings, source=github, embedder=failing_embedder,
        on_progress=messages.append,
    )
    assert result.index_error == "Fake embedder is set to fail."
    ws = Workspace(result.workspace)
    assert ws.load_meta().indexed is False
    assert not is_indexed(ws)
    assert (ws.repo_dir / "README.md").is_file()
    assert not any(m.startswith("Indexed ") for m in messages)


def test_skipped_entries_are_reported(settings):
    class SkippingSource(BrokenSource):
        def fetch(self, reference, dest):
            dest.mkdir(parents=True)
            (dest / "ok.py").write_text("x = 1\n", encoding="utf-8")
            return FetchResult(
                source_type="broken",
                reference=reference,
                name="broken",
                file_count=1,
                skipped=[SkippedEntry(path="notes.txt:hidden", reason="bad name")],
            )

    messages: list[str] = []
    result = exhume(
        "broken:x", settings=settings, source=SkippingSource(), on_progress=messages.append
    )
    assert result.skipped == [SkippedEntry(path="notes.txt:hidden", reason="bad name")]
    assert any(m.startswith("Skipped 1 entries") for m in messages)


def test_exhume_needs_no_groq_key(settings, github, fake_embedder):
    assert settings.groq_api_key is None
    result = exhume(
        URL, settings=settings, source=github, embedder=fake_embedder, indexer=RecordingIndexer()
    )
    assert result.meta.indexed is True
