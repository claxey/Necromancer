"""Workspace layout and metadata.

A workspace looks like this:

    <workspace>/
      necromancer.json   # WorkspaceMeta
      repo/              # extracted source files
      index/             # vector store data
      AUTOPSY.md         # generated report
      autopsy.json       # AutopsyEnvelope: the same report as structured data
"""

from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

META_FILENAME = "necromancer.json"
REPO_DIRNAME = "repo"
INDEX_DIRNAME = "index"
REPORT_FILENAME = "AUTOPSY.md"
AUTOPSY_JSON_FILENAME = "autopsy.json"


class WorkspaceMeta(BaseModel):
    name: str
    source_type: str
    reference: str
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    file_count: int = 0
    indexed: bool = False
    chunk_count: int = 0


class Workspace:
    """Paths and metadata access for one workspace folder."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    @property
    def repo_dir(self) -> Path:
        return self.path / REPO_DIRNAME

    @property
    def index_dir(self) -> Path:
        return self.path / INDEX_DIRNAME

    @property
    def meta_path(self) -> Path:
        return self.path / META_FILENAME

    @property
    def report_path(self) -> Path:
        return self.path / REPORT_FILENAME

    @property
    def autopsy_json_path(self) -> Path:
        return self.path / AUTOPSY_JSON_FILENAME

    def exists(self) -> bool:
        """True if this folder looks like a Necromancer workspace."""
        return self.meta_path.is_file()

    def load_meta(self) -> WorkspaceMeta:
        return WorkspaceMeta.model_validate_json(self.meta_path.read_text(encoding="utf-8"))

    def save_meta(self, meta: WorkspaceMeta) -> None:
        self.path.mkdir(parents=True, exist_ok=True)
        self.meta_path.write_text(meta.model_dump_json(indent=2), encoding="utf-8")
