from pathlib import Path

import pytest

from necromancer.core import sources
from necromancer.core.errors import InvalidReferenceError
from necromancer.core.sources import (
    FetchResult,
    GitHubSource,
    Source,
    register_source,
    registered_sources,
    resolve_source,
)


class HeritageSource(Source):
    """A stand-in for a future Software Heritage source."""

    source_type = "swh"
    example = "swh:1:dir:<id>"

    @classmethod
    def can_handle(cls, reference: str) -> bool:
        return reference.startswith("swh:")

    def workspace_name(self, reference: str) -> str:
        return reference.replace(":", "_")

    def fetch(self, reference: str, dest: Path) -> FetchResult:
        dest.mkdir(parents=True)
        (dest / "main.py").write_text("print('hi')\n", encoding="utf-8")
        return FetchResult(source_type="swh", reference=reference, name=reference, file_count=1)


@pytest.fixture
def isolated_registry(monkeypatch):
    monkeypatch.setattr(sources, "_SOURCES", list(sources._SOURCES))


def test_github_is_registered_by_default():
    assert GitHubSource in registered_sources()


def test_resolves_github():
    assert isinstance(resolve_source("https://github.com/a/b"), GitHubSource)


def test_unknown_reference_lists_supported_forms():
    with pytest.raises(InvalidReferenceError, match="Don't know how to fetch") as info:
        resolve_source("https://gitlab.com/a/b")
    assert "https://github.com/<owner>/<repo>" in str(info.value)


def test_empty_reference():
    with pytest.raises(InvalidReferenceError):
        resolve_source("   ")


def test_new_source_needs_only_registration(isolated_registry):
    assert register_source(HeritageSource) is HeritageSource
    assert isinstance(resolve_source("swh:1:dir:abc"), HeritageSource)
    assert isinstance(resolve_source("https://github.com/a/b"), GitHubSource)


def test_register_is_idempotent(isolated_registry):
    register_source(HeritageSource)
    register_source(HeritageSource)
    assert registered_sources().count(HeritageSource) == 1


def test_registry_change_does_not_leak():
    assert HeritageSource not in registered_sources()
