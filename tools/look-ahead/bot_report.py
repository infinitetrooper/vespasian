"""Does look-ahead lift the bot's rating? Reads the bot's saved games and nothing else (docs/look-ahead-bot.md).

    .venv/bin/python tools/look-ahead/bot_report.py [GAMES_FOLDER]     (default /Users/akhilvarma/Developer/vespasian/showdown-live/games)

For every model that has rated best-of-one games with look-ahead, those games beside the same model's games without it.

The rule, fixed 2026-12-26 before the first game: the average rating after each game, leaving out a side's first 50 games (the
rating needs them to settle), with at least 200 games left with look-ahead. HELPS or HURTS needs a difference above the margin, else
NO DIFFERENCE SHOWN. The margin is twice the standard error of the difference: a settled Showdown rating swings by about 59
points (K 40) and forgets a swing in about 17 games, so the average of n games is off by about 59 * sqrt(34 / n).
"""
from __future__ import annotations

import json
import math
import sys
from collections import Counter
from pathlib import Path

GAMES = Path("/Users/akhilvarma/Developer/vespasian/showdown-live/games")
SKIP, LEAST = 50, 200
SWING, MEMORY = 59.0, 34.0
UNFINISHED = ("stopped", "dropped", "unknown")


def lines(file: Path) -> list:
    return [json.loads(x) for x in file.read_text().splitlines() if x.strip()] if file.is_file() else []


def sides(games: Path) -> dict:
    """{hash of the weights: {hash as written: its finished rated Bo1 games, oldest first}}; "HASH+la1" looks 1 turn ahead."""
    out: dict = {}
    for x in sorted(lines(games / "ladder.jsonl"), key=lambda x: x["t"]):
        if not x["set"] and x["ended"] not in UNFINISHED and x.get("model_sha") and not x.get("resumed_by"):
            out.setdefault(x["model_sha"].split("+")[0], {}).setdefault(x["model_sha"], []).append(x)
    return out


def average(rows: list) -> tuple:
    """(the average rating after the first SKIP games, how many games are in it)"""
    got = [x["rating_after"] for x in rows[SKIP:] if x["rating_after"] is not None]
    return (sum(got) / len(got) if got else None), len(got)


def verdict(look: list, plain: list) -> tuple:
    """(word, difference, margin)"""
    (a, n), (b, m) = average(look), average(plain)
    if not n or not m:
        return "TOO EARLY", None, None
    margin = 2 * SWING * math.sqrt(MEMORY * (1 / n + 1 / m))
    word = "TOO EARLY" if n < LEAST else "HELPS" if a - b > margin else "HURTS" if b - a > margin else "NO DIFFERENCE SHOWN"
    return word, a - b, margin


def rate(rows: list) -> str:
    if not rows:
        return "none"
    won = sum(0.5 if x["won"] is None else x["won"] for x in rows)
    return f"{won / len(rows):.0%} of {len(rows)}"


def turns(games: Path, rows: list) -> dict:
    """How the look-ahead went on the turns of these games: {"turns", "looked", "changed", "p90_s", "why": Counter}"""
    seen = [(x["look_ahead"], x["i"]) for r in rows if r["sheets"] == "open" for room in r["rooms"]
            for x in lines(games / room / "odds.jsonl") if x.get("look_ahead")]
    good = [(k, i) for k, i in seen if not k["reason"]]
    ms = sorted(k["ms"] for k, _ in good if k.get("ms") is not None)
    return {"turns": len(seen), "looked": len(good), "changed": sum(i != k["raw"] for k, i in good),
            "p90_s": ms[min(len(ms) - 1, int(0.9 * len(ms)))] / 1000 if ms else None,
            "why": Counter(":".join(k["reason"].split(":")[:3]) for k, _ in seen if k["reason"])}


def report(games: Path) -> str:
    out = []
    for by in sides(games).values():
        plain = next((v for k, v in by.items() if "+" not in k), [])
        for key, look in by.items():
            if "+" not in key:
                continue
            word, gain, margin = verdict(look, plain)
            n = average(look)[1]
            out += [f"{look[-1]['model']}: {word}"]
            if gain is not None:
                out += [f"  Average rating {gain:+.0f} against the same model without look-ahead; more than {margin:.0f} would be more than luck."]
            if word == "TOO EARLY":
                out += [f"  {n} of the {LEAST} games that count are played (the first {SKIP} do not count)."]
            out += ["", f"  {'':24}{'look-ahead':>16}{'without':>16}"]
            num = lambda x: "-" if x is None else f"{x:.0f}"                                                # noqa: E731
            for name, f in (("rated games", lambda r: str(len(r))), ("average rating", lambda r: num(average(r)[0])),
                            ("rating now", lambda r: num(r[-1]["rating_after"]) if r else "-"),
                            ("won", rate), ("  open sheets", lambda r: rate([x for x in r if x["sheets"] == "open"])),
                            ("  closed sheets", lambda r: rate([x for x in r if x["sheets"] == "closed"]))):
                out += [f"  {name:24}{f(look):>16}{f(plain):>16}"]
            t = turns(games, look)
            if t["turns"]:
                out += ["", f"  Looked ahead on {t['looked'] / t['turns']:.0%} of its turns with open sheets (never with closed ones), and played another move than "
                            f"without on {t['changed'] / max(1, t['looked']):.0%} of them."]
                out += [f"  Nine moves in ten were ready within {t['p90_s']:.1f} s."] if t["p90_s"] is not None else []
                out += ["  Did not look ahead because of: " + ", ".join(f"{k} {v}" for k, v in t["why"].most_common(5)) + "."] if t["why"] else []
            out += [""]
    return "\n".join(out) if out else f"No rated game with look-ahead in {games} yet."


if __name__ == "__main__":
    print(report(Path(sys.argv[1]) if len(sys.argv) > 1 else GAMES))
