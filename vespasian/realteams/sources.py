"""The downloads, and public replay logs read into team sides.

    fetch_usage(out, months, cutoffs=(0, 1760))   Smogon's detailed ("chaos") files of every Champions format of those months
    fetch_replays(out, formats, max_pages)        every public replay of the formats, newest first, each log once
    parse_log(text) -> [side]      {"side", "player", "rating", "won", "poke": [names], "sets": [set] or None}
        sets: the open team sheet (|showteam|), without stat points: {"species", "item", "ability", "moves", "nature"}
    read_sides(folder) -> yields every side of every log in the folder, with the replay's "id"
    fetch_tournaments(out, since, name_has="M-D")     Limitless standings of the Regulation M-D tournaments since a date
    read_entries(folder) -> yields every tournament entry with a full team list as a side: "rating" is None, and
        "event" is {"placing", "players", "wins", "losses"}
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

STATS = "https://www.smogon.com/stats"
REPLAYS = "https://replay.pokemonshowdown.com"
AGENT = {"User-Agent": "team-research-script"}
LIMITLESS = "https://play.limitlesstcg.com/api"
LIMITLESS_WAIT = 6.5        # seconds between requests: 50 in 5 minutes are allowed
PAGE = 51                   # a full page of the replay search; a shorter one is the last


def to_id(text) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text).lower())


def get(url: str, tries: int = 4) -> bytes | None:
    for k in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=60).read()
        except OSError:
            time.sleep(2 + 3 * k)
    return None


def fetch_usage(out, months, cutoffs=(0, 1760)) -> list[Path]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    done = []
    for month in months:
        listing = (get(f"{STATS}/{month}/chaos/") or b"").decode()
        for name in sorted(set(re.findall(r'href="(gen9champions[a-z0-9]+-(\d+)\.json)"', listing))):
            path = out / f"{month}-{name[0]}"
            if int(name[1]) in cutoffs and not path.exists():
                data = get(f"{STATS}/{month}/chaos/{name[0]}")
                if data:
                    path.write_bytes(data)
            if path.exists():
                done.append(path)
    return done


def fetch_replays(out, formats, max_pages: int = 3000) -> int:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)

    def one(row):
        path = out / f"{row['id']}.log"
        if not path.exists():
            data = get(f"{REPLAYS}/{row['id']}.log")
            if data:
                path.write_bytes(data)

    found = 0
    with ThreadPoolExecutor(6) as threads:
        for fmt in formats:
            before = None
            for _ in range(max_pages):
                data = get(f"{REPLAYS}/search.json?format={fmt}" + (f"&before={before}" if before else ""))
                rows = json.loads(data) if data else []
                if not rows:
                    break
                list(threads.map(one, rows))
                found += len(rows)
                before = rows[-1]["uploadtime"]
                if len(rows) < PAGE:
                    break
    return found


def parse_log(text: str) -> list[dict]:
    poke, show, rating, name, winner = {"p1": [], "p2": []}, {}, {}, {}, None
    for line in text.splitlines():
        p = line.split("|")
        if len(p) < 3 or p[0]:
            continue
        if p[1] == "player" and len(p) > 3 and p[3]:
            name[p[2]] = p[3]
            rating[p[2]] = int(p[5]) if len(p) > 5 and p[5].isdigit() else None
        elif p[1] == "poke" and p[2] in poke:
            poke[p[2]].append(p[3].split(",")[0])
        elif p[1] == "showteam":
            show[p[2]] = "|".join(p[3:])
        elif p[1] == "win":
            winner = p[2]
    out = []
    for side in ("p1", "p2"):
        if len(poke[side]) != 6:
            continue
        sets = None
        if side in show:
            fields = [m.split("|") for m in show[side].split("]")]
            sets = [{"species": x[1] or x[0], "item": to_id(x[2]), "ability": to_id(x[3]),
                     "moves": [to_id(v) for v in x[4].split(",") if v], "nature": to_id(x[5])} for x in fields if len(x) >= 6]
        out.append({"side": side, "player": to_id(name.get(side, "")), "rating": rating.get(side),
                    "won": winner is not None and to_id(winner) == to_id(name.get(side, "")), "poke": poke[side], "sets": sets})
    return out


def read_sides(folder):
    for path in sorted(Path(folder).glob("*.log")):
        for side in parse_log(path.read_text(errors="replace")):
            yield {"id": path.stem, **side}


def fetch_tournaments(out, since: str, name_has: str = "M-D") -> int:
    """Tournaments whose format is Regulation M-D, or a custom format with `name_has` in the name; the largest first."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    listed = []
    for page in range(1, 50):
        rows = json.loads(get(f"{LIMITLESS}/tournaments?game=VGC&limit=500&page={page}") or b"[]")
        time.sleep(LIMITLESS_WAIT)
        listed += rows
        if not rows or rows[-1]["date"] < since:
            break
    mine = [t for t in listed if t["date"] >= since and (t["format"] == "M-D" or (t["format"] == "CUSTOM" and name_has in t["name"].upper()))]
    (out / "index.json").write_text(json.dumps(mine))
    for t in sorted(mine, key=lambda t: -t["players"]):
        path = out / f"{t['id']}.json"
        if not path.exists():
            data = get(f"{LIMITLESS}/tournaments/{t['id']}/standings")
            time.sleep(LIMITLESS_WAIT)
            if data:
                path.write_bytes(data)
    return len(mine)


def read_entries(folder):
    folder = Path(folder)
    index = folder / "index.json"
    for t in json.loads(index.read_text()) if index.exists() else []:
        path = folder / f"{t['id']}.json"
        for row in json.loads(path.read_text()) if path.exists() else []:
            team, record = row.get("decklist") or [], row.get("record") or {}
            if len(team) != 6 or not all(isinstance(m, dict) and m.get("name") for m in team):
                continue
            yield {"id": t["id"], "side": row.get("player") or "", "player": to_id(row.get("player") or row.get("name") or ""),
                   "rating": None, "won": False, "poke": [m["name"] for m in team],
                   "sets": [{"species": m["name"], "item": to_id(m.get("item") or ""), "ability": to_id(m.get("ability") or ""),
                             "moves": [to_id(a) for a in m.get("attacks") or [] if a], "nature": to_id(m.get("nature") or "")} for m in team],
                   "event": {"placing": row.get("placing"), "players": t["players"], "wins": record.get("wins", 0),
                             "losses": record.get("losses", 0)}}
