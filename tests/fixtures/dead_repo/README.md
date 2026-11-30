# Graveyard

Graveyard is a tiny CSV-to-HTML report tool. Point it at a CSV file on the web and it
renders a simple HTML table, using settings from `~/.graveyardrc`.

Written for Python 2.6 in 2011 and not touched since.

## Usage

    python setup.py install
    python -m graveyard.report

It asks for a CSV URL and writes `report.html`.
