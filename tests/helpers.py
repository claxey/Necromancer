"""Shared test helpers: the fixture repo, a zip builder, and a fake package registry.

The fixture repo marks every line that should produce a legacy-usage finding with a
trailing `# expect: <rule-id>` comment. `expected_findings()` reads those markers, so
tests can compare detector output against an exact expected set.
"""

import io
import re
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from necromancer.core.errors import NetworkError


class NetworkBlockedError(RuntimeError):
    """Raised when a test tries to open a real network connection.

    Deliberately not an OSError: code under test maps OSError-style failures to
    friendly "service unavailable" errors, which would hide an accidental network call.
    """


FIXTURE_DIR = Path(__file__).parent / "fixtures" / "dead_repo"
FIXTURE_ZIP_TOP = "dead_repo-abc123"

# A fixed "today" so registry status rules give stable results.
REGISTRY_NOW = datetime(2025, 10, 31, tzinfo=UTC)

_EXPECT_RE = re.compile(r"#\s*expect:\s*([\w-]+(?:\s*,\s*[\w-]+)*)\s*$")


def fixture_files() -> list[Path]:
    """All fixture files, relative to FIXTURE_DIR, sorted, with forward-slash semantics."""
    return sorted(p.relative_to(FIXTURE_DIR) for p in FIXTURE_DIR.rglob("*") if p.is_file())


def build_fixture_zip(top: str = FIXTURE_ZIP_TOP) -> bytes:
    """Zip the fixture repo the way GitHub does: one top-level folder, with directory entries."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{top}/", "")
        dirs = sorted({p.parent for p in fixture_files() if p.parent != Path(".")})
        for d in dirs:
            zf.writestr(f"{top}/{d.as_posix()}/", "")
        for rel in fixture_files():
            zf.write(FIXTURE_DIR / rel, f"{top}/{rel.as_posix()}")
    return buf.getvalue()


def expected_findings() -> set[tuple[str, int, str]]:
    """(relative path, 1-based line, rule id) for every `# expect:` marker in the fixture."""
    found: set[tuple[str, int, str]] = set()
    for rel in fixture_files():
        if rel.suffix != ".py":
            continue
        text = (FIXTURE_DIR / rel).read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            match = _EXPECT_RE.search(line)
            if match:
                for rule_id in match.group(1).split(","):
                    found.add((rel.as_posix(), lineno, rule_id.strip()))
    return found


def _pypi(version: str, uploaded: str, classifiers: list[str] | None = None) -> dict:
    file_info = {"upload_time": uploaded, "upload_time_iso_8601": uploaded + "Z", "yanked": False}
    return {
        "info": {"version": version, "classifiers": classifiers or []},
        "releases": {version: [file_info]},
    }


def _npm(latest: str, released: str, deprecated: str | None = None) -> dict:
    version_info: dict = {"version": latest}
    if deprecated:
        version_info["deprecated"] = deprecated
    return {
        "dist-tags": {"latest": latest},
        "versions": {latest: version_info},
        "time": {latest: released + "Z"},
    }


# Canned registry data for the fixture's dependencies, relative to REGISTRY_NOW.
# Packages not listed here (for example PIL) behave as "not on registry".
REGISTRY_DATA: dict[tuple[str, str], dict] = {
    # Declared 1.4.22, latest 5.x, released recently -> outdated
    ("pypi", "django"): _pypi("5.1.2", "2024-10-08T13:00:00"),
    # No release since 2015 -> dead
    ("pypi", "nose"): _pypi("1.3.7", "2015-06-02T09:00:00"),
    # Unpinned, recent -> alive
    ("pypi", "requests"): _pypi("2.32.3", "2024-05-29T15:00:00"),
    # Deprecated on npm -> dead
    ("npm", "left-pad"): _npm(
        "1.3.0", "2018-04-09T12:00:00", deprecated="use String.prototype.padStart()"
    ),
    # Declared ~0.4.5, latest 1.x, released within 3 years -> outdated
    ("npm", "grunt"): _npm("1.6.1", "2023-01-31T12:00:00"),
}


class FakeRegistry:
    """Stands in for `fetch_json(url) -> dict | None` against PyPI and npm.

    Returns None for unknown packages (like a 404). With offline=True, raises NetworkError.
    Records every requested URL in `calls`.
    """

    def __init__(self, data: dict[tuple[str, str], dict] | None = None, offline: bool = False):
        self.data = REGISTRY_DATA if data is None else data
        self.offline = offline
        self.calls: list[str] = []

    def __call__(self, url: str) -> dict | None:
        self.calls.append(url)
        if self.offline:
            raise NetworkError(f"registry unreachable: {url}")
        return self.data.get(self._key(url))

    @staticmethod
    def _key(url: str) -> tuple[str, str]:
        parsed = urlparse(url)
        parts = [p for p in parsed.path.split("/") if p]
        if parsed.netloc == "pypi.org" and len(parts) == 3 and parts[0] == "pypi":
            return ("pypi", parts[1].lower())
        if parsed.netloc == "registry.npmjs.org" and parts:
            return ("npm", "/".join(parts).lower())
        raise AssertionError(f"unexpected registry URL in test: {url}")


def make_indexed_workspace(root: Path, repo: Path = FIXTURE_DIR, *, index: bool = True):
    """A workspace under `root` holding a copy of `repo`, indexed with FakeEmbedder."""
    import shutil

    from necromancer.core.index import build_index
    from necromancer.core.llm import FakeEmbedder
    from necromancer.core.workspace import Workspace, WorkspaceMeta

    ws = Workspace(root / "ghost__graveyard")
    shutil.copytree(repo, ws.repo_dir)
    ws.save_meta(
        WorkspaceMeta(
            name="ghost/graveyard",
            source_type="github",
            reference="https://github.com/ghost/graveyard",
            file_count=sum(1 for p in repo.rglob("*") if p.is_file()),
        )
    )
    if index:
        build_index(ws, FakeEmbedder())
    return ws
