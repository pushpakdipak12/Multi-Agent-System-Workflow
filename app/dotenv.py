"""Read the project's .env into the environment when the app or a script starts, so settings
don't have to be typed into each PowerShell window.

- Only names that aren't already set are filled: a value set in the terminal still wins.
- Lines: NAME=value. Blank lines and lines starting with # are skipped, so are lines
  without "=" or with a space in the name. Quotes around a value are removed, and an
  unquoted value stops at " #" (a comment after it).
- Tests set CLINIC_NO_DOTENV=1, so your keys never reach the test suite.
- CLINIC_DOTENV=path reads another file instead.
"""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def parse(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        name, value = line.split("=", 1)
        name, value = name.strip(), value.strip()
        if not _NAME.match(name):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        out[name] = value
    return out


def load(path: str | os.PathLike | None = None) -> list[str]:
    """Fill unset variables from .env; return the names it set."""
    if os.environ.get("CLINIC_NO_DOTENV") == "1":
        return []
    p = Path(path or os.environ.get("CLINIC_DOTENV") or ROOT / ".env")
    if not p.is_file():
        return []
    try:
        values = parse(p.read_text(encoding="utf-8-sig", errors="replace"))
    except OSError:
        return []
    done = []
    for k, v in values.items():
        if k not in os.environ and v != "":
            os.environ[k] = v
            done.append(k)
    return done
