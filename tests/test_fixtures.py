"""Sanity checks on the fixture repo and test helpers, so later tests can rely on them."""

import io
import zipfile

import pytest

from necromancer.core.errors import NetworkError
from tests.helpers import FIXTURE_ZIP_TOP, FakeRegistry, expected_findings, fixture_files

# Rule ids from the legacy-detection table in design.md.
DESIGN_RULE_IDS = {
    "py2-print",
    "py2-except-comma",
    "py2-raw-input",
    "py2-xrange",
    "py2-unicode",
    "py2-basestring",
    "py2-iteritems",
    "py2-has-key",
    "py2-removed-module",
    "py2-ur-literal",
    "py2-octal",
    "py-removed-asyncore",
}


def test_fixture_has_expected_files():
    names = {p.as_posix() for p in fixture_files()}
    assert {
        "README.md",
        "requirements.txt",
        "setup.py",
        "package.json",
        "graveyard/__init__.py",
        "graveyard/report.py",
        "graveyard/util.py",
    } <= names


def test_markers_cover_every_design_rule():
    rules = {rule for _, _, rule in expected_findings()}
    assert rules == DESIGN_RULE_IDS


def test_marker_lines_are_real_code():
    for path, line, _ in expected_findings():
        assert line >= 1
        assert not path.startswith("/")


def test_python2_code_really_fails_on_python3(fixture_dir):
    for rel in ("setup.py", "graveyard/report.py", "graveyard/util.py"):
        source = (fixture_dir / rel).read_text(encoding="utf-8")
        with pytest.raises(SyntaxError):
            compile(source, rel, "exec")


def test_fixture_zip_layout(fixture_zip):
    with zipfile.ZipFile(io.BytesIO(fixture_zip)) as zf:
        names = zf.namelist()
    assert all(n.startswith(FIXTURE_ZIP_TOP + "/") for n in names)
    assert f"{FIXTURE_ZIP_TOP}/graveyard/report.py" in names
    assert f"{FIXTURE_ZIP_TOP}/graveyard/" in names
    file_entries = [n for n in names if not n.endswith("/")]
    assert len(file_entries) == len(fixture_files())


def test_fake_registry_lookups(fake_registry):
    assert fake_registry("https://pypi.org/pypi/Django/json")["info"]["version"] == "5.1.2"
    assert fake_registry("https://registry.npmjs.org/left-pad")["dist-tags"]["latest"] == "1.3.0"
    assert fake_registry("https://pypi.org/pypi/PIL/json") is None
    assert fake_registry.calls == [
        "https://pypi.org/pypi/Django/json",
        "https://registry.npmjs.org/left-pad",
        "https://pypi.org/pypi/PIL/json",
    ]


def test_offline_registry_raises(offline_registry):
    with pytest.raises(NetworkError):
        offline_registry("https://pypi.org/pypi/nose/json")


def test_fake_registry_rejects_unexpected_urls():
    with pytest.raises(AssertionError):
        FakeRegistry()("https://example.com/whatever")
