"""Sources that fetch code into a workspace.

GitHub now; Software Heritage and the Wayback Machine later. To add a source,
implement `Source` and call `register_source()`. The exhume code does not change.
"""

from necromancer.core.errors import InvalidReferenceError
from necromancer.core.sources.base import ExtractResult, FetchResult, SkippedEntry, Source
from necromancer.core.sources.github import GitHubSource

__all__ = [
    "ExtractResult",
    "FetchResult",
    "GitHubSource",
    "SkippedEntry",
    "Source",
    "register_source",
    "registered_sources",
    "resolve_source",
]

_SOURCES: list[type[Source]] = []


def register_source(cls: type[Source]) -> type[Source]:
    """Add a source class to the registry. Usable as a decorator."""
    if cls not in _SOURCES:
        _SOURCES.append(cls)
    return cls


def registered_sources() -> tuple[type[Source], ...]:
    return tuple(_SOURCES)


def resolve_source(reference: str) -> Source:
    """An instance of the first registered source that can handle `reference`."""
    for cls in _SOURCES:
        if cls.can_handle(reference):
            return cls()
    examples = ", ".join(cls.example for cls in _SOURCES)
    raise InvalidReferenceError(
        f"Don't know how to fetch {reference.strip()!r}. Supported: {examples}."
    )


register_source(GitHubSource)
