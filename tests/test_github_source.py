from functools import partial

import httpx
import pytest

from necromancer.core.errors import NetworkError, SourceNotFoundError, UnsafeArchiveError
from necromancer.core.sources import GitHubSource
from necromancer.core.sources.github import http_download
from tests.helpers import FIXTURE_DIR, fixture_files

URL = "https://github.com/ghost/graveyard"
CODELOAD = "https://codeload.github.com/ghost/graveyard/zip/HEAD"


def mock_download(handler):
    """http_download wired to an httpx.MockTransport instead of the network."""
    return partial(http_download, transport=httpx.MockTransport(handler))


# ---------- GitHubSource.fetch with an injected download ----------


def test_fetch_with_fake_download(tmp_path, fixture_zip):
    urls = []

    def download(url):
        urls.append(url)
        return fixture_zip

    dest = tmp_path / "repo"
    result = GitHubSource(download=download).fetch(f"  {URL}.git/ ", dest)
    assert urls == [CODELOAD]
    assert result.source_type == "github"
    assert result.name == "ghost/graveyard"
    assert result.reference == f"{URL}.git/"
    assert result.file_count == len(fixture_files())
    assert (dest / "graveyard" / "report.py").read_bytes() == (
        FIXTURE_DIR / "graveyard" / "report.py"
    ).read_bytes()


def test_fetch_not_found_message_names_repo(tmp_path):
    def download(url):
        raise SourceNotFoundError(f"Nothing found at {url}.")

    with pytest.raises(SourceNotFoundError, match="ghost/graveyard was not found") as info:
        GitHubSource(download=download).fetch(URL, tmp_path / "repo")
    assert "Private repositories" in str(info.value)
    assert not (tmp_path / "repo").exists()


def test_fetch_rejects_unsafe_archive(tmp_path):
    with pytest.raises(UnsafeArchiveError):
        GitHubSource(download=lambda url: b"not a zip").fetch(URL, tmp_path / "repo")


# ---------- the real http_download, against a mocked transport ----------


def test_http_download_follows_redirect(tmp_path, fixture_zip):
    branch_zip = "https://codeload.github.com/ghost/graveyard/zip/refs/heads/master"
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path.endswith("/zip/HEAD"):
            return httpx.Response(302, headers={"location": branch_zip})
        return httpx.Response(200, content=fixture_zip)

    result = GitHubSource(download=mock_download(handler)).fetch(URL, tmp_path / "repo")
    assert result.file_count == len(fixture_files())
    assert seen == [CODELOAD, branch_zip]


def test_http_download_404_becomes_not_found(tmp_path):
    source = GitHubSource(download=mock_download(lambda r: httpx.Response(404)))
    with pytest.raises(SourceNotFoundError, match="ghost/graveyard was not found"):
        source.fetch(URL, tmp_path / "repo")


@pytest.mark.parametrize("status", [403, 500, 503])
def test_http_download_other_errors_are_network_errors(tmp_path, status):
    source = GitHubSource(download=mock_download(lambda r: httpx.Response(status)))
    with pytest.raises(NetworkError, match=f"HTTP {status}"):
        source.fetch(URL, tmp_path / "repo")


def test_http_download_connection_failure(tmp_path):
    def handler(request):
        raise httpx.ConnectError("no route to host", request=request)

    with pytest.raises(NetworkError, match="Could not download"):
        GitHubSource(download=mock_download(handler)).fetch(URL, tmp_path / "repo")


def test_http_download_timeout(tmp_path):
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(NetworkError, match="Timed out"):
        GitHubSource(download=mock_download(handler)).fetch(URL, tmp_path / "repo")


def test_http_download_size_limit():
    transport = httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * 100))
    with pytest.raises(UnsafeArchiveError, match="larger than"):
        http_download(CODELOAD, transport=transport, max_bytes=10)
