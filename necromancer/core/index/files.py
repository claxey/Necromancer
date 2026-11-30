"""Choose which files in a repository are worth indexing and analyzing."""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "venv",
        ".venv",
        "env",
        "__pycache__",
        "dist",
        "build",
        ".tox",
        ".eggs",
    }
)
MAX_FILE_BYTES = 1_000_000
BINARY_SNIFF_BYTES = 8192


@dataclass(frozen=True)
class SourceFile:
    path: str  # relative to the root, forward slashes
    text: str


def decode_text(data: bytes) -> str | None:
    """Text for `data`, or None if it looks binary.

    Tries UTF-8 first, then latin-1, because old code is often latin-1.
    """
    if b"\x00" in data[:BINARY_SNIFF_BYTES]:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def iter_source_files(root: Path, max_bytes: int = MAX_FILE_BYTES) -> Iterator[SourceFile]:
    """Text files under `root`, in a stable order.

    Skips the folders in SKIP_DIRS, symlinks, files larger than `max_bytes`, and
    binary files.
    """
    root = Path(root)
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        base = Path(current)
        for name in sorted(files):
            path = base / name
            if path.is_symlink():
                continue
            try:
                if path.stat().st_size > max_bytes:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            text = decode_text(data)
            if text is None:
                continue
            yield SourceFile(path=path.relative_to(root).as_posix(), text=text)
