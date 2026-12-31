"""Command-line scripts. Run them as `python -m scripts.<name>` from the project folder."""
import sys

# Windows terminals and redirected output often default to cp1252, which can't print
# Hindi or Marathi replies. Print UTF-8 everywhere instead of crashing.
for _stream in (sys.stdout, sys.stderr):
    try:
        if (_stream.encoding or "").lower().replace("-", "") != "utf8":
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
