"""Importing the resurrect package must not load Chroma or sentence-transformers.

Each check runs in a fresh interpreter, so modules already imported by other
tests in this process can't hide a heavy import.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

import necromancer.core.resurrect

RESURRECT_DIR = Path(necromancer.core.resurrect.__file__).parent
PROJECT_ROOT = RESURRECT_DIR.parents[2]
HEAVY = ("chromadb", "sentence_transformers")

pytestmark = pytest.mark.subprocess


def _resurrect_modules() -> list[str]:
    names = []
    for path in sorted(RESURRECT_DIR.rglob("*.py")):
        parts = path.relative_to(PROJECT_ROOT).with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        names.append(".".join(parts))
    return names


def _loaded_heavy_modules(modules: list[str]) -> list[str]:
    script = (
        "import importlib, json, sys\n"
        f"for name in {modules!r}:\n"
        "    importlib.import_module(name)\n"
        f"print(json.dumps([m for m in {HEAVY!r} if m in sys.modules]))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_finds_resurrect_modules():
    modules = _resurrect_modules()
    assert "necromancer.core.resurrect" in modules
    assert "necromancer.core.resurrect.rules" in modules


@pytest.mark.parametrize("module", _resurrect_modules())
def test_resurrect_module_does_not_load_heavy_dependencies(module):
    assert _loaded_heavy_modules([module]) == []


def test_index_store_names_still_importable():
    # The store re-exports must keep working, and chromadb loads only when used.
    script = (
        "import sys\n"
        "from necromancer.core.index import ChunkHit, build_index, is_indexed, query_index\n"
        "assert 'chromadb' not in sys.modules\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
