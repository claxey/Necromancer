"""Generate the smoke test used when a project has no usable tests.

`generate_smoke_test(repo_dir)` returns the source text of
`test_necromancer_smoke.py`; the caller writes it to the top level of the
staging copy. Generation never imports or runs project code: modules are found
from file and folder names, and entry points from file text (`ast.parse` of
`setup.py` with a regex fallback for Python 2 files, `tomllib` for
`pyproject.toml`, and a regex for `if __name__ == "__main__"`).

The generated file has one import check per top-level module and package and,
when an entry point is found, one check that runs it with `--help` in a child
process (30 second timeout, standard input closed). That check passes when the
process ends within the timeout and its standard error shows no Python
traceback and no `SyntaxError`/`IndentationError`/`TabError` line (a script
run directly reports a syntax error without a "Traceback" header). The exit
code is not checked: many old scripts treat `--help` as an unknown option.
"""

import ast
import keyword
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from necromancer.core.index.files import MAX_FILE_BYTES, decode_text
from necromancer.core.resurrect.copytree import SKIP_DIRS, is_junction
from necromancer.core.resurrect.discovery import TEST_DIR_NAMES, is_test_file

SMOKE_TEST_FILENAME = "test_necromancer_smoke.py"
HELP_TIMEOUT_SECONDS = 30

# Top-level folders that are never treated as importable packages.
_NON_PACKAGE_DIRS = TEST_DIR_NAMES | {"doc", "docs"}

# `if __name__ == "__main__":` at column 0, either quote style.
_MAIN_GUARD = re.compile(r"""^if\s+__name__\s*==\s*(['"])__main__\1\s*:""", re.MULTILINE)
_ARGV_USE = re.compile(r"\bargparse\b|\bsys\.argv\b")

_DOTTED = r"[^\W\d]\w*(?:\s*\.\s*[^\W\d]\w*)*"
# `module.path:attr.path`, optionally followed by `[extras]`.
_ENTRY_SPEC = re.compile(rf"^\s*({_DOTTED})\s*:\s*({_DOTTED})\s*(?:\[[^\]]*\])?\s*$")
# `name = module:attr` inside setup.py text (list item or ini-style line).
_SETUP_ENTRY = re.compile(rf"([\w.\-]+)\s*=\s*({_DOTTED}\s*:\s*{_DOTTED})")
_SETUP_SCRIPTS = re.compile(r"\bscripts\s*=\s*[\[(]([^\])]*)[\])]")
_QUOTED = re.compile(r"""['"]([^'"\n]+)['"]""")

EntryKind = Literal["package_main", "root_main", "console_script", "script"]


@dataclass(frozen=True)
class EntryPoint:
    """An entry point found by the lexical scan.

    `target` is the package name (`package_main`), the relative posix path of
    the file (`root_main`, `script`), or `module:attr` (`console_script`).
    `name` is the console script name, or the target for the other kinds.
    """

    kind: EntryKind
    target: str
    name: str


# ---------------------------------------------------------------------------
# Lexical scan helpers
# ---------------------------------------------------------------------------


def _is_link(path: Path) -> bool:
    return path.is_symlink() or is_junction(path)


def _read_text(path: Path) -> str | None:
    """File text, or None for a missing, linked, oversized, or binary file."""
    try:
        if _is_link(path) or not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
            return None
        return decode_text(path.read_bytes())
    except OSError:
        return None


def _is_module_name(name: str) -> bool:
    """A name `import` accepts, excluding dunder names like `__init__`."""
    return (
        name.isidentifier()
        and not keyword.iskeyword(name)
        and not (name.startswith("__") and name.endswith("__"))
    )


def _dotted_parts(text: str) -> list[str] | None:
    parts = [part.strip() for part in text.split(".")]
    return parts if all(p.isidentifier() and not keyword.iskeyword(p) for p in parts) else None


def _top_level(repo_dir: Path) -> tuple[list[Path], list[Path]]:
    """Sorted top-level files and folders, without links and skipped folders."""
    try:
        entries = sorted(repo_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return [], []
    files: list[Path] = []
    dirs: list[Path] = []
    for path in entries:
        if _is_link(path):
            continue
        if path.is_dir():
            if path.name not in SKIP_DIRS and path.name.casefold() not in _NON_PACKAGE_DIRS:
                dirs.append(path)
        elif path.is_file():
            files.append(path)
    return files, dirs


def _is_candidate_file(path: Path) -> bool:
    """A top-level `.py` file that is not `setup.py` and not a test file."""
    return path.suffix == ".py" and path.name != "setup.py" and not is_test_file(path.name)


def _is_package(path: Path) -> bool:
    init = path / "__init__.py"
    return init.is_file() and not _is_link(init)


def find_modules(repo_dir: Path) -> list[str]:
    """Sorted names of the top-level modules and packages under `repo_dir`."""
    files, dirs = _top_level(Path(repo_dir))
    names = {p.stem for p in files if _is_candidate_file(p) and _is_module_name(p.stem)}
    names |= {p.name for p in dirs if _is_module_name(p.name) and _is_package(p)}
    return sorted(names)


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def _console_entry(name: str, spec: str) -> EntryPoint | None:
    match = _ENTRY_SPEC.match(spec)
    if match is None:
        return None
    module, attr = _dotted_parts(match.group(1)), _dotted_parts(match.group(2))
    if module is None or attr is None or not name.strip():
        return None
    return EntryPoint("console_script", f"{'.'.join(module)}:{'.'.join(attr)}", name.strip())


def _pyproject_scripts(text: str) -> list[EntryPoint]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []
    tables = [
        data.get("project", {}).get("scripts", {}),
        data.get("tool", {}).get("poetry", {}).get("scripts", {}),
    ]
    out = []
    for table in tables:
        if not isinstance(table, dict):
            continue
        for name, spec in table.items():
            if isinstance(spec, str) and (entry := _console_entry(name, spec)):
                out.append(entry)
    return out


def _ini_console_scripts(text: str) -> list[tuple[str, str]]:
    """`name = spec` pairs from the `[console_scripts]` section of an ini string."""
    pairs = []
    in_section = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            in_section = stripped == "[console_scripts]"
        elif in_section and "=" in stripped:
            name, _, spec = stripped.partition("=")
            pairs.append((name, spec))
    return pairs


def _str_items(node: ast.expr) -> list[str]:
    if isinstance(node, ast.List | ast.Tuple):
        return [
            e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)
        ]
    return []


def _setup_via_ast(text: str) -> tuple[list[tuple[str, str]], list[str]] | None:
    """(console script pairs, script paths) from literal setup() arguments.

    Returns None when the file does not parse as Python 3.
    """
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    pairs: list[tuple[str, str]] = []
    scripts: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg == "scripts":
                scripts.extend(_str_items(kw.value))
            elif kw.arg == "entry_points":
                value = kw.value
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    pairs.extend(_ini_console_scripts(value.value))
                elif isinstance(value, ast.Dict):
                    for key, item in zip(value.keys, value.values, strict=True):
                        if isinstance(key, ast.Constant) and key.value == "console_scripts":
                            if isinstance(item, ast.Constant) and isinstance(item.value, str):
                                pairs.extend(_ini_console_scripts(f"[console_scripts]\n{item.value}"))
                            for spec in _str_items(item):
                                name, _, target = spec.partition("=")
                                pairs.append((name, target))
    return pairs, scripts


def _setup_via_regex(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """The fallback for setup.py files that do not parse as Python 3."""
    pairs: list[tuple[str, str]] = []
    start = text.find("console_scripts")
    if start >= 0:
        end = text.find("gui_scripts", start)
        region = text[start : end if end >= 0 else len(text)]
        pairs = [(m.group(1), m.group(2)) for m in _SETUP_ENTRY.finditer(region)]
    scripts = [q for m in _SETUP_SCRIPTS.finditer(text) for q in _QUOTED.findall(m.group(1))]
    return pairs, scripts


def _safe_relative(repo_dir: Path, raw: str) -> str | None:
    """`raw` as a relative posix path to a regular file inside `repo_dir`, or None."""
    rel = raw.strip().replace("\\", "/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts or rel.startswith("/") or ":" in rel or ".." in parts:
        return None
    path = repo_dir.joinpath(*parts)
    current = repo_dir
    for part in parts:
        current = current / part
        if _is_link(current):
            return None
    return "/".join(parts) if path.is_file() else None


def _is_python_script(path: Path) -> bool:
    """A `.py` file, or a file whose first line is a shebang naming python."""
    if path.suffix == ".py":
        return True
    text = _read_text(path)
    first = text.splitlines()[0] if text else ""
    return first.startswith("#!") and "python" in first


def _setup_entries(repo_dir: Path) -> tuple[list[EntryPoint], list[EntryPoint]]:
    text = _read_text(repo_dir / "setup.py")
    if text is None:
        return [], []
    parsed = _setup_via_ast(text)
    pairs, scripts = parsed if parsed is not None else _setup_via_regex(text)
    consoles = [e for name, spec in pairs if (e := _console_entry(name, spec))]
    script_entries = []
    for raw in scripts:
        rel = _safe_relative(repo_dir, raw)
        if rel is not None and _is_python_script(repo_dir / rel):
            script_entries.append(EntryPoint("script", rel, rel))
    return consoles, script_entries


def find_entry_point(repo_dir: Path) -> EntryPoint | None:
    """The first entry point found, checking the forms in the design's order.

    1. A top-level `__main__.py`, then a top-level package's `__main__.py`.
    2. A console script in `pyproject.toml` (`[project.scripts]`, then
       `[tool.poetry.scripts]`), then in `setup.py` (`entry_points`), then a
       Python file listed in `setup.py`'s `scripts`.
    3. A top-level `.py` file with an `if __name__ == "__main__":` guard that
       mentions `argparse` or `sys.argv`.

    Within a form, candidates are taken in sorted order. Returns None when
    nothing matches; a missed entry point only means no `--help` check.
    """
    repo_dir = Path(repo_dir)
    files, dirs = _top_level(repo_dir)

    root_main = repo_dir / "__main__.py"
    if root_main.is_file() and not _is_link(root_main):
        return EntryPoint("root_main", "__main__.py", "__main__.py")
    for folder in dirs:
        main = folder / "__main__.py"
        is_main = main.is_file() and not _is_link(main)
        if is_main and _is_module_name(folder.name) and _is_package(folder):
            return EntryPoint("package_main", folder.name, folder.name)

    consoles: list[EntryPoint] = []
    pyproject = _read_text(repo_dir / "pyproject.toml")
    if pyproject is not None:
        consoles = _pyproject_scripts(pyproject)
    setup_consoles, setup_scripts = _setup_entries(repo_dir)
    for group in (consoles, setup_consoles, setup_scripts):
        if group:
            return min(group, key=lambda e: (e.name, e.target))

    for path in files:
        if not _is_candidate_file(path) or path.name == "__main__.py":
            continue
        text = _read_text(path)
        if text and _MAIN_GUARD.search(text) and _ARGV_USE.search(text):
            return EntryPoint("script", path.name, path.name)
    return None


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

_HEADER = '''\
# Generated by Necromancer. Do not edit: resurrect treats this as a test file.
"""Generated by Necromancer because the project had no usable tests.

This checks only that the project's modules import and (if found) its entry point
starts. It does not verify the project's own behavior is correct; see RESURRECTION.md.
"""

import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

_SYNTAX_ERROR = re.compile(r"^(?:SyntaxError|IndentationError|TabError):", re.MULTILINE)


def _run_help(args):
    # Passes when the process ends within the timeout and shows no Python traceback.
    # The exit code is not checked: old scripts often reject `--help`.
    result = subprocess.run(
        [sys.executable, *args, "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        errors="replace",
        timeout={timeout},
        stdin=subprocess.DEVNULL,
    )
    assert "Traceback (most recent call last)" not in result.stderr, result.stderr
    assert not _SYNTAX_ERROR.search(result.stderr), result.stderr
'''

_NOTHING_FOUND = '''

def test_project_has_something_to_check():
    raise AssertionError(
        "Necromancer found no importable top-level module, package, or entry point, "
        "so there is nothing to smoke test."
    )
'''


def _entry_args(entry: EntryPoint) -> str:
    """Python source for the argument list passed to `_run_help`."""
    if entry.kind == "package_main":
        return f'["-m", {entry.target!r}]'
    if entry.kind in ("root_main", "script"):
        parts = ", ".join(repr(p) for p in entry.target.split("/"))
        return f"[os.path.join(ROOT, {parts})]"
    module, attr = entry.target.split(":")
    first, _, rest = attr.partition(".")
    call = f"{first}.{rest}" if rest else first
    code = (
        f"import sys\nsys.argv[0] = {entry.name!r}\n"
        f"from {module} import {first}\nsys.exit({call}())\n"
    )
    return f'["-c", {code!r}]'


def generate_smoke_test(repo_dir: Path) -> str:
    """Source text of `test_necromancer_smoke.py` for the project at `repo_dir`.

    Reads file names and file text only; nothing under `repo_dir` is imported
    or run. The output is deterministic for a given tree.
    """
    modules = find_modules(repo_dir)
    entry = find_entry_point(repo_dir)
    chunks = [_HEADER.replace("{timeout}", str(HELP_TIMEOUT_SECONDS))]
    for name in modules:
        chunks.append(f"\n\ndef test_import_{name}():\n    import {name}  # noqa: F401\n")
    if entry is not None:
        label = {
            "package_main": "the package's __main__.py",
            "root_main": "the top-level __main__.py",
            "console_script": f"console script {entry.name!r} ({entry.target})",
            "script": f"script {entry.target!r}",
        }[entry.kind]
        chunks.append(
            f"\n\ndef test_entry_point_help():\n"
            f"    # Entry point: {label.replace(chr(10), ' ')}\n"
            f"    _run_help({_entry_args(entry)})\n"
        )
    if not modules and entry is None:
        chunks.append(_NOTHING_FOUND)
    return "".join(chunks)
