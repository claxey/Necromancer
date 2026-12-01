"""Detect Python 2 and removed-standard-library usage, line by line.

Python 2 files often won't parse as Python 3, so `ast` can't be relied on. Instead each
line is cleaned (string contents blanked, comments removed, triple-quoted regions
tracked across lines) and matched against a table of regex rules. Because the rule table
is data, adding a rule doesn't touch the scanner.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from necromancer.core.autopsy.models import Finding, Severity
from necromancer.core.index.files import iter_source_files

_PYPI_REMOVED = {
    "urllib2": "urllib.request / urllib.error",
    "ConfigParser": "configparser",
    "cPickle": "pickle",
    "StringIO": "io.StringIO",
    "cStringIO": "io.StringIO",
    "Queue": "queue",
    "HTMLParser": "html.parser",
    "httplib": "http.client",
    "urlparse": "urllib.parse",
}
_PY312_REMOVED = {
    "asyncore": "asyncio",
    "asynchat": "asyncio",
    "imp": "importlib",
    "distutils": "setuptools / packaging",
}

# `six.iteritems(d)` and `future.utils.iteritems(d)` are Python 3-safe helpers, not the
# removed dict method, so calls on those modules are excluded. Shared with the
# `py2-iteritems` fix in resurrect so detection and fixing stay in step.
_IGNORED_ITERITEMS_PREFIXES = r"(?<!\bsix)(?<!\butils)"


@dataclass(frozen=True)
class Rule:
    id: str
    regex: re.Pattern[str]
    message: str
    replacement: str
    severity: Severity
    use_raw: bool = False  # match the raw line (before strings are blanked)
    module_map: dict[str, str] | None = None  # per-module replacement, keyed by group "mod"


RULES: list[Rule] = [
    Rule("py2-print", re.compile(r"^\s*print(?:\s+[^(\s=]|\s*$)"),
         "print statement (Python 2)", "print(...)", "error"),
    Rule("py2-except-comma", re.compile(r"except\s+[\w.]+\s*,\s*\w+\s*:"),
         "except with a comma (Python 2)", "except X as e:", "error"),
    Rule("py2-raw-input", re.compile(r"\braw_input\s*\("),
         "raw_input was renamed", "input()", "error"),
    Rule("py2-xrange", re.compile(r"\bxrange\s*\("),
         "xrange was removed", "range()", "error"),
    Rule("py2-unicode", re.compile(r"\bunicode\s*\("),
         "unicode was removed", "str()", "error"),
    Rule("py2-basestring", re.compile(r"\bbasestring\b"),
         "basestring was removed", "str", "error"),
    # Excludes `six.` and `utils.` calls; see _IGNORED_ITERITEMS_PREFIXES.
    Rule("py2-iteritems",
         re.compile(_IGNORED_ITERITEMS_PREFIXES + r"\.iter(?:items|keys|values)\s*\("),
         "dict.iter* was removed", ".items() / .keys() / .values()", "error"),
    Rule("py2-has-key", re.compile(r"\.has_key\s*\("),
         "dict.has_key was removed", "key in d", "error"),
    Rule("py2-removed-module",
         re.compile(r"^\s*(?:import|from)\s+(?P<mod>urllib2|ConfigParser|cPickle|StringIO"
                    r"|cStringIO|Queue|HTMLParser|httplib|urlparse)\b"),
         "was removed or renamed in Python 3", "", "error", module_map=_PYPI_REMOVED),
    Rule("py2-ur-literal", re.compile(r"(?i)\bur['\"]"),
         "ur'' string literals were removed", 'r"..."', "error", use_raw=True),
    # A whole number with a leading zero, like 0755. Not part of a decimal (0.01),
    # exponent (1e05), hex (0x01), or name, and not all zeros (00 is valid Python 3).
    Rule("py2-octal", re.compile(r"(?<![\w.])0[0-7]*[1-7][0-7]*(?![\w.])"),
         "old octal literal (Python 2)", "0o...", "error"),
    Rule("py-removed-asyncore",
         re.compile(r"^\s*(?:import|from)\s+(?P<mod>asyncore|asynchat|imp|distutils)\b"),
         "was removed in Python 3.12", "", "warning", module_map=_PY312_REMOVED),
]


def clean_lines(text: str) -> list[str]:
    """One cleaned line per source line: string contents and comments become spaces.

    Length is preserved so column positions stay meaningful. Triple-quoted strings
    (docstrings) and one-quote strings continued with a backslash at the end of a line
    are tracked across line boundaries.
    """
    lines = text.splitlines()
    cleaned: list[str] = []
    in_triple: str | None = None
    in_str: str | None = None
    for line in lines:
        out: list[str] = []
        i, n = 0, len(line)
        continued = False
        while i < n:
            if in_triple is not None:
                if line.startswith(in_triple, i):
                    out.append("   ")
                    i += 3
                    in_triple = None
                else:
                    out.append(" ")
                    i += 1
                continue
            ch = line[i]
            if in_str is not None:
                if ch == "\\":
                    continued = i + 1 == n  # backslash-newline: the string goes on
                    out.append("  "[: n - i])
                    i += 2
                    continue
                out.append(" ")
                i += 1
                if ch == in_str:
                    in_str = None
                continue
            if ch == "#":
                break  # comment to end of line
            if line.startswith(('"""', "'''"), i):
                in_triple = line[i : i + 3]
                out.append("   ")
                i += 3
                continue
            if ch in ("'", '"'):
                in_str = ch
                out.append(" ")
                i += 1
                continue
            out.append(ch)
            i += 1
        if not continued:
            in_str = None
        cleaned.append("".join(out))
    return cleaned


def _finding(path: str, line_no: int, rule: Rule, match: re.Match[str]) -> Finding:
    message, replacement = rule.message, rule.replacement
    if rule.module_map is not None:
        mod = match.group("mod")
        replacement = rule.module_map.get(mod, replacement)
        message = f"`{mod}` {rule.message}"
    return Finding(
        path=path,
        line=line_no,
        rule_id=rule.id,
        pattern=match.group(0).strip(),
        message=message,
        replacement=replacement,
        severity=rule.severity,
    )


def scan_source(path: str, text: str) -> list[Finding]:
    """Findings for one Python source, newest line last."""
    raw_lines = text.splitlines()
    cleaned = clean_lines(text)
    findings: list[Finding] = []
    for line_no, (raw, clean) in enumerate(zip(raw_lines, cleaned, strict=True), start=1):
        for rule in RULES:
            match = rule.regex.search(raw if rule.use_raw else clean)
            if match:
                findings.append(_finding(path, line_no, rule, match))
    return findings


def scan_repo(repo_dir: Path) -> list[Finding]:
    """Findings across every `.py` file under `repo_dir`."""
    findings: list[Finding] = []
    for source in _python_files(repo_dir):
        findings.extend(scan_source(source.path, source.text))
    return findings


def _python_files(repo_dir: Path) -> Iterator:
    for source in iter_source_files(Path(repo_dir)):
        if source.path.endswith(".py"):
            yield source
