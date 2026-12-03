import ast
import importlib
import re

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from necromancer.core.autopsy.legacy import scan_source
from necromancer.core.resurrect.rules import (
    _MODULE_REWRITE,
    RULE_FIXES,
    _sub_code,
    apply_rule_fixes,
    fix_basestring,
    fix_except_comma,
    fix_has_key,
    fix_iteritems,
    fix_octal,
    fix_print,
    fix_raw_input,
    fix_removed_module,
    fix_unicode,
    fix_ur_literal,
    fix_xrange,
)

# ---------- fix_print: positive cases ----------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('print "hi"\n', 'print("hi")\n'),
        ("print x\n", "print(x)\n"),
        ("print\n", "print()\n"),
        ("print a, b, c\n", "print(a, b, c)\n"),
        ('print "a, b", f(x, y)\n', 'print("a, b", f(x, y))\n'),
        ("print x,\n", 'print(x, end=" ")\n'),
        ("print a, b,\n", 'print(a, b, end=" ")\n'),
        ('print >>sys.stderr, "oops"\n', 'print("oops", file=sys.stderr)\n'),
        ("print >> f, a, b\n", "print(a, b, file=f)\n"),
        ("print >>f, x,\n", 'print(x, file=f, end=" ")\n'),
        ("print >>f\n", "print(file=f)\n"),
        ("    print x\n", "    print(x)\n"),
        ("print x  # say it\n", "print(x)  # say it\n"),
        ("print x; y = 1\n", "print(x); y = 1\n"),
        ("print 'a' % (b,)\n", "print('a' % (b,))\n"),
        ("print x\r\n", "print(x)\r\n"),
        ("print x", "print(x)"),
    ],
)
def test_fix_print_rewrites_statements(before, after):
    assert fix_print(before) == after


def test_fix_print_keeps_other_lines_byte_for_byte():
    text = "def f(x):\n    '''Doc.'''\n    print x\n    return x  # done\n"
    assert fix_print(text) == "def f(x):\n    '''Doc.'''\n    print(x)\n    return x  # done\n"


def test_fixed_print_forms_parse_as_python3():
    text = 'import sys\nx = 1\nprint x\nprint x,\nprint >>sys.stderr, "e", x\nprint\n'
    ast.parse(fix_print(text))


# ---------- fix_print: negative cases ----------


@pytest.mark.parametrize(
    "text",
    [
        's = "print x"\n',
        "s = 'print >>f, x'\n",
        "# print x\n",
        "x = 1  # print x\n",
        '"""\nprint x\n"""\n',
        "def f():\n    '''Usage:\n    print x,\n    '''\n",
        "print(x)\n",
        "print (x)\n",
        "print = log\n",
        "printer x\n",
        "x.print y\n",
        'print """start\nprint x\n"""\n',
        "print foo(a,\n          b)\n",
        "print a, \\\n    b\n",
    ],
)
def test_fix_print_leaves_strings_comments_and_calls_alone(text):
    assert fix_print(text) == text


# ---------- fix_print: idempotence ----------


@pytest.mark.parametrize(
    "text",
    [
        "print x\n",
        "print a, b\n",
        "print x,\n",
        "print >>f, x\n",
        "print >>f, x,\n",
        "print\n",
        'print "a", 1  # c\nprint(y)\n',
    ],
)
def test_fix_print_is_idempotent(text):
    once = fix_print(text)
    assert once != text
    assert fix_print(once) == once


# ---------- fix_except_comma ----------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("except ValueError, e:\n", "except ValueError as e:\n"),
        ("    except os.error, err:\n", "    except os.error as err:\n"),
        ("except (A, B), e:\n", "except (A, B) as e:\n"),
        ("except(A, b.C), e:\n", "except (A, b.C) as e:\n"),
        ("except  KeyError ,e :\n", "except KeyError as e:\n"),
        ("except IOError, e:  # oops, e\n", "except IOError as e:  # oops, e\n"),
        ("except IOError, e: pass\n", "except IOError as e: pass\n"),
        ("except IOError, e:\r\n", "except IOError as e:\r\n"),
    ],
)
def test_fix_except_comma_rewrites_clauses(before, after):
    assert fix_except_comma(before) == after


def test_fixed_except_parses_as_python3():
    text = (
        "try:\n    pass\n"
        "except ValueError, e:\n    pass\n"
        "except (KeyError, OSError), e:\n    pass\n"
    )
    ast.parse(fix_except_comma(text))


@pytest.mark.parametrize(
    "text",
    [
        's = "except ValueError, e:"\n',
        "# except ValueError, e:\n",
        "x = 1  # except (A, B), e:\n",
        '"""\nexcept ValueError, e:\n"""\n',
        "except ValueError as e:\n",
        "except (A, B) as e:\n",
        "except (A, B):\n",
        "except ValueError:\n",
        "except:\n",
        "myexcept X, e:\n",
    ],
)
def test_fix_except_comma_leaves_strings_comments_and_py3_alone(text):
    assert fix_except_comma(text) == text


@pytest.mark.parametrize(
    "text",
    ["except ValueError, e:\n", "except (A, B), e:\n", "try:\n    x\nexcept os.error, e:\n    y\n"],
)
def test_fix_except_comma_is_idempotent(text):
    once = fix_except_comma(text)
    assert once != text
    assert fix_except_comma(once) == once


# ---------- word-boundary renames ----------


@pytest.mark.parametrize(
    ("fix", "before", "after"),
    [
        (fix_raw_input, 'name = raw_input("Name? ")\n', 'name = input("Name? ")\n'),
        (fix_raw_input, "x = int(raw_input())\n", "x = int(input())\n"),
        (fix_raw_input, "x = raw_input ()\n", "x = input ()\n"),
        (fix_xrange, "for i in xrange(10):\n", "for i in range(10):\n"),
        (fix_xrange, "r = list(xrange(1, n))  # xrange\n", "r = list(range(1, n))  # xrange\n"),
        (fix_xrange, "a = xrange(2) + [xrange(3)]\n", "a = range(2) + [range(3)]\n"),
        (fix_unicode, "s = unicode(x)\n", "s = str(x)\n"),
        (fix_unicode, 's = unicode("a") + unicode(b)\n', 's = str("a") + str(b)\n'),
        (fix_basestring, "isinstance(x, basestring)\n", "isinstance(x, str)\n"),
        (fix_basestring, "types = (basestring, int)\n", "types = (str, int)\n"),
        (fix_basestring, "t = basestring\r\n", "t = str\r\n"),
    ],
)
def test_word_fixes_rewrite_builtins(fix, before, after):
    assert fix(before) == after


@pytest.mark.parametrize(
    ("fix", "text"),
    [
        # names that only contain the word
        (fix_raw_input, "my_raw_input()\n"),
        (fix_raw_input, "raw_input_helper()\n"),
        (fix_xrange, "my_xrange(3)\n"),
        (fix_xrange, "xrange_helper(3)\n"),
        (fix_unicode, "from __future__ import unicode_literals\n"),
        (fix_unicode, "to_unicode(x)\n"),
        (fix_basestring, "my_basestring = 1\n"),
        (fix_basestring, "basestring_types = ()\n"),
        # attributes and definitions are someone else's name, not the builtin
        (fix_unicode, "s = obj.unicode(x)\n"),
        (fix_xrange, "self.xrange(3)\n"),
        (fix_raw_input, "    def raw_input(self):\n"),
        (fix_unicode, "def unicode(self):\n"),
        (fix_basestring, "x = mod.basestring\n"),
        # bare names that aren't calls (call-only rules)
        (fix_xrange, "r = xrange\n"),
        (fix_unicode, "unicode = str\n"),
        (fix_raw_input, "prompt = raw_input\n"),
        # strings and comments
        (fix_raw_input, 's = "raw_input()"\n'),
        (fix_xrange, "# for i in xrange(3):\n"),
        (fix_unicode, "x = 1  # unicode(x)\n"),
        (fix_basestring, "'''\nisinstance(x, basestring)\n'''\n"),
        (fix_basestring, "s = 'basestring'\n"),
    ],
)
def test_word_fixes_leave_other_names_strings_and_comments_alone(fix, text):
    assert fix(text) == text


@pytest.mark.parametrize(
    ("fix", "text"),
    [
        (fix_raw_input, "x = raw_input()\n"),
        (fix_xrange, "for i in xrange(3): pass\n"),
        (fix_unicode, "s = unicode(x)\n"),
        (fix_basestring, "isinstance(x, basestring)\n"),
    ],
)
def test_word_fixes_are_idempotent(fix, text):
    once = fix(text)
    assert once != text
    assert fix(once) == once


def test_word_fixes_clear_the_matching_findings():
    text = (
        "name = raw_input()\n"
        "for i in xrange(3):\n"
        "    s = unicode(i)\n"
        "ok = isinstance(s, basestring)\n"
    )
    rule_ids = {"py2-raw-input", "py2-xrange", "py2-unicode", "py2-basestring"}
    assert {f.rule_id for f in scan_source("a.py", text)} == rule_ids
    fixed, changed, _ = apply_rule_fixes(text)
    assert changed == ["py2-raw-input", "py2-xrange", "py2-unicode", "py2-basestring"]
    assert not {f.rule_id for f in scan_source("a.py", fixed)} & rule_ids
    ast.parse(fixed)


# ---------- fix_iteritems ----------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("for k, v in d.iteritems():\n", "for k, v in d.items():\n"),
        ("ks = list(d.iterkeys())\n", "ks = list(d.keys())\n"),
        ("vs = sorted(self.data.itervalues())\n", "vs = sorted(self.data.values())\n"),
        ("x = d.iteritems ()\n", "x = d.items ()\n"),
        ("a = f().iterkeys() + g[0].itervalues()\n", "a = f().keys() + g[0].values()\n"),
        ("for k in d.iterkeys():  # d.iterkeys()\n", "for k in d.keys():  # d.iterkeys()\n"),
        ("x = d.iteritems()\r\n", "x = d.items()\r\n"),
    ],
)
def test_fix_iteritems_rewrites_dict_methods(before, after):
    assert fix_iteritems(before) == after


@pytest.mark.parametrize(
    "text",
    [
        # Python 3-safe helpers from six and future
        "for k, v in six.iteritems(d):\n",
        "ks = six.iterkeys(d)\n",
        "vs = future.utils.itervalues(d)\n",
        "from future.utils import iteritems\nfor k, v in iteritems(d):\n",
        # strings and comments
        's = "d.iteritems()"\n',
        "# for k, v in d.iteritems():\n",
        "'''\nd.itervalues()\n'''\n",
        # not a call, or a different name
        "f = d.iteritems\n",
        "d.iteritems_sorted()\n",
        "d.items()\n",
    ],
)
def test_fix_iteritems_leaves_six_strings_comments_and_py3_alone(text):
    assert fix_iteritems(text) == text


def test_fix_iteritems_is_idempotent():
    text = "for k, v in d.iteritems():\n    s = six.iteritems(e)\n"
    once = fix_iteritems(text)
    assert once == "for k, v in d.items():\n    s = six.iteritems(e)\n"
    assert fix_iteritems(once) == once


def test_fix_iteritems_clears_the_matching_findings():
    text = "for k in d.iterkeys():\n    v = list(d.itervalues())\npairs = d.iteritems()\n"
    assert {f.rule_id for f in scan_source("a.py", text)} == {"py2-iteritems"}
    fixed, changed, _ = apply_rule_fixes(text)
    assert changed == ["py2-iteritems"]
    assert not {f.rule_id for f in scan_source("a.py", fixed)} & {"py2-iteritems"}
    ast.parse(fixed)


# ---------- fix_has_key ----------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # whole expressions: unwrapped
        ("if d.has_key(k):\n", "if k in d:\n"),
        ("    elif d.has_key(k):\n", "    elif k in d:\n"),
        ("while d.has_key(k): pass\n", "while k in d: pass\n"),
        ('assert d.has_key(k), "missing"\n', 'assert k in d, "missing"\n'),
        ("return d.has_key(k)\n", "return k in d\n"),
        ("found = d.has_key(k)\n", "found = k in d\n"),
        ("d.has_key(k)\n", "k in d\n"),
        ("ok = x and d.has_key(k)\n", "ok = x and k in d\n"),
        ("if d.has_key(a) or e.has_key(b):\n", "if a in d or b in e:\n"),
        ("f(d.has_key(k), 1)\n", "f(k in d, 1)\n"),
        ("x = d.has_key(k); y = 1\n", "x = k in d; y = 1\n"),
        # receivers
        ("if self.cache.has_key(k):\n", "if k in self.cache:\n"),
        ("if d[0].has_key(k):\n", "if k in d[0]:\n"),
        ("if d['a'][i].has_key(k):\n", "if k in d['a'][i]:\n"),
        # arguments
        ('if d.has_key("a(b"):\n', 'if "a(b" in d:\n'),
        ("if d.has_key(a[0]):\n", "if a[0] in d:\n"),
        ("if d.has_key(a + b):\n", "if (a + b) in d:\n"),
        ("if d.has_key (k):\n", "if k in d:\n"),
        # not
        ("if not d.has_key(k):\n", "if k not in d:\n"),
        ("ok = x or not d.has_key(k)\n", "ok = x or k not in d\n"),
        ("if not d.has_key(k) == True:\n", "if not (k in d) == True:\n"),
        ("if x is not d.has_key(k):\n", "if x is not (k in d):\n"),
        # precedence could change: wrapped
        ("if d.has_key(k) == True:\n", "if (k in d) == True:\n"),
        ("n = -d.has_key(k)\n", "n = -(k in d)\n"),
        ("n = 1 + d.has_key(k)\n", "n = 1 + (k in d)\n"),
        ("if x == d.has_key(k):\n", "if x == (k in d):\n"),
        ("y = a if d.has_key(k) else b\n", "y = a if (k in d) else b\n"),
        # comments and line endings kept
        ("if d.has_key(k):  # d.has_key(k)\n", "if k in d:  # d.has_key(k)\n"),
        ("if d.has_key(k):\r\n", "if k in d:\r\n"),
    ],
)
def test_fix_has_key_rewrites_simple_calls(before, after):
    assert fix_has_key(before) == after


def test_fix_has_key_wraps_on_continuation_lines():
    # A bare `k in d` here would join `a + k in d`, a comparison chain.
    text = "x = (a +\n     d.has_key(k))\ny = a + \\\n    d.has_key(k)\n"
    assert fix_has_key(text) == "x = (a +\n     (k in d))\ny = a + \\\n    (k in d)\n"
    text = "z = (d.has_key(k)\n     == 1)\n"
    assert fix_has_key(text) == "z = ((k in d)\n     == 1)\n"


@pytest.mark.parametrize(
    "text",
    [
        # nested parentheses in the argument or the receiver
        "if d.has_key(f(k)):\n",
        "if d.has_key((a, b)):\n",
        "if get().has_key(k):\n",
        "if d[f(x)].has_key(k):\n",
        "if (d).has_key(k):\n",
        # arguments that span lines, are empty, or have a comma
        "if d.has_key(\n        k):\n",
        "d.has_key()\n",
        "d.has_key(a, b)\n",
        # receivers that aren't names
        "'abc'.has_key(k)\n",
        "{}.has_key(k)\n",
        # strings and comments
        's = "d.has_key(k)"\n',
        "# if d.has_key(k):\n",
        "'''\nd.has_key(k)\n'''\n",
        # not a call, or a different name
        "f = d.has_key\n",
        "d.has_keys(k)\n",
        "if k in d:\n",
    ],
)
def test_fix_has_key_leaves_nested_strings_comments_and_py3_alone(text):
    assert fix_has_key(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "if d.has_key(k):\n",
        "if not d.has_key(k):\n",
        "n = -d.has_key(k) + d.has_key(f(x))\n",
        "if d.has_key(f(k)):\n    x = d.has_key(e.has_key(k))\n",
    ],
)
def test_fix_has_key_is_idempotent(text):
    once = fix_has_key(text)
    assert fix_has_key(once) == once


def test_fix_has_key_clears_the_matching_findings():
    text = (
        "if d.has_key(k):\n"
        "    ok = not self.cache.has_key(k)\n"
        "n = d[0].has_key(k) == True\n"
        "skip = get().has_key(k)\n"
    )
    before = [f.line for f in scan_source("a.py", text) if f.rule_id == "py2-has-key"]
    assert before == [1, 2, 3, 4]
    fixed, changed, _ = apply_rule_fixes(text)
    assert changed == ["py2-has-key"]
    after = [f.line for f in scan_source("a.py", fixed) if f.rule_id == "py2-has-key"]
    assert after == [4]  # the nested receiver stays for review
    ast.parse(fixed)


# ---------- fix_removed_module ----------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("import urllib2 as u2\n", "import urllib.request as u2\n"),
        ("from urllib2 import urlopen\n", "from urllib.request import urlopen\n"),
        ("import urllib2\nurllib2.urlopen(u)\n",
         "import urllib.request as urllib2\nurllib2.urlopen(u)\n"),
        ("from urllib2 import urlopen, HTTPError\n",
         "from urllib.request import urlopen; from urllib.error import HTTPError\n"),
        ("from urllib2 import URLError as E\n", "from urllib.error import URLError as E\n"),
        ("from urllib2 import (Request, urlopen)\n",
         "from urllib.request import (Request, urlopen)\n"),
        ("import ConfigParser\nc = ConfigParser.ConfigParser()\n",
         "import configparser as ConfigParser\nc = ConfigParser.ConfigParser()\n"),
        ("from ConfigParser import RawConfigParser\n",
         "from configparser import RawConfigParser\n"),
        ("import cPickle as pickle\n", "import pickle\n"),
        ("import cPickle\n", "import pickle as cPickle\n"),
        ("import Queue\nq = Queue.Queue()\n", "import queue as Queue\nq = Queue.Queue()\n"),
        ("from Queue import Queue, Empty\n", "from queue import Queue, Empty\n"),
        ("from StringIO import StringIO\n", "from io import StringIO\n"),
        ("from cStringIO import StringIO as SIO\n", "from io import StringIO as SIO\n"),
        ("import cStringIO\nb = cStringIO.StringIO()\n",
         "import io as cStringIO\nb = cStringIO.StringIO()\n"),
        ("import StringIO\n", "import io as StringIO\n"),
        ("import os, urllib2\n", "import os, urllib.request as urllib2\n"),
        ("import os, cPickle as pickle, sys\n", "import os, pickle, sys\n"),
        ("import cPickle as pickle  # fast\n", "import pickle  # fast\n"),
        ("import cPickle; import Queue\n", "import pickle as cPickle; import queue as Queue\n"),
        ("def f():\n    import cPickle as pickle\n",
         "def f():\n    import pickle\n"),
    ],
)  # fmt: skip
def test_fix_removed_module_rewrites_imports(before, after):
    assert fix_removed_module(before) == after
    ast.parse(after)


def test_fix_removed_module_keeps_try_except_fallbacks_working():
    text = (
        "try:\n"
        "    import cPickle as pickle\n"
        "except ImportError:\n"
        "    import pickle\n"
        "try:\n"
        "    from cStringIO import StringIO\n"
        "except ImportError:\n"
        "    from StringIO import StringIO\n"
    )
    fixed = fix_removed_module(text)
    assert fixed == (
        "try:\n"
        "    import pickle\n"
        "except ImportError:\n"
        "    import pickle\n"
        "try:\n"
        "    from io import StringIO\n"
        "except ImportError:\n"
        "    from io import StringIO\n"
    )
    namespace: dict = {}
    exec(fixed, namespace)  # runs on Python 3: every import resolves
    assert namespace["pickle"].loads(namespace["pickle"].dumps(1)) == 1
    assert namespace["StringIO"]("x").read() == "x"


@pytest.mark.parametrize(
    "text",
    [
        # Uses the target module lacks under that name: left for review.
        "import urllib2\ntry:\n    urllib2.urlopen(u)\nexcept urllib2.HTTPError:\n    pass\n",
        "import ConfigParser\nc = ConfigParser.SafeConfigParser()\n",
        "from ConfigParser import SafeConfigParser\n",
        "import cStringIO\nt = cStringIO.InputType\n",
        "from urllib2 import urlopen, quote\n",
        # Forms the fix doesn't parse.
        "from urllib2 import *\n",
        "from urllib2 import (urlopen,\n    Request)\n",
        "from urllib2 import urlopen, \\\n    Request\n",
        "try: import cPickle as pickle\nexcept ImportError: import pickle\n",
        # Strings, comments, and modules outside the table.
        "s = 'import urllib2'\n",
        "# import cPickle\n",
        '"""\nimport Queue\n"""\n',
        "import asyncore\n",
        "import httplib\n",
        "import urllib.request as urllib2\nimport pickle\n",
    ],
)
def test_fix_removed_module_leaves_unsafe_forms_strings_and_py3_alone(text):
    assert fix_removed_module(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "import urllib2\n",
        "import cPickle\n",
        "from urllib2 import urlopen, HTTPError\n",
        "import os, Queue as q, StringIO\n",
    ],
)
def test_fix_removed_module_is_idempotent(text):
    once = fix_removed_module(text)
    assert once != text
    assert fix_removed_module(once) == once


def test_fix_removed_module_clears_the_matching_findings():
    text = (
        "import urllib2 as u2\n"
        "from urllib2 import urlopen, HTTPError\n"
        "import ConfigParser\n"
        "import cPickle as pickle\n"
        "from Queue import Queue\n"
        "from StringIO import StringIO\n"
        "import cStringIO\n"
        "import asyncore\n"
    )
    findings = scan_source("a.py", text)
    before = [f.line for f in findings if f.rule_id == "py2-removed-module"]
    assert before == [1, 2, 3, 4, 5, 6, 7]
    fixed, changed, _ = apply_rule_fixes(text)
    assert changed == ["py2-removed-module"]
    after = scan_source("a.py", fixed)
    assert [f.line for f in after if f.rule_id == "py2-removed-module"] == []
    assert [f.line for f in after if f.rule_id == "py-removed-asyncore"] == [8]
    ast.parse(fixed)


def test_module_templates_name_real_python3_attributes():
    for rule in _MODULE_REWRITE.values():
        for target, names in ((rule.target, rule.names), (rule.split_target, rule.split_names)):
            if target is None:
                continue
            module = importlib.import_module(target)
            missing = sorted(n for n in names if not hasattr(module, n))
            assert missing == [], f"{target} lacks {missing}"


# ---------- fix_octal ----------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("os.chmod(p, 0755)\n", "os.chmod(p, 0o755)\n"),
        ("mode = 07\n", "mode = 0o7\n"),
        ("mode = 0007\n", "mode = 0o007\n"),
        ("x = -0644\n", "x = -0o644\n"),
        ("y = x[0755]\n", "y = x[0o755]\n"),
        ("a, b = 0644, 0755  # 0600\n", "a, b = 0o644, 0o755  # 0600\n"),
    ],
)
def test_fix_octal_rewrites_old_octals(before, after):
    assert fix_octal(before) == after


@pytest.mark.parametrize(
    "text",
    [
        "x = 0\n",
        "x = 00\n",
        "x = 0.5\n",
        "x = 0.01\n",
        "x = 1e010\n",
        "x = 0x1\n",
        "x = 0o755\n",
        "x = 08\n",
        "v0755 = f0755\n",
        "x = 0755L\n",  # a py2 long: the detector doesn't report it, so it's left
        's = "0755"\n',
        "x = 1  # chmod 0755\n",
        'doc = """\n0755\n"""\n',
    ],
)
def test_fix_octal_leaves_other_numbers_strings_and_comments_alone(text):
    assert fix_octal(text) == text


def test_fix_octal_is_idempotent_and_clears_findings():
    text = "os.chmod(p, 0755)\nm = -0644\nx = 1\n"
    assert [f.line for f in scan_source("a.py", text) if f.rule_id == "py2-octal"] == [1, 2]
    fixed = fix_octal(text)
    assert fix_octal(fixed) == fixed
    assert [f for f in scan_source("a.py", fixed) if f.rule_id == "py2-octal"] == []
    ast.parse(fixed)


# ---------- fix_ur_literal ----------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('x = ur"\\d+"\n', 'x = r"\\d+"\n'),
        ("x = ur'a'\n", "x = r'a'\n"),
        ('x = UR"a"\n', 'x = R"a"\n'),
        ("x = Ur'''a'''\n", "x = r'''a'''\n"),
        ("x = uR'a'\n", "x = R'a'\n"),
        ('f(ur"a", ur"b")  # ur"c"\n', 'f(r"a", r"b")  # ur"c"\n'),
        ('x = ur"""\nur"inner"\n"""\n', 'x = r"""\nur"inner"\n"""\n'),
    ],
)
def test_fix_ur_literal_drops_the_u(before, after):
    assert fix_ur_literal(before) == after


@pytest.mark.parametrize(
    "text",
    [
        'x = r"a"\n',
        'x = u"a"\n',
        "ur = 1\n",
        "ur.attr = 1\n",
        "your = 2\n",
        'four"x"\n',
        's = "say ur\'hi\'"\n',
        "x = 1  # ur'x'\n",
    ],
)
def test_fix_ur_literal_leaves_other_names_strings_and_comments_alone(text):
    assert fix_ur_literal(text) == text


def test_fix_ur_literal_is_idempotent_and_clears_findings():
    text = 'a = ur"\\w+"\nb = UR\'x\'\nc = 1\n'
    assert [f.line for f in scan_source("a.py", text) if f.rule_id == "py2-ur-literal"] == [1, 2]
    fixed = fix_ur_literal(text)
    assert fix_ur_literal(fixed) == fixed
    assert [f for f in scan_source("a.py", fixed) if f.rule_id == "py2-ur-literal"] == []
    ast.parse(fixed)


# ---------- the shared helper ----------


def test_sub_code_edits_real_code_only():
    pattern = re.compile(r"\bxrange\b")
    text = 'for i in xrange(3):  # xrange\n    s = "xrange"\n'
    out = _sub_code(text, pattern, lambda m: "range")
    assert out == 'for i in range(3):  # xrange\n    s = "xrange"\n'


# ---------- the table and the shell ----------


def test_rule_fixes_table():
    assert RULE_FIXES["py2-print"] is fix_print
    assert RULE_FIXES["py2-except-comma"] is fix_except_comma
    assert RULE_FIXES["py2-raw-input"] is fix_raw_input
    assert RULE_FIXES["py2-xrange"] is fix_xrange
    assert RULE_FIXES["py2-unicode"] is fix_unicode
    assert RULE_FIXES["py2-basestring"] is fix_basestring
    assert RULE_FIXES["py2-iteritems"] is fix_iteritems
    assert RULE_FIXES["py2-has-key"] is fix_has_key
    assert RULE_FIXES["py2-removed-module"] is fix_removed_module
    assert RULE_FIXES["py2-octal"] is fix_octal
    assert RULE_FIXES["py2-ur-literal"] is fix_ur_literal
    assert "py-removed-asyncore" not in RULE_FIXES


def test_apply_rule_fixes_reports_changed_rule_ids():
    assert apply_rule_fixes("print x\n") == ("print(x)\n", ["py2-print"], {"py2-print": 1})
    text = "try:\n    pass\nexcept IOError, e:\n    print e\n"
    assert apply_rule_fixes(text) == (
        "try:\n    pass\nexcept IOError as e:\n    print(e)\n",
        ["py2-print", "py2-except-comma"],
        {"py2-print": 1, "py2-except-comma": 1},
    )


def test_apply_rule_fixes_unchanged_text_reports_nothing():
    assert apply_rule_fixes("print(x)\n") == ("print(x)\n", [], {})
    fixed, _, _ = apply_rule_fixes("print a, b\nprint >>f, c,\n")
    assert apply_rule_fixes(fixed) == (fixed, [], {})


# ---------- apply_rule_fixes: every rule on one file ----------

_MULTI_SAMPLE = (
    "import os, sys\n"
    "import urllib2\n"
    "from ConfigParser import RawConfigParser\n"
    "import cPickle as pickle\n"
    "import asyncore\n"
    "\n"
    "def main(d, path):\n"
    '    name = raw_input("name: ")\n'
    "    for i in xrange(3):\n"
    "        print i,\n"
    '    print >>sys.stderr, "done", name\n'
    "    s = unicode(name)\n"
    "    if isinstance(s, basestring):\n"
    '        print "is text"\n'
    "    for k, v in d.iteritems():\n"
    "        print k, v\n"
    "    if d.has_key(name):\n"
    '        print d.has_key(name), "found"\n'
    "    os.chmod(path, 0755)\n"
    '    pattern = ur"\\d+"\n'
    "    try:\n"
    "        data = urllib2.urlopen(path).read()\n"
    "    except IOError, e:\n"
    "        print e\n"
    "    keep = get(d).has_key(name)\n"
    "    return pickle.loads(data), RawConfigParser(), pattern, keep\n"
)

_MULTI_FIXED = (
    "import os, sys\n"
    "import urllib.request as urllib2\n"
    "from configparser import RawConfigParser\n"
    "import pickle\n"
    "import asyncore\n"
    "\n"
    "def main(d, path):\n"
    '    name = input("name: ")\n'
    "    for i in range(3):\n"
    '        print(i, end=" ")\n'
    '    print("done", name, file=sys.stderr)\n'
    "    s = str(name)\n"
    "    if isinstance(s, str):\n"
    '        print("is text")\n'
    "    for k, v in d.items():\n"
    "        print(k, v)\n"
    "    if name in d:\n"
    '        print(name in d, "found")\n'
    "    os.chmod(path, 0o755)\n"
    '    pattern = r"\\d+"\n'
    "    try:\n"
    "        data = urllib2.urlopen(path).read()\n"
    "    except IOError as e:\n"
    "        print(e)\n"
    "    keep = get(d).has_key(name)\n"
    "    return pickle.loads(data), RawConfigParser(), pattern, keep\n"
)


def test_apply_rule_fixes_runs_every_rule_on_one_file():
    result = apply_rule_fixes(_MULTI_SAMPLE)
    assert result.text == _MULTI_FIXED
    assert result.rule_ids == list(RULE_FIXES)  # every rule changed something, in order
    assert result.lines_changed == {
        "py2-print": 6,
        "py2-except-comma": 1,
        "py2-raw-input": 1,
        "py2-xrange": 1,
        "py2-unicode": 1,
        "py2-basestring": 1,
        "py2-iteritems": 1,
        "py2-has-key": 2,
        "py2-removed-module": 3,
        "py2-octal": 1,
        "py2-ur-literal": 1,
    }
    ast.parse(result.text)


def test_apply_rule_fixes_clears_every_fixed_finding_on_one_file():
    before = {(f.rule_id, f.line) for f in scan_source("a.py", _MULTI_SAMPLE)}
    assert {rule_id for rule_id, _ in before} == set(RULE_FIXES) | {"py-removed-asyncore"}
    after = {(f.rule_id, f.line) for f in scan_source("a.py", apply_rule_fixes(_MULTI_SAMPLE).text)}
    # Only the deliberately left-alone forms remain: asyncore (no replacement) and a
    # has_key whose receiver is a call.
    assert after == {("py-removed-asyncore", 5), ("py2-has-key", 25)}


def test_apply_rule_fixes_second_application_changes_nothing():
    once = apply_rule_fixes(_MULTI_SAMPLE).text
    assert apply_rule_fixes(once) == (once, [], {})


def test_apply_rule_fixes_runs_print_before_has_key():
    # In the other order, `print d.has_key(k), x` would become `print (k in d), x`,
    # which fix_print skips as an existing call and Python 3 reads as a tuple.
    order = list(RULE_FIXES)
    assert order.index("py2-print") < order.index("py2-has-key")
    assert order.index("py2-iteritems") < order.index("py2-has-key")
    assert apply_rule_fixes("print d.has_key(k), x\n").text == "print(k in d, x)\n"


# ---------- Property 1: idempotence over generated Python 2 source ----------
#
# Random text alone almost never triggers a rule, so the generator builds source from
# Python 2 building blocks every rule rewrites (and near-misses it must leave alone),
# mixed with strings, comments, docstrings, triple-quoted blocks, continuations,
# indentation, CRLF/LF endings, and identifier noise.

_KNOWN_NAMES = st.sampled_from([
    "x", "y", "k", "d", "e", "f", "name", "data", "self.cache", "obj.attr", "d[0]",
    "d[i][j]", "print_", "has_key", "unicode_x", "ur", "u", "print", "six", "pickle",
])  # fmt: skip
_NOISE = st.from_regex(r"[A-Za-z_][A-Za-z0-9_]{0,8}", fullmatch=True)
_IDENT = st.one_of(_KNOWN_NAMES, _KNOWN_NAMES, _NOISE)
_STRING = st.sampled_from([
    '"hi"', "'a, b'", '"print x"', "'# not a comment'", 'u"text"', 'b"raw"', 'r"\\d+"',
    '"d.has_key(k)"', "''", '""', '"""one line"""', "'''x, y'''", 'ur"\\u1234"',
    "UR'x'", 'Ur"""a"""', "uR''", "'it\\'s'", '"0755"', '"xrange(3)"', '"a\\\\"',
    '"except X, e:"', "'import cPickle'", 'f"{x}"', 'ur "spaced"',
])  # fmt: skip
_NUMBER = st.sampled_from([
    "0", "00", "0.5", "0.01", "1e010", "0x1F", "0o755", "0755", "0007", "0644L", "10",
    "012", "1_000", "0b101", "09",
])  # fmt: skip
_CALLEE = st.sampled_from([
    "raw_input", "xrange", "unicode", "basestring", "len", "f", "obj.unicode",
    "six.iteritems", "future.utils.iteritems", "print", "input", "range", "str",
])  # fmt: skip


def _fmt(template: str, *parts: st.SearchStrategy[str]) -> st.SearchStrategy[str]:
    return st.tuples(*parts).map(lambda values: template.format(*values))


def _extend(inner: st.SearchStrategy[str]) -> st.SearchStrategy[str]:
    return st.one_of(
        _fmt("{}({})", _CALLEE, inner),
        _fmt("{}( {} , {} )", _CALLEE, inner, inner),
        _fmt("{}()", _CALLEE),
        _fmt("{}.iteritems()", _IDENT),
        _fmt("{}.iterkeys ()", inner),
        _fmt("{}.itervalues()", _IDENT),
        _fmt("{}.has_key({})", _IDENT, inner),
        _fmt("{}.has_key( {} )", _IDENT, _IDENT),
        _fmt("{}.has_key({}.has_key({}))", _IDENT, _IDENT, inner),
        _fmt("get({}).has_key({})", inner, inner),
        _fmt("{}.has_key({}, {})", _IDENT, inner, inner),
        _fmt("not {}.has_key({})", _IDENT, inner),
        _fmt("isinstance({}, basestring)", inner),
        _fmt("({}, {})", inner, inner),
        _fmt("[{}]", inner),
        _fmt("{} + {}", inner, inner),
        _fmt("{} == {}", inner, inner),
        _fmt("{} and {}", inner, inner),
        _fmt("{} or not {}", inner, inner),
        _fmt("{} is not {}", inner, inner),
        _fmt("-{}", inner),
        _fmt("{}[{}]", _IDENT, inner),
        _fmt("lambda: {}", inner),
    )


_EXPR = st.recursive(st.one_of(_IDENT, _STRING, _NUMBER), _extend, max_leaves=5)
_TYPE = st.one_of(_IDENT, st.sampled_from(["ValueError", "os.error", "socket.timeout"]))


def _import_lines() -> st.SearchStrategy[str]:
    """Import statements (and alias uses) for every module in the template table."""
    modules = sorted(_MODULE_REWRITE)
    names = sorted(
        {n for rule in _MODULE_REWRITE.values() for n in rule.names | rule.split_names}
        | {"SafeConfigParser", "InputType", "*", "missing"}
    )
    module = st.sampled_from([*modules, "os", "sys", "urllib", "urllib.request"])
    name = st.sampled_from(names)
    alias = st.sampled_from([*modules, "pickle", "io", "queue", "configparser", "q", "_c"])
    name_list = st.lists(
        st.one_of(name, _fmt("{} as {}", name, _IDENT)), min_size=1, max_size=3
    ).map(", ".join)
    return st.one_of(
        _fmt("import {}", module),
        _fmt("import {} as {}", module, alias),
        _fmt("import {}, {}", module, module),
        _fmt("import {} as {}, {}", module, alias, module),
        _fmt("from {} import {}", module, name_list),
        _fmt("from {} import ({})", module, name_list),
        _fmt("from {} import ({},)", module, name_list),
        _fmt("from {} import (", module),
        _fmt("from {} import {}, \\", module, name),
        _fmt("try: import {}", module),
        _fmt("{} = {}.{}()", _IDENT, alias, name),
        _fmt("{}.{}({})", alias, name, _EXPR),
    )


@st.composite
def _valid_import(draw: st.DrawFn) -> str:
    """An import the template table can rewrite: names the target module provides."""
    module = draw(st.sampled_from(sorted(_MODULE_REWRITE)))
    rule = _MODULE_REWRITE[module]
    names = draw(st.lists(st.sampled_from(sorted(rule.names | rule.split_names)),
                          min_size=1, max_size=3, unique=True))
    alias = draw(st.sampled_from([module, rule.target.split(".")[-1], "m"]))
    form = draw(st.integers(0, 4))
    if form == 0:
        return f"import {module}"
    if form == 1:
        return f"import {module} as {alias}"
    if form == 2:
        return f"import os, {module} as {alias}; {alias}.{names[0]}"
    if form == 3:
        return f"from {module} import ({', '.join(names)},)"
    return f"from {module} import {', '.join(f'{n} as _{n}' for n in names)}"


_STATEMENT = st.one_of(
    _valid_import(),
    _valid_import(),
    _valid_import(),
    _fmt("print {}", _IDENT),
    _fmt("print {}, {}", _STRING, _IDENT),
    # print statements
    _fmt("print {}", _EXPR),
    _fmt("print {}, {}", _EXPR, _EXPR),
    _fmt("print {},", _EXPR),
    _fmt("print {}, {},", _EXPR, _EXPR),
    _fmt("print >>{}, {}", _IDENT, _EXPR),
    _fmt("print >> {}, {},", _IDENT, _EXPR),
    _fmt("print >>{}", _IDENT),
    _fmt("print ({}), {}", _EXPR, _EXPR),
    _fmt("print({})", _EXPR),
    _fmt("print ,{}", _EXPR),
    _fmt("print {}; {}", _EXPR, _EXPR),
    _fmt("print = {}", _EXPR),
    st.just("print"),
    # except clauses
    _fmt("except {}, {}:", _TYPE, _IDENT),
    _fmt("except ({}, {}), {}:", _TYPE, _TYPE, _IDENT),
    _fmt("except({}),{}:", _TYPE, _IDENT),
    _fmt("except {} as {}:", _TYPE, _IDENT),
    _fmt("try: {}\nexcept {}, {}: print {}", _EXPR, _TYPE, _IDENT, _EXPR),
    # renamed builtins and dict methods
    _fmt("{} = raw_input({})", _IDENT, _EXPR),
    _fmt("for {} in xrange({}):", _IDENT, _EXPR),
    _fmt("{} = unicode({})", _IDENT, _EXPR),
    _fmt("if isinstance({}, (basestring, {})):", _EXPR, _IDENT),
    _fmt("def unicode({}): return basestring", _IDENT),
    _fmt("for {}, {} in {}.iteritems():", _IDENT, _IDENT, _EXPR),
    _fmt("{} = six.iteritems({})", _IDENT, _EXPR),
    # has_key in its contexts
    _fmt("if {}.has_key({}):", _IDENT, _EXPR),
    _fmt("elif not {}.has_key({}) and {}:", _IDENT, _IDENT, _EXPR),
    _fmt("while {}.has_key({}) or {}:", _IDENT, _EXPR, _EXPR),
    _fmt("assert {}.has_key({}), {}", _IDENT, _IDENT, _STRING),
    _fmt("return not {}.has_key({})", _IDENT, _EXPR),
    _fmt("return {} is not {}.has_key({})", _IDENT, _IDENT, _IDENT),
    _fmt("{} = {}.has_key({}) == True", _IDENT, _IDENT, _EXPR),
    _fmt("{} = -{}.has_key({})", _IDENT, _IDENT, _IDENT),
    _fmt("f({}.has_key({}), {})", _IDENT, _EXPR, _EXPR),
    _fmt("{}.has_key({}); {}.has_key({})", _IDENT, _IDENT, _IDENT, _IDENT),
    _fmt("x = {}.has_key(", _IDENT),
    # octal and ur literals
    _fmt("os.chmod({}, {})", _EXPR, _NUMBER),
    _fmt("{} = {} + {}", _IDENT, _NUMBER, _NUMBER),
    _fmt("{} = ur{}", _IDENT, _STRING),
    _fmt("{} = UR'{}'", _IDENT, _NOISE),
    _fmt('{} = uR"{}" + Ur"\\d"', _IDENT, _NOISE),
    # imports
    _import_lines(),
    # plain lines and noise
    _fmt("{} = {}", _IDENT, _EXPR),
    _fmt("def {}({}):", _NOISE, _IDENT),
    _fmt("class {}({}):", _NOISE, _IDENT),
    _fmt("return {}", _EXPR),
    _fmt("if {}: print {}", _EXPR, _EXPR),
    _fmt("{} {} {}", _NOISE, _NOISE, _NOISE),
    st.text(max_size=20).map(lambda s: s.replace("\r", "").replace("\n", "")),
    st.sampled_from(["", "pass", "else:", "try:", "finally:", "    ", "\\", "(", ")", "]"]),
)

_COMMENT = st.one_of(
    st.just(""),
    _fmt("  # {}", _STATEMENT).map(lambda s: s.split("\n")[0]),
    st.sampled_from(["  # print x", "#d.has_key(k)", "  # 0755 ur'x'"]),
)


def _blocks() -> st.SearchStrategy[list[str]]:
    """One source unit as lines (without endings): a statement or a multi-line block."""
    single = st.tuples(_STATEMENT, _COMMENT).map(lambda t: (t[0] + t[1]).split("\n"))
    return st.one_of(
        single,
        single,
        single,
        single,
        # triple-quoted strings and docstrings spanning lines, with code-like contents
        st.tuples(st.sampled_from(['"""', "'''", 'x = """', "s = u'''", "ur'''"]), _STATEMENT,
                  _STATEMENT).map(lambda t: [t[0] + t[1], t[2], t[0][-3:]]),
        st.tuples(_STATEMENT, _STATEMENT).map(
            lambda t: ['"""' + t[0], t[1] + ' """ + ' + "unicode(x)"]
        ),
        # backslash continuations and open brackets
        st.tuples(_STATEMENT, _STATEMENT).map(lambda t: [t[0] + " \\", "    " + t[1]]),
        st.tuples(_EXPR, _EXPR).map(lambda t: [f"print f({t[0]},", f"    {t[1]})"]),
        st.tuples(_IDENT, _EXPR).map(lambda t: [f"y = [{t[0]}.has_key(k),", f" {t[1]}]"]),
        st.tuples(_EXPR, _EXPR).map(lambda t: ['print "a" + \\', f"  {t[0]}, {t[1]}"]),
        st.tuples(_STATEMENT).map(lambda t: ['x = "abc\\', t[0] + '"']),
    )


@st.composite
def _py2_sources(draw: st.DrawFn) -> str:
    blocks = draw(st.lists(_blocks(), min_size=1, max_size=8))
    indents = st.sampled_from(["", "", "    ", "        ", "\t", "  "])
    endings = st.sampled_from(["\n", "\n", "\r\n"])
    out: list[str] = []
    for block in blocks:
        indent = draw(indents)
        for line in block:
            out.append(indent + line + draw(endings))
    if draw(st.booleans()):
        out[-1] = out[-1].rstrip("\r\n")
    return "".join(out)


# Feature: resurrect, Property 1: Rule-based fixes are idempotent
@pytest.mark.parametrize("rule_id", list(RULE_FIXES))
@settings(max_examples=100, deadline=None)
@given(text=_py2_sources())
def test_property_rule_fixes_are_idempotent(rule_id, text):
    """**Validates: Requirements 4.6**"""
    fix = RULE_FIXES[rule_id]
    once = fix(text)
    assert fix(once) == once


# Feature: resurrect, Property 1: Rule-based fixes are idempotent
@settings(max_examples=100, deadline=None)
@given(text=_py2_sources())
def test_property_apply_rule_fixes_is_idempotent(text):
    """**Validates: Requirements 4.6**"""
    once = apply_rule_fixes(text)
    again = apply_rule_fixes(once.text)
    assert again.text == once.text
    assert again.rule_ids == []
    assert again.lines_changed == {}


# ---------- Property 2: no edits inside strings or comments ----------
#
# Every rule's pattern (the Property 1 building blocks) is placed only inside a string
# literal's content or a comment, in Python 3 code that triggers no rule by itself.
# Characters `str.splitlines` treats as line breaks (and NUL, which Python 3 source
# can't hold) are replaced in payloads: they are not part of any rule's pattern.

_PAYLOAD_BREAKS = str.maketrans(dict.fromkeys("\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029\x00", " "))

_RULE_PATTERN = st.one_of(
    _fmt("print {}", _EXPR),
    _fmt("print {}, {},", _STRING, _IDENT),
    _fmt("print >>{}, {}", _IDENT, _EXPR),
    _fmt("except {}, {}:", _TYPE, _IDENT),
    _fmt("{} = raw_input({})", _IDENT, _EXPR),
    _fmt("for {} in xrange({}):", _IDENT, _EXPR),
    _fmt("{} = unicode({})", _IDENT, _EXPR),
    _fmt("isinstance({}, basestring)", _EXPR),
    _fmt("for k, v in {}.iteritems():", _IDENT),
    _fmt("if {}.has_key({}):", _IDENT, _EXPR),
    _valid_import(),
    _fmt("os.chmod({}, {})", _IDENT, _NUMBER),
    _fmt("{} = ur{}", _IDENT, _STRING),
    _fmt("{} = UR'{}'", _IDENT, _NOISE),
)
_PAYLOAD = st.one_of(_RULE_PATTERN, _RULE_PATTERN, _STATEMENT, _EXPR).map(
    lambda s: s.translate(_PAYLOAD_BREAKS)
)
_STR_PREFIXES = st.sampled_from(["", "", "r", "R", "u", "U", "b", "B", "br", "Rb", "rB", "BR"])


def _escape(body: str, prefix: str, quote: str) -> str:
    """String-literal content holding `body`: backslashes doubled, quotes escaped.

    Both escapes are valid in raw literals too (`r'\\''` keeps the backslash), and a
    raw body then never ends in an odd backslash. Bytes literals get ASCII only.
    """
    if "b" in prefix.lower():
        body = body.encode("ascii", "replace").decode("ascii")
    return body.replace("\\", "\\\\").replace(quote, "\\" + quote)


def _escape_triple(body: str, prefix: str, quote: str) -> str:
    """Triple-quoted content with only the quotes that must be escaped escaped: a run
    of three, and one right before the closing quotes. `""` stays as it is."""
    if "b" in prefix.lower():
        body = body.encode("ascii", "replace").decode("ascii")
    body = body.replace("\\", "\\\\")
    if body.endswith(quote):  # first: the run-of-three fix below also ends in a quote
        body = body[:-1] + "\\" + quote
    while quote * 3 in body:
        body = body.replace(quote * 3, quote * 2 + "\\" + quote, 1)
    return body


@st.composite
def _hiding_literal(draw: st.DrawFn) -> str:
    """A string literal whose content holds rule patterns."""
    prefix = draw(_STR_PREFIXES)
    quote = draw(st.sampled_from(["'", '"']))
    form = draw(st.sampled_from(["single", "triple", "multiline", "continued"]))
    if form == "single":
        return f"{prefix}{quote}{_escape(draw(_PAYLOAD), prefix, quote)}{quote}"
    if form == "continued":  # backslash-newline inside a one-quote literal
        parts = draw(st.lists(_PAYLOAD, min_size=2, max_size=3))
        body = "\\\n".join(_escape(p, prefix, quote) for p in parts)
        return f"{prefix}{quote}{body}{quote}"
    triple = quote * 3
    escape = draw(st.sampled_from([_escape, _escape_triple]))
    if form == "triple":
        return f"{prefix}{triple}{escape(draw(_PAYLOAD), prefix, quote)}{triple}"
    lines = draw(st.lists(_PAYLOAD, min_size=1, max_size=4))
    indent = draw(st.sampled_from(["", "    ", "\t"]))
    lead, tail = draw(st.sampled_from([("\n", "\n"), ("", "\n"), ("\n", ""), ("", "")]))
    body = lead + "\n".join(indent + line for line in lines) + tail
    return f"{prefix}{triple}{escape(body, prefix, quote)}{triple}"


@st.composite
def _hiding_comment(draw: st.DrawFn) -> str:
    return draw(st.sampled_from(["#", "# ", "#  "])) + draw(_PAYLOAD)


def _hiding_unit() -> st.SearchStrategy[str]:
    """Python 3 statements (possibly multi-line) that trigger nothing outside the
    literals and comments placed in them."""
    lit, comment = _hiding_literal(), _hiding_comment()
    return st.one_of(
        _fmt("value = {}", lit),
        _fmt("{}", lit),
        _fmt("result = len({}) + 1", lit),
        _fmt("call({}, other)", lit),
        _fmt("def helper():\n    {}\n    return 1", lit),
        _fmt("items = [\n    {},\n    {},\n]", lit, lit),
        _fmt("value = {}  {}", lit, comment),
        _fmt("{}", comment),
        _fmt("count = 1  {}", comment),
        _fmt("def helper():\n    {}\n    pass", comment),
        _fmt("if count:\n    {}\n    total = 2  {}", comment, comment),
        st.sampled_from(["pass", "count = 10", "total = count + 1", "", "def g(a):\n    return a"]),
    )


@st.composite
def _hidden_pattern_sources(draw: st.DrawFn) -> str:
    units = draw(st.lists(_hiding_unit(), min_size=1, max_size=5))
    text = "\n".join(units) + draw(st.sampled_from(["\n", ""]))
    if draw(st.booleans()):
        text = text.replace("\n", "\r\n")
    return text


# Feature: resurrect, Property 2: Rule-based fixes do not touch strings or comments
@pytest.mark.parametrize("rule_id", list(RULE_FIXES))
@settings(max_examples=100, deadline=None)
@given(text=_hidden_pattern_sources())
def test_property_rule_fixes_leave_strings_and_comments_alone(rule_id, text):
    """**Validates: Requirements 4.4**"""
    ast.parse(text)  # the generator's own guarantee: valid Python 3
    assert RULE_FIXES[rule_id](text) == text


# Feature: resurrect, Property 2: Rule-based fixes do not touch strings or comments
@settings(max_examples=100, deadline=None)
@given(text=_hidden_pattern_sources())
def test_property_apply_rule_fixes_leaves_strings_and_comments_alone(text):
    """**Validates: Requirements 4.4**"""
    ast.parse(text)
    assert apply_rule_fixes(text) == (text, [], {})


# ---------- Property 3: fixed Python 2 constructs parse as Python 3 ----------

_P3_VAR = st.sampled_from(["value", "data", "d", "item", "obj.attr", "self.cache", "d[k]"])
_P3_ARG = st.one_of(_P3_VAR, st.sampled_from(['"text"', "'a, b'", "10", "0o755", "k + 1"]))
_P3_CALL_ARG = st.one_of(_P3_ARG, st.sampled_from(["len(items)", "f(a, b)", "[1, 2]"]))
_P3_OCTAL = st.text("01234567", min_size=1, max_size=4).filter(lambda s: s.strip("0"))
_P3_UR = _fmt(
    "value = {}{}",
    st.sampled_from(["ur", "UR", "Ur", "uR"]),
    st.sampled_from(['"\\d+"', "'word'", '""', "'''a b'''", '"\\\\"', "'print x'"]),
)


@st.composite
def _p3_removed_module(draw: st.DrawFn) -> str:
    module = draw(st.sampled_from(sorted(_MODULE_REWRITE)))
    rule = _MODULE_REWRITE[module]
    names = draw(st.lists(st.sampled_from(sorted(rule.names | rule.split_names)),
                          min_size=1, max_size=3, unique=True))  # fmt: skip
    return draw(st.sampled_from([
        f"import {module}", f"import {module} as m", f"from {module} import {', '.join(names)}",
    ]))  # fmt: skip


_P3_CONSTRUCTS: dict[str, st.SearchStrategy[str]] = {
    "py2-print": st.one_of(
        st.just("print"),
        _fmt("print {}", _P3_ARG),
        _fmt("print {}, {}", _P3_ARG, _P3_CALL_ARG),
        _fmt("print {},", _P3_ARG),
        _fmt("print >>sys.stderr, {}", _P3_CALL_ARG),
    ),
    "py2-except-comma": _fmt(
        "try:\n    pass\nexcept {}, {}:\n    pass",
        st.sampled_from(["ValueError", "os.error", "KeyError"]),
        st.sampled_from(["e", "err"]),
    ),
    "py2-raw-input": _fmt("value = raw_input({})", st.sampled_from(["", '"> "', "prompt"])),
    "py2-xrange": st.one_of(
        _fmt("for i in xrange({}):\n    pass", _P3_CALL_ARG),
        _fmt("value = list(xrange(1, {}))", _P3_ARG),
    ),
    "py2-unicode": _fmt("value = unicode({})", _P3_CALL_ARG),
    "py2-basestring": st.one_of(
        _fmt("if isinstance({}, basestring):\n    pass", _P3_VAR), st.just("value = basestring")
    ),
    "py2-iteritems": _fmt(
        "for k, v in {}.{}():\n    pass",
        _P3_VAR,
        st.sampled_from(["iteritems", "iterkeys", "itervalues"]),
    ),
    "py2-has-key": st.one_of(
        _fmt("if {}.has_key({}):\n    pass", _P3_VAR, _P3_ARG),
        _fmt("value = not {}.has_key({})", _P3_VAR, _P3_ARG),
    ),
    "py2-removed-module": _p3_removed_module(),
    "py2-octal": st.one_of(
        _fmt("os.chmod(value, 0{})", _P3_OCTAL), _fmt("value = 0{}", _P3_OCTAL)
    ),
    "py2-ur-literal": _P3_UR,
}
_P3_CONTEXT = st.sampled_from([
    "x = 1", "count = len(items)", "name = 'print x'", "def helper(a):\n    return a", "",
])  # fmt: skip


@st.composite
def _p3_source(draw: st.DrawFn, construct: st.SearchStrategy[str]) -> str:
    lines = draw(construct).split("\n")
    if draw(st.booleans()):  # nest inside a def or if
        indent = draw(st.sampled_from(["    ", "  "]))
        header = draw(st.sampled_from(["def run(value):", "if value:"]))
        lines = [header] + [indent + line for line in lines]
    before, after = draw(st.lists(_P3_CONTEXT, max_size=3)), draw(st.lists(_P3_CONTEXT, max_size=3))
    text = "\n".join([*before, *lines, *after]) + "\n"
    return text.replace("\n", "\r\n") if draw(st.booleans()) else text


def test_property3_generators_cover_every_rule():
    assert set(_P3_CONSTRUCTS) == set(RULE_FIXES)


# Feature: resurrect, Property 3: Fixed Python 2 constructs parse as Python 3
@pytest.mark.parametrize("rule_id", list(RULE_FIXES))
@settings(max_examples=100, deadline=None)
@given(data=st.data())
def test_property_fixed_python2_constructs_parse_as_python3(rule_id, data):
    """**Validates: Requirements 4.1, 4.2**

    Each source holds one construct the rule's fix rewrites, in plain Python 3 context.
    Forms the fix deliberately leaves for review are excluded: a call in a has_key
    receiver (`get().has_key(k)`), attribute uses like `obj.unicode(`, Python 2 longs
    (`0755L`), and modules without a template.
    """
    text = data.draw(_p3_source(_P3_CONSTRUCTS[rule_id]), label="source")
    assert rule_id in {f.rule_id for f in scan_source("gen.py", text)}  # precondition
    fixed = RULE_FIXES[rule_id](text)
    assert fixed != text
    ast.parse(fixed)
