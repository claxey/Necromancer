from datetime import UTC, datetime

from necromancer.core.workspace import Workspace, WorkspaceMeta


def test_paths(tmp_path):
    ws = Workspace(tmp_path / "owner__repo")
    assert ws.repo_dir == tmp_path / "owner__repo" / "repo"
    assert ws.index_dir == tmp_path / "owner__repo" / "index"
    assert ws.meta_path == tmp_path / "owner__repo" / "necromancer.json"
    assert ws.report_path == tmp_path / "owner__repo" / "AUTOPSY.md"


def test_meta_round_trip(tmp_path):
    ws = Workspace(tmp_path / "ws")
    assert not ws.exists()
    meta = WorkspaceMeta(
        name="owner/repo",
        source_type="github",
        reference="https://github.com/owner/repo",
        fetched_at=datetime(2025, 10, 31, 23, 59, tzinfo=UTC),
        file_count=12,
        indexed=True,
        chunk_count=40,
    )
    ws.save_meta(meta)
    assert ws.exists()
    assert ws.load_meta() == meta


def test_meta_defaults():
    meta = WorkspaceMeta(name="a/b", source_type="github", reference="x")
    assert meta.indexed is False
    assert meta.chunk_count == 0
    assert meta.fetched_at.tzinfo is not None
