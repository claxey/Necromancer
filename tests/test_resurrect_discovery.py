"""Lexical test discovery: test-file classification and usable-tests detection."""

import ast
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from necromancer.core.resurrect.discovery import choose_runner, has_usable_tests, is_test_file

PY2_TEST = '''\
import unittest

class ReportTests(unittest.TestCase):
    def test_total(self):
        print "total"
        self.assertEquals(1, 1)
'''


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --- is_test_file ---------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "test_report.py",
        "pkg/test_report.py",
        "report_test.py",
        "pkg/sub/report_test.py",
        "conftest.py",
        "pkg/conftest.py",
        "tests/helpers.py",
        "tests/__init__.py",
        "test/unit/helpers.py",
        "src/pkg/tests/deep/nested/util.py",
        "pkg\\tests\\helpers.py",
        "pkg\\test_report.py",
        "./tests/helpers.py",
        "Tests/Helpers.py",
        "TEST_REPORT.PY",
    ],
)
def test_is_test_file_true(path):
    assert is_test_file(path)


@pytest.mark.parametrize(
    "path",
    [
        "report.py",
        "pkg/report.py",
        "testing.py",
        "contest.py",
        "latest.py",
        "pkg/testutils/helpers.py",
        "attests/helpers.py",
        "tests/data.json",
        "tests/README.md",
        "test_report.txt",
        "tests",
        "setup.py",
        "",
    ],
)
def test_is_test_file_false(path):
    assert not is_test_file(path)


def test_is_test_file_accepts_path_objects_with_either_separator():
    assert is_test_file(PureWindowsPath("pkg\\tests\\helpers.py"))
    assert is_test_file(PurePosixPath("pkg/tests/helpers.py"))
    assert is_test_file(Path("pkg") / "tests" / "helpers.py")
    assert not is_test_file(PureWindowsPath("pkg\\report.py"))


def test_is_test_file_agrees_across_separators():
    for rel in ["a/tests/b.py", "a/b_test.py", "a/b.py", "a/conftest.py"]:
        assert is_test_file(rel) == is_test_file(rel.replace("/", "\\"))


# --- has_usable_tests -----------------------------------------------------


def test_python2_test_file_counts_even_though_it_does_not_parse(tmp_path):
    write(tmp_path, "tests/test_report.py", PY2_TEST)
    with pytest.raises(SyntaxError):
        ast.parse(PY2_TEST)
    assert has_usable_tests(tmp_path)


def test_def_test_in_tests_subfolder(tmp_path):
    write(tmp_path, "tests/unit/helpers.py", "def test_add():\n    assert 1 + 1 == 2\n")
    assert has_usable_tests(tmp_path)


def test_suffix_test_file(tmp_path):
    write(tmp_path, "pkg/report_test.py", "def test_total():\n    pass\n")
    assert has_usable_tests(tmp_path)


def test_conftest_with_test_class(tmp_path):
    write(tmp_path, "conftest.py", "class TestThing:\n    pass\n")
    assert has_usable_tests(tmp_path)


def test_python2_old_style_test_class_without_bases(tmp_path):
    write(tmp_path, "test_old.py", "class TestOld:\n    print 'x'\n")
    assert has_usable_tests(tmp_path)


def test_testcase_subclass_with_any_name(tmp_path):
    write(
        tmp_path,
        "tests/checks.py",
        "from unittest import TestCase\n\nclass Checks(\n    TestCase,\n):\n    pass\n",
    )
    assert has_usable_tests(tmp_path)


def test_indented_and_async_test_functions(tmp_path):
    write(tmp_path, "test_a.py", "if True:\n    async def test_x():\n        pass\n")
    assert has_usable_tests(tmp_path)


def test_test_shaped_code_outside_test_files_does_not_count(tmp_path):
    write(tmp_path, "report.py", "def test_total():\n    pass\n\nclass TestThing: pass\n")
    write(tmp_path, "pkg/helpers.py", "import unittest\nclass A(unittest.TestCase): pass\n")
    assert not has_usable_tests(tmp_path)


def test_test_file_without_tests_does_not_count(tmp_path):
    write(tmp_path, "tests/__init__.py", "")
    write(tmp_path, "conftest.py", "import pytest\n\n@pytest.fixture\ndef thing():\n    pass\n")
    write(tmp_path, "test_helpers.py", "def helper():\n    pass\n# def test_x(): no\n")
    assert has_usable_tests(tmp_path) is False


def test_tests_in_skipped_folders_do_not_count(tmp_path):
    write(tmp_path, ".venv/lib/site-packages/pkg/tests/test_x.py", "def test_x(): pass\n")
    write(tmp_path, "node_modules/x/test_y.py", "def test_y(): pass\n")
    assert not has_usable_tests(tmp_path)


def test_latin1_test_file_counts(tmp_path):
    path = tmp_path / "tests" / "test_names.py"
    path.parent.mkdir()
    path.write_bytes("# caf\xe9\ndef test_name():\n    pass\n".encode("latin-1"))
    assert has_usable_tests(tmp_path)


def test_empty_repo_has_no_usable_tests(tmp_path):
    assert not has_usable_tests(tmp_path)


def test_dead_repo_fixture_has_no_usable_tests():
    fixture = Path(__file__).parent / "fixtures" / "dead_repo"
    assert has_usable_tests(fixture) is False


# --- choose_runner --------------------------------------------------------


def test_choose_runner_is_always_pytest(tmp_path):
    assert choose_runner(tmp_path) == "pytest"
    write(tmp_path, "tests/test_report.py", PY2_TEST)
    assert choose_runner(tmp_path) == "pytest"
