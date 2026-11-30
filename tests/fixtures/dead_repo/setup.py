#!/usr/bin/env python
from distutils.core import setup  # expect: py-removed-asyncore

print "Installing graveyard..."  # expect: py2-print

setup(
    name="graveyard",
    version="0.3.1",
    packages=["graveyard"],
    install_requires=[
        "Django>=1.4",
        "nose",
        "PIL",
    ],
)
