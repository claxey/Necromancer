"""The core library must not depend on the CLI, so a GUI can reuse it."""

import ast
from pathlib import Path

import necromancer.core

CORE_DIR = Path(necromancer.core.__file__).parent
FORBIDDEN = ("typer", "necromancer.cli")


def _imported_modules(tree: ast.AST) -> list[str]:
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return names


def _is_forbidden(module: str) -> bool:
    return any(module == f or module.startswith(f + ".") for f in FORBIDDEN)


def test_core_has_python_files():
    assert list(CORE_DIR.rglob("*.py"))


def test_core_does_not_import_cli_or_typer():
    violations = []
    for path in CORE_DIR.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for module in _imported_modules(tree):
            if _is_forbidden(module):
                violations.append(f"{path.relative_to(CORE_DIR)} imports {module}")
    assert not violations, "\n".join(violations)


def test_checker_detects_violations():
    tree = ast.parse("import typer\nfrom necromancer.cli.main import app\nimport typeriffic\n")
    found = [m for m in _imported_modules(tree) if _is_forbidden(m)]
    assert found == ["typer", "necromancer.cli.main"]
