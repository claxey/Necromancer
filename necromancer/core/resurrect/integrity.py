"""Detect test weakening between the original tree and the working copy.

Everything here is lexical. Test files are scanned with regular expressions
over text whose string contents and comments have been blanked, never with
`ast.parse`, because Python 2 test files that do not parse are exactly the
files a resurrection must check. Pytest configuration files are read with the
standard library's INI and TOML parsers.

The checker only reports losses: a missing test file, a removed test name or
class, fewer assertions, a new skip or expected-failure marker, or a pytest
setting that now deselects tests. Added tests and assertions are allowed, and
the rule-based fixes never change any of the scanned properties.
"""

import configparser
import re
import shlex
import tomllib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, ClassVar

from pydantic import BaseModel

from necromancer.core.resurrect.discovery import is_test_file

# Requirement 11.4's marker strings, each with the pattern that finds it.
# `\b` after a name keeps `pytest.mark.skip` from matching `pytest.mark.skipif`.
SKIP_MARKERS: dict[str, re.Pattern[str]] = {
    "pytest.mark.skip": re.compile(r"\bpytest\.mark\.skip\b"),
    "pytest.mark.skipif": re.compile(r"\bpytest\.mark\.skipif\b"),
    "pytest.mark.xfail": re.compile(r"\bpytest\.mark\.xfail\b"),
    "pytest.skip(...)": re.compile(r"\bpytest\.skip\s*\("),
    "pytest.importorskip(...)": re.compile(r"\bpytest\.importorskip\s*\("),
    "pytest.xfail(...)": re.compile(r"\bpytest\.xfail\s*\("),
    "unittest.skip": re.compile(r"\bunittest\.skip\b"),
    "unittest.skipIf": re.compile(r"\bunittest\.skipIf\b"),
    "unittest.skipUnless": re.compile(r"\bunittest\.skipUnless\b"),
    "unittest.expectedFailure": re.compile(r"\bunittest\.expectedFailure\b"),
}

PYTEST_CONFIG_NAMES = frozenset({"pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml"})
_INI_SECTIONS = ("pytest", "tool:pytest")

_DEF = re.compile(r"^\s*(?:async\s+)?def\s+(\w+)\s*\(")
_CLASS = re.compile(r"^\s*class\s+(\w+)\s*(?:\((?P<bases>.*)\))?\s*:")
# `assert x` and `assert(x)`, but not `self.assert...` or a name like `assert_x`.
_ASSERT_STATEMENT = re.compile(r"(?<![\w.])assert\b")
# `self.assertEqual(`, `self.assert_(`, `self.fail(`, and the Python 2 aliases
# `failIf...(` and `failUnless...(`.
_ASSERT_CALL = re.compile(r"\.(?:assert\w*|fail(?:If\w*|Unless\w*)?)\s*\(")

# conftest.py: changes to these lists, and new definitions or calls of these
# hooks, can drop tests from collection.
_COLLECT_IGNORE = re.compile(
    r"\bcollect_ignore(?:_glob)?\b\s*(?:\+?=|\.\s*(?:append|extend|insert)\b)"
)
_COLLECTION_HOOK = re.compile(
    r"\bpytest_(?:ignore_collect|collection_modifyitems|collect_file|pycollect_makeitem"
    r"|runtest_setup|deselected)\b"
)

# addopts options that select fewer tests or stop the run early. Value-taking
# options also compare their value, so a changed `-k` expression is caught.
_ADDOPTS_WITH_VALUE = frozenset({"-k", "-m", "--deselect", "--ignore", "--ignore-glob",
                                 "--maxfail"})
_ADDOPTS_FLAGS = frozenset({"-x", "--exitfirst", "--lf", "--last-failed", "--sw",
                            "--stepwise", "--sw-skip", "--stepwise-skip", "--co",
                            "--collect-only"})
# Short options that take a value; in a cluster like `-qx`, letters after one
# of these belong to its value, not to other flags.
_SHORT_WITH_VALUE = frozenset("kmpcorWn")
# Settings whose patterns narrow collection when set or when a pattern is lost.
_NARROWING_KEYS = ("testpaths", "python_files", "python_classes", "python_functions")
_TRUE = frozenset({"true", "1", "yes", "on"})


class TestFileSnapshot(BaseModel):
    """What a test file contains, as far as integrity is concerned."""

    __test__: ClassVar[bool] = False  # not a pytest test class

    test_names: set[str]  # `def test*` names, qualified by enclosing scopes
    class_names: set[str]  # `Test*` classes and classes based on `TestCase`
    assertion_count: int
    skip_markers: list[str]  # one entry per marker occurrence, sorted


# --- lexical helpers --------------------------------------------------------


def _blank_strings_and_comments(text: str) -> list[str]:
    """One line per source line, with string contents and comments as spaces.

    Triple-quoted strings are tracked across lines. Line lengths are kept.
    """
    cleaned: list[str] = []
    in_triple: str | None = None
    for line in text.splitlines():
        out: list[str] = []
        i, n = 0, len(line)
        in_str: str | None = None
        while i < n:
            if in_triple is not None:
                if line.startswith(in_triple, i):
                    out.append("   ")
                    i += 3
                    in_triple = None
                elif line[i] == "\\":
                    out.append("  ")
                    i += 2
                else:
                    out.append(" ")
                    i += 1
                continue
            ch = line[i]
            if in_str is not None:
                if ch == "\\":
                    out.append("  ")
                    i += 2
                    continue
                out.append(" ")
                i += 1
                if ch == in_str:
                    in_str = None
                continue
            if ch == "#":
                break
            if line.startswith(('"""', "'''"), i):
                in_triple = line[i : i + 3]
                out.append("   ")
                i += 3
                continue
            if ch in ("'", '"'):
                in_str = ch
                out.append(" ")
                i += 1
                continue
            out.append(ch)
            i += 1
        cleaned.append("".join(out))
    return cleaned


@dataclass(frozen=True)
class _LogicalLine:
    indent: int
    code: str  # physical lines joined, strings and comments blanked
    raw: str  # the same physical lines, unchanged


def _logical_lines(text: str) -> Iterator[_LogicalLine]:
    """Join lines continued by open brackets or a trailing backslash.

    Lines that are blank after cleaning (comments, docstring bodies) are skipped.
    """
    raw_lines = text.splitlines()
    clean_lines = _blank_strings_and_comments(text)
    depth = 0
    code_parts: list[str] = []
    raw_parts: list[str] = []
    indent = 0
    for raw, code in zip(raw_lines, clean_lines, strict=True):
        if not code_parts:
            if not code.strip():
                continue
            expanded = code.expandtabs(8)
            indent = len(expanded) - len(expanded.lstrip())
        code_parts.append(code)
        raw_parts.append(raw)
        for ch in code:
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth = max(0, depth - 1)
        if depth == 0 and not code.rstrip().endswith("\\"):
            yield _LogicalLine(indent, " ".join(code_parts), "\n".join(raw_parts))
            code_parts, raw_parts = [], []
    if code_parts:
        yield _LogicalLine(indent, " ".join(code_parts), "\n".join(raw_parts))


def snapshot_test_file(text: str) -> TestFileSnapshot:
    """Scan a test file's text for its tests, classes, assertions, and markers."""
    test_names: set[str] = set()
    class_names: set[str] = set()
    scopes: list[tuple[int, str]] = []  # (indent, name) of enclosing defs and classes
    for line in _logical_lines(text):
        while scopes and scopes[-1][0] >= line.indent:
            scopes.pop()
        prefix = "".join(f"{name}." for _, name in scopes)
        if match := _CLASS.match(line.code):
            name = match.group(1)
            bases = match.group("bases") or ""
            if name.startswith("Test") or re.search(r"\bTestCase\b", bases):
                class_names.add(prefix + name)
            scopes.append((line.indent, name))
        elif match := _DEF.match(line.code):
            name = match.group(1)
            if name.startswith("test"):
                test_names.add(prefix + name)
            scopes.append((line.indent, name))

    code = "\n".join(_blank_strings_and_comments(text))
    assertion_count = len(_ASSERT_STATEMENT.findall(code)) + len(_ASSERT_CALL.findall(code))
    # Markers are matched in the raw text, strings and comments included: a false
    # positive only reverts an attempt, which is the safe direction.
    markers = [label for label, pattern in SKIP_MARKERS.items() for _ in pattern.finditer(text)]
    return TestFileSnapshot(
        test_names=test_names,
        class_names=class_names,
        assertion_count=assertion_count,
        skip_markers=sorted(markers),
    )


# --- pytest configuration ---------------------------------------------------


def _basename(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1].casefold()


def is_pytest_config_file(path: str) -> bool:
    """True if `path` names a file whose pytest settings the checker compares.

    These are `pytest.ini`, `tox.ini`, `setup.cfg`, and `pyproject.toml`. The
    `conftest.py` files are test files and are checked through `is_test_file`.
    """
    return _basename(path) in PYTEST_CONFIG_NAMES


def _split_value(value: Any, *, shell: bool) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, bool):
        return [str(value).lower()]
    text = str(value)
    if shell:
        try:
            return shlex.split(text)
        except ValueError:
            pass
    return text.split()


def _pytest_settings(path: str, text: str) -> dict[str, list[str]]:
    """The pytest settings in a config file, each split into tokens.

    A file that fails to parse yields no settings: pytest would then fail to
    start, which ends in errors, not in fewer tests.
    """
    raw: dict[str, Any] = {}
    if _basename(path) == "pyproject.toml":
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            return {}
        table = data.get("tool", {}).get("pytest", {})
        if isinstance(table, dict):
            ini_options = table.get("ini_options", {})
            # pytest 9 also reads settings directly from `[tool.pytest]`.
            raw.update({k: v for k, v in table.items() if k != "ini_options"})
            if isinstance(ini_options, dict):
                raw.update(ini_options)
    else:
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            parser.read_string(text)
        except configparser.Error:
            return {}
        for section in _INI_SECTIONS:
            if parser.has_section(section):
                raw.update(parser.items(section))
    return {key: _split_value(value, shell=key == "addopts") for key, value in raw.items()}


def _deselecting_options(tokens: list[str]) -> Counter[str]:
    """The addopts options that drop tests, with their values where they take one."""
    found: Counter[str] = Counter()
    i = 0
    while i < len(tokens):
        token = tokens[i]
        name, sep, inline = token.partition("=")
        if token.startswith("--"):
            if name in _ADDOPTS_WITH_VALUE:
                if sep:
                    found[f"{name} {inline}"] += 1
                elif i + 1 < len(tokens):
                    found[f"{name} {tokens[i + 1]}"] += 1
                    i += 1
                else:
                    found[name] += 1
            elif name in _ADDOPTS_FLAGS:
                found[name] += 1
        elif token.startswith("-") and len(token) > 1:
            for pos, letter in enumerate(token[1:], start=1):
                if letter in ("k", "m"):
                    value = token[pos + 1 :]
                    if not value and i + 1 < len(tokens):
                        value = tokens[i + 1]
                        i += 1
                    found[f"-{letter} {value}".rstrip()] += 1
                    break
                if letter == "x":
                    found["-x"] += 1
                elif letter in _SHORT_WITH_VALUE:
                    break  # the rest of the token is this option's value
        i += 1
    return found


def _is_true(tokens: list[str]) -> bool:
    return len(tokens) == 1 and tokens[0].casefold() in _TRUE


def _config_violations(path: str, before: str, after: str) -> list[str]:
    old = _pytest_settings(path, before)
    new = _pytest_settings(path, after)
    violations: list[str] = []

    added = _deselecting_options(new.get("addopts", [])) - _deselecting_options(
        old.get("addopts", [])
    )
    for option in sorted(added):
        violations.append(f"{path}: pytest `addopts` now deselects tests with `{option}`")

    for key in _NARROWING_KEYS:
        if key not in new:
            continue  # removing the setting only widens collection
        if key not in old:
            violations.append(f"{path}: pytest `{key}` was added, which narrows collection")
        elif lost := set(old[key]) - set(new[key]):
            violations.append(
                f"{path}: pytest `{key}` lost {', '.join(sorted(lost))}, which narrows collection"
            )

    if "norecursedirs" in new:
        extra = set(new["norecursedirs"]) - set(old.get("norecursedirs", []))
        if extra:
            violations.append(
                f"{path}: pytest `norecursedirs` now skips {', '.join(sorted(extra))}"
            )

    if _is_true(old.get("xfail_strict", [])) and not _is_true(new.get("xfail_strict", [])):
        violations.append(f"{path}: pytest `xfail_strict` was turned off")
    return violations


def _conftest_violations(path: str, before: str, after: str) -> list[str]:
    """New `collect_ignore` changes or collection hooks in a conftest.py."""

    def scan(text: str) -> tuple[Counter[str], Counter[str]]:
        ignores: Counter[str] = Counter()
        hooks: Counter[str] = Counter()
        for line in _logical_lines(text):
            if _COLLECT_IGNORE.search(line.code):
                ignores[" ".join(line.raw.split())] += 1
            for match in _COLLECTION_HOOK.finditer(line.code):
                hooks[match.group(0)] += 1
        return ignores, hooks

    old_ignores, old_hooks = scan(before)
    new_ignores, new_hooks = scan(after)
    violations = [
        f"{path}: conftest.py now ignores tests during collection: `{line}`"
        for line in sorted(new_ignores - old_ignores)
    ]
    violations += [
        f"{path}: conftest.py adds `{hook}`, which can drop or skip tests"
        for hook in sorted(new_hooks - old_hooks)
    ]
    return violations


# --- the check --------------------------------------------------------------


def _test_file_violations(path: str, before: str, after: str) -> list[str]:
    old = snapshot_test_file(before)
    new = snapshot_test_file(after)
    violations: list[str] = []
    if lost := old.test_names - new.test_names:
        violations.append(f"{path}: tests removed or renamed: {', '.join(sorted(lost))}")
    if lost := old.class_names - new.class_names:
        violations.append(
            f"{path}: test classes removed or renamed: {', '.join(sorted(lost))}"
        )
    if new.assertion_count < old.assertion_count:
        violations.append(
            f"{path}: assertion count dropped from {old.assertion_count} "
            f"to {new.assertion_count}"
        )
    for marker in sorted(Counter(new.skip_markers) - Counter(old.skip_markers)):
        violations.append(f"{path}: skip or expected-failure marker added: `{marker}`")
    return violations


def check_integrity(original: dict[str, str], working: dict[str, str]) -> list[str]:
    """Compare test files and pytest config between two snapshots of a project.

    `original` and `working` map relative paths (either slash) to file text:
    the test files and pytest config files as they were in `repo/`, and the
    same kinds of files in the staging copy now. Paths that are neither test
    files nor pytest config files are ignored. Returns one description per
    violation, sorted by path; an empty list means no weakening was found.
    """
    before = {path.replace("\\", "/"): text for path, text in original.items()}
    after = {path.replace("\\", "/"): text for path, text in working.items()}
    violations: list[str] = []
    for path in sorted(before.keys() | after.keys()):
        old, new = before.get(path), after.get(path)
        if is_test_file(path):
            if old is not None and new is None:
                violations.append(
                    f"{path}: test file is missing (deleted, renamed, or moved)"
                )
                continue
            if old is not None and new is not None:
                violations += _test_file_violations(path, old, new)
            if _basename(path) == "conftest.py":
                violations += _conftest_violations(path, old or "", new or "")
        elif is_pytest_config_file(path):
            violations += _config_violations(path, old or "", new or "")
    return violations
