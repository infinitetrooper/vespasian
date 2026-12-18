"""The bot's only two chat lines (docs/verification/phase-8.md, readings 6 and 7; checks 8.5a, 8.5b, 8.3b).

    WIN_CHANCE = "I think I win {x}%"          X = 100 x the value output, rounded half up to a whole number
    WARNING_PREFIX = "Outside my training or rarely seen in it: "
    win_chance_text(value) -> str              the win-chance line for a value in [0, 1]
    warning_text(entries) -> str               WARNING_PREFIX + ", ".join(entries)
    matches_template(line) -> bool             the line is exactly one of the two, and nothing else:
        - a win-chance line with a whole number 0-100 (no decimals, no extra text);
        - a warning line whose entries are each a species, move, item or ability name of the format's dictionary
          (data/dictionary.json, the names Showdown shows), listed once each. So a warning line can carry no
          number, nature, odds or free text.

Rounding: the value is read as the decimal it prints as (Python's shortest repr), then rounded half up, so 0.625 ->
63 and 0.645 -> 65 (never to even), 0.6449 -> 64.
"""
from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DICTIONARY = ROOT / "data" / "dictionary.json"
WIN_CHANCE = "I think I win {x}%"
WARNING_PREFIX = "Outside my training or rarely seen in it: "
NAME_CATEGORIES = ("species", "moves", "items", "abilities")
_WIN_RX = re.compile(r"I think I win (100|[1-9]?[0-9])%")


def win_chance_percent(value: float) -> int:
    v = float(value)
    if v != v:  # NaN
        raise ValueError("the value output is not a number")
    v = min(1.0, max(0.0, v))
    return int((Decimal(repr(v)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def win_chance_text(value: float) -> str:
    return WIN_CHANCE.format(x=win_chance_percent(value))


def warning_text(entries) -> str:
    entries = [str(e) for e in entries]
    if not entries:
        raise ValueError("a warning lists at least one entry")
    return WARNING_PREFIX + ", ".join(entries)


@lru_cache(maxsize=1)
def known_names() -> frozenset:
    """Every species, move, item and ability name of the format's dictionary (as Showdown shows them)."""
    d = json.loads(DICTIONARY.read_text())
    out = set()
    for cat in NAME_CATEGORIES:
        for e in d["categories"][cat]["entries"]:
            if e.get("name"):
                out.add(str(e["name"]))
    return frozenset(out)


def is_win_chance(line: str) -> bool:
    return isinstance(line, str) and _WIN_RX.fullmatch(line) is not None


def warning_entries(line: str):
    """The entries of a warning line, or None when the line is not a well-formed warning."""
    if not isinstance(line, str) or not line.startswith(WARNING_PREFIX):
        return None
    rest = line[len(WARNING_PREFIX):]
    if not rest:
        return None
    entries = rest.split(", ")
    names = known_names()
    if len(set(entries)) != len(entries) or not all(e in names for e in entries):
        return None
    return entries


def matches_template(line: str) -> bool:
    return is_win_chance(line) or warning_entries(line) is not None


__all__ = ["WIN_CHANCE", "WARNING_PREFIX", "win_chance_text", "win_chance_percent", "warning_text",
           "matches_template", "is_win_chance", "warning_entries", "known_names"]
