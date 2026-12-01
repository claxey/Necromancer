"""Bump pinned dependency versions in manifest text. Nothing in the repo is executed.

Each function takes the manifest text, a package name, and a new version, and returns the
text with only the version token after `==` replaced. Names match case- and
separator-insensitively via `canonicalize_name`. A dependency that isn't pinned with `==`
is left alone, so callers detect "nothing to bump" by comparing output to input.

The places searched mirror what `necromancer.core.autopsy.deps` reads, so a bump only ever
touches a dependency the autopsy reported.

`choose_bumps` / `ReleaseSelector` decide the new version for each `outdated` dependency
(see the "compatible release" section at the end of this module).
"""

import ast
import platform
import re
from collections.abc import Iterator
from typing import Literal

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel

# The autopsy's text fallback for Python 2 setup.py, shared so both find the same list.
from necromancer.core.autopsy.deps import setup_install_requires_span
from necromancer.core.autopsy.models import Dependency
from necromancer.core.autopsy.registry import FetchJson, default_fetch_json, registry_url
from necromancer.core.errors import NetworkError

_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
# Optional extras, then `==` (but not `===`), with surrounding spaces kept as-is.
_PIN = r"[ \t]*(?:\[[^\]\n'\"]*\][ \t]*)?==(?!=)[ \t]*"
_VERSION_CHARS = r"[A-Za-z0-9._+!-]+"
# A whole version token; a wildcard pin such as `==1.*` doesn't count as pinned.
_VERSION = rf"{_VERSION_CHARS}(?![A-Za-z0-9._+!*-])"

# A requirement at the start of a requirements.txt line. Comment and option lines
# (`#`, `-r`, `-e`) can't match because a name must start with a letter or digit.
_REQ_LINE = re.compile(
    rf"^(?P<head>[ \t]*(?P<name>{_NAME}){_PIN})(?P<version>{_VERSION})", re.MULTILINE
)
# A requirement at the start of a string's contents (a pyproject array element). Used
# with `.match(text, pos, endpos)`, which anchors at `pos`; a `^` would not match there.
_SPEC = re.compile(rf"(?P<head>[ \t]*(?P<name>{_NAME}){_PIN})(?P<version>{_VERSION})")
# A requirement at the start of a Python string literal, prefix and quotes included.
_PY_LITERAL_SPEC = re.compile(
    rf"^(?P<head>[rRuUbB]{{0,2}}(?:\"\"\"|'''|\"|')[ \t]*(?P<name>{_NAME}){_PIN})"
    rf"(?P<version>{_VERSION})"
)
# A requirement inside any quoted string, for the regex fallback on Python 2 setup.py.
_QUOTED_SPEC = re.compile(
    rf"(?P<head>[\"'][ \t]*(?P<name>{_NAME}){_PIN})(?P<version>{_VERSION})"
)
# A Poetry dependency line: `name = "==1.0"` or `name = { version = "==1.0", ... }`.
_POETRY_LINE = re.compile(
    rf"^(?P<head>[ \t]*(?P<kq>[\"']?)(?P<name>{_NAME})(?P=kq)[ \t]*=[ \t]*"
    rf"(?:\{{[^}}\n]*?\bversion[ \t]*=[ \t]*)?[\"'][ \t]*==(?!=)[ \t]*)"
    rf"(?P<version>{_VERSION})",
    re.MULTILINE,
)

_TOML_HEADER = re.compile(r"^[ \t]*\[\[?([^\]\n]*)\]\]?[ \t]*(?:#.*)?$", re.MULTILINE)
_PROJECT_DEPENDENCIES = re.compile(r"^[ \t]*dependencies[ \t]*=[ \t]*\[", re.MULTILINE)

_NEWLINE = re.compile(r"\r\n|\r|\n")


def _check_version(new_version: str) -> None:
    if not re.fullmatch(_VERSION_CHARS, new_version):
        raise ValueError(f"not a version: {new_version!r}")
    try:
        Version(new_version)
    except InvalidVersion as exc:
        raise ValueError(f"not a version: {new_version!r}") from exc


def _replace_version(match: re.Match[str], target: str, new_version: str) -> str:
    if canonicalize_name(match["name"]) != target:
        return match[0]
    return match["head"] + new_version


def _bump_spans(
    text: str,
    spans: list[tuple[int, int]],
    pattern: re.Pattern[str],
    name: str,
    new_version: str,
) -> str:
    """Apply `pattern` within each (start, end) span of `text`, last span first."""
    _check_version(new_version)
    target = canonicalize_name(name)
    for start, end in sorted(spans, reverse=True):
        segment = pattern.sub(lambda m: _replace_version(m, target, new_version), text[start:end])
        text = text[:start] + segment + text[end:]
    return text


def bump_requirements_txt(text: str, name: str, new_version: str) -> str:
    """Bump `name==<old>` to `name==<new_version>` on every requirements.txt line pinning it."""
    return _bump_spans(text, [(0, len(text))], _REQ_LINE, name, new_version)


# ---------------------------------------------------------------- pyproject.toml


def _toml_sections(text: str) -> Iterator[tuple[str, int, int]]:
    """(table name, body start, body end) for each table; the root table has name ''."""
    headers = list(_TOML_HEADER.finditer(text))
    starts = [0] + [h.end() for h in headers]
    ends = [h.start() for h in headers] + [len(text)]
    names = [""] + [re.sub(r"[\s\"']", "", h[1]) for h in headers]
    yield from zip(names, starts, ends, strict=True)


def _toml_array_strings(text: str, i: int) -> list[tuple[int, int]] | None:
    """Content spans of the strings in the TOML array whose `[` ends just before `i`.

    Skips comments and nested arrays' brackets. Returns None for an unterminated array.
    """
    strings: list[tuple[int, int]] = []
    depth = 1
    while i < len(text):
        c = text[i]
        if c in "\"'":
            delim = c * 3 if text.startswith(c * 3, i) else c
            i += len(delim)
            start = i
            while i < len(text) and not text.startswith(delim, i):
                i += 2 if c == '"' and text[i] == "\\" else 1
            strings.append((start, min(i, len(text))))
            i += len(delim)
            continue
        if c == "#":
            newline = text.find("\n", i)
            i = len(text) if newline < 0 else newline
            continue
        if c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return strings
        i += 1
    return None


def bump_pyproject_dependency(text: str, name: str, new_version: str) -> str:
    """Bump an `==` pin in `[project] dependencies` or `[tool.poetry.dependencies]`."""
    _check_version(new_version)
    target = canonicalize_name(name)
    matches: list[re.Match[str]] = []
    for table, start, end in _toml_sections(text):
        if table == "project":
            opener = _PROJECT_DEPENDENCIES.search(text, start, end)
            if opener is None:
                continue
            for s_start, s_end in _toml_array_strings(text, opener.end()) or []:
                if match := _SPEC.match(text, s_start, s_end):
                    matches.append(match)
        elif table == "tool.poetry.dependencies":
            matches.extend(_POETRY_LINE.finditer(text, start, end))
    tokens = [m.span("version") for m in matches if canonicalize_name(m["name"]) == target]
    for v_start, v_end in sorted(tokens, reverse=True):
        text = text[:v_start] + new_version + text[v_end:]
    return text


# ---------------------------------------------------------------- setup.py


def _line_starts(text: str) -> list[int]:
    return [0] + [m.end() for m in _NEWLINE.finditer(text)]


def _char_offset(text: str, line_starts: list[int], lineno: int, byte_col: int) -> int:
    """Convert an ast (1-based line, UTF-8 byte column) position to a str index."""
    line_start = line_starts[lineno - 1]
    line = text[line_start : line_starts[lineno] if lineno < len(line_starts) else len(text)]
    return line_start + len(line.encode("utf-8")[:byte_col].decode("utf-8", errors="ignore"))


def _setup_literal_spans(text: str) -> list[tuple[int, int]] | None:
    """Source spans of the `install_requires` string literals, or None on a SyntaxError.

    Finds the same list `autopsy/deps.py` reads: the first `install_requires=[...]`
    keyword argument in `ast.walk` order.
    """
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    line_starts = _line_starts(text)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg == "install_requires" and isinstance(kw.value, ast.List):
                return [
                    (
                        _char_offset(text, line_starts, el.lineno, el.col_offset),
                        _char_offset(text, line_starts, el.end_lineno, el.end_col_offset),
                    )
                    for el in kw.value.elts
                    if isinstance(el, ast.Constant)
                    and isinstance(el.value, str)
                    and el.end_lineno is not None
                    and el.end_col_offset is not None
                ]
    return []


def bump_setup_py_install_requires(text: str, name: str, new_version: str) -> str:
    """Bump an `==` pin among the `install_requires` string literals of a setup.py.

    The file is parsed (Python 3) or pattern-matched (Python 2), never executed.
    """
    spans = _setup_literal_spans(text)
    if spans is not None:
        return _bump_spans(text, spans, _PY_LITERAL_SPEC, name, new_version)
    span = setup_install_requires_span(text)
    return _bump_spans(text, [span] if span else [], _QUOTED_SPEC, name, new_version)


# ---------------------------------------------------------------- compatible release
#
# Which version to bump an `outdated` dependency to. PyPI candidates come from the
# registry JSON, filtered by each release's `requires_python` against the running
# interpreter. When the registry gives no `requires_python` data at all, the result is
# `Dependency.latest` unfiltered. npm has no interpreter constraint, so an npm dependency
# gets `Dependency.latest` as given, without a lookup.

BumpOutcome = Literal["bump", "needs-review", "skip"]

_PYPI_PIN = re.compile(r"^\s*==(?!=)\s*(?P<version>[^\s,;]+)\s*$")
_NPM_PIN = re.compile(r"^\s*=?\s*v?(?P<version>\d[^\s]*)\s*$")


class BumpChoice(BaseModel):
    """The bump decision for one dependency.

    `bump`: change the pin to `new_version`. `needs-review`: an outdated, pinned
    dependency with no usable newer release (the lookup failed, or nothing newer is
    compatible); the manifest stays unchanged. `skip`: never bumped (not outdated,
    `dead`, `unknown`, or not pinned).
    """

    name: str
    ecosystem: str
    manifest: str
    outcome: BumpOutcome
    new_version: str | None = None
    reason: str | None = None


def _parse_version(raw: object) -> Version | None:
    if not isinstance(raw, str):
        return None
    try:
        return Version(raw)
    except InvalidVersion:
        return None


def _pinned_version(dep: Dependency) -> Version | None:
    """The exact pinned version, or None when the dependency isn't pinned to one."""
    if not dep.declared:
        return None
    pattern = _NPM_PIN if dep.ecosystem == "npm" else _PYPI_PIN
    match = pattern.match(dep.declared)
    return _parse_version(match["version"]) if match else None


def _python_ok(requires_python: object, python: Version) -> bool:
    if not requires_python:
        return True
    try:
        return SpecifierSet(str(requires_python)).contains(python, prereleases=True)
    except InvalidSpecifier:
        return False  # can't tell, so don't pick it


def _latest_compatible_pypi(data: dict, latest: str | None, python: Version) -> str | None:
    """The newest non-yanked, final release up to `latest` that supports `python`."""
    info = data.get("info") if isinstance(data.get("info"), dict) else {}
    releases = data.get("releases") if isinstance(data.get("releases"), dict) else {}
    latest = latest or info.get("version")
    files_by_release = {
        raw: [f for f in files if isinstance(f, dict)]
        for raw, files in releases.items()
        if isinstance(files, list)
    }
    has_python_data = bool(info.get("requires_python")) or any(
        f.get("requires_python") for files in files_by_release.values() for f in files
    )
    if not has_python_data:
        return latest if _parse_version(latest) else None

    ceiling = _parse_version(latest)
    best: tuple[Version, str] | None = None
    for raw, files in files_by_release.items():
        version = _parse_version(raw)
        if version is None or version.is_prerelease or (ceiling and version > ceiling):
            continue
        usable = [f for f in files if not f.get("yanked")]
        # The newest release's files may omit the field that `info` carries.
        fallback = info.get("requires_python") if raw == info.get("version") else None
        if not any(_python_ok(f.get("requires_python") or fallback, python) for f in usable):
            continue
        if best is None or version > best[0]:
            best = (version, raw)
    return best[1] if best else None


class ReleaseSelector:
    """Picks bump versions for one run, fetching each package's registry JSON once.

    `fetch_json` has the `autopsy.registry` signature, so tests inject `FakeRegistry`.
    `python_version` defaults to the running interpreter.
    """

    def __init__(
        self, fetch_json: FetchJson = default_fetch_json, *, python_version: str | None = None
    ):
        self._fetch_json = fetch_json
        self.python = Version(python_version or platform.python_version())
        # (ecosystem, canonical name) -> registry JSON, or None for a failed lookup.
        self._cache: dict[tuple[str, str], dict | None] = {}

    def _lookup(self, dep: Dependency) -> dict | None:
        key = (dep.ecosystem, canonicalize_name(dep.name))
        if key not in self._cache:
            try:
                data = self._fetch_json(registry_url(dep.ecosystem, dep.name))
            except NetworkError:
                data = None
            self._cache[key] = data if isinstance(data, dict) else None
        return self._cache[key]

    def choose(self, dep: Dependency) -> BumpChoice:
        def choice(outcome: BumpOutcome, reason: str, version: str | None = None) -> BumpChoice:
            return BumpChoice(
                name=dep.name,
                ecosystem=dep.ecosystem,
                manifest=dep.manifest,
                outcome=outcome,
                new_version=version,
                reason=reason,
            )

        if dep.status != "outdated":
            return choice("skip", f"status is {dep.status}")
        pinned = _pinned_version(dep)
        if pinned is None:
            return choice("skip", "not pinned to an exact version")

        if dep.ecosystem == "npm":
            candidate = dep.latest if _parse_version(dep.latest) else None
        else:
            data = self._lookup(dep)
            if data is None:
                return choice("needs-review", "registry lookup failed")
            candidate = _latest_compatible_pypi(data, dep.latest, self.python)

        if candidate is None:
            return choice("needs-review", f"no release compatible with Python {self.python}")
        candidate_version = _parse_version(candidate)
        if candidate_version is None or candidate_version <= pinned:
            return choice("needs-review", f"no compatible release newer than {pinned}")
        return choice("bump", f"{pinned} -> {candidate}", candidate)


def choose_bumps(
    deps: list[Dependency],
    fetch_json: FetchJson = default_fetch_json,
    *,
    python_version: str | None = None,
) -> list[BumpChoice]:
    """One `BumpChoice` per dependency, in order, sharing one lookup cache."""
    selector = ReleaseSelector(fetch_json, python_version=python_version)
    return [selector.choose(dep) for dep in deps]
