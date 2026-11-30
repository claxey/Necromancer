"""The interface every code source implements.

GitHub now; Software Heritage and the Wayback Machine later.
"""

from abc import ABC, abstractmethod
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel


class SkippedEntry(BaseModel):
    path: str  # relative path inside the repository
    reason: str  # why it wasn't written, e.g. "symbolic link"


class ExtractResult(BaseModel):
    file_count: int
    skipped: list[SkippedEntry] = []


class FetchResult(BaseModel):
    source_type: str  # e.g. "github"
    reference: str  # what the user passed, e.g. the URL
    name: str  # human-readable project name, e.g. "owner/repo"
    file_count: int  # files written to the destination
    skipped: list[SkippedEntry] = []  # entries in the source that were not written


class Source(ABC):
    """Fetches code from one kind of origin into a local folder.

    Implementations must never execute anything they download.
    """

    source_type: ClassVar[str]
    example: ClassVar[str]  # shown in "unsupported reference" errors

    @classmethod
    @abstractmethod
    def can_handle(cls, reference: str) -> bool:
        """True if this source is responsible for `reference`.

        Return True for references that clearly belong to this source even if they are
        malformed, so `workspace_name` and `fetch` can explain what is wrong.
        """

    @abstractmethod
    def workspace_name(self, reference: str) -> str:
        """Default workspace folder name for `reference`, as one safe path component.

        Raises `InvalidReferenceError` if the reference is malformed.
        """

    @abstractmethod
    def fetch(self, reference: str, dest: Path) -> FetchResult:
        """Download `reference` into `dest`, which must not exist yet."""
