"""Parse declared dependencies from manifest files. Nothing in the repo is executed."""

import ast
import json
import os
import re
import tomllib
from fnmatch import fnmatch
from pathlib import Path

from packaging.requirements import Requirement

from necromancer.core.autopsy.models import Dependency, Ecosystem
from necromancer.core.index.files import SKIP_DIRS

# (name, declared-or-None) pairs, before a Dependency is built.
ParsedDep = tuple[str, str | None]

_SETUP_INSTALL_REQUIRES_OPEN = re.compile(r"install_requires\s*=\s*\[")
_QUOTED = re.compile(r"""['"]([^'"]+)['"]""")
_INLINE_COMMENT = re.compile(r"\s+#.*$")


def _requirement(spec: str) -> ParsedDep | None:
    try:
        req = Requirement(spec)
    except Exception:
        return None
    return req.name, (str(req.specifier) or None)


def parse_requirements_txt(text: str) -> list[ParsedDep]:
    out: list[ParsedDep] = []
    for raw in text.splitlines():
        line = _INLINE_COMMENT.sub("", raw.strip())
        if not line or line.startswith(("#", "-")):
            continue  # blank, comment, or an option like -r / -e / --hash
        parsed = _requirement(line)
        if parsed:
            out.append(parsed)
    return out


def _setup_via_ast(text: str) -> list[str] | None:
    """Literal `install_requires` strings, or None if the file won't parse as Python 3."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None  # old setup.py is often Python 2; caller falls back to regex
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg == "install_requires" and isinstance(kw.value, ast.List):
                return [
                    el.value
                    for el in kw.value.elts
                    if isinstance(el, ast.Constant) and isinstance(el.value, str)
                ]
    return []


def _closing_bracket(text: str, i: int) -> int | None:
    """Index of the `]` closing the list whose `[` ends just before `i`, or None.

    Skips Python string literals (single, double, triple-quoted; backslash escapes) and
    `#` comments, so a `]` inside `'pkg[extra]==1'` or a comment doesn't end the list.
    """
    depth = 1
    n = len(text)
    while i < n:
        c = text[i]
        if c in "\"'":
            delim = c * 3 if text.startswith(c * 3, i) else c
            i += len(delim)
            while i < n and not text.startswith(delim, i):
                if text[i] == "\\":
                    i += 2
                elif len(delim) == 1 and text[i] == "\n":
                    break  # an unclosed one-line string ends at the line break
                else:
                    i += 1
            i += len(delim) if text.startswith(delim, i) else 0
            continue
        if c == "#":
            newline = text.find("\n", i)
            i = n if newline < 0 else newline
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def setup_install_requires_span(text: str) -> tuple[int, int] | None:
    """(start, end) of the text between `install_requires=[` and its matching `]`.

    The text-based fallback for setup.py files that won't parse as Python 3. Returns None
    when there's no `install_requires=[` or the list is never closed.
    """
    match = _SETUP_INSTALL_REQUIRES_OPEN.search(text)
    if match is None:
        return None
    end = _closing_bracket(text, match.end())
    return None if end is None else (match.end(), end)


def _setup_via_regex(text: str) -> list[str]:
    span = setup_install_requires_span(text)
    return _QUOTED.findall(text[span[0] : span[1]]) if span else []


def parse_setup_py(text: str) -> list[ParsedDep]:
    specs = _setup_via_ast(text)
    if specs is None:
        specs = _setup_via_regex(text)
    return [parsed for spec in specs if (parsed := _requirement(spec))]


def parse_pyproject(text: str) -> list[ParsedDep]:
    data = tomllib.loads(text)
    out: list[ParsedDep] = []
    for spec in data.get("project", {}).get("dependencies", []):
        if isinstance(spec, str) and (parsed := _requirement(spec)):
            out.append(parsed)
    poetry = data.get("tool", {}).get("poetry", {}).get("dependencies", {})
    for name, constraint in poetry.items():
        if name.lower() == "python":
            continue
        declared = None
        if isinstance(constraint, str) and constraint not in ("", "*"):
            declared = constraint
        out.append((name, declared))
    return out


def parse_package_json(text: str) -> list[ParsedDep]:
    data = json.loads(text)
    out: list[ParsedDep] = []
    for section in ("dependencies", "devDependencies"):
        deps = data.get(section)
        if isinstance(deps, dict):
            for name, version in deps.items():
                out.append((name, version or None))
    return out


def _manifest_kind(filename: str) -> tuple[Ecosystem, object] | None:
    if filename == "setup.py":
        return "pypi", parse_setup_py
    if filename == "pyproject.toml":
        return "pypi", parse_pyproject
    if filename == "package.json":
        return "npm", parse_package_json
    if fnmatch(filename, "requirements*.txt"):
        return "pypi", parse_requirements_txt
    return None


def _iter_manifests(repo_dir: Path):
    for current, dirs, files in os.walk(repo_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            kind = _manifest_kind(name)
            if kind is not None:
                yield Path(current) / name, kind


def find_manifests(repo_dir: Path) -> list[Path]:
    """Paths of every dependency manifest under `repo_dir`, in a stable order."""
    return [path for path, _ in _iter_manifests(Path(repo_dir))]


def parse_dependencies(repo_dir: Path) -> list[Dependency]:
    """Every declared dependency found under `repo_dir`.

    A package listed twice in the same manifest is kept once. The same package in two
    different manifests is kept once per manifest, so the report can show each source.
    """
    repo_dir = Path(repo_dir)
    results: list[Dependency] = []
    for path, (ecosystem, parser) in _iter_manifests(repo_dir):
        try:
            parsed = parser(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue  # unreadable or malformed manifest; skip it
        manifest = path.relative_to(repo_dir).as_posix()
        seen: set[str] = set()
        for name, declared in parsed:
            key = name.lower()
            if key in seen:
                continue
            seen.add(key)
            results.append(
                Dependency(name=name, declared=declared, manifest=manifest, ecosystem=ecosystem)
            )
    return results
