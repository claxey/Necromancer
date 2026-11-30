import os

import pytest

from necromancer.core.index import chunk_file, iter_source_files
from necromancer.core.index.files import decode_text
from tests.helpers import FIXTURE_DIR, fixture_files


def write(root, rel, data: bytes | str = "x = 1\n"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode("utf-8")
    path.write_bytes(data)
    return path


# ---------- iter_source_files ----------


def test_fixture_files_are_all_text():
    found = [f.path for f in iter_source_files(FIXTURE_DIR)]
    assert sorted(found) == sorted(p.as_posix() for p in fixture_files())
    assert all("\\" not in p for p in found)


def test_skips_non_source_folders_at_any_depth(tmp_path):
    write(tmp_path, "src/app.py")
    for skipped in [
        ".git/config",
        "node_modules/left-pad/index.js",
        "venv/lib/site.py",
        ".venv/lib/site.py",
        "env/lib/site.py",
        "src/__pycache__/app.cpython-27.pyc",
        "dist/pkg.js",
        "build/lib/app.py",
        ".tox/py27/x.py",
        ".eggs/x.py",
        "web/node_modules/x/index.js",
    ]:
        write(tmp_path, skipped)
    assert [f.path for f in iter_source_files(tmp_path)] == ["src/app.py"]


def test_folder_names_only_match_exactly(tmp_path):
    write(tmp_path, "builder/make.py")
    write(tmp_path, "environment/settings.py")
    assert [f.path for f in iter_source_files(tmp_path)] == [
        "builder/make.py",
        "environment/settings.py",
    ]


def test_skips_large_and_binary_files(tmp_path):
    write(tmp_path, "small.py", "a = 1\n")
    write(tmp_path, "big.py", "a = 1\n" * 100)
    write(tmp_path, "logo.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    assert [f.path for f in iter_source_files(tmp_path, max_bytes=50)] == ["small.py"]


def test_stable_sorted_order(tmp_path):
    for rel in ["b.py", "a.py", "pkg/z.py", "pkg/a.py", "c/x.py"]:
        write(tmp_path, rel)
    assert [f.path for f in iter_source_files(tmp_path)] == [
        "a.py",
        "b.py",
        "c/x.py",
        "pkg/a.py",
        "pkg/z.py",
    ]


def test_skips_symlinks(tmp_path):
    target = write(tmp_path, "real.py")
    try:
        os.symlink(target, tmp_path / "link.py")
    except (OSError, NotImplementedError):
        pytest.skip("this system doesn't allow creating symlinks")
    assert [f.path for f in iter_source_files(tmp_path)] == ["real.py"]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"print 'hi'\n", "print 'hi'\n"),
        ("café = 1\n".encode(), "café = 1\n"),
        (b"caf\xe9 = 1\n", "café = 1\n"),  # latin-1, common in old code
        (b"\xef\xbb\xbfx = 1\n", "x = 1\n"),  # UTF-8 byte-order mark removed
        (b"abc\x00def", None),
        (b"", ""),
    ],
)
def test_decode_text(data, expected):
    assert decode_text(data) == expected


# ---------- chunk_file ----------


def numbered(n: int) -> str:
    return "\n".join(f"line {i}" for i in range(1, n + 1)) + "\n"


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (1, [(1, 1)]),
        (60, [(1, 60)]),
        (61, [(1, 60), (51, 61)]),
        (130, [(1, 60), (51, 110), (101, 130)]),
    ],
)
def test_window_boundaries(lines, expected):
    chunks = chunk_file("a.py", numbered(lines))
    assert [(c.start_line, c.end_line) for c in chunks] == expected


def test_chunk_text_ids_and_overlap():
    chunks = chunk_file("pkg/a.py", numbered(70), size=60, overlap=10)
    first, second = chunks
    assert first.id == "pkg/a.py:1"
    assert second.id == "pkg/a.py:51"
    assert first.path == "pkg/a.py"
    assert first.text.splitlines()[0] == "line 1"
    assert first.text.splitlines()[-1] == "line 60"
    assert second.text.splitlines()[:10] == first.text.splitlines()[-10:]
    assert second.text.splitlines()[-1] == "line 70"


def test_no_overlap():
    chunks = chunk_file("a.py", numbered(5), size=2, overlap=0)
    assert [(c.start_line, c.end_line) for c in chunks] == [(1, 2), (3, 4), (5, 5)]


@pytest.mark.parametrize("text", ["", "\n", "   \n\t\n  "])
def test_empty_or_blank_files_give_no_chunks(text):
    assert chunk_file("a.py", text) == []


def test_blank_windows_are_dropped():
    text = "a = 1\n" + "\n" * 10 + "b = 2\n"
    chunks = chunk_file("a.py", text, size=3, overlap=0)
    assert [c.text.strip() for c in chunks] == ["a = 1", "b = 2"]


def test_embedding_text_includes_path():
    (chunk,) = chunk_file("graveyard/report.py", "def render(): pass\n")
    assert chunk.embedding_text() == "graveyard/report.py\ndef render(): pass"


@pytest.mark.parametrize(("size", "overlap"), [(0, 0), (10, 10), (10, 11), (10, -1)])
def test_invalid_parameters(size, overlap):
    with pytest.raises(ValueError):
        chunk_file("a.py", "x\n", size=size, overlap=overlap)
