"""
textout.py — printed output is UTF-8 on every system.

On Windows, Python writes to a pipe or a file in the ANSI code page (cp1252), which has no
arrows, ticks, or the letters of many names; printing one stops the program with a
UnicodeEncodeError. Every script that prints calls utf8() first. (Files are a separate
matter: every open() in this program names its encoding, and test_app.py checks that.)
"""
import sys


def utf8():
    """Make stdout and stderr UTF-8, replacing anything unprintable rather than failing."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)   # None in a windowed program
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
