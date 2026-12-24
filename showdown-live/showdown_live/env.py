"""The bot account's name and password, from showdown-live/.env and from nowhere else.

    read_env(path) -> (username, password, warnings)      Refused when the file or one of the two values is missing

The file holds KEY=VALUE lines, whole lines of comment that begin with `#`, and values with or without quotes. A `#` inside
a value belongs to it (passwords may hold one), so there are no comments behind a value. Nothing in a value is expanded.
The process environment is never read for these two, so a password left there by another program is never used.
"""
from __future__ import annotations

from pathlib import Path

from showdown_live import Refused

KEYS = ("SHOWDOWN_USERNAME", "SHOWDOWN_PASSWORD")


def _parse(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, eq, value = line.removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip()
        if not eq or key not in KEYS:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key] = value
    return out


def read_env(path) -> tuple[str, str, list[str]]:
    path = Path(path)
    if not path.is_file():
        raise Refused(f"no .env in {path.parent}: copy .env.example to .env and fill it in")
    try:
        got = _parse(path.read_text(encoding="utf-8-sig"))
        mode = path.stat().st_mode
    except (OSError, UnicodeDecodeError) as e:
        raise Refused(f"{path} could not be read ({type(e).__name__})") from None
    for key in KEYS:
        if not got.get(key):
            raise Refused(f"{key} is empty in {path}")
    warnings = []
    if mode & 0o077:
        warnings.append(f".env can be read by other users of this computer: run chmod 600 {path}")
    return got[KEYS[0]], got[KEYS[1]], warnings
