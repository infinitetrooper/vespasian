"""The bot account's name and password, from showdown-live/.env and from nowhere else; vgc.bot's from the project's .env.

    read_env(path) -> (username, password, warnings)      Refused when the file or one of the two values is missing
    read_vgc(path) -> (name, token, warnings) | None     None without a VGC_BOT_TOKEN there. VGC_BOT_NAME is only needed for
                                                         another name than Vespasian

The file holds KEY=VALUE lines, whole lines of comment that begin with `#`, and values with or without quotes. A `#` inside
a value belongs to it (passwords may hold one), so there are no comments behind a value. Nothing in a value is expanded.
The process environment is never read for these two, so a password left there by another program is never used.
"""
from __future__ import annotations

from pathlib import Path

from showdown_live import Refused

KEYS = ("SHOWDOWN_USERNAME", "SHOWDOWN_PASSWORD")
VGC_KEYS = ("VGC_BOT_NAME", "VGC_BOT_TOKEN")
VGC_NAME = "Vespasian"


def _parse(text: str, keys=KEYS) -> dict:
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, eq, value = line.removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip()
        if not eq or key not in keys:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key] = value
    return out


def _read(path: Path, keys) -> tuple[dict, list[str]]:
    try:
        got = _parse(path.read_text(encoding="utf-8-sig"), keys)
        mode = path.stat().st_mode
    except (OSError, UnicodeDecodeError) as e:
        raise Refused(f"{path} could not be read ({type(e).__name__})") from None
    return got, ([f".env can be read by other users of this computer: run chmod 600 {path}"] if mode & 0o077 else [])


def read_vgc(path) -> tuple[str, str, list[str]] | None:
    path = Path(path)
    if not path.is_file():
        return None
    got, warnings = _read(path, VGC_KEYS)
    token = got.get("VGC_BOT_TOKEN")
    return (got.get("VGC_BOT_NAME") or VGC_NAME, token, warnings) if token else None


def read_env(path) -> tuple[str, str, list[str]]:
    path = Path(path)
    if not path.is_file():
        raise Refused(f"no .env in {path.parent}: copy .env.example to .env and fill it in")
    got, warnings = _read(path, KEYS)
    for key in KEYS:
        if not got.get(key):
            raise Refused(f"{key} is empty in {path}")
    return got[KEYS[0]], got[KEYS[1]], warnings
