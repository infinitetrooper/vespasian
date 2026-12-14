"""The compact stats table: Phase 1's named cleanup exception (data/stats-table.json.gz).

Later phases need it after the raw stats files are deleted: the max-damage bot's assumed spread, Phase 2's
fixed teams, the coverage check 3.1 [C13], the fact probabilities [C11], the generator's spreads [C15]
and the teammate figures in 4.5. It holds everything the stats list for each pool entry: every spread,
move, item, ability and teammate with its blended usage weight.

    build(stats_dir, entries, species, *, fmt, months, cutoff=1500) -> table
    write(table, path)   gzip JSON (sorted keys, so the same table gives the same bytes)
    load(path) -> table
    check(table, stats_dir) -> {"entries_checked", "mismatches": [str]}

Table layout:
    {"format", "cutoff", "months", "battles": {month: n},
     "source": {relpath: sha256},        the summary table and chaos file of every month
     "pool": [entry names, in rank order],
     "megas": {mega row: its pool entry},
     "members": {row: [stats names whose counts make the row]},
     "entries": {row: {"spreads", "moves", "items", "abilities", "teammates": {value: weight}}}}
Rows: one per pool entry under the entry's name, with the counts of every stats name folded into it
merged (e.g. Charizard = Charizard + Charizard-Mega-X + Charizard-Mega-Y); and one per Mega in the stats
that is folded into a pool entry, under the Mega's own name, beside its base.
Weight (decisions.md row "Stats table weights"): for a value v of a category in a row,
    weight(v) = sum over months m of battles_m * share_m(v) / sum over months of battles_m,
    share_m(v) = count_m(v) / (sum of all counts of that category in that row in month m), 0 if absent.
battles_m is the chaos file's "number of battles" (it must equal the summary table's "Total battles").
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
from pathlib import Path

CATEGORIES = {"spreads": "Spreads", "moves": "Moves", "items": "Items", "abilities": "Abilities",
              "teammates": "Teammates"}
TOLERANCE = 1e-9
_TOTAL_BATTLES = re.compile(r"Total battles:\s*(\d+)")


def _summary_rel(month: str, fmt: str, cutoff: int) -> str:
    return f"{month}/{fmt}-{cutoff}.txt"


def _chaos_rel(month: str, fmt: str, cutoff: int) -> str:
    return f"{month}/chaos/{fmt}-{cutoff}.json"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _read_month(stats_dir: Path, month: str, fmt: str, cutoff: int) -> tuple[int, dict]:
    chaos = json.loads((stats_dir / _chaos_rel(month, fmt, cutoff)).read_text(encoding="utf-8"))
    battles = int(chaos["info"]["number of battles"])
    m = _TOTAL_BATTLES.search((stats_dir / _summary_rel(month, fmt, cutoff)).read_text(encoding="utf-8"))
    if not m or int(m[1]) != battles:
        raise ValueError(f"{month}: battles differ between the chaos file ({battles}) and the summary table "
                         f"({m[1] if m else 'missing'})")
    return battles, chaos["data"]


def _rows(entries: list[dict], species: dict) -> tuple[dict[str, list[str]], dict[str, str]]:
    members: dict[str, list[str]] = {}
    megas: dict[str, str] = {}
    for e in entries:
        members[e["entry"]] = sorted(e["members"])
        for m in e["members"]:
            rec = species[m]
            if rec.get("isMega"):
                row = rec["name"]
                if row in members and row not in megas:
                    raise ValueError(f"Mega row {row} collides with a pool entry")
                members[row] = [m]
                megas[row] = e["entry"]
    return members, megas


def _compute(members: dict[str, list[str]], months: list[str], battles: dict[str, int],
             data: dict[str, dict]) -> dict[str, dict]:
    total = sum(battles[m] for m in months)
    out: dict[str, dict] = {}
    for row, names in members.items():
        cats: dict[str, dict[str, float]] = {}
        for key, field in CATEGORIES.items():
            acc: dict[str, float] = {}
            for month in months:
                counts: dict[str, float] = {}
                for n in names:
                    for v, c in (data[month].get(n, {}).get(field) or {}).items():
                        counts[v] = counts.get(v, 0.0) + float(c)
                tot = sum(counts.values())
                if not counts or tot == 0:
                    continue
                for v, c in counts.items():
                    acc[v] = acc.get(v, 0.0) + battles[month] * (c / tot)
            cats[key] = {v: w / total for v, w in sorted(acc.items())}
        out[row] = cats
    return out


def build(stats_dir, entries: list[dict], species: dict, *, fmt: str, months: list[str], cutoff: int = 1500) -> dict:
    stats_dir = Path(stats_dir)
    battles, data, source = {}, {}, {}
    for m in months:
        battles[m], data[m] = _read_month(stats_dir, m, fmt, cutoff)
        for rel in (_summary_rel(m, fmt, cutoff), _chaos_rel(m, fmt, cutoff)):
            source[rel] = _sha(stats_dir / rel)
    members, megas = _rows(entries, species)
    return {
        "format": fmt, "cutoff": cutoff, "months": list(months), "battles": battles, "source": source,
        "pool": [e["entry"] for e in sorted(entries, key=lambda e: e["rank"])],
        "megas": megas, "members": members,
        "entries": _compute(members, months, battles, data),
    }


def write(table: dict, path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(table, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        with gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0, compresslevel=9) as gz:
            gz.write(raw)
    tmp.replace(path)
    return path


def load(path) -> dict:
    with gzip.open(Path(path), "rb") as f:
        return json.loads(f.read().decode("utf-8"))


def check(table: dict, stats_dir) -> dict:
    """Recompute every row from the raw chaos files; compare every value, weight and source checksum."""
    stats_dir = Path(stats_dir)
    bad: list[str] = []
    fmt, cutoff, months = table["format"], table["cutoff"], table["months"]
    expected_source = set()
    for m in months:
        expected_source |= {_summary_rel(m, fmt, cutoff), _chaos_rel(m, fmt, cutoff)}
    if set(table["source"]) != expected_source:
        bad.append(f"source files {sorted(table['source'])} != {sorted(expected_source)}")
    for rel, sha in sorted(table["source"].items()):
        p = stats_dir / rel
        if not p.is_file():
            bad.append(f"source {rel}: missing")
        elif _sha(p) != sha:
            bad.append(f"source {rel}: checksum differs")
    battles, data = {}, {}
    for m in months:
        battles[m], data[m] = _read_month(stats_dir, m, fmt, cutoff)
    if battles != table["battles"]:
        bad.append(f"battles {table['battles']} != files {battles}")
    members = table["members"]
    if set(members) != set(table["entries"]):
        bad.append("rows in 'members' and 'entries' differ")
    for e in table["pool"]:
        if e not in table["entries"]:
            bad.append(f"pool entry {e} has no row")
    for mega, base in table["megas"].items():
        if mega not in table["entries"] or base not in table["pool"]:
            bad.append(f"Mega row {mega} (base {base}) missing or its base is not a pool entry")
        elif not set(members[mega]) <= set(members[base]):
            bad.append(f"Mega row {mega} is not folded into {base}")
    for row, names in members.items():
        # a member may be missing from the chaos files (they leave out names under about 0.01% usage,
        # e.g. Mawile, which is listed only as Mawile-Mega); but a row with no data at all is a fault
        if not any(n in data[m] for m in months for n in names):
            bad.append(f"{row}: none of its members {names} is in any chaos file")
    fresh = _compute({r: members[r] for r in members if r in table["entries"]}, months, battles, data)
    checked = 0
    for row, cats in table["entries"].items():
        if row not in fresh:
            continue
        checked += 1
        for key in CATEGORIES:
            got, want = cats.get(key, {}), fresh[row][key]
            for v in sorted(set(got) | set(want)):
                if v not in got:
                    bad.append(f"{row} {key}: {v!r} missing from the table")
                elif v not in want:
                    bad.append(f"{row} {key}: {v!r} not in the raw files")
                elif abs(got[v] - want[v]) > TOLERANCE:
                    bad.append(f"{row} {key}: {v!r} weight {got[v]!r} != {want[v]!r}")
    return {"entries_checked": checked, "mismatches": bad}
