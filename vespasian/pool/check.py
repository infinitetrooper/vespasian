"""The C13 rule check on a built pool list (check 1.9c).

    check_rule(entries, species, *, n=100, floor=2000) -> {"entries", "megas", "cosmetic",
        "separate_forms_ok", "floor_ok", "problems": [str]}

  entries            how many entries the list has (pass: exactly n)
  megas              entries that are a Mega forme (pass: 0)
  cosmetic           entries that are a cosmetic or gender forme of their base species, i.e. Showdown lists
                     them as cosmetic or gives them the same base stats and types as the base (pass: 0)
  separate_forms_ok  checked for every entry against Showdown's form data: the entry exists in Showdown,
                     and every stats name folded into it is the entry itself, a cosmetic or gender forme of
                     it, or a Mega that evolves from it (or from a cosmetic forme of it). So no forme that
                     battles differently is folded into another entry, and no name is in two entries.
  floor_ok           the n-th entry has >= floor team appearances [A3]
`species` maps names to Showdown's form records (vespasian.pool.forms.species_data); an entry name is
looked up directly, or else through the records it appears in (its own, its base's, a Mega's megaFrom).
"""
from __future__ import annotations


def _same(a: dict, b: dict) -> bool:
    return a["baseStats"] == b["baseStats"] and list(a["types"]) == list(b["types"])


def _index(species: dict) -> dict[str, tuple[dict, dict]]:
    """name -> (its record, its base species' record), over every record the form data holds."""
    idx: dict[str, tuple[dict, dict]] = {}
    for rec in species.values():
        base = rec["base"]
        idx.setdefault(base["name"], (base, base))
        if rec.get("isMega") and rec.get("megaFrom"):
            idx.setdefault(rec["megaFrom"]["name"], (rec["megaFrom"], base))
    for key, rec in species.items():  # full records win over the partial ones above
        idx[rec["name"]] = (rec, rec["base"])
        idx[key] = (rec, rec["base"])
    return idx


def _cosmetic_of_base(rec: dict, base: dict) -> bool:
    return rec["name"] != base["name"] and (bool(rec.get("isCosmeticOfBase")) or _same(rec, base))


def check_rule(entries: list[dict], species: dict, *, n: int = 100, floor: int = 2000) -> dict:
    idx = _index(species)
    problems: list[str] = []
    megas = cosmetic = 0
    forms_ok = True
    seen_members: dict[str, str] = {}
    names = [e["entry"] for e in entries]

    if len(entries) != n:
        problems.append(f"{len(entries)} entries, expected exactly {n}")
    if len(set(names)) != len(names):
        problems.append("an entry is listed twice")
        forms_ok = False
    if [e.get("rank") for e in entries] != list(range(1, len(entries) + 1)):
        problems.append("ranks are not 1..N in order")

    for e in entries:
        name = e["entry"]
        if name not in idx:
            problems.append(f"{name}: no Showdown form data")
            forms_ok = False
            continue
        rec, base = idx[name]
        if not rec.get("exists", True):
            problems.append(f"{name}: Showdown does not know this species")
            forms_ok = False
        if rec.get("isMega"):
            megas += 1
            problems.append(f"{name}: a Mega entry")
        if _cosmetic_of_base(rec, base):
            cosmetic += 1
            problems.append(f"{name}: a cosmetic or gender forme of {base['name']} (same stats and types)")
        for m in e.get("members", [name]):
            if m in seen_members and seen_members[m] != name:
                problems.append(f"{m} is in both {seen_members[m]} and {name}")
                forms_ok = False
            seen_members[m] = name
            if m not in idx:
                problems.append(f"{name}: member {m} has no Showdown form data")
                forms_ok = False
                continue
            mrec, mbase = idx[m]
            if mrec["name"] == name:
                continue
            if mrec.get("isMega"):
                frm = mrec.get("megaFrom") or {}
                ok = frm.get("name") == name or (mbase["name"] == name and _cosmetic_of_base(frm, mbase))
                why = f"a Mega of {frm.get('name')}"
            else:
                ok = mbase["name"] == name and _cosmetic_of_base(mrec, mbase)
                why = "a forme that battles differently" if mbase["name"] == name else f"a forme of {mbase['name']}"
            if not ok:
                forms_ok = False
                problems.append(f"{name}: member {m} ({why}) should not be folded into it")

    floor_ok = len(entries) >= n and n > 0 and entries[n - 1]["team_appearances"] >= floor
    if not floor_ok:
        last = entries[n - 1] if len(entries) >= n and n > 0 else None
        problems.append(f"entry {n} " + (f"{last['entry']} has {last['team_appearances']:,} team appearances, "
                                         f"below {floor:,}" if last else "does not exist"))
    return {"entries": len(entries), "megas": megas, "cosmetic": cosmetic, "separate_forms_ok": forms_ok,
            "floor_ok": floor_ok, "problems": problems}
