"""Fetch public GitHub repositories as zip archives (no git needed, nothing executed)."""

import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from necromancer.core.errors import (
    InvalidReferenceError,
    NetworkError,
    SourceNotFoundError,
    UnsafeArchiveError,
)
from necromancer.core.sources.archive import safe_extract
from necromancer.core.sources.base import FetchResult, Source

GITHUB_HOSTS = frozenset({"github.com", "www.github.com"})
GITHUB_EXAMPLE = "https://github.com/<owner>/<repo>"
DEFAULT_MAX_DOWNLOAD_BYTES = 500 * 1024 * 1024
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

Download = Callable[[str], bytes]


def _invalid(url: str, reason: str) -> InvalidReferenceError:
    return InvalidReferenceError(
        f"Not a GitHub repository URL: {url!r} ({reason}). Expected {GITHUB_EXAMPLE}."
    )


def parse_github_url(url: str) -> tuple[str, str]:
    """Return (owner, repo) for `https://github.com/<owner>/<repo>`.

    Accepts an optional `.git` suffix and trailing `/`. Anything else, including deeper
    paths such as `/tree/main`, raises `InvalidReferenceError`.
    """
    text = url.strip()
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https"):
        raise _invalid(url, "it must start with https://")
    if parts.netloc.lower() not in GITHUB_HOSTS:
        raise _invalid(url, "the host must be github.com")
    if parts.query or parts.fragment:
        raise _invalid(url, "remove the ?query or #fragment")
    path = parts.path[:-1] if parts.path.endswith("/") else parts.path
    segments = path.split("/")[1:]
    if len(segments) != 2:
        raise _invalid(url, "it must name exactly one owner and one repository")
    owner, repo = segments
    if repo.endswith(".git"):
        repo = repo[: -len(".git")]
    for name in (owner, repo):
        if not _NAME_RE.fullmatch(name) or set(name) == {"."}:
            raise _invalid(url, f"{name!r} is not a valid GitHub name")
    return owner, repo


def archive_url(owner: str, repo: str) -> str:
    """The zip of the default branch's latest commit."""
    return f"https://codeload.github.com/{owner}/{repo}/zip/HEAD"


def http_download(
    url: str,
    *,
    timeout: float = 60.0,
    max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
    transport: httpx.BaseTransport | None = None,
) -> bytes:
    """GET `url` (following redirects) and return the body, up to `max_bytes`."""
    try:
        with (
            httpx.Client(follow_redirects=True, timeout=timeout, transport=transport) as client,
            client.stream("GET", url) as response,
        ):
            if response.status_code == 404:
                raise SourceNotFoundError(f"Nothing found at {url}.")
            if response.status_code >= 400:
                raise NetworkError(f"Download failed: HTTP {response.status_code} from {url}.")
            body = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    raise UnsafeArchiveError(
                        f"The archive is larger than {max_bytes // (1024 * 1024)} MB. "
                        "Refusing to download it."
                    )
            return bytes(body)
    except httpx.TimeoutException as exc:
        raise NetworkError(f"Timed out downloading {url}. Check your connection.") from exc
    except httpx.TransportError as exc:
        raise NetworkError(f"Could not download {url}: {exc}") from exc


class GitHubSource(Source):
    """Public GitHub repositories, downloaded from codeload.github.com as a zip."""

    source_type = "github"
    example = GITHUB_EXAMPLE

    def __init__(self, download: Download | None = None) -> None:
        self.download = download or http_download

    @classmethod
    def can_handle(cls, reference: str) -> bool:
        text = reference.strip()
        if text.lower().startswith(("github.com/", "www.github.com/")):
            return True  # missing scheme; parse_github_url explains the fix
        return urlsplit(text).hostname in GITHUB_HOSTS

    def workspace_name(self, reference: str) -> str:
        owner, repo = parse_github_url(reference)
        return f"{owner}__{repo}"

    def fetch(self, reference: str, dest: Path) -> FetchResult:
        owner, repo = parse_github_url(reference)
        try:
            data = self.download(archive_url(owner, repo))
        except SourceNotFoundError:
            raise SourceNotFoundError(
                f"GitHub repository {owner}/{repo} was not found. Check the URL. "
                "Private repositories aren't supported."
            ) from None
        extracted = safe_extract(data, dest)
        return FetchResult(
            source_type=self.source_type,
            reference=reference.strip(),
            name=f"{owner}/{repo}",
            file_count=extracted.file_count,
            skipped=extracted.skipped,
        )
