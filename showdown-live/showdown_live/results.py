"""The bot's results, open-sheet and closed-sheet games reported apart (user decision 2026-12-18, "Phase 8:
closed-sheet games on the server").

A closed-sheet game (the opponent denied open team sheets, or did not answer) is played from what team preview and
the battle have shown. For a model that did not train on closed sheets (V1) those are inputs it never trained on, and
every such game is flagged off-training in its saved folder (result.json "sheets": "closed", "off_training": true; each
decisions.jsonl and odds.jsonl line "rules": "closed", "off_training": true) and in the games folder's results.jsonl and
ladder.jsonl. For a model that trained on them (V2) "off_training" is false, and the lines here do not say "off-training".
Either way a closed game's results are never mixed with the open-sheet games' results.

    by_model(games_dir) -> {label: {"challenges": summarize's shape, "rated": ladder_summary's shape}}
        label = the model and the start of its weights' hash, "V6 (a1b2c3d4e5f6)", or "unknown" for games saved before
        they named their model; in the order the models first played. Challenges and rated games are never mixed
        A game taken up again counts for the model that began it ("resumed_by" in its line names the one that finished it)
    format_by_model(games_dir) -> the lines `python showdown-live results` prints
    summarize(games_dir, keep=None) -> {"open": group, "closed": group, "not_counted": n}
        group = {"games", "won", "lost", "tied", "unknown", "win_rate" (draws count half; over the games whose result
                 is known; None with none), "rooms", "off_training" (how many were flagged so; a closed line that does
                 not say, from before the flag, counts)}
        Read from <games_dir>/results.jsonl (one line per counted game: a forfeit or a departure is saved but never
        counted, reading 8), of the lines `keep` accepts when it is given. A line without "sheets" is read from its game's result.json.
    format_summary(summary) -> its plain-English lines
    ladder_summary(games_dir, keep=None) -> {"bo1": part, "bo3": part}      rated games (Bo1) and rated sets (Bo3), never mixed
        part = {"open": group, "closed": group, "forfeits": group, "unfinished": n, "first_rating", "last_rating"}
        Read from <games_dir>/ladder.jsonl (src/ladder.js). "open" and "closed" hold what was played out;
        "forfeits" every one ended by a forfeit or by the timer, whichever side; "unfinished" the ones the bot left or
        lost sight of (their result is not known here). The ratings are the server's own, None while none was seen.
    format_ladder_summary(summary) -> its lines; none when no rated game was played
    vgc_summary(games_dir) -> {label: {ladder's name: {"won", "lost", "tied", "unfinished"}}}      from vgc.bot's own games folder;
        a forfeit or a loss on time counts there as any other. format_vgc(games_dir) -> its lines; none without a game
"""
from __future__ import annotations

import json
from pathlib import Path


def _group() -> dict:
    return {"games": 0, "won": 0, "lost": 0, "tied": 0, "unknown": 0, "win_rate": None, "rooms": [], "off_training": 0}


def _add(g: dict, line: dict, closed: bool) -> None:
    g["games"] += 1
    g["rooms"].append(line.get("room"))
    g["off_training"] += bool(line.get("off_training", closed))


def _off(g: dict) -> str:
    """How a group's off-training games are said: nothing when none is."""
    n = g["off_training"]
    return "" if not n else " (off-training)" if n == g["games"] else f" ({n} off-training)"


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


def _read(f: Path) -> list[dict]:
    return [json.loads(x) for x in f.read_text().splitlines() if x.strip()] if f.is_file() else []


def summarize(games_dir, keep=None) -> dict:
    games_dir = Path(games_dir)
    out = {"open": _group(), "closed": _group(), "not_counted": 0}
    lines = [x for x in _read(games_dir / "results.jsonl") if keep is None or keep(x)]
    for line in lines:
        sheets = _sheets(games_dir, line)
        g = out[sheets]
        _add(g, line, sheets == "closed")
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
    counted = {line.get("folder", line.get("room")) for line in lines}
    for f in games_dir.glob("*/result.json"):
        if f.parent.name not in counted and (keep is None or keep(json.loads(f.read_text()))):
            out["not_counted"] += 1
    return out


def format_summary(s: dict) -> list[str]:
    def line(name, g):
        if not g["games"]:
            return f"{name}: no games yet"
        unknown = f", {g['unknown']} with no result recorded" if g["unknown"] else ""
        rate = "no known results" if g["win_rate"] is None else f"win rate {100 * g['win_rate']:.1f}%"
        return f"{name}: {g['games']} games, {g['won']} won, {g['lost']} lost, {g['tied']} drawn{unknown} ({rate})"
    off = _off(s["closed"]).replace("off-training)", "off-training: the model never trained on these inputs)")
    return [line("Open team sheets", s["open"]),
            line("Closed team sheets" + off, s["closed"]),
            f"Not counted (forfeits and departures): {s['not_counted']}"]


def ladder_summary(games_dir, keep=None) -> dict:
    lines = _read(Path(games_dir) / "ladder.jsonl")
    out = {k: {"open": _group(), "closed": _group(), "forfeits": _group(), "unfinished": 0, "first_rating": None,
               "last_rating": None} for k in ("bo1", "bo3")}
    last = {line["room"]: i for i, line in enumerate(lines)}
    for i, line in enumerate(lines):
        if line["ended"] in ("stopped", "dropped", "unknown") and line["room"] and last[line["room"]] > i:
            continue                    # a later session finished this game: its line counts
        if keep is not None and not keep(line):
            continue
        part = out["bo3" if line["set"] else "bo1"]
        if part["first_rating"] is None:
            part["first_rating"] = line["rating_before"]
        if line["rating_after"] is not None:
            part["last_rating"] = line["rating_after"]
        if line["ended"] in ("stopped", "dropped", "unknown"):
            part["unfinished"] += 1
            continue
        given_up = line["ended"] in ("forfeit", "timeout")
        g = part["forfeits" if given_up else "closed" if line["sheets"] == "closed" else "open"]
        _add(g, line, line["sheets"] == "closed")
        g["tied" if line["won"] is None else "won" if line["won"] else "lost"] += 1
    for part in out.values():
        for k in ("open", "closed", "forfeits"):
            g = part[k]
            if g["games"]:
                g["win_rate"] = (g["won"] + 0.5 * g["tied"]) / g["games"]
    return out


def format_ladder_summary(s: dict) -> list[str]:
    out = []
    for kind, name, unit in (("bo1", "Rated Bo1", "games"), ("bo3", "Rated Bo3", "sets")):
        p = s[kind]
        if not (p["unfinished"] or any(p[k]["games"] for k in ("open", "closed", "forfeits"))):
            continue
        rating = ("no rating seen" if p["last_rating"] is None
                  else f"rating {p['first_rating']} at the start, {p['last_rating']} now")
        out.append(f"{name}: {rating}")
        for k, what in (("open", "open team sheets"), ("closed", "closed team sheets" + _off(p["closed"])),
                        ("forfeits", "ended by a forfeit or the timer")):
            g = p[k]
            if g["games"]:
                out.append(f"  {what}: {g['games']} {unit}, {g['won']} won, {g['lost']} lost, {g['tied']} drawn "
                           f"(win rate {100 * g['win_rate']:.1f}%)")
        if p["unfinished"]:
            out.append(f"  left before the end (result not known here): {p['unfinished']}")
    return out


def _labels(games_dir):
    """line -> its model's label. The same weights are one model: games saved as "V7" go with those of "MD-V1 V7"."""
    lines = [x for f in ("ladder.jsonl", "results.jsonl") for x in _read(Path(games_dir) / f) if x.get("model")]
    named = {x.get("model_sha"): x["model"] for x in lines if " " in x["model"]}

    def label(line: dict) -> str:
        sha = line.get("model_sha")
        return f"{named.get(sha, line['model'])} ({str(sha)[:12]})" if line.get("model") else "unknown"

    return label


def _finished_by_another(games_dir) -> dict:
    """{(label, "bo1" | "bo3" | "challenges"): games or sets begun by that model and finished by another one}"""
    out, _label = {}, _labels(games_dir)
    rated = [("bo3" if x["set"] else "bo1", x) for x in _read(Path(games_dir) / "ladder.jsonl")
             if x["ended"] not in ("stopped", "dropped", "unknown")]
    rest = [("challenges", x) for x in _read(Path(games_dir) / "results.jsonl") if not x.get("rated")]
    for kind, x in rated + rest:
        if x.get("resumed_by"):
            out[_label(x), kind] = out.get((_label(x), kind), 0) + 1
    return out


def by_model(games_dir) -> dict:
    games_dir, _label = Path(games_dir), _labels(games_dir)
    lines = _read(games_dir / "ladder.jsonl") + _read(games_dir / "results.jsonl")
    lines.sort(key=lambda x: x.get("t", 0))
    labels = dict.fromkeys(sorted((_label(x) for x in lines), key="unknown".__ne__))      # "unknown" is the oldest
    return {m: {"challenges": summarize(games_dir, lambda x, m=m: _label(x) == m and not x.get("rated")),
                "rated": ladder_summary(games_dir, lambda x, m=m: _label(x) == m)} for m in labels}


def _one_line(name: str, unit: str, groups: list, extra: str = "") -> str:
    """`groups`: (words, group) pairs."""
    n, won, lost, tied = (sum(g[k] for _, g in groups) for k in ("games", "won", "lost", "tied"))
    known = won + lost + tied
    rate = f" ({100 * (won + 0.5 * tied) / known:.0f}%)" if known else ""
    kinds = ", ".join(words.format(g["games"]) for words, g in groups if g["games"])
    return (f"  {name}: {n} {unit}{'' if n == 1 else 's'}, {won} won, {lost} lost{f', {tied} drawn' if tied else ''}"
            f"{rate}{'; ' + kinds if kinds else ''}{extra}")


OPEN = "open sheets {}"


def _closed(g: dict) -> tuple:
    return "closed sheets {}" + _off(g), g


def format_by_model(games_dir) -> list[str]:
    models = by_model(games_dir)
    if not models:
        return [f"no saved games in {games_dir}"]
    out, others = [], _finished_by_another(games_dir)

    def by_others(label, kind):
        n = others.get((label, kind))
        return f"; finished by another model {n}" if n else ""

    for label, m in models.items():
        out.append(f"Model {label}")
        for kind, unit in (("bo1", "game"), ("bo3", "set")):
            p = m["rated"][kind]
            groups = [(OPEN, p["open"]), _closed(p["closed"]),
                      ("ended by a forfeit or the timer {}", p["forfeits"])]
            if not (p["unfinished"] or any(g["games"] for _, g in groups)):
                continue
            extra = f"; left before the end (result not known here) {p['unfinished']}" if p["unfinished"] else ""
            extra += ("; no rating seen" if p["last_rating"] is None
                      else f"; rating {p['first_rating']} -> {p['last_rating']}") + by_others(label, kind)
            out.append(_one_line(f"Rated {kind}", unit, groups, extra))
        c = m["challenges"]
        if c["open"]["games"] or c["closed"]["games"] or c["not_counted"]:
            extra = f"; not counted (forfeits) {c['not_counted']}" if c["not_counted"] else ""
            extra += by_others(label, "challenges")
            out.append(_one_line("Challenges", "game", [(OPEN, c["open"]), _closed(c["closed"])], extra))
    now = [f"{k} {p['last_rating']}" for k, p in ladder_summary(games_dir).items() if p["last_rating"] is not None]
    out.append(f"Account rating now (last seen): {', '.join(now)}" if now else "Account rating: none seen yet")
    return out


VGC_NAMES = {"gen9championsvgc2026regmdots": "open sheets", "gen9championsvgc2026regmdotsrandom": "open sheets, random teams",
             "gen9championsvgc2026regmd": "closed sheets", "gen9championsvgc2026regmdrandom": "closed sheets, random teams"}


def vgc_summary(games_dir) -> dict:
    lines, label, out = _read(Path(games_dir) / "ladder.jsonl"), _labels(games_dir), {}
    last = {line["room"]: i for i, line in enumerate(lines)}
    for i, line in enumerate(lines):
        if last[line["room"]] > i:
            continue                    # taken up again after a lost connection: the last line counts
        ladders = out.setdefault(label(line), {})
        g = ladders.setdefault(VGC_NAMES.get(line["format"], line["format"]), dict.fromkeys(("won", "lost", "tied", "unfinished"), 0))
        left = line["ended"] in ("stopped", "dropped", "unknown")
        g["unfinished" if left else "tied" if line["won"] is None else "won" if line["won"] else "lost"] += 1
    return out


def format_vgc(games_dir) -> list[str]:
    out = []
    for label, ladders in vgc_summary(games_dir).items():
        out.append(f"vgc.bot, model {label}")
        for name in sorted(ladders, key=[*VGC_NAMES.values(), *ladders].index):
            g = ladders[name]
            n = g["won"] + g["lost"] + g["tied"]
            out.append(f"  {name}: {n} game{'' if n == 1 else 's'}, {g['won']} won, {g['lost']} lost"
                       + (f", {g['tied']} drawn" if g["tied"] else "") + (f" ({100 * (g['won'] + g['tied'] / 2) / n:.0f}%)" if n else "")
                       + (f"; left before the end {g['unfinished']}" if g["unfinished"] else ""))
    return out


__all__ = ["by_model", "format_vgc", "vgc_summary", "format_by_model", "summarize", "format_summary", "ladder_summary", "format_ladder_summary"]
