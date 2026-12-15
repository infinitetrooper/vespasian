"""The 8 fixed teams of Phase 2's thin slice (check 2.0a; agreed default "Phase 2's 8 fixed teams").

Rules (decisions.md, "Phase 2 fixed teams"), applied to the pinned stats table data/stats-table.json.gz:
  - the top 20 pool entries, in pool order;
  - the entries whose most common item is a Mega Stone are the holders; team i gets holder i mod (number of
    holders); the other 5 places come from the remaining (non-Mega) entries in a fixed round-robin: team i
    takes non-Mega entries 5i, 5i+1, ..., 5i+4 (mod their count);
  - each set = the entry's most common ability, its 4 most common moves, its most common item and its most
    common spread (nature and Stat Points); ties go to the id that sorts first;
  - a team's members are listed in pool order; if the Reg M-D validator rejects a team, the later member
    takes its next most common legal choice for the rejected part (each change is listed in "changes",
    starting with the species). A member that is not the team's holder never takes a Mega Stone.

    build_fixed_teams(table=data/stats-table.json.gz) -> list of 8 dicts
        {"packed", "sets": [6 {species, item, ability, moves, nature, evs}], "mega_holder", "changes"}
    validate_packed(packed_teams) -> list of problem lists (empty = accepted)
    is_mega_stone(item) -> bool (Showdown's Champions item data)
    load_fixed_teams(out_dir=runs/phase-2) -> the same list, built once and cached in out_dir/teams.json
        (rebuilt when the stats table's hash differs from the one the cache was built from)

Validation and packing go through engine/tools/fixed_teams.js (Showdown's own validator for
gen9championsvgc2026regmd); "packed" is the validator's output team, the team a battle receives.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TABLE = ROOT / "data" / "stats-table.json.gz"
TOOL = ROOT / "engine" / "tools" / "fixed_teams.js"
OUT_DIR = ROOT / "runs" / "phase-2"
TOP_N = 20
N_TEAMS = 8
TEAM_SIZE = 6
STATS = ("hp", "atk", "def", "spa", "spd", "spe")
NO_ITEM = ("", "nothing")
MAX_FIXES = 200


def _id(s) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s).lower())


def _ranked(d: dict, skip=("",)) -> list[str]:
    """Keys by weight, highest first; equal weights in id order."""
    return [k for k, _ in sorted(d.items(), key=lambda kv: (-kv[1], kv[0])) if k not in skip]


def _node(args: list[str], payload=None):
    out = subprocess.run(["node", str(TOOL), *args], cwd=ROOT, capture_output=True, text=True,
                         input=None if payload is None else json.dumps(payload), timeout=300)
    if out.returncode != 0:
        raise RuntimeError(f"fixed_teams.js {args[0]} failed: {out.stderr.strip()}")
    return json.loads(out.stdout)


@lru_cache(maxsize=1)
def _mega_stones() -> frozenset:
    return frozenset(_node(["megastones"]))


def is_mega_stone(item) -> bool:
    return _id(item) in _mega_stones()


def validate_packed(packed_teams) -> list[list[str]]:
    return _node(["validate"], list(packed_teams))


def _pack(teams: list[list[dict]]) -> list[dict]:
    return _node(["pack"], [[_showdown_set(s) for s in t] for t in teams])


def _showdown_set(s: dict) -> dict:
    return {"name": "", "species": s["species"], "item": s["item"], "ability": s["ability"],
            "moves": list(s["moves"]), "nature": s["nature"], "evs": dict(s["evs"]), "level": 50}


def _load_table(table) -> dict:
    if isinstance(table, dict):
        return table
    return json.loads(gzip.open(Path(table)).read())


def _base_set(species: str, row: dict) -> dict:
    nature, sp = _ranked(row["spreads"])[0].split(":")
    evs = dict(zip(STATS, (int(x) for x in sp.split("/"))))
    return {"species": species, "item": _ranked(row["items"], NO_ITEM)[0], "ability": _ranked(row["abilities"])[0],
            "moves": _ranked(row["moves"])[:4], "nature": nature, "evs": evs}


def _members(pool: list[str], entries: dict) -> tuple[list[list[str]], list[str]]:
    top = pool[:TOP_N]
    holders = [sp for sp in top if is_mega_stone(_ranked(entries[sp]["items"], NO_ITEM)[0])]
    others = [sp for sp in top if sp not in holders]
    if not holders or len(others) < TEAM_SIZE - 1:
        raise ValueError(f"fixed teams: need Mega holders and {TEAM_SIZE - 1}+ others; got {holders}, {others}")
    order = {sp: i for i, sp in enumerate(top)}
    teams, team_holders = [], []
    for i in range(N_TEAMS):
        h = holders[i % len(holders)]
        rest = [others[(5 * i + k) % len(others)] for k in range(TEAM_SIZE - 1)]
        teams.append(sorted([h, *rest], key=order.__getitem__))
        team_holders.append(h)
    return teams, team_holders


def _species_in(problem: str, sets: list[dict]) -> int | None:
    """Index of the latest set whose species the problem names (None if none does)."""
    hit = None
    for i, s in enumerate(sets):
        if re.search(rf"(^|\W){re.escape(s['species'])}(\W|$)", problem):
            hit = i
    return hit


def _next_item(s: dict, row: dict, used: set, holder: bool) -> str | None:
    for item in _ranked(row["items"], NO_ITEM):
        if item == s["item"] or item in used or (is_mega_stone(item) and not holder):
            continue
        if s.get("_tried_items") and item in s["_tried_items"]:
            continue
        return item
    return None


def _fix_team(sets: list[dict], holder: str, entries: dict, problems: list[str], changes: list[str]) -> None:
    """Applies one fix for the validator's problems: the later member moves to its next most common choice."""
    text = " ".join(problems)
    if "Item Clause" in text or "limited to one of each item" in text.lower():
        seen = {}
        for i, s in enumerate(sets):
            it = _id(s["item"])
            if it in seen:
                row = entries[s["species"]]
                used = {_id(x["item"]) for x in sets}
                new = _next_item(s, row, used, s["species"] == holder)
                if new is None:
                    raise ValueError(f"fixed teams: no other item for {s['species']}")
                changes.append(f"{s['species']}: item {s['item']} -> {new} (Item Clause: "
                               f"{sets[seen[it]]['species']} holds {s['item']})")
                s["item"] = new
                return
            seen[it] = i
    for p in problems:
        i = _species_in(p, sets)
        if i is None:
            continue
        s = sets[i]
        row = entries[s["species"]]
        low = p.lower()
        if "ability" in low:
            tried = s.setdefault("_tried_abilities", {_id(s["ability"])})
            nxt = next((a for a in _ranked(row["abilities"]) if a not in tried), None)
            if nxt:
                changes.append(f"{s['species']}: ability {s['ability']} -> {nxt} (validator: {p})")
                tried.add(nxt)
                s["ability"] = nxt
                return
        if "item" in low:
            tried = s.setdefault("_tried_items", {_id(s["item"])})
            nxt = _next_item(s, row, {_id(x["item"]) for x in sets}, s["species"] == holder)
            if nxt:
                changes.append(f"{s['species']}: item {s['item']} -> {nxt} (validator: {p})")
                tried.add(nxt)
                s["item"] = nxt
                return
        for m in list(s["moves"]):
            mv = re.escape(m)
            if re.search(mv, _id(p)) or any(_id(w) == m for w in re.findall(r"[A-Za-z' -]+", p)):
                tried = s.setdefault("_tried_moves", set(s["moves"]))
                nxt = next((x for x in _ranked(row["moves"]) if x not in tried), None)
                if nxt:
                    changes.append(f"{s['species']}: move {m} -> {nxt} (validator: {p})")
                    tried.add(nxt)
                    s["moves"] = [nxt if x == m else x for x in s["moves"]]
                    return
    raise ValueError(f"fixed teams: can't resolve validator problems {problems}")


def build_fixed_teams(table=TABLE) -> list[dict]:
    t = _load_table(table)
    entries = t["entries"]
    member_lists, holders = _members(t["pool"], entries)
    teams = [[_base_set(sp, entries[sp]) for sp in members] for members in member_lists]
    changes: list[list[str]] = [[] for _ in teams]
    packed = _pack(teams)
    for _ in range(MAX_FIXES):
        bad = [i for i, r in enumerate(packed) if r["problems"]]
        if not bad:
            break
        for i in bad:
            _fix_team(teams[i], holders[i], entries, packed[i]["problems"], changes[i])
        packed = _pack(teams)
    else:
        raise ValueError(f"fixed teams: still rejected after {MAX_FIXES} fixes: "
                         f"{[r['problems'] for r in packed if r['problems']]}")
    out = []
    for i, sets in enumerate(teams):
        clean = [{k: v for k, v in s.items() if not k.startswith("_")} for s in sets]
        out.append({"packed": packed[i]["packed"], "sets": clean, "mega_holder": holders[i], "changes": changes[i]})
    return out


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_fixed_teams(out_dir=OUT_DIR) -> list[dict]:
    out_dir = Path(out_dir)
    path = out_dir / "teams.json"
    sha = _sha256(TABLE)
    if path.exists():
        cached = json.loads(path.read_text())
        if cached.get("table_sha256") == sha and len(cached.get("teams", [])) == N_TEAMS:
            return cached["teams"]
    teams = build_fixed_teams()
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"table_sha256": sha, "teams": teams}, indent=1))
    tmp.replace(path)
    return teams


__all__ = ["TOP_N", "build_fixed_teams", "validate_packed", "is_mega_stone", "load_fixed_teams"]
