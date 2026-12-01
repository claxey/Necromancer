"""A tiny household ledger. Written for Python 2.7."""


def parse_amount(text):
    try:
        return int(text)
    except ValueError, e:
        return None


def total(entries):
    result = 0
    for name, amount in entries.iteritems():
        result += amount
    return result


def report_lines(entries):
    return ["%s: %d" % (name, amount) for name, amount in sorted(entries.iteritems())]


def ask_amount(prompt, read=None):
    # `read` lets callers (and tests) supply the answer; the default asks on stdin.
    if read is None:
        return parse_amount(raw_input(prompt))
    return parse_amount(read(prompt))


def show(entries):
    for line in report_lines(entries):
        print line
