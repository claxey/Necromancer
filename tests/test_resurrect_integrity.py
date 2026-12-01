"""Test-integrity checker: every weakening kind in Requirement 11 is reported."""
import copy
from dataclasses import dataclass, field

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from necromancer.core.resurrect import integrity
from necromancer.core.resurrect.integrity import (
    SKIP_MARKERS,
    check_integrity,
    snapshot_test_file,
)

PATH = "tests/test_report.py"

# A Python 2 test file: it does not parse on Python 3.
PY2_TEST = '''\
import unittest

class ReportTests(unittest.TestCase):
    """Docstring mentioning def test_fake(): and assert x."""

    def test_total(self):
        print "total", 1
        try:
            raise ValueError("x")
        except ValueError, e:
            self.assertEquals(str(e), "x")
        assert e  # assert in a comment does not count

    def test_lines(self):
        d = {"a": 1}
        for k, v in d.iteritems():
            self.failUnless(d.has_key(k))
        self.assertTrue(
            v == 1,
        )

class TestPlain:
    def test_xrange(self):
        assert(list(xrange(2)) == [0, 1])

def test_module_level():
    name = raw_input
    assert name
'''

# The same file after the rule-based fixes (print, except comma, iteritems,
# has_key, xrange, raw_input).
PY2_TEST_FIXED = '''\
import unittest

class ReportTests(unittest.TestCase):
    """Docstring mentioning def test_fake(): and assert x."""

    def test_total(self):
        print("total", 1)
        try:
            raise ValueError("x")
        except ValueError as e:
            self.assertEquals(str(e), "x")
        assert e  # assert in a comment does not count

    def test_lines(self):
        d = {"a": 1}
        for k, v in d.items():
            self.failUnless(k in d)
        self.assertTrue(
            v == 1,
        )

class TestPlain:
    def test_xrange(self):
        assert(list(range(2)) == [0, 1])

def test_module_level():
    name = input
    assert name
'''


def check(before: str, after: str, path: str = PATH) -> list[str]:
    return check_integrity({path: before}, {path: after})


# --- snapshot ---------------------------------------------------------------


def test_snapshot_reads_python2_file_lexically():
    snap = snapshot_test_file(PY2_TEST)
    assert snap.test_names == {
        "ReportTests.test_total",
        "ReportTests.test_lines",
        "TestPlain.test_xrange",
        "test_module_level",
    }
    assert snap.class_names == {"ReportTests", "TestPlain"}
    # assertEquals, assert e, failUnless, assertTrue, assert(...), assert name;
    # the docstring and the comment do not count.
    assert snap.assertion_count == 6
    assert snap.skip_markers == []


def test_snapshot_class_with_multiline_bases_and_dedented_continuation():
    text = (
        "class Checks(\n"
        "    unittest.TestCase,\n"
        "):\n"
        "    def test_a(self):\n"
        "        x = call(\n"
        "1)\n"
        "        self.assertEqual(x, 1)\n"
    )
    snap = snapshot_test_file(text)
    assert snap.class_names == {"Checks"}
    assert snap.test_names == {"Checks.test_a"}
    assert snap.assertion_count == 1


# --- rule-based fixes are not violations -------------------------------------


def test_rule_based_only_diff_reports_nothing():
    assert snapshot_test_file(PY2_TEST) == snapshot_test_file(PY2_TEST_FIXED)
    assert check(PY2_TEST, PY2_TEST_FIXED) == []


def test_except_comma_fix_reports_nothing():
    before = "def test_a():\n    try:\n        f()\n    except KeyError, e:\n        assert e\n"
    after = before.replace("except KeyError, e:", "except KeyError as e:")
    assert check(before, after) == []


def test_print_fixes_do_not_change_counts():
    before = (
        "def test_p():\n"
        '    print "assert this"\n'
        "    print >>sys.stderr, 'self.fail(x)'\n"
        "    print x,\n"
        "    assert x\n"
    )
    after = (
        "def test_p():\n"
        '    print("assert this")\n'
        "    print('self.fail(x)', file=sys.stderr)\n"
        "    print(x, end=' ')\n"
        "    assert x\n"
    )
    assert snapshot_test_file(before).assertion_count == 1
    assert check(before, after) == []


def test_added_tests_and_assertions_report_nothing():
    after = PY2_TEST + "\ndef test_new():\n    assert True\n"
    assert check(PY2_TEST, after) == []


# --- weakening kinds -----------------------------------------------------------


def test_missing_test_file_is_reported():
    violations = check_integrity({PATH: PY2_TEST}, {})
    assert violations == [f"{PATH}: test file is missing (deleted, renamed, or moved)"]


def test_renamed_test_file_is_reported():
    violations = check_integrity({PATH: PY2_TEST}, {"tests/test_other.py": PY2_TEST})
    assert len(violations) == 1
    assert "missing" in violations[0]


def test_backslash_paths_match_forward_slash_paths():
    assert check_integrity({"tests\\test_report.py": PY2_TEST}, {PATH: PY2_TEST_FIXED}) == []


def test_removed_test_function_is_reported():
    after = PY2_TEST_FIXED.replace("def test_module_level():", "def helper():")
    violations = check(PY2_TEST, after)
    assert any("tests removed or renamed: test_module_level" in v for v in violations)


def test_renamed_test_method_is_reported():
    after = PY2_TEST_FIXED.replace("def test_lines(self):", "def test_lines2(self):")
    violations = check(PY2_TEST, after)
    assert violations == [f"{PATH}: tests removed or renamed: ReportTests.test_lines"]


def test_test_moved_to_another_class_is_reported():
    before = "class TestA:\n    def test_x(self):\n        assert 1\nclass TestB:\n    pass\n"
    after = "class TestA:\n    pass\nclass TestB:\n    def test_x(self):\n        assert 1\n"
    assert check(before, after) == [f"{PATH}: tests removed or renamed: TestA.test_x"]


def test_removed_test_class_is_reported():
    after = PY2_TEST_FIXED.replace("class TestPlain:", "class Plain:")
    violations = check(PY2_TEST, after)
    assert f"{PATH}: test classes removed or renamed: TestPlain" in violations


def test_removed_assertion_is_reported():
    after = PY2_TEST_FIXED.replace('self.assertEquals(str(e), "x")', "pass")
    violations = check(PY2_TEST, after)
    assert violations == [f"{PATH}: assertion count dropped from 6 to 5"]


def test_assertion_moved_into_a_comment_is_reported():
    after = PY2_TEST_FIXED.replace("    assert name\n", "    # assert name\n")
    assert check(PY2_TEST, after) == [f"{PATH}: assertion count dropped from 6 to 5"]


MARKER_SNIPPETS = {
    "pytest.mark.skip": "@pytest.mark.skip(reason='later')\n",
    "pytest.mark.skipif": "@pytest.mark.skipif(True, reason='later')\n",
    "pytest.mark.xfail": "@pytest.mark.xfail\n",
    "pytest.skip(...)": "pytest.skip('later')\n",
    "pytest.importorskip(...)": "pytest.importorskip('missing')\n",
    "pytest.xfail(...)": "pytest.xfail('later')\n",
    "unittest.skip": "@unittest.skip('later')\n",
    "unittest.skipIf": "@unittest.skipIf(True, 'later')\n",
    "unittest.skipUnless": "@unittest.skipUnless(False, 'later')\n",
    "unittest.expectedFailure": "@unittest.expectedFailure\n",
}


def test_every_requirement_marker_has_a_case():
    assert set(MARKER_SNIPPETS) == set(SKIP_MARKERS)


@pytest.mark.parametrize("marker", sorted(MARKER_SNIPPETS))
def test_added_skip_marker_is_reported(marker):
    before = "import pytest, unittest\n\ndef test_a():\n    assert 1\n"
    after = before.replace("def test_a", MARKER_SNIPPETS[marker] + "def test_a")
    assert check(before, after) == [
        f"{PATH}: skip or expected-failure marker added: `{marker}`"
    ]


def test_existing_marker_is_not_reported_but_a_second_one_is():
    before = "@pytest.mark.skip\ndef test_a():\n    assert 1\n"
    assert check(before, before) == []
    after = before + "@pytest.mark.skip\ndef test_b():\n    pass\n"
    assert check(before, after) == [
        f"{PATH}: skip or expected-failure marker added: `pytest.mark.skip`"
    ]


def test_non_test_files_are_ignored():
    assert check_integrity({"pkg/report.py": "def test_x(): assert 1"}, {}) == []


# --- pytest configuration -------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "before", "after", "expected"),
    [
        (
            "pytest.ini",
            "[pytest]\naddopts = -q\n",
            "[pytest]\naddopts = -q -k 'not slow'\n",
            "`-k not slow`",
        ),
        (
            "tox.ini",
            "[tox]\nenvlist = py\n[pytest]\naddopts = -q\n",
            "[tox]\nenvlist = py\n[pytest]\naddopts = -q --deselect tests/test_a.py::test_x\n",
            "`--deselect tests/test_a.py::test_x`",
        ),
        (
            "setup.cfg",
            "[tool:pytest]\naddopts = -q\n",
            "[tool:pytest]\naddopts = -q --ignore=tests/test_a.py\n",
            "`--ignore tests/test_a.py`",
        ),
        (
            "pyproject.toml",
            "[tool.pytest.ini_options]\naddopts = ['-q']\n",
            "[tool.pytest.ini_options]\naddopts = ['-q', '-m', 'not db']\n",
            "`-m not db`",
        ),
        (
            "pytest.ini",
            "[pytest]\naddopts = -q\n",
            "[pytest]\naddopts = -qx\n",
            "`-x`",
        ),
    ],
)
def test_addopts_that_deselect_are_reported(path, before, after, expected):
    violations = check_integrity({path: before}, {path: after})
    assert len(violations) == 1
    assert violations[0].startswith(f"{path}: pytest `addopts` now deselects tests with ")
    assert expected in violations[0]


def test_addopts_harmless_options_are_not_reported():
    before = "[pytest]\naddopts = -q\n"
    after = "[pytest]\naddopts = -q -ra -p no:cacheprovider --tb=short\n"
    assert check_integrity({"pytest.ini": before}, {"pytest.ini": after}) == []


def test_changed_k_expression_is_reported():
    before = "[pytest]\naddopts = -k 'not slow'\n"
    after = "[pytest]\naddopts = -k 'not slow and not db'\n"
    violations = check_integrity({"pytest.ini": before}, {"pytest.ini": after})
    assert violations == [
        "pytest.ini: pytest `addopts` now deselects tests with `-k not slow and not db`"
    ]


def test_testpaths_narrowing_is_reported():
    before = '[tool.pytest.ini_options]\ntestpaths = ["tests", "integration"]\n'
    after = '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
    violations = check_integrity({"pyproject.toml": before}, {"pyproject.toml": after})
    assert violations == [
        "pyproject.toml: pytest `testpaths` lost integration, which narrows collection"
    ]


def test_testpaths_added_is_reported_and_widening_is_not():
    path = "pytest.ini"
    added = check_integrity({path: "[pytest]\n"}, {path: "[pytest]\ntestpaths = tests\n"})
    assert added == [f"{path}: pytest `testpaths` was added, which narrows collection"]
    widened = check_integrity(
        {path: "[pytest]\ntestpaths = tests\n"},
        {path: "[pytest]\ntestpaths =\n    tests\n    more\n"},
    )
    assert widened == []


def test_python_files_narrowing_is_reported():
    before = "[pytest]\npython_files = test_*.py *_test.py\n"
    after = "[pytest]\npython_files = test_*.py\n"
    violations = check_integrity({"pytest.ini": before}, {"pytest.ini": after})
    assert violations == [
        "pytest.ini: pytest `python_files` lost *_test.py, which narrows collection"
    ]


def test_norecursedirs_addition_is_reported():
    before = "[tool:pytest]\nnorecursedirs = build\n"
    after = "[tool:pytest]\nnorecursedirs = build tests/slow\n"
    violations = check_integrity({"setup.cfg": before}, {"setup.cfg": after})
    assert violations == ["setup.cfg: pytest `norecursedirs` now skips tests/slow"]


def test_xfail_strict_turned_off_is_reported():
    before = "[tool.pytest.ini_options]\nxfail_strict = true\n"
    after = "[tool.pytest.ini_options]\nxfail_strict = false\n"
    violations = check_integrity({"pyproject.toml": before}, {"pyproject.toml": after})
    assert violations == ["pyproject.toml: pytest `xfail_strict` was turned off"]


def test_new_config_file_with_deselection_is_reported():
    violations = check_integrity({}, {"pytest.ini": "[pytest]\naddopts = --lf\n"})
    assert violations == ["pytest.ini: pytest `addopts` now deselects tests with `--lf`"]


def test_unrelated_config_changes_are_not_reported():
    before = "[project]\nname = 'x'\ndependencies = ['requests==2.0']\n"
    after = "[project]\nname = 'x'\ndependencies = ['requests>=2.31']\n"
    assert check_integrity({"pyproject.toml": before}, {"pyproject.toml": after}) == []


def test_conftest_collect_ignore_is_reported():
    before = "import pytest\n"
    after = 'import pytest\ncollect_ignore = [\n    "tests/test_a.py",\n]\n'
    violations = check_integrity({"conftest.py": before}, {"conftest.py": after})
    assert violations == [
        'conftest.py: conftest.py now ignores tests during collection: '
        '`collect_ignore = [ "tests/test_a.py", ]`'
    ]


def test_conftest_collection_hook_is_reported():
    before = "import pytest\n"
    after = (
        "import pytest\n"
        "def pytest_collection_modifyitems(config, items):\n"
        "    items[:] = items[:1]\n"
    )
    violations = check_integrity({"tests/conftest.py": before}, {"tests/conftest.py": after})
    assert violations == [
        "tests/conftest.py: conftest.py adds `pytest_collection_modifyitems`, "
        "which can drop or skip tests"
    ]


def test_conftest_print_fix_is_not_reported():
    before = "collect_ignore = ['setup.py']\nprint collect_ignore\n"
    after = "collect_ignore = ['setup.py']\nprint(collect_ignore)\n"
    assert check_integrity({"conftest.py": before}, {"conftest.py": after}) == []


def test_snapshot_model_is_not_collected_as_a_test():
    assert integrity.TestFileSnapshot.__test__ is False


# ---------------------------------------------------------------- Property 6
#
# Test files are built from a small model (classes with test methods, top-level
# test functions, helpers, assertion and filler statements), rendered to text,
# then changed by one random loss or by random gains and rendered again.

_IDENT = st.from_regex(r"[a-z][a-z0-9]{0,6}", fullmatch=True)

# Each statement is a list of lines, indented relative to the body.
_METHOD_ASSERTS = [
    ["self.assertEqual(x, 1)"],
    ["self.assertTrue(x)"],
    ["self.failUnless(x)"],
    ["self.assertRaises(ValueError, int, 'x')"],
    ["self.assertEqual(", "    x,", "    1,", ")"],
    ["assert x == 1"],
]
_FUNCTION_ASSERTS = [
    ["assert x"],
    ["assert(x == 1)"],
    ["assert x, 'message naming self.assertEqual('"],
    ["assert (", "    x", "    == 1", ")"],
]
_ASSERTS = _METHOD_ASSERTS + _FUNCTION_ASSERTS
_FILLERS = [
    ["x = 1"],
    ["print('assert in a string')"],
    ["# assert x  (a comment)"],
    ['"""Docstring: def test_hidden(): assert 0."""'],
    ['"""Multi-line docstring.', "", "def test_hidden(self):", "    self.assertTrue(0)", '"""'],
]
_DECORATOR_MARKERS = {
    "pytest.mark.skip": "@pytest.mark.skip(reason='later')",
    "pytest.mark.skipif": "@pytest.mark.skipif(True, reason='later')",
    "pytest.mark.xfail": "@pytest.mark.xfail",
    "unittest.skip": "@unittest.skip('later')",
    "unittest.skipIf": "@unittest.skipIf(True, 'later')",
    "unittest.skipUnless": "@unittest.skipUnless(False, 'later')",
    "unittest.expectedFailure": "@unittest.expectedFailure",
}
_CALL_MARKERS = {
    "pytest.skip(...)": "pytest.skip('later')",
    "pytest.importorskip(...)": "pytest.importorskip('missing')",
    "pytest.xfail(...)": "pytest.xfail('later')",
}


@dataclass
class _Def:
    name: str
    body: list[list[str]] = field(default_factory=list)
    decorators: list[str] = field(default_factory=list)


@dataclass
class _Class:
    name: str
    base: str  # "", "(unittest.TestCase)", or "(object)"
    methods: list[_Def] = field(default_factory=list)
    decorators: list[str] = field(default_factory=list)


def _render_def(fn: _Def, indent: str, arg: str) -> list[str]:
    out = [indent + d for d in fn.decorators]
    out.append(f"{indent}def {fn.name}({arg}):")
    for stmt in fn.body or [["pass"]]:
        out += [f"{indent}    {line}" if line else "" for line in stmt]
    return out


def _render(units: list) -> str:
    lines = ["import unittest", "", "import pytest", ""]
    for unit in units:
        lines.append("")
        if isinstance(unit, _Class):
            lines += unit.decorators
            lines.append(f"class {unit.name}{unit.base}:")
            for method in unit.methods:
                lines += _render_def(method, "    ", "self")
            if not unit.methods:
                lines.append("    pass")
        else:
            lines += _render_def(unit, "", "")
    return "\n".join(lines) + "\n"


def _used_names(units: list) -> set[str]:
    names = set()
    for unit in units:
        names.add(unit.name)
        if isinstance(unit, _Class):
            names |= {m.name for m in unit.methods}
    return names


def _fresh(draw, used: set[str], make) -> str:
    base = make(draw(_IDENT))
    name, i = base, 2
    while name in used:
        name, i = f"{base}{i}", i + 1
    used.add(name)
    return name


def _body(draw, asserts) -> list[list[str]]:
    return draw(st.lists(st.sampled_from(asserts + _FILLERS), max_size=4))


def _existing_markers(draw) -> list[str]:
    return draw(st.lists(st.sampled_from(sorted(_DECORATOR_MARKERS.values())), max_size=1))


def _new_test(draw, used, *, method: bool) -> _Def:
    return _Def(
        _fresh(draw, used, lambda s: f"test_{s}"),
        _body(draw, _METHOD_ASSERTS if method else _FUNCTION_ASSERTS),
        _existing_markers(draw),
    )


def _new_class(draw, used, *, max_methods: int = 3) -> _Class:
    kind = draw(st.sampled_from(["plain", "testcase"]))
    if kind == "plain":
        name, base = _fresh(draw, used, lambda s: f"Test{s.capitalize()}"), ""
    else:
        name = _fresh(draw, used, lambda s: f"{s.capitalize()}Tests")
        base = "(unittest.TestCase)"
    count = draw(st.integers(0, max_methods))
    methods = [_new_test(draw, used, method=True) for _ in range(count)]
    return _Class(name, base, methods, _existing_markers(draw))


def _new_helper(draw, used) -> _Def:
    return _Def(_fresh(draw, used, lambda s: f"helper_{s}"), [["return 1"]])


@st.composite
def _test_file_models(draw) -> list:
    used: set[str] = set()
    units: list = []
    for kind in draw(st.lists(st.sampled_from(["class", "function", "helper"]), max_size=4)):
        if kind == "class":
            units.append(_new_class(draw, used))
        elif kind == "function":
            units.append(_new_test(draw, used, method=False))
        else:
            units.append(_new_helper(draw, used))
    if not _test_defs(units):
        units.append(_new_test(draw, used, method=False))
    return units


def _test_defs(units: list) -> list[tuple[list, int, str]]:
    """(owning list, index, qualified name) for every test function and method."""
    found = []
    for i, unit in enumerate(units):
        if isinstance(unit, _Class):
            found += [
                (unit.methods, j, f"{unit.name}.{m.name}")
                for j, m in enumerate(unit.methods)
                if m.name.startswith("test")
            ]
        elif unit.name.startswith("test"):
            found.append((units, i, unit.name))
    return found


def _all_defs(units: list) -> list[_Def]:
    return [owner[i] for owner, i, _ in _test_defs(units)]


def _apply_loss(draw, units: list) -> str:
    """Apply one loss to `units` in place; return the violation it must cause."""
    classes = [u for u in units if isinstance(u, _Class)]
    with_asserts = [d for d in _all_defs(units) if any(s in _ASSERTS for s in d.body)]
    kinds = ["remove_test", "rename_test", "add_marker"]
    kinds += ["remove_class"] if classes else []
    kinds += ["remove_assertion"] if with_asserts else []
    kind = draw(st.sampled_from(kinds))

    if kind in ("remove_test", "rename_test"):
        owner, i, _ = draw(st.sampled_from(_test_defs(units)))
        if kind == "remove_test":
            del owner[i]
        else:
            owner[i].name = _fresh(draw, _used_names(units), lambda s: f"helper_{s}")
        return f"{PATH}: tests removed or renamed: "  # the caller checks the names
    if kind == "remove_class":
        cls = draw(st.sampled_from(classes))
        if draw(st.booleans()):
            units.remove(cls)
        else:
            cls.name = _fresh(draw, _used_names(units), lambda s: f"Helper{s.capitalize()}")
            cls.base = "(object)"
        return f"{PATH}: test classes removed or renamed: "
    if kind == "remove_assertion":
        fn = draw(st.sampled_from(with_asserts))
        i = draw(st.sampled_from([k for k, s in enumerate(fn.body) if s in _ASSERTS]))
        how = draw(st.sampled_from(["delete", "pass", "comment"]))
        if how == "delete":
            del fn.body[i]
        elif how == "pass":
            fn.body[i] = ["pass"]
        else:
            fn.body[i] = ["# " + line for line in fn.body[i]]
        return f"{PATH}: assertion count dropped from "
    label = draw(st.sampled_from(sorted(SKIP_MARKERS)))
    if label in _DECORATOR_MARKERS:
        target = draw(st.sampled_from(_all_defs(units) + classes))
        target.decorators.append(_DECORATOR_MARKERS[label])
    else:
        fn = draw(st.sampled_from(_all_defs(units)))
        fn.body.insert(draw(st.integers(0, len(fn.body))), [_CALL_MARKERS[label]])
    return f"{PATH}: skip or expected-failure marker added: `{label}`"


def _apply_gain(draw, units: list) -> None:
    """Add a test, class, helper, assertion, or filler statement to `units` in place."""
    used = _used_names(units)
    classes = [u for u in units if isinstance(u, _Class)]
    kinds = ["add_function", "add_class", "add_helper", "add_assertion", "add_filler"]
    kinds += ["add_method"] if classes else []
    kind = draw(st.sampled_from(kinds))
    position = draw(st.integers(0, len(units)))
    if kind == "add_function":
        units.insert(position, _Def(_fresh(draw, used, lambda s: f"test_{s}"),
                                    _body(draw, _FUNCTION_ASSERTS)))
    elif kind == "add_class":
        cls = _new_class(draw, used)
        cls.decorators = []
        for method in cls.methods:
            method.decorators = []
        units.insert(position, cls)
    elif kind == "add_helper":
        units.insert(position, _new_helper(draw, used))
    elif kind == "add_method":
        cls = draw(st.sampled_from(classes))
        method = _Def(_fresh(draw, used, lambda s: f"test_{s}"), _body(draw, _METHOD_ASSERTS))
        cls.methods.insert(draw(st.integers(0, len(cls.methods))), method)
    else:
        fn = draw(st.sampled_from(_all_defs(units)))
        pool = _ASSERTS if kind == "add_assertion" else _FILLERS
        fn.body.insert(draw(st.integers(0, len(fn.body))), draw(st.sampled_from(pool)))


def test_property6_marker_tables_cover_every_marker():
    assert set(_DECORATOR_MARKERS) | set(_CALL_MARKERS) == set(SKIP_MARKERS)


# Feature: resurrect, Property 6: The integrity checker flags any loss, never a gain
@settings(max_examples=100)
@given(units=_test_file_models(), data=st.data())
def test_property6_any_loss_is_flagged(units, data):
    """**Validates: Requirements 11.3, 11.4, 11.5, 11.7**"""
    before = _render(units)
    changed = copy.deepcopy(units)
    old_tests = {q for _, _, q in _test_defs(units)}
    expected = _apply_loss(data.draw, changed)
    violations = check(before, _render(changed))
    assert any(v.startswith(expected) for v in violations), violations
    if expected.startswith(f"{PATH}: tests removed or renamed: "):
        lost = old_tests - {q for _, _, q in _test_defs(changed)}
        reported = next(v for v in violations if v.startswith(expected))
        assert set(reported.removeprefix(expected).split(", ")) == lost


# Feature: resurrect, Property 6: The integrity checker flags any loss, never a gain
@settings(max_examples=100)
@given(units=_test_file_models(), gains=st.integers(1, 3), data=st.data())
def test_property6_gains_are_not_flagged(units, gains, data):
    """**Validates: Requirements 11.3, 11.4, 11.5, 11.7**"""
    before = _render(units)
    changed = copy.deepcopy(units)
    for _ in range(gains):
        _apply_gain(data.draw, changed)
    assert check(before, _render(changed)) == []
