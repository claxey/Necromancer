"""Find a project's tests without importing or parsing them.

Everything here is lexical: file names, path components, and regular
expressions over source text. Python 2 test files that `ast.parse` rejects
still count, because they are exactly the files a resurrection has to fix.
"""

import os
import re
from pathlib import Path, PurePath
from typing import Literal

from necromancer.core.index.files import MAX_FILE_BYTES, SKIP_DIRS, decode_text

TEST_DIR_NAMES = frozenset({"test", "tests"})

# `def test...` at any indentation, sync or async.
_TEST_FUNCTION = re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+test\w*[ \t]*\(", re.MULTILINE)
# `class Test...` with or without bases (Python 2 old-style classes have none).
_TEST_CLASS_NAME = re.compile(r"^[ \t]*class[ \t]+Test\w*[ \t]*[(:]", re.MULTILINE)
# Any class whose base list names TestCase, e.g. `unittest.TestCase` or an
# imported `TestCase`. The base list may span lines, so `[^)]*` crosses newlines.
_TEST_CASE_BASE = re.compile(r"^[ \t]*class[ \t]+\w+[ \t]*\([^)]*\bTestCase\b", re.MULTILINE)


def _parts(path: str | PurePath) -> list[str]:
    """Path components, splitting on both separators, case-folded."""
    text = os.fspath(path).replace("\\", "/")
    return [part.casefold() for part in text.split("/") if part not in ("", ".")]


def is_test_file(path: str | PurePath) -> bool:
    """True if `path` names a test file.

    A test file is a `.py` file named `test_*.py`, `*_test.py`, or
    `conftest.py`, or any `.py` file under a folder named `test` or `tests`.
    Pass a path relative to the project root; forward and back slashes are
    both accepted. Matching ignores case, because Windows and macOS file
    systems do, and a protected file must stay protected under any spelling.
    """
    parts = _parts(path)
    if not parts:
        return False
    *folders, name = parts
    if not name.endswith(".py"):
        return False
    if name == "conftest.py" or name.startswith("test_") or name.endswith("_test.py"):
        return True
    return any(folder in TEST_DIR_NAMES for folder in folders)


def _contains_tests(text: str) -> bool:
    return bool(
        _TEST_FUNCTION.search(text)
        or _TEST_CLASS_NAME.search(text)
        or _TEST_CASE_BASE.search(text)
    )


def has_usable_tests(repo_dir: Path) -> bool:
    """True if some test file under `repo_dir` contains a test.

    A test is a `def test...` function, a class named `Test*`, or a class whose
    bases name `TestCase`. Files are scanned as text, never parsed or imported.
    Skips the same folders, symlinks, oversized files, and binary files as the
    indexer.
    """
    root = Path(repo_dir)
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        base = Path(current)
        for name in sorted(files):
            path = base / name
            if not is_test_file(path.relative_to(root)) or path.is_symlink():
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            text = decode_text(data)
            if text is not None and _contains_tests(text):
                return True
    return False


def choose_runner(repo_dir: Path) -> Literal["pytest", "unittest"]:
    """The test runner to use for `repo_dir`.

    Always `"pytest"`: it also collects `unittest.TestCase` classes. The
    argument and the `"unittest"` option are kept as a seam for a future
    fallback.
    """
    return "pytest"
