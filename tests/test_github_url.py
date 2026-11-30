import pytest

from necromancer.core.errors import InvalidReferenceError
from necromancer.core.sources import GitHubSource
from necromancer.core.sources.github import archive_url, parse_github_url


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/owner/repo",
        "https://github.com/owner/repo/",
        "https://github.com/owner/repo.git",
        "https://github.com/owner/repo.git/",
        "http://github.com/owner/repo",
        "https://www.github.com/owner/repo",
        "https://GitHub.com/owner/repo",
        "  https://github.com/owner/repo  ",
    ],
)
def test_valid_forms(url):
    assert parse_github_url(url) == ("owner", "repo")


def test_names_with_dots_dashes_underscores():
    assert parse_github_url("https://github.com/my-org/py_lib.v2") == ("my-org", "py_lib.v2")


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("github.com/owner/repo", "https://"),
        ("ftp://github.com/owner/repo", "https://"),
        ("https://gitlab.com/owner/repo", "github.com"),
        ("https://github.com.evil.example/owner/repo", "github.com"),
        ("https://github.com:8443/owner/repo", "github.com"),
        ("https://user@github.com/owner/repo", "github.com"),
        ("https://github.com/owner", "exactly one owner"),
        ("https://github.com/", "exactly one owner"),
        ("https://github.com/owner/repo/tree/main", "exactly one owner"),
        ("https://github.com//repo", "not a valid GitHub name"),
        ("https://github.com/owner/repo?tab=readme", "query"),
        ("https://github.com/owner/repo#readme", "query"),
        ("https://github.com/owner/..", "not a valid GitHub name"),
        ("https://github.com/../repo", "not a valid GitHub name"),
        ("https://github.com/owner/.git", "not a valid GitHub name"),
        ("https://github.com/own er/repo", "not a valid GitHub name"),
        ("https://github.com/owner/re%2Fpo", "not a valid GitHub name"),
        ("", "https://"),
    ],
)
def test_invalid_forms(url, reason):
    with pytest.raises(InvalidReferenceError, match="Not a GitHub repository URL") as info:
        parse_github_url(url)
    assert reason in str(info.value)
    assert "https://github.com/<owner>/<repo>" in str(info.value)


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ("https://github.com/owner/repo", True),
        ("https://github.com/owner", True),  # handled, so the error can explain it
        ("github.com/owner/repo", True),
        ("https://www.github.com/a/b", True),
        ("https://gitlab.com/owner/repo", False),
        ("swh:1:dir:abc", False),
        ("", False),
    ],
)
def test_can_handle(reference, expected):
    assert GitHubSource.can_handle(reference) is expected


def test_workspace_name():
    assert GitHubSource().workspace_name("https://github.com/owner/repo.git") == "owner__repo"


def test_archive_url():
    assert archive_url("owner", "repo") == "https://codeload.github.com/owner/repo/zip/HEAD"
