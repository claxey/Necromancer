"""Rule-based Python 2 fixes: pure text-in, text-out functions.

Every fix uses `legacy.clean_lines`, the same scanner the autopsy detector uses, to
decide where a match is real code. The edit itself is made on the original line, so
string contents and comments are never changed. Each fix matches only the Python 2
form it rewrites, so applying it twice gives the same text as applying it once.

To add a fix, write a `str -> str` function and add it to `RULE_FIXES` under the
autopsy rule id it repairs, at the position the ordering notes above `RULE_FIXES`
call for. `apply_rule_fixes` runs the table in insertion order.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from itertools import zip_longest
from typing import NamedTuple

from necromancer.core.autopsy.legacy import _IGNORED_ITERITEMS_PREFIXES, clean_lines

RuleFix = Callable[[str], str]
LineEdit = Callable[[str, str], str]  # (raw_code, clean_code) -> new raw_code


IndexedLineEdit = Callable[[int, str, str], str]  # (line_index, raw_code, clean_code)


def _edit_code_lines(text: str, edit: LineEdit) -> str:
    """Apply `edit` to the code part of every line and rejoin the text.

    `edit` receives the line's code (the original text up to any comment) and the
    same span from `clean_lines`, where string contents are blanked. It returns the
    new code. Line endings and trailing comments are kept exactly. A line whose
    cleaned form is longer than the original is left unchanged, because its columns
    no longer line up (a safety check; `clean_lines` keeps lengths equal).
    """
    return _edit_code_lines_at(text, lambda _index, code, clean: edit(code, clean))


def _edit_code_lines_at(text: str, edit: IndexedLineEdit) -> str:
    """`_edit_code_lines`, with the 0-based line index passed to `edit` first."""
    with_ends = text.splitlines(keepends=True)
    out: list[str] = []
    for index, (full, clean) in enumerate(zip(with_ends, clean_lines(text), strict=True)):
        raw = full.rstrip("\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")
        ending = full[len(raw) :]
        if len(clean) > len(raw):
            out.append(full)
            continue
        code, comment = raw[: len(clean)], raw[len(clean) :]
        out.append(edit(index, code, clean) + comment + ending)
    return "".join(out)


def _sub_code(text: str, pattern: re.Pattern[str], repl: Callable[[re.Match[str]], str]) -> str:
    """Replace each match of `pattern` found in real code with `repl(match)`.

    Matching runs on the cleaned line, so a match inside a string or comment is never
    seen. The replacement is spliced into the original line at the same columns.
    """

    def edit(code: str, clean: str) -> str:
        parts: list[str] = []
        last = 0
        for match in pattern.finditer(clean):
            parts.append(code[last : match.start()])
            parts.append(repl(match))
            last = match.end()
        parts.append(code[last:])
        return "".join(parts)

    return _edit_code_lines(text, edit)


# ---------- py2-print ----------

# `print` as the first word of a line of real code. Whether it is a statement is decided
# from the original text after it: an argument that starts with `(` or `=` is left alone,
# so `print(x)` never changes and the fix is idempotent.
_PRINT_START = re.compile(r"^(?P<indent>\s*)print(?=\s|$)")
_OPENERS, _CLOSERS = "([{", ")]}"


def _top_level_commas(clean: str) -> list[int] | None:
    """Columns of commas outside brackets, or None if the brackets don't balance."""
    depth = 0
    commas: list[int] = []
    for i, ch in enumerate(clean):
        if ch in _OPENERS:
            depth += 1
        elif ch in _CLOSERS:
            depth -= 1
            if depth < 0:
                return None
        elif ch == "," and depth == 0:
            commas.append(i)
    return commas if depth == 0 else None


def _split_args(raw: str, clean: str) -> list[str] | None:
    """Split `raw` on its top-level commas, located through `clean`."""
    commas = _top_level_commas(clean)
    if commas is None:
        return None
    bounds = [-1, *commas, len(raw)]
    return [raw[a + 1 : b].strip() for a, b in zip(bounds, bounds[1:], strict=False)]


def _ends_inside_triple_quote(code: str) -> bool:
    """True if a triple-quoted string opened on this line continues on the next one."""
    return clean_lines(code + "\nx")[1] != "x"


def _rewrite_print(code: str, clean: str) -> str:
    match = _PRINT_START.match(clean)
    if not match:
        return code
    # Stop at the first `;` so `print x; y = 1` only rewrites the print statement.
    semi = clean.find(";", match.end())
    stop = semi if semi != -1 else len(clean)
    segment = code[match.end() : stop]
    body = segment.strip()
    start = match.end() + len(segment) - len(segment.lstrip())
    end = start + len(body)
    body_clean = clean[start:end]
    if body.startswith(("(", "=")):
        return code  # already a call, or an assignment
    if body.endswith("\\") or _ends_inside_triple_quote(code):
        return code  # continues on the next line; leave it for review
    args = _split_args(body, body_clean) if body else []
    if args is None:
        return code  # unbalanced brackets: the statement spans lines
    keywords: list[str] = []
    if args and args[0].startswith(">>"):
        target = args.pop(0)[2:].strip()
        if not target:
            return code
        keywords.append(f"file={target}")
    if args and args[-1] == "":
        args.pop()  # trailing comma: Python 2 printed a space instead of a newline
        keywords.append('end=" "')
    if any(not arg for arg in args):
        return code  # an empty argument (like `print ,x`) isn't a form we know
    call = ", ".join(args + keywords)
    return f"{match.group('indent')}print({call}){code[end:]}"


def fix_print(text: str) -> str:
    """`print x` -> `print(x)`, `print >>f, x` -> `print(x, file=f)`, and
    `print x,` -> `print(x, end=" ")`. Multi-line print statements are left alone."""
    return _edit_code_lines(text, _rewrite_print)


# ---------- py2-except-comma ----------

# The exception type is a dotted name or a one-line tuple of dotted names. Both forms
# hold only word characters, dots, commas, and spaces, so the cleaned match is the same
# text as the original and can be reused in the replacement. `except X as e:` and
# `except (A, B):` have no comma after the type, so they never match.
_EXCEPT_COMMA = re.compile(
    r"\bexcept(?:\s+(?P<name>[\w.]+)|\s*(?P<tuple>\([\w.,\s]*\)))\s*,\s*(?P<var>\w+)\s*:"
)


def _rewrite_except(match: re.Match[str]) -> str:
    types = match.group("name") or match.group("tuple")
    return f"except {types} as {match.group('var')}:"


def fix_except_comma(text: str) -> str:
    """`except X, e:` -> `except X as e:` and `except (A, B), e:` -> `except (A, B) as e:`."""
    return _sub_code(text, _EXCEPT_COMMA, _rewrite_except)


# ---------- py2-raw-input, py2-xrange, py2-unicode, py2-basestring ----------

# The name as a whole word, matching the autopsy rules' `\b` patterns. Two forms the
# autopsy rules also flag are left alone because they are not the builtin: an attribute
# (`obj.unicode(`) and a definition (`def unicode(`). Renaming those would break a
# user's own method; the finding stays and goes to review instead.
_NOT_BUILTIN = r"(?<!\.)(?<!\bdef )"


def _builtin_name(name: str, *, call_only: bool) -> re.Pattern[str]:
    """`name` as a whole word, optionally only when followed by `(` (spaces allowed)."""
    tail = r"(?=\s*\()" if call_only else r"\b"
    return re.compile(rf"{_NOT_BUILTIN}\b{name}{tail}")


_RAW_INPUT = _builtin_name("raw_input", call_only=True)
_XRANGE = _builtin_name("xrange", call_only=True)
_UNICODE = _builtin_name("unicode", call_only=True)
_BASESTRING = _builtin_name("basestring", call_only=False)


def fix_raw_input(text: str) -> str:
    """`raw_input(` -> `input(`."""
    return _sub_code(text, _RAW_INPUT, lambda m: "input")


def fix_xrange(text: str) -> str:
    """`xrange(` -> `range(`."""
    return _sub_code(text, _XRANGE, lambda m: "range")


def fix_unicode(text: str) -> str:
    """`unicode(` -> `str(`."""
    return _sub_code(text, _UNICODE, lambda m: "str")


def fix_basestring(text: str) -> str:
    """`basestring` -> `str`, with or without a call (it's mostly used as a type)."""
    return _sub_code(text, _BASESTRING, lambda m: "str")


# ---------- py2-iteritems ----------

# The same match as the autopsy rule, including its exclusion of `six.iteritems(d)` and
# `future.utils.iteritems(d)`, which are Python 3-safe helpers. The `(` is a lookahead,
# so only `.iterX` is replaced and any space before the paren is kept.
_ITER_METHOD = re.compile(
    _IGNORED_ITERITEMS_PREFIXES + r"\.iter(?P<kind>items|keys|values)(?=\s*\()"
)


def fix_iteritems(text: str) -> str:
    """`.iteritems(` / `.iterkeys(` / `.itervalues(` -> `.items(` / `.keys(` / `.values(`."""
    return _sub_code(text, _ITER_METHOD, lambda m: f".{m.group('kind')}")


# ---------- py2-has-key ----------

# `d.has_key(k)` -> `k in d`. Only simple forms are rewritten; anything else is left
# unchanged so the finding stays and goes to review:
# - the receiver must be a name, dotted name, or subscript chain (`d`, `self.cache`,
#   `d[0]`). A call anywhere in it (`get().has_key(k)`, `d[f(x)].has_key(k)`) counts
#   as nested parentheses;
# - the argument must be on the same line, hold no parentheses, and have no top-level
#   comma.
#
# Precedence. `in` binds looser than arithmetic and chains with comparisons, so a bare
# `k in d` is only safe where a whole expression stands. The rewrite is unwrapped when
# the match is bounded on the left by the start of a statement, `if`, `elif`, `while`,
# `assert`, `return`, `and`, `or`, `=` (assignment), `(`, or `,`, and on the right by the
# end of a statement, `:`, `;`, `)`, `,`, `and`, or `or`. `not d.has_key(k)` with such a
# right boundary becomes `k not in d`. Everywhere else the rewrite is wrapped as
# `(k in d)`, so `d.has_key(k) == True` becomes `(k in d) == True` and `-d.has_key(k)`
# becomes `-(k in d)`. A line that continues a bracket or backslash from the line before
# has no statement start, and a line that continues onto the next has no statement end.
# A complex argument is wrapped too: `d.has_key(a + b)` becomes `(a + b) in d`.
_HAS_KEY = re.compile(r"\.has_key\s*\(")
_SIMPLE_ARG = re.compile(
    r"(?:[^\W\d]\w*(?:\.\w+)*|\d[\w.]*|[rRbBuUfF]{0,2}\s+)(?:\[[^\[\]]*\])*"
)
_LEFT_BOUND = re.compile(
    r"(?:(?<![\w.])(?:if|elif|while|assert|return|and|or)\s+|(?<![=!<>])=\s*|[(,]\s*)$"
)
_LEFT_NOT = re.compile(r"(?<![\w.])not\s+$")
_LEFT_IS_NOT = re.compile(r"(?<![\w.])is\s+not\s+$")
_RIGHT_BOUND = re.compile(r"\s*(?:[:;),]|(?:and|or)(?![\w.]))")


def _line_continuations(cleaned: list[str]) -> list[tuple[bool, bool]]:
    """(continues the previous line, continues onto the next line) for every line."""
    out: list[tuple[bool, bool]] = []
    depth = 0
    continued = False
    for clean in cleaned:
        starts = continued
        for ch in clean:
            if ch in _OPENERS:
                depth += 1
            elif ch in _CLOSERS:
                depth = max(depth - 1, 0)
        continued = depth > 0 or clean.rstrip().endswith("\\")
        out.append((starts, continued))
    return out


def _receiver_start(clean: str, dot: int) -> int | None:
    """Column where the receiver of `.has_key` at `dot` starts, or None if unsupported."""
    i = dot
    while i > 0:
        ch = clean[i - 1]
        if ch.isalnum() or ch in "._":
            i -= 1
        elif ch == "]":
            depth = 0
            j = i - 1
            while j >= 0:
                c = clean[j]
                if c in "()":
                    return None
                if c == "]":
                    depth += 1
                elif c == "[":
                    depth -= 1
                    if depth == 0:
                        break
                j -= 1
            else:
                return None
            i = j
        elif ch == ")":
            return None  # a call in the receiver
        else:
            break
    if i == dot or not (clean[i].isalpha() or clean[i] == "_"):
        return None
    return i


def _matching_close(clean: str, open_paren: int) -> int:
    """Column of the `)` closing the `(` at `open_paren`, or the line length if none."""
    depth = 0
    for i in range(open_paren, len(clean)):
        if clean[i] == "(":
            depth += 1
        elif clean[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return len(clean)


def _rewrite_has_key(code: str, clean: str, starts_continued: bool, ends_continued: bool) -> str:
    parts: list[str] = []
    last = 0
    # A match left unchanged for nested parentheses also blocks every match inside its
    # argument. Otherwise `d.has_key(e.has_key(k))` would become `d.has_key(k in e)`,
    # which a second pass would rewrite again.
    blocked_until = -1
    for match in _HAS_KEY.finditer(clean):
        dot, arg_start = match.start(), match.end()
        if dot < blocked_until:
            continue
        recv = _receiver_start(clean, dot)
        close = clean.find(")", arg_start)
        if close == -1 or "(" in clean[arg_start:close]:
            blocked_until = _matching_close(clean, arg_start - 1)
            continue  # nested parentheses, or the argument continues on the next line
        if recv is None or recv < last:
            continue
        arg_clean_full = clean[arg_start:close]
        if _top_level_commas(arg_clean_full) != []:
            continue  # a comma, or unbalanced brackets
        arg_full = code[arg_start:close]
        arg = arg_full.strip()
        if not arg:
            continue
        lead = len(arg_full) - len(arg_full.lstrip())
        if not _SIMPLE_ARG.fullmatch(arg_clean_full[lead : lead + len(arg)]):
            arg = f"({arg})"
        receiver = code[recv:dot]
        left, right = clean[:recv], clean[close + 1 :]
        right_bound = bool(_RIGHT_BOUND.match(right)) or (
            not right.strip() and not ends_continued
        )
        left_bound = bool(_LEFT_BOUND.search(left)) or (
            not left.strip() and not starts_continued
        )
        start = recv
        not_match = _LEFT_NOT.search(left)
        if right_bound and not_match and not _LEFT_IS_NOT.search(left):
            start = not_match.start()
            new = f"{arg} not in {receiver}"
        elif right_bound and left_bound:
            new = f"{arg} in {receiver}"
        else:
            new = f"({arg} in {receiver})"
        if start < last:
            continue
        parts.append(code[last:start])
        parts.append(new)
        last = close + 1
    parts.append(code[last:])
    return "".join(parts)


def fix_has_key(text: str) -> str:
    """`d.has_key(k)` -> `k in d`, wrapped as `(k in d)` where precedence could change.
    Matches with nested parentheses are left unchanged."""
    contexts = _line_continuations(clean_lines(text))
    return _edit_code_lines_at(
        text, lambda i, code, clean: _rewrite_has_key(code, clean, *contexts[i])
    )


# ---------- py2-removed-module ----------


@dataclass(frozen=True)
class _ModuleRewrite:
    """Where a removed module went and which of its names exist there.

    `names` are the Python 2 names that exist under the same name in `target`.
    `split_names` moved to `split_target` instead (only urllib2's exceptions).
    """

    target: str
    names: frozenset[str]
    split_target: str | None = None
    split_names: frozenset[str] = frozenset()


_URLLIB2_REQUEST = frozenset({
    "urlopen", "install_opener", "build_opener", "Request", "OpenerDirector",
    "BaseHandler", "HTTPDefaultErrorHandler", "HTTPRedirectHandler", "ProxyHandler",
    "HTTPPasswordMgr", "HTTPPasswordMgrWithDefaultRealm", "AbstractBasicAuthHandler",
    "HTTPBasicAuthHandler", "ProxyBasicAuthHandler", "AbstractDigestAuthHandler",
    "HTTPDigestAuthHandler", "ProxyDigestAuthHandler", "HTTPHandler", "HTTPSHandler",
    "HTTPCookieProcessor", "UnknownHandler", "FileHandler", "FTPHandler",
    "CacheFTPHandler", "HTTPErrorProcessor",
})  # fmt: skip

# The per-module templates. With `X` the removed module and `T` its entry here:
# - `import X` becomes `import T as X`, so `X.name` uses elsewhere keep working;
# - `import X as a` becomes `import T as a`, or `import T` when `a` already is `T`
#   (`import cPickle as pickle` -> `import pickle`);
# - `from X import n, m as k` becomes `from T import n, m as k`.
# Every name the code uses must be listed for its module, either imported by name or
# used as `alias.name` anywhere in the file; otherwise that import is left unchanged
# and the finding goes to review. That keeps the fix from writing an import that works
# but breaks at a later use, such as `ConfigParser.SafeConfigParser` (removed in 3.12)
# or `cStringIO.InputType` (no `io` equivalent).
_MODULE_REWRITE: dict[str, _ModuleRewrite] = {
    # urllib2 split in two. `from urllib2 import urlopen, HTTPError` becomes
    # `from urllib.request import urlopen; from urllib.error import HTTPError` on one
    # line, so later line numbers don't move. `import urllib2` becomes
    # `import urllib.request as urllib2`, which only covers the urllib.request names:
    # `urllib2.HTTPError` and `urllib2.URLError` resolve on urllib.request only
    # through an undocumented re-export, so a file using them is left unchanged.
    "urllib2": _ModuleRewrite(
        "urllib.request", _URLLIB2_REQUEST,
        "urllib.error", frozenset({"URLError", "HTTPError"}),
    ),
    # A plain rename. Python 3's ConfigParser is Python 2's SafeConfigParser, whose
    # own name was removed in 3.12, so SafeConfigParser is not listed.
    "ConfigParser": _ModuleRewrite("configparser", frozenset({
        "ConfigParser", "RawConfigParser", "Error", "NoSectionError",
        "DuplicateSectionError", "NoOptionError", "InterpolationError",
        "InterpolationDepthError", "InterpolationMissingOptionError",
        "InterpolationSyntaxError", "MissingSectionHeaderError", "ParsingError",
        "DEFAULTSECT", "MAX_INTERPOLATION_DEPTH",
    })),
    # The C accelerator is built into pickle in Python 3.
    "cPickle": _ModuleRewrite("pickle", frozenset({
        "dump", "dumps", "load", "loads", "Pickler", "Unpickler", "HIGHEST_PROTOCOL",
        "PickleError", "PicklingError", "UnpicklingError",
    })),
    "Queue": _ModuleRewrite("queue", frozenset({
        "Queue", "LifoQueue", "PriorityQueue", "Empty", "Full",
    })),
    # Both become io.StringIO, as the design specifies (`from io import StringIO`, or
    # `import io as StringIO` so `StringIO.StringIO()` still works). io.StringIO holds
    # text only; code that writes bytes into it fails at run time and is left to the
    # test run and the LLM fix loop.
    "StringIO": _ModuleRewrite("io", frozenset({"StringIO"})),
    "cStringIO": _ModuleRewrite("io", frozenset({"StringIO"})),
}  # fmt: skip

def fixable_module(name: str) -> bool:
    """True if `fix_removed_module` has a rewrite template for the removed module `name`.

    The autopsy flags more modules under `py2-removed-module` (`HTMLParser`, `httplib`,
    `urlparse`) than this fix rewrites, so the fix plan asks per module.
    """
    return name in _MODULE_REWRITE


_IMPORT_STMT = re.compile(r"(?P<head>\s*import\s+)(?P<items>\S.*?)\s*")
_FROM_STMT = re.compile(
    r"(?P<head>\s*from\s+)(?P<mod>\w+)(?P<mid>\s+import\s+)(?P<names>\S.*?)\s*"
)
_IMPORT_ITEM = re.compile(r"(?P<mod>[^\W\d]\w*(?:\.\w+)*)(?:\s+as\s+(?P<alias>[^\W\d]\w*))?")
_FROM_NAME = re.compile(r"(?P<name>[^\W\d]\w*)(?:\s+as\s+[^\W\d]\w*)?")


def _split_keep_space(text: str) -> list[tuple[str, str, str]]:
    """Split on commas into (leading space, item, trailing space) triples."""
    out: list[tuple[str, str, str]] = []
    for piece in text.split(","):
        core = piece.strip()
        lead = piece[: len(piece) - len(piece.lstrip())]
        out.append((lead, core, piece[len(lead) + len(core) :]))
    return out


def _rewrite_import_item(item: str, used: Callable[[str], set[str]]) -> str | None:
    """New text for one `X` / `X as a` item, the same text if not ours, None if unknown."""
    match = _IMPORT_ITEM.fullmatch(item)
    if match is None:
        return None
    rule = _MODULE_REWRITE.get(match.group("mod"))
    if rule is None:
        return item
    alias = match.group("alias") or match.group("mod")
    if not used(alias) <= rule.names:
        return item  # a use the target module doesn't provide: leave for review
    return rule.target if alias == rule.target else f"{rule.target} as {alias}"


def _rewrite_import(seg: str, used: Callable[[str], set[str]]) -> str:
    match = _IMPORT_STMT.fullmatch(seg)
    if match is None:
        return seg
    parts: list[str] = []
    for lead, core, trail in _split_keep_space(match.group("items")):
        new = _rewrite_import_item(core, used)
        if new is None:
            return seg  # not a simple one-line import (continuation, star, typo)
        parts.append(lead + new + trail)
    return seg[: match.start("items")] + ",".join(parts) + seg[match.end("items") :]


def _rewrite_from(seg: str) -> str:
    match = _FROM_STMT.fullmatch(seg)
    if match is None or (rule := _MODULE_REWRITE.get(match.group("mod"))) is None:
        return seg
    names = match.group("names")
    if names.startswith("("):
        if not names.endswith(")"):
            return seg  # the parenthesized list continues on the next line
        names = names[1:-1].strip().removesuffix(",")
    main: list[str] = []
    moved: list[str] = []
    for _lead, core, _trail in _split_keep_space(names):
        name = _FROM_NAME.fullmatch(core)
        if name is None:
            return seg  # `*`, a backslash continuation, or an empty item
        if name.group("name") in rule.names:
            main.append(core)
        elif name.group("name") in rule.split_names:
            moved.append(core)
        else:
            return seg  # a name the target module doesn't provide
    if not moved:
        target = rule.target
    elif not main:
        target = rule.split_target
    else:
        return (
            f"{match.group('head')}{rule.target}{match.group('mid')}{', '.join(main)}; "
            f"from {rule.split_target} import {', '.join(moved)}"
            f"{seg[match.end('names') :]}"
        )
    return seg[: match.start("mod")] + str(target) + seg[match.end("mod") :]


def fix_removed_module(text: str) -> str:
    """Rewrite imports of `urllib2`, `ConfigParser`, `cPickle`, `Queue`, `StringIO`, and
    `cStringIO` to their Python 3 modules, keeping `as` aliases (see `_MODULE_REWRITE`).

    Only one-line import statements are rewritten. `;`-separated statements on a line
    are handled one by one; a statement after a compound header (`try: import X`), a
    multi-line import, and `from X import *` are left unchanged.
    """
    cleaned = "\n".join(clean_lines(text))
    uses: dict[str, set[str]] = {}

    def used(alias: str) -> set[str]:
        if alias not in uses:
            pattern = re.compile(rf"(?<![\w.]){re.escape(alias)}\s*\.\s*([^\W\d]\w*)")
            uses[alias] = {m.group(1) for m in pattern.finditer(cleaned)}
        return uses[alias]

    def edit(code: str, clean: str) -> str:
        bounds = [-1, *(i for i, ch in enumerate(clean) if ch == ";"), len(clean)]
        segments: list[str] = []
        for a, b in zip(bounds, bounds[1:], strict=False):
            seg, seg_clean = code[a + 1 : b], clean[a + 1 : b]
            if seg == seg_clean:  # a statement holding a string is not an import
                seg = _rewrite_from(_rewrite_import(seg, used))
            segments.append(seg)
        return ";".join(segments)

    return _edit_code_lines(text, edit)


# ---------- py2-octal ----------

# The autopsy rule's regex, unchanged, so a fixed number is exactly a reported one. It
# never matches `0`, `00`, `0.5`, `0.01`, `1e010`, `0x1`, `0o755`, or a digit inside a
# name. A Python 2 long like `0755L` is not matched either (the `L` is a word character),
# so the detector doesn't report it and this fix leaves it alone for review.
_OCTAL = re.compile(r"(?<![\w.])0[0-7]*[1-7][0-7]*(?![\w.])")


def fix_octal(text: str) -> str:
    """`0755` -> `0o755`. Leading zeros after the first are kept (`0007` -> `0o007`)."""
    return _sub_code(text, _OCTAL, lambda m: "0o" + m.group(0)[1:])


# ---------- py2-ur-literal ----------

# `ur` as a whole word in real code, directly before a string's opening quote. The
# quote itself is blanked by `clean_lines`, so the match is on the cleaned prefix and
# the quote is checked in the original line. A `ur` that clean_lines kept is outside
# any string, so the quote after it opens a literal.
#
# Semantics: Python 2's `ur"\u1234"` still decoded `\u` and `\U` escapes; Python 3's
# `r"\u1234"` keeps them as six literal characters. The design keeps the `r` (raw is
# the more common intent, for regexes), so a literal relying on `\u` escapes changes
# meaning and needs review.
_UR_PREFIX = re.compile(r"(?i)\bu(?=r )")


def _rewrite_ur(code: str, clean: str) -> str:
    # `r ` on the cleaned line: the blanked position must be a quote in the original.
    drop = [m.start() for m in _UR_PREFIX.finditer(clean) if code[m.start() + 2] in "'\""]
    for start in reversed(drop):
        code = code[:start] + code[start + 1 :]
    return code


def fix_ur_literal(text: str) -> str:
    """`ur"..."` -> `r"..."` for any case of the prefix (`UR'...'` -> `R'...'`)."""
    return _edit_code_lines(text, _rewrite_ur)


# ---------- the table ----------

# `apply_rule_fixes` runs the fixes in this table's order, and the order is deliberate:
# - `py2-print` runs first. `fix_print` leaves a statement alone when its argument
#   starts with `(`, treating it as a call already. A fix that can put a `(` right after
#   `print` must therefore run after it: `fix_has_key` run first turns
#   `print d.has_key(k), x` into `print (k in d), x`, which `fix_print` then skips and
#   Python 3 reads as a tuple expression. Run in this order it becomes
#   `print(k in d, x)`. `print >>f, x` is also rewritten before any other rule sees it.
# - The renames (`raw_input`, `xrange`, `unicode`, `basestring`, `.iteritems`) come
#   next. They swap one name for another in place and don't interact with each other.
# - `py2-has-key` runs after them, as the last fix that reshapes expressions: it moves
#   the receiver and argument around (`d.has_key(k)` -> `k in d`), so it sees the final
#   names and no later fix re-reads the expression it built.
# - `py2-removed-module` only touches import statements, which no other fix edits, so
#   its position doesn't matter.
# - `py2-octal` and `py2-ur-literal` change one token in place and run last.
RULE_FIXES: dict[str, RuleFix] = {
    "py2-print": fix_print,
    "py2-except-comma": fix_except_comma,
    "py2-raw-input": fix_raw_input,
    "py2-xrange": fix_xrange,
    "py2-unicode": fix_unicode,
    "py2-basestring": fix_basestring,
    "py2-iteritems": fix_iteritems,
    "py2-has-key": fix_has_key,
    "py2-removed-module": fix_removed_module,
    "py2-octal": fix_octal,
    "py2-ur-literal": fix_ur_literal,
    # py-removed-asyncore is intentionally absent: it has no 1:1 replacement (Req 4.3).
}


class RuleFixResult(NamedTuple):
    """What `apply_rule_fixes` did to one file's text.

    `rule_ids` lists the rules that changed the text, in the order they ran.
    `lines_changed` maps each of those ids to the number of lines whose text that rule
    changed, for the change record. Every fix rewrites lines in place and never adds or
    removes one, so this count is both the lines added and the lines removed.
    """

    text: str
    rule_ids: list[str]
    lines_changed: dict[str, int]


def _count_changed_lines(before: str, after: str) -> int:
    """Number of line positions whose text (line ending included) differs."""
    old, new = before.splitlines(keepends=True), after.splitlines(keepends=True)
    return sum(a != b for a, b in zip_longest(old, new))


def apply_rule_fixes(text: str) -> RuleFixResult:
    """Apply every fix in `RULE_FIXES`, in table order (see the comment above it).

    Each fix runs on the previous fix's output. A rule that leaves the text unchanged
    is not reported. Running this on its own output changes nothing and reports no
    rules.
    """
    rule_ids: list[str] = []
    lines_changed: dict[str, int] = {}
    for rule_id, fix in RULE_FIXES.items():
        fixed = fix(text)
        if fixed != text:
            rule_ids.append(rule_id)
            lines_changed[rule_id] = _count_changed_lines(text, fixed)
            text = fixed
    return RuleFixResult(text, rule_ids, lines_changed)
