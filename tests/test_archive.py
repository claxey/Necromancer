import io
import os
import stat
import zipfile

import pytest

from necromancer.core.errors import UnsafeArchiveError
from necromancer.core.sources.archive import safe_extract, windows_name_problem
from tests.helpers import FIXTURE_DIR, fixture_files

on_windows = os.name == "nt"


def make_zip(entries: dict[str, bytes | None], symlinks: dict[str, str] | None = None) -> bytes:
    """Build a zip. A value of None makes a directory entry."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in entries.items():
            if content is None:
                zf.writestr(name if name.endswith("/") else name + "/", "")
            else:
                zf.writestr(name, content)
        for name, target in (symlinks or {}).items():
            info = zipfile.ZipInfo(name)
            info.create_system = 3  # Unix, so the mode bits are meaningful
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, target)
    return buf.getvalue()


def test_extracts_fixture_and_strips_top_folder(tmp_path, fixture_zip):
    dest = tmp_path / "repo"
    result = safe_extract(fixture_zip, dest)
    assert result.file_count == len(fixture_files())
    assert result.skipped == []
    for rel in fixture_files():
        assert (dest / rel).read_bytes() == (FIXTURE_DIR / rel).read_bytes()
    assert not (dest / "dead_repo-abc123").exists()


def test_keeps_layout_when_there_is_no_single_top_folder(tmp_path):
    data = make_zip({"a.py": b"x", "pkg/b.py": b"y"})
    assert safe_extract(data, tmp_path / "out").file_count == 2
    assert (tmp_path / "out" / "a.py").read_bytes() == b"x"
    assert (tmp_path / "out" / "pkg" / "b.py").read_bytes() == b"y"


def test_single_file_at_root_is_not_stripped(tmp_path):
    assert safe_extract(make_zip({"README": b"hi"}), tmp_path / "out").file_count == 1
    assert (tmp_path / "out" / "README").read_bytes() == b"hi"


def test_empty_directories_are_created(tmp_path):
    data = make_zip({"top/": None, "top/empty/": None, "top/a.txt": b"a"})
    assert safe_extract(data, tmp_path / "out").file_count == 1
    assert (tmp_path / "out" / "empty").is_dir()


@pytest.mark.parametrize(
    "bad_name",
    [
        "../evil.txt",
        "top/../../evil.txt",
        "top/..\\..\\evil.txt",
        "/etc/passwd",
        "\\windows\\evil.txt",
    ],
)
@pytest.mark.parametrize("windows", [True, False])
def test_unsafe_entries_rejected_and_nothing_written(tmp_path, bad_name, windows):
    data = make_zip({"top/ok.txt": b"ok", bad_name: b"evil"})
    dest = tmp_path / "out"
    with pytest.raises(UnsafeArchiveError):
        safe_extract(data, dest, windows=windows)
    assert not dest.exists()
    assert not (tmp_path / "evil.txt").exists()


# ---------- file names Windows can't store ----------


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("top/notes.txt:hidden", "character"),  # alternate data stream
        ("top/D:evil.txt", "character"),  # another drive
        ("top/C:evil.txt", "character"),
        ("top/what?.txt", "character"),
        ("top/a<b>.txt", "character"),
        ('top/say"hi".txt', "character"),
        ("top/tab\there.txt", "character"),
        ("top/trailing.", "space or dot"),
        ("top/trailing ", "space or dot"),
        ("top/CON", "device"),
        ("top/con.txt", "device"),
        ("top/sub/LPT1.log", "device"),
        ("top/nul/inside.txt", "device"),
    ],
)
def test_windows_skips_names_it_cannot_store(tmp_path, name, reason):
    data = make_zip({"top/ok.txt": b"ok", name: b"x"})
    dest = tmp_path / "out"
    result = safe_extract(data, dest, windows=True)
    assert result.file_count == 1
    assert (dest / "ok.txt").read_bytes() == b"ok"
    assert len(result.skipped) == 1
    assert reason in result.skipped[0].reason
    assert sorted(p.name for p in dest.rglob("*")) == ["ok.txt"]


def test_windows_skips_absolute_drive_path_at_top_level(tmp_path):
    # Two top-level entries, so nothing is stripped.
    data = make_zip({"ok.txt": b"ok", "C:/Windows/evil.txt": b"evil"})
    dest = tmp_path / "out"
    result = safe_extract(data, dest, windows=True)
    assert result.file_count == 1
    assert [s.path for s in result.skipped] == ["C:/Windows/evil.txt"]
    assert sorted(p.name for p in dest.rglob("*")) == ["ok.txt"]


@pytest.mark.parametrize(
    "name", ["console.py", "connect.txt", "nullable.py", "COM10.txt", "a.b.c", "v1.2"]
)
def test_windows_allows_lookalike_names(name):
    assert windows_name_problem([name]) is None


@pytest.mark.skipif(on_windows, reason="colons are legal file-name characters only on POSIX")
def test_posix_keeps_names_with_colons(tmp_path):
    data = make_zip({"top/ok.txt": b"ok", "top/D:evil.txt": b"fine here"})
    result = safe_extract(data, tmp_path / "out", windows=False)
    assert result.file_count == 2
    assert (tmp_path / "out" / "D:evil.txt").read_bytes() == b"fine here"


@pytest.mark.skipif(not on_windows, reason="drive-relative paths only exist on Windows")
def test_containment_check_catches_drive_escape_without_name_rules(tmp_path):
    # With the Windows name rules switched off, the resolve-inside-dest check alone
    # must still stop "D:evil.txt" from landing on another drive.
    other_drive = "Z" if str(tmp_path)[0].upper() != "Z" else "Y"
    data = make_zip({f"top/{other_drive}:evil.txt": b"evil", "top/ok.txt": b"ok"})
    with pytest.raises(UnsafeArchiveError, match="outside the workspace"):
        safe_extract(data, tmp_path / "out", windows=False)
    assert not (tmp_path / "out").exists()


# ---------- symlinks, size limits, bad input ----------


@pytest.mark.parametrize("windows", [True, False])
def test_symlinks_are_skipped_and_reported(tmp_path, windows):
    data = make_zip({"top/real.txt": b"real"}, symlinks={"top/link": "/etc/passwd"})
    dest = tmp_path / "out"
    result = safe_extract(data, dest, windows=windows)
    assert result.file_count == 1
    assert [(s.path, s.reason) for s in result.skipped] == [("link", "symbolic link")]
    assert not (dest / "link").exists()
    assert (dest / "real.txt").read_bytes() == b"real"


def test_declared_size_limit(tmp_path):
    data = make_zip({"top/big.bin": b"x" * 100})
    with pytest.raises(UnsafeArchiveError, match="Refusing to extract"):
        safe_extract(data, tmp_path / "out", max_total_bytes=10)
    assert not (tmp_path / "out").exists()


def test_total_size_limit_across_files(tmp_path):
    data = make_zip({"top/a.bin": b"x" * 50, "top/b.bin": b"y" * 50})
    with pytest.raises(UnsafeArchiveError, match="Refusing to extract"):
        safe_extract(data, tmp_path / "out", max_total_bytes=60)
    assert not (tmp_path / "out").exists()


def test_not_a_zip(tmp_path):
    with pytest.raises(UnsafeArchiveError, match="not a valid zip"):
        safe_extract(b"<html>rate limited</html>", tmp_path / "out")
    assert not (tmp_path / "out").exists()
