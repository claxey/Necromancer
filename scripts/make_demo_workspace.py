"""Build workspaces/demo__py2_failing_repo from the bundled Python 2 fixture.

`exhume` only downloads from GitHub, so this script creates the same workspace layout
locally: a copy of tests/fixtures/py2_failing_repo in repo/, the metadata file, and the
code index built with the real embedding model. Run it from the project root:

    python scripts/make_demo_workspace.py [--force]
"""

import argparse
import shutil
import sys
from pathlib import Path

from necromancer.core.config import load_settings
from necromancer.core.index import build_index
from necromancer.core.llm import get_embedder
from necromancer.core.workspace import Workspace, WorkspaceMeta

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "py2_failing_repo"
NAME = "demo__py2_failing_repo"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="replace an existing demo workspace")
    args = parser.parse_args()

    settings = load_settings()
    ws = Workspace(settings.workspaces_dir / NAME)
    if ws.path.exists():
        if not args.force:
            print(f"{ws.path} already exists. Use --force to rebuild it.")
            return 0
        shutil.rmtree(ws.path)

    shutil.copytree(FIXTURE, ws.repo_dir)
    ws.save_meta(
        WorkspaceMeta(
            name="demo/py2_failing_repo",
            source_type="local",
            reference=str(FIXTURE),
            file_count=sum(1 for p in ws.repo_dir.rglob("*") if p.is_file()),
        )
    )
    print("Indexing (the embedding model downloads once on first use)...")
    chunks = build_index(ws, get_embedder(settings))
    ws.save_meta(ws.load_meta().model_copy(update={"indexed": True, "chunk_count": chunks}))
    print(f"Built {ws.path} ({chunks} chunks indexed).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
