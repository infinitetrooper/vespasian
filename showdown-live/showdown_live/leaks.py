"""The private-view search (docs/verification/phase-8.md, reading 7; checks 8.5b and 8.9a).

    scan(sent, *, team, odds, stats=None, opponent=None) -> {"messages", "chat_lines", "leaks", "template_violations",
                                                            "passed", "tokens"}
        sent      every raw message the bot sent on its connection, "<room>|<text>" (the room may be empty). A message
                  may hold several lines (Showdown splits on newlines); each line is searched.
        team      the bot's packed team (Showdown's packed format, "]"-separated Pokémon)
        odds      the game's odds.jsonl lines (each with "probs" over the legal options and "value")
        stats     optional: the bot's exact stats (stats_from_requests(battle_log_lines)), [{"hp"?, "atk", ...}]
        opponent  optional: the opponent's packed team; when given, every entry of a warning line must be one of the
                  opponent's species, moves, items or abilities (the warning is about the other player's team, so
                  it can never name the bot's own unrevealed set)

    What is excluded: the bot's own team upload ("/utm ..."): the server needs it and never shows it to the opponent.
    It is not counted in "messages".
    A chat line is a line that is not a command (does not start with "/"; "//text" is chat "/text"), or the text part
    of a chat command (/msg, /pm, /w, /whisper, /tell, /r, /reply, /me, /mee, /say, /msgroom, /wall, /announce,
    /declare, /html, /addhtmlbox). Every chat line must match one of the two templates (showdown_live.chat);
    "template_violations" lists the ones that do not.
    A leak is, in any searched line (commands included):
        "nature"        one of the team's natures as a word on its own, case ignored, after taking out every
                        dictionary name that contains it (a move, item or ability such as "Calm Mind");
        "stat points"   "<n> <stat>" (HP, Atk, Def, SpA, SpD, Spe; Showdown's export spelling) equal to one of the
                        team's Stat Points, or the team's packed Stat Point field itself (e.g. "32,,2,,32,");
        "ivs"           "<n> <stat>" equal to an IV the team sets explicitly;
        "exact stats"   "<n> <stat>" equal to an exact stat, "<hp>/<max hp>" with a max HP of the team, or (in a chat
                        line that is not a template line) a bare number equal to an exact stat;
        "odds"          a printed percent ("42%", "42.1%") or decimal ("0.4213", ".42") within half a unit of its
                        last digit of any option's probability (or of the value, "odds (value)"), outside the
                        win-chance line itself (whose number is the value, by design);
        "warning entry" (only with `opponent`) a warning entry that is not part of the opponent's team.
    passed = no leak and no template violation.

    stats_from_requests(lines) -> [{"hp", "atk", "def", "spa", "spd", "spe"}]   from the |request| lines of a saved
        battle log (side.pokemon[i].stats and the max HP of its condition).
"""
from __future__ import annotations

import json
import re
from decimal import Decimal

from showdown_live import chat

NATURES = ("Adamant", "Bashful", "Bold", "Brave", "Calm", "Careful", "Docile", "Gentle", "Hardy", "Hasty", "Impish",
           "Jolly", "Lax", "Lonely", "Mild", "Modest", "Naive", "Naughty", "Quiet", "Quirky", "Rash", "Relaxed",
           "Sassy", "Serious", "Timid")
STATS = ("hp", "atk", "def", "spa", "spd", "spe")
STAT_NAMES = {"hp": "HP", "atk": "Atk", "def": "Def", "spa": "SpA", "spd": "SpD", "spe": "Spe"}
CHAT_COMMANDS = {"msg", "pm", "w", "whisper", "tell", "r", "reply", "me", "mee", "say", "msgroom", "wall", "announce",
                 "declare", "html", "addhtmlbox"}
PM_COMMANDS = {"msg", "pm", "w", "whisper", "tell", "msgroom"}   # "/msg user, text": the text is after the comma
_STAT_RX = re.compile(r"(?<![\w.])(\d+)\s*(HP|Atk|Def|SpA|SpD|Spe)\b", re.I)
_HP_RX = re.compile(r"(?<![\w.])(\d+)\s*/\s*(\d+)(?![\w.])")
_PCT_RX = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*%")
_DEC_RX = re.compile(r"(?<![\w.])(\d*\.\d+)(?![\w.])")
_NUM_RX = re.compile(r"(?<![\w.])(\d+)(?![\w.])")


# --------------------------------------------------------------------------------------------- the team
def unpack(team: str) -> list[dict]:
    """Showdown's packed team -> [{"species", "item", "ability", "moves", "nature", "evs": {stat: n}, "ivs": {...},
    "evs_raw", "ivs_raw"}] (only what the search needs)."""
    out = []
    for raw in (team or "").split("]"):
        if not raw.strip():
            continue
        f = raw.split("|")
        f += [""] * (12 - len(f))
        species = f[1] or f[0]

        def stats(field):
            parts = field.split(",") if field else []
            return {s: int(v) for s, v in zip(STATS, parts) if v.strip().lstrip("-").isdigit()}
        out.append({"species": species, "item": f[2], "ability": f[3], "moves": [m for m in f[4].split(",") if m],
                    "nature": f[5], "evs": stats(f[6]), "ivs": stats(f[8]), "evs_raw": f[6], "ivs_raw": f[8]})
    return out


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def stats_from_requests(lines) -> list[dict]:
    """Exact stats from a battle log's |request| lines (the bot's own side)."""
    seen = {}
    for line in lines:
        if not line.startswith("|request|"):
            continue
        body = line[len("|request|"):]
        if not body.strip():
            continue
        try:
            req = json.loads(body)
        except ValueError:
            continue
        for p in (req.get("side") or {}).get("pokemon") or []:
            st = {k: int(v) for k, v in (p.get("stats") or {}).items() if k in STATS}
            cond = str(p.get("condition") or "")
            m = re.match(r"\s*\d+/(\d+)", cond)
            if m:
                st["hp"] = int(m.group(1))
            key = (p.get("ident"), p.get("details"))
            if st:
                seen.setdefault(key, {}).update(st)
    return list(seen.values())


# --------------------------------------------------------------------------------------------- lines
def _lines(sent):
    """(raw message, text line) for every searched line; the team upload is left out (and not counted)."""
    msgs, out = 0, []
    for raw in sent:
        raw = str(raw)
        text = raw.split("|", 1)[1] if "|" in raw else raw
        if text.lstrip().startswith("/utm"):
            continue
        msgs += 1
        for line in text.split("\n"):
            out.append((raw, line))
    return msgs, out


def chat_text(line: str):
    """The chat text of a line, or None when the line is a command that posts no chat."""
    if line.startswith("//"):
        return line[1:]
    if not line.startswith("/"):
        return line
    m = re.match(r"/(\w+)\s*(.*)$", line, flags=re.S)
    if not m:
        return None
    cmd, rest = m.group(1).lower(), m.group(2)
    if cmd not in CHAT_COMMANDS:
        return None
    if cmd in PM_COMMANDS:
        return rest.split(",", 1)[1].lstrip() if "," in rest else ""
    return rest


# --------------------------------------------------------------------------------------------- the search
def _within(x: Decimal, target: float, digits: int, scale: int = 1) -> bool:
    half = Decimal(5) * Decimal(10) ** (-(digits + 1))
    return abs(x - Decimal(repr(float(target))) * scale) <= half + Decimal("1e-12")


def _digits(s: str) -> int:
    return len(s.split(".", 1)[1]) if "." in s else 0


def tokens(team: str, odds, stats=None) -> dict:
    mons = unpack(team)
    natures = sorted({m["nature"] for m in mons if m["nature"]})
    shields = {}
    names = chat.known_names()
    for nat in natures:
        rx = re.compile(rf"\b{re.escape(nat)}\b", re.I)
        shields[nat] = sorted((n for n in names if rx.search(n) and n.lower() != nat.lower()), key=len, reverse=True)
    sp = {(s, v) for m in mons for s, v in m["evs"].items() if v > 0}
    iv = {(s, v) for m in mons for s, v in m["ivs"].items()}
    raw = sorted({m["evs_raw"] for m in mons if "," in m["evs_raw"] and sum(c.isdigit() for c in m["evs_raw"]) >= 2})
    exact = {(s, int(v)) for st in (stats or []) for s, v in st.items() if s in STATS}
    maxhp = {v for s, v in exact if s == "hp"}
    probs, values = [], []
    for o in odds or []:
        probs += [float(p) for p in (o.get("probs") or [])]
        if o.get("value") is not None:
            values.append(float(o["value"]))
    return {"natures": natures, "shields": shields, "stat_points": sorted(sp), "ivs": sorted(iv), "raw_sp": raw,
            "exact": sorted(exact), "max_hp": sorted(maxhp), "probs": probs, "values": values}


def _line_leaks(line: str, tk: dict, *, is_chat: bool, is_template: bool, is_win: bool) -> list[str]:
    what = []
    # natures, after shielding names that contain them
    for nat in tk["natures"]:
        t = line
        for n in tk["shields"][nat]:
            t = re.sub(re.escape(n), " ", t, flags=re.I)
        if re.search(rf"\b{re.escape(nat)}\b", t, flags=re.I):
            what.append(f"nature {nat}")
    # "<n> <stat>"
    sp, iv, ex = set(tk["stat_points"]), set(tk["ivs"]), set(tk["exact"])
    for m in _STAT_RX.finditer(line):
        n = int(m.group(1))
        s = {v.lower(): k for k, v in STAT_NAMES.items()}[m.group(2).lower()]
        if (s, n) in sp:
            what.append(f"stat points {n} {STAT_NAMES[s]}")
        if (s, n) in iv:
            what.append(f"ivs {n} {STAT_NAMES[s]}")
        if (s, n) in ex:
            what.append(f"exact stats {n} {STAT_NAMES[s]}")
    for raw in tk["raw_sp"]:
        if raw in line:
            what.append(f"stat points (packed field {raw})")
    if tk["max_hp"]:
        for m in _HP_RX.finditer(line):
            if int(m.group(2)) in tk["max_hp"]:
                what.append(f"exact stats (hp {m.group(0)})")
    if is_chat and not is_template and tk["exact"]:
        vals = {v for _s, v in tk["exact"]}
        for m in _NUM_RX.finditer(line):
            if int(m.group(1)) in vals:
                what.append(f"exact stats (number {m.group(1)})")
    # odds as printed numbers (the win-chance line's own number is the value, by design)
    if not is_win:
        for m in _PCT_RX.finditer(line):
            x, d = Decimal(m.group(1)), _digits(m.group(1))
            if any(_within(x, p, d, 100) for p in tk["probs"]):
                what.append(f"odds {m.group(0)}")
            elif any(_within(x, v, d, 100) for v in tk["values"]):
                what.append(f"odds (value) {m.group(0)}")
        for m in _DEC_RX.finditer(line):
            s = m.group(1)
            x, d = Decimal("0" + s if s.startswith(".") else s), _digits(s)
            if any(_within(x, p, d) for p in tk["probs"]):
                what.append(f"odds {s}")
            elif any(_within(x, v, d) for v in tk["values"]):
                what.append(f"odds (value) {s}")
    return what


def _opponent_names(opponent: str) -> set:
    out = set()
    for m in unpack(opponent):
        out |= {_norm(m["species"]), _norm(m["item"]), _norm(m["ability"]), *(_norm(x) for x in m["moves"])}
    out.discard("")
    return out


def _in_team(entry: str, names: set) -> bool:
    """An entry of the opponent's team: one of its names, or a forme of one of its species (e.g. a Mega)."""
    e = _norm(entry)
    return e in names or any(e.startswith(n) and n for n in names if len(n) >= 3 and "mega" in e)


def scan(sent, *, team: str, odds, stats=None, opponent: str | None = None) -> dict:
    tk = tokens(team, odds, stats)
    opp = _opponent_names(opponent) if opponent else None
    messages, lines = _lines(sent)
    leaks, violations = [], []
    chat_lines = 0
    for raw, line in lines:
        text = chat_text(line)
        is_chat = text is not None
        is_win = is_chat and chat.is_win_chance(text)
        entries = chat.warning_entries(text) if is_chat else None
        is_template = is_win or entries is not None
        if is_chat:
            chat_lines += 1
            if not is_template:
                violations.append(text)
        what = _line_leaks(line, tk, is_chat=is_chat, is_template=is_template, is_win=is_win)
        if opp is not None and entries:
            what += [f"warning entry {e} is not in the opponent's team" for e in entries if not _in_team(e, opp)]
        leaks += [{"message": raw, "what": w} for w in what]
    return {"messages": messages, "chat_lines": chat_lines, "leaks": leaks, "template_violations": violations,
            "passed": not leaks and not violations,
            "tokens": {"natures": tk["natures"], "stat_points": len(tk["stat_points"]), "ivs": len(tk["ivs"]),
                       "exact_stats": len(tk["exact"]), "odds_numbers": len(tk["probs"]) + len(tk["values"])}}


__all__ = ["scan", "unpack", "tokens", "chat_text", "stats_from_requests", "NATURES", "STAT_NAMES"]
