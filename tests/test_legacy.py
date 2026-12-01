import pytest

from necromancer.core.autopsy.legacy import clean_lines, scan_repo, scan_source
from tests.helpers import FIXTURE_DIR, expected_findings


def rule_ids(text):
    return [f.rule_id for f in scan_source("x.py", text)]


# ---------- the fixture: every expected finding, and nothing else ----------


def test_scan_repo_matches_markers_exactly():
    found = {(f.path, f.line, f.rule_id) for f in scan_repo(FIXTURE_DIR)}
    assert found == expected_findings()


def test_findings_carry_replacements():
    findings = scan_repo(FIXTURE_DIR)
    by_rule = {f.rule_id for f in findings}
    assert "py2-print" in by_rule
    # the urllib2 import maps to its specific replacement
    urllib2 = next(f for f in findings if f.pattern == "import urllib2")
    assert urllib2.rule_id == "py2-removed-module"
    assert "urllib.request" in urllib2.replacement
    assert urllib2.severity == "error"
    # the Python 3.12 removals are warnings, not errors
    removed_312 = [f for f in findings if f.rule_id == "py-removed-asyncore"]
    assert removed_312 and all(f.severity == "warning" for f in removed_312)


# ---------- each rule fires on a positive line ----------


@pytest.mark.parametrize(
    ("line", "rule_id"),
    [
        ('print "hi"', "py2-print"),
        ("print", "py2-print"),
        ("except IOError, e:", "py2-except-comma"),
        ("x = raw_input()", "py2-raw-input"),
        ("for i in xrange(10):", "py2-xrange"),
        ("s = unicode(x)", "py2-unicode"),
        ("isinstance(x, basestring)", "py2-basestring"),
        ("d.iteritems()", "py2-iteritems"),
        ("d.iterkeys()", "py2-iteritems"),
        ("d.has_key('k')", "py2-has-key"),
        ("import urllib2", "py2-removed-module"),
        ("from StringIO import StringIO", "py2-removed-module"),
        ('p = ur"\\d+"', "py2-ur-literal"),
        ("mode = 0755", "py2-octal"),
        ("import imp", "py-removed-asyncore"),
        ("from distutils.core import setup", "py-removed-asyncore"),
    ],
)
def test_each_rule_matches(line, rule_id):
    assert rule_id in rule_ids(line)


# ---------- modern code is not flagged ----------


@pytest.mark.parametrize(
    "line",
    [
        'print("done")',
        "printer = 1",
        "print = 1",
        "d.items()",
        "range(10)",
        "str(x)",
        "import os",
        "from urllib.request import urlopen",
        "mode = 0o755",
        "value = 0",
        "count = 2024",
        "x = 1.0",
        # decimals and other literals that merely contain "0<digit>" (seen in jina-ai/serve)
        "await asyncio.sleep(0.01)",
        "time.sleep(0.001)",
        "delay = 0.05",
        "x = 01.5",
        "big = 1e05",
        "mask = 0x01",
        "z = 05j",
        "zero = 00",
        "items[0]",
        "version_01 = 1",
        "except (IOError, OSError) as e:",
        'r = r"\\d+"',
        'b = b"bytes"',
        # Python 2/3 compatibility helpers are not Python 2-only code
        "for k, v in six.iteritems(kwargs):",
        "keys = six.iterkeys(d)",
        "vals = list(six.itervalues( d ))",
        "for k, v in future.utils.iteritems(d):",
        "from future.utils import iteritems",
    ],
)
def test_modern_code_is_clean(line):
    assert rule_ids(line) == []


@pytest.mark.parametrize(
    "line",
    [
        "for k, v in kwargs.iteritems():",
        "x = mysix.iteritems()",  # a name that merely ends in "six"
        "data.iterkeys()",
        "obj.utils_map.itervalues()",
    ],
)
def test_real_dict_iter_methods_still_flagged(line):
    assert rule_ids(line) == ["py2-iteritems"]


@pytest.mark.parametrize(
    "line",
    ["mode = 0755", "os.chmod(path, 0644)", "x = -05", "perms = (0700, 0600)", "f(007)"],
)
def test_real_octal_literals_still_flagged(line):
    assert "py2-octal" in rule_ids(line)


# ---------- strings, comments, and docstrings are ignored ----------


def test_pattern_inside_string_is_ignored():
    assert rule_ids('html = "never call xrange( here"') == []


def test_pattern_inside_comment_is_ignored():
    assert rule_ids("x = 1  # print foo and raw_input() and xrange()") == []


def test_pattern_inside_docstring_is_ignored():
    text = '"""\nuse print foo and xrange(10) and unicode(x)\n"""\nx = 1\n'
    assert scan_source("x.py", text) == []


def test_real_code_after_docstring_is_still_scanned():
    text = '"""docs mention print foo"""\nprint "real"\n'
    findings = scan_source("x.py", text)
    assert [f.line for f in findings] == [2]
    assert findings[0].rule_id == "py2-print"


def test_multiline_string_tracked_across_lines():
    text = 'x = """\nprint inside\n"""\nd.has_key(k)\n'
    findings = scan_source("x.py", text)
    assert [(f.line, f.rule_id) for f in findings] == [(4, "py2-has-key")]


# ---------- clean_lines keeps line count and blanks the right spans ----------


def test_clean_lines_preserves_line_count():
    text = "a = 1\n# comment\n'''\ntriple\n'''\nb = 2\n"
    assert len(clean_lines(text)) == len(text.splitlines())


def test_clean_lines_blanks_string_and_comment_content():
    (cleaned,) = clean_lines('x = "secret"  # note')
    assert "secret" not in cleaned
    assert "note" not in cleaned
    assert cleaned.startswith("x = ")


def test_clean_lines_keeps_code_outside_strings():
    (cleaned,) = clean_lines('call("arg", flag)')
    assert "arg" not in cleaned
    assert "flag" in cleaned


def test_clean_lines_follows_a_backslash_continued_string():
    text = "x = 'print a\\\nprint b' + c\ny = 1\n"
    first, second, third = clean_lines(text)
    assert first == "x =          "
    assert second == "         + c"
    assert third == "y = 1"
