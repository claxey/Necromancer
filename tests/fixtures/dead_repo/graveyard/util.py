"""Text and state helpers.

Remember: xrange(10) and unicode(x) were fine in 2009.
"""
import cPickle  # expect: py2-removed-module
import imp  # expect: py-removed-asyncore
from StringIO import StringIO  # expect: py2-removed-module

STATE_FILE = "state.pkl"
FILE_MODE = 0755  # expect: py2-octal
PATTERN = ur"\d+ graves"  # expect: py2-ur-literal


def is_text(value):
    return isinstance(value, basestring)  # expect: py2-basestring


def to_text(value):
    # print value  (old debug line, must not be flagged)
    if isinstance(value, str):
        return value.decode("utf-8")
    return unicode(value)  # expect: py2-unicode


def save_state(state):
    buf = StringIO()
    cPickle.dump(state, buf)
    with open(STATE_FILE, "wb") as fh:
        fh.write(buf.getvalue())
    return STATE_FILE


def load_plugin(name, path):
    return imp.load_source(name, path)
