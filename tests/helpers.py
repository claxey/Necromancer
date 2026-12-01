"""Shared test helpers: the fixture repo, a zip builder, and a fake package registry.

The fixture repo marks every line that should produce a legacy-usage finding with a
trailing `# expect: <rule-id>` comment. `expected_findings()` reads those markers, so
tests can compare detector output against an exact expected set.
"""

import io
import json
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
    # py2_rules_only_repo: declared ==3.10, latest 6.x, released recently -> outdated,
    # and choose_bumps bumps it to 6.0.2 (no requires_python data, so latest is used).
    ("pypi", "pyyaml"): _pypi("6.0.2", "2024-08-06T17:00:00"),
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


# --- resurrect fixture: py2_rules_only_repo ---------------------------------
#
# A Python 2 project whose only problems are ones `resurrect/rules.py` fixes
# (print statement, `except X, e:`, `raw_input(`, `.iteritems(`), plus one
# outdated pinned dependency (PyYAML==3.10, see REGISTRY_DATA). Read-only in
# the repo; tests work on a copy.

PY2_RULES_ONLY_DIR = Path(__file__).parent / "fixtures" / "py2_rules_only_repo"


def copy_py2_rules_only_repo(tmp_path: Path, name: str = "py2_rules_only_repo") -> Path:
    """Copy py2_rules_only_repo to `tmp_path / name` and return the copy's path."""
    import shutil

    dest = tmp_path / name
    shutil.copytree(PY2_RULES_ONLY_DIR, dest)
    return dest


def make_py2_rules_only_workspace(root: Path, *, index: bool = True):
    """`make_indexed_workspace` with a copy of py2_rules_only_repo as `repo/`."""
    return make_indexed_workspace(root, PY2_RULES_ONLY_DIR, index=index)


# --- end py2_rules_only_repo -------------------------------------------------


# --- resurrect fixture: py2_failing_repo ------------------------------------
#
# The same kind of project as py2_rules_only_repo (same rule-fixable Python 2
# code, same PyYAML==3.10 pin), plus one failure no rule covers:
# `ledger.average` uses Python 2 integer division `/`, so on Python 3
# `test_average_is_whole_units` gets 575.5 instead of 575. The legacy scan does
# not flag it and the rules do not change it; the one-line edit in
# PY2_FAILING_LLM_REPLY (`/` to `//`) fixes it.
#
# The fixture holds a `.env` file with a fake value. The loaders also add a
# folder link named PY2_FAILING_LINK_NAME at copy time (symlinks are unreliable
# in git and fixture folders on Windows): a directory symlink, or a junction on
# Windows when symlinks need a privilege this account lacks. If neither can be
# made, the copy has no link and the loader returns as usual. Read-only in the
# repo; tests work on a copy.

PY2_FAILING_DIR = Path(__file__).parent / "fixtures" / "py2_failing_repo"
PY2_FAILING_ENV_FILE = ".env"
PY2_FAILING_LINK_NAME = "linked"
PY2_FAILING_UNCOVERED_TEST = "test_ledger.py::test_average_is_whole_units"

PY2_FAILING_LLM_EDIT = {
    "file": "ledger.py",
    "old": "return total(entries) / len(entries)",
    "new": "return total(entries) // len(entries)",
    "reason": "Python 3 `/` is true division; `//` keeps Python 2's whole-unit result.",
}
PY2_FAILING_LLM_REPLY = json.dumps({"edits": [PY2_FAILING_LLM_EDIT]})


def py2_failing_provider():
    """A FakeProvider whose every reply is PY2_FAILING_LLM_REPLY."""
    from necromancer.core.llm import FakeProvider

    return FakeProvider(reply=PY2_FAILING_LLM_REPLY)


def add_fixture_link(repo: Path, target: Path) -> Path | None:
    """Create `repo / PY2_FAILING_LINK_NAME` linking to the folder `target`.

    Creates `target` (holding one text file) if it does not exist. Tries a
    directory symlink, then a junction on Windows. Returns the link's path, or
    None if the platform allows neither.
    """
    import os

    target.mkdir(parents=True, exist_ok=True)
    (target / "shared.txt").write_text("outside the project\n", encoding="utf-8")
    link = repo / PY2_FAILING_LINK_NAME
    try:
        os.symlink(target, link, target_is_directory=True)
        return link
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        try:
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
            return link
        except OSError:
            pass
    return None


def copy_py2_failing_repo(tmp_path: Path, name: str = "py2_failing_repo") -> Path:
    """Copy py2_failing_repo to `tmp_path / name`, add the folder link, return the copy.

    The link points to `tmp_path / (name + "-link-target")`, outside the copy.
    """
    import shutil

    dest = tmp_path / name
    shutil.copytree(PY2_FAILING_DIR, dest)
    add_fixture_link(dest, tmp_path / f"{name}-link-target")
    return dest


def make_py2_failing_workspace(root: Path, *, index: bool = True):
    """`make_indexed_workspace` with py2_failing_repo as `repo/`, plus the folder link.

    The link is added after indexing and points to `root / "link-target"`.
    """
    ws = make_indexed_workspace(root, PY2_FAILING_DIR, index=index)
    add_fixture_link(ws.repo_dir, root / "link-target")
    return ws


# --- end py2_failing_repo ----------------------------------------------------
