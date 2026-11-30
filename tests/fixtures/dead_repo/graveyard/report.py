# -*- coding: utf-8 -*-
"""Render CSV files as HTML reports.

Old notes: you used to type print foo and raw_input() here.
"""
import os
import urllib2  # expect: py2-removed-module
import ConfigParser  # expect: py2-removed-module

from graveyard.util import is_text, save_state, to_text

DEFAULTS = {"title": "Graveyard report", "columns": "name,age"}


def load_config(path):
    parser = ConfigParser.ConfigParser()
    try:
        parser.read(path)
    except IOError, e:  # expect: py2-except-comma
        print "could not read config:", e  # expect: py2-print
        return DEFAULTS
    settings = dict(DEFAULTS)
    for key, value in parser.items("report"):
        settings[key] = value
    return settings


def fetch_rows(url):
    response = urllib2.urlopen(url)
    rows = []
    for line in response.read().splitlines():
        rows.append(line.split(","))
    return rows


def render(rows, settings):
    html = ["<h1>%s</h1>" % settings["title"]]
    html.append("<p>Tip: never call xrange( in templates</p>")
    for i in xrange(len(rows)):  # expect: py2-xrange
        cells = "".join("<td>%s</td>" % to_text(c) for c in rows[i])
        html.append("<tr>%s</tr>" % cells)
    for key, value in settings.iteritems():  # expect: py2-iteritems
        html.append("<!-- %s=%s -->" % (key, value))
    return "\n".join(html)


def main():
    url = raw_input("CSV URL: ")  # expect: py2-raw-input
    settings = load_config(os.path.expanduser("~/.graveyardrc"))
    if settings.has_key("output"):  # expect: py2-has-key
        out = settings["output"]
    else:
        out = "report.html"
    rows = fetch_rows(url)
    html = render(rows, settings)
    if is_text(html):
        open(out, "w").write(html)
    save_state({"last_url": url})
    print  # expect: py2-print
    print "wrote", out  # expect: py2-print
    print("done")


if __name__ == "__main__":
    main()
