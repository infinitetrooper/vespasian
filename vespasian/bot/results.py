"""The bot's results, open-sheet and closed-sheet games reported apart (user decision 2026-12-18, "Phase 8:
closed-sheet games on the server").

A closed-sheet game (the opponent denied open team sheets, or did not answer) is played from what team preview and
the battle have shown: inputs the model never trained on. Every such game is flagged off-training in its saved folder
(result.json "sheets": "closed", "off_training": true; each decisions.jsonl and odds.jsonl line "rules": "closed",
"off_training": true) and in the games folder's results.jsonl, and its results are never mixed with the open-sheet
games' results.

    summarize(games_dir) -> {"open": group, "closed": group, "not_counted": n}
        group = {"games", "won", "lost", "tied", "unknown", "win_rate" (draws count half; over the games whose result
                 is known; None with none), "rooms"}
        Read from <games_dir>/results.jsonl (one line per counted game: a forfeit or a departure is saved but never
        counted, reading 8). A line without "sheets" is read from its game's result.json.
    format_summary(summary) -> the plain-English lines `python -m vespasian.bot results` prints
"""
from __future__ import annotations

import json
from pathlib import Path


def _group() -> dict:
    return {"games": 0, "won": 0, "lost": 0, "tied": 0, "unknown": 0, "win_rate": None, "rooms": []}


def _sheets(games_dir: Path, line: dict) -> str:
    s = line.get("sheets")
    if s in ("open", "closed"):
        return s
    try:
        res = json.loads((games_dir / str(line.get("room")) / "result.json").read_text())
        return "closed" if res.get("sheets") == "closed" else "open"
    except (OSError, ValueError):
        return "open" if line.get("off_training") is False else "closed" if line.get("off_training") else "open"


def _won(games_dir: Path, line: dict):
    """True / False; "tie"; None when the line and its result.json cannot tell (never guessed)."""
    if line.get("ended") == "tie":
        return "tie"
    if "won" in line:
        return bool(line["won"])
    try:
        res = json.loads((games_dir / str(line.get("room")) / "result.json").read_text())
        bot = "".join(c for c in str(res.get("bot", "")).lower() if c.isalnum())
        return "".join(c for c in str(line["winner"]).lower() if c.isalnum()) == bot
    except (OSError, ValueError, KeyError):
        return None


def summarize(games_dir) -> dict:
    games_dir = Path(games_dir)
    out = {"open": _group(), "closed": _group(), "not_counted": 0}
    f = games_dir / "results.jsonl"
    lines = [json.loads(x) for x in f.read_text().splitlines() if x.strip()] if f.is_file() else []
    for line in lines:
        g = out[_sheets(games_dir, line)]
        g["games"] += 1
        g["rooms"].append(line.get("room"))
        w = _won(games_dir, line)
        if w == "tie":
            g["tied"] += 1
        elif w is None:
            g["unknown"] += 1
        elif w:
            g["won"] += 1
        else:
            g["lost"] += 1
    for g in (out["open"], out["closed"]):
        known = g["won"] + g["lost"] + g["tied"]
        if known:
            g["win_rate"] = (g["won"] + 0.5 * g["tied"]) / known
    counted = {line.get("room") for line in lines}
    out["not_counted"] = sum(1 for d in games_dir.iterdir() if d.is_dir() and (d / "result.json").is_file()
                             and d.name not in counted) if games_dir.is_dir() else 0
    return out


def format_summary(s: dict) -> list[str]:
    def line(name, g):
        if not g["games"]:
            return f"{name}: no games yet"
        unknown = f", {g['unknown']} with no result recorded" if g["unknown"] else ""
        rate = "no known results" if g["win_rate"] is None else f"win rate {100 * g['win_rate']:.1f}%"
        return f"{name}: {g['games']} games, {g['won']} won, {g['lost']} lost, {g['tied']} drawn{unknown} ({rate})"
    return [line("Open team sheets", s["open"]),
            line("Closed team sheets (off-training: the model never trained on these inputs)", s["closed"]),
            f"Not counted (forfeits and departures): {s['not_counted']}"]


__all__ = ["summarize", "format_summary"]
