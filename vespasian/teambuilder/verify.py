"""The team builder's cloud checks C1 to C20 (docs/team-builder-plan.md, section 2.1).

    run(only=None, fast=False, out=OUT) -> (rows, exit_code)
        rows = [{"id", "pass", "measured", "threshold"}], one per check asked for, merged by id into `out`.
        exit_code is 0 only if every one of them passed.

A check is a function of `fast` returning (passed, measured); its marks come from thresholds.py. `fast` uses the small
sizes: a smoke test, never a formal result, written to verify-fast.json instead. A check that raises has failed.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter
from pathlib import Path

from vespasian.teambuilder import mutate as mu
from vespasian.teambuilder import universe as un
from vespasian.teambuilder.generate import fill, random_team
from vespasian.teambuilder.nodeproc import NodePool
from vespasian.teambuilder.team import LEVELS, canonical, merge_key, team_id
from vespasian.teambuilder.thresholds import THRESHOLDS as T
from vespasian.teambuilder.universe import rng_for

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "runs" / "teambuilder" / "verify.json"
SEED = 20261223             # every check's draws


def plain(x):
    """Thresholds and measurements as plain JSON values."""
    if hasattr(x, "items"):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [plain(v) for v in x]
    return x


def sizes(check: str, fast: bool) -> dict:
    return T[check]["fast" if fast else "full"]


def real_universe() -> un.Universe:
    with tempfile.TemporaryDirectory() as d:
        return un.load(un.build(Path(d) / "universe.json"))


def random_teams(u, count: int, purpose: str, validate, pool: str = "all"):
    """`count` valid random teams for one check -> (rows, redraw counts)."""
    return fill(count, lambda i: (random_team(u, rng_for(SEED, purpose, i), pool=pool), {}), validate, set())


# ---- the legal list and teams ------------------------------------------------------------------------------------

def c1(fast: bool):
    t = T["C1"]
    with tempfile.TemporaryDirectory() as d:
        files = [un.build(Path(d) / f"{i}.json").read_bytes() for i in range(2)]
    data = json.loads(files[0])
    u = un.Universe(data)
    live = {k: {e["key"] for e in v["entries"]} for k, v in
            json.loads((ROOT / "data" / "dictionary.json").read_text())["categories"].items()}
    used = {"species": set(u.species), "items": {*u.items, *data["stones"]},
            "moves": {m for s in u.species.values() for m in s["moves"]},
            "abilities": {a for s in u.species.values() for a in s["abilities"]}}
    pool = json.loads(gzip.decompress((ROOT / "data" / "stats-table.json.gz").read_bytes()))["pool"]
    names = {s["name"] for s in u.species.values()}
    m = {"sha256": [hashlib.sha256(f).hexdigest() for f in files], "forms": len(u.species),
         "forms_before_merging": len(u.species) + len(data["aliases"]), "aliases": data["aliases"],
         "pool_present": sum(p in names for p in pool), "newcomers_missing": sorted(set(t["newcomers"]) - set(u.species)),
         "items": len(used["items"]), "stones": len(data["stones"]),
         "not_in_dictionary": sorted(x for k, v in used.items() for x in v - live[k])}
    ok = (files[0] == files[1] and t["min_forms"] <= m["forms"] <= t["max_forms"] and
          m["pool_present"] == len(pool) == t["pool"] and not m["newcomers_missing"] and
          m["items"] == t["items"] and m["stones"] == t["stones"] and not m["not_in_dictionary"])
    return ok, m


def c2(fast: bool):
    t, n = T["C2"], sizes("C2", fast)["teams"]
    u = real_universe()
    with NodePool() as pool:
        rows, redrawn = random_teams(u, n, "c2", pool.validate)
        valid = sum(r["ok"] for r in pool.validate([r.team for r in rows]))
    mons = [m for r in rows for m in r.team["mons"]]
    forms, items = (Counter({k: 0 for k in keys}) for keys in (u.species, u.items))
    forms.update(m["species"] for m in mons)
    items.update(m["item"] for m in mons if m["item"] in items)
    m = {"teams": n, "valid": valid, "redrawn": redrawn, "redraw_rate": sum(redrawn.values()) / n,
         "least_form": forms.most_common()[-1], "least_item": items.most_common()[-1],
         "stone_holders": sum(x["item"] not in items for x in mons)}
    ok = (valid == n and m["redraw_rate"] <= t["max_redraw_rate"] and m["least_item"][1] >= t["min_item_count"] and
          (fast or m["least_form"][1] >= t["min_form_count"]))
    return ok, m


def c3(fast: bool):
    t, size = T["C3"], sizes("C3", fast)
    u = real_universe()
    ops = [op for op in mu.SHARES for _ in range(size["per_operator"])]
    with NodePool() as pool:
        parents = [r.team for r in random_teams(u, 1_000, "c3-parents", pool.validate)[0]]
        seen = {team_id(p) for p in parents}
        rows, invalid, unchanged = [], Counter(), 0

        def draw(i):
            r = rng_for(SEED, "c3", block, i)
            parent = r.randrange(len(parents))
            child, how = mu.mutate(parents[parent], u, r, parents, op=op)
            return child, {**how, "parent": parent}

        # an equal share of the children for each operator, the rest drawn by the operators' own shares
        for block, (op, n) in enumerate([*Counter(ops).items(), (None, size["children"] - len(ops))]):
            more, redrawn = fill(n, draw, pool.validate, seen)
            rows += more
            invalid[op or "by share"] = redrawn["invalid"]
            unchanged += redrawn["repeated"]
        valid = sum(r["ok"] for r in pool.validate([r.team for r in rows]))
    bad = [v for r in rows for v in mu.violations(parents[r.origin["parent"]], r.team, r.origin, parents)]
    keys = sum(merge_key(parents[r.origin["parent"]], "stats") != merge_key(r.team, "stats")
               for r in rows if r.origin["op"] == "stats")
    per_op = Counter(r.origin["op"] for r in rows)
    m = {"children": len(rows), "valid": valid, "per_operator": per_op, "redrawn_invalid": invalid,
         "redrawn_unchanged": unchanged, "violations": len(bad), "examples": bad[:5], "stats_keys_changed": keys}
    ok = (len(rows) == valid == size["children"] and min(per_op[op] for op in mu.SHARES) >= size["per_operator"] and
          len(bad) <= t["max_violations"] and keys == 0)
    return ok, m


def round_trip(pool: NodePool, rows) -> list[dict]:
    """Every team that does not survive export, import and the validator unchanged (C4; the report runs it too)."""
    back = pool.import_texts(pool.export([r.packed for r in rows]))
    return [{"id": r.id, "problems": b["problems"]} for r, b in zip(rows, back, strict=True)
            if not (b["ok"] and b["packed"] == r.packed and canonical(b["team"]) == canonical(r.team))]


def c4(fast: bool):
    n = sizes("C4", fast)["teams"]
    with NodePool() as pool:
        rows, _ = random_teams(real_universe(), n, "c4", pool.validate)
        bad = round_trip(pool, rows)
    return len(rows) == n and len(bad) <= T["C4"]["max_mismatches"], {"teams": n, "mismatches": len(bad), "examples": bad[:5]}


def c5(fast: bool):
    n = sizes("C5", fast)["teams"]
    u = real_universe()
    failures = Counter()
    for i in range(n):
        r = rng_for(SEED, "c5", i)
        t = random_team(u, r)

        def changed(**fields):
            slot = r.randrange(6)
            return {"mons": [{**m, **{k: f(m) for k, f in fields.items()}} if j == slot else m
                             for j, m in enumerate(t["mons"])]}

        mixed = {"mons": r.sample([{**m, "moves": r.sample(m["moves"], len(m["moves"]))} for m in t["mons"]], 6)}
        failures["order changes the id"] += team_id(mixed) != team_id(t)
        nature = changed(nature=lambda m: r.choice([x for x in u.natures if x != m["nature"]]))
        points = changed(sp=lambda m: m["sp"][1:] + m["sp"][:1] if len(set(m["sp"])) > 1 else [32, 32, 2, 0, 0, 0])
        for other in (nature, points):
            failures["spread changes the stats key"] += merge_key(other, "stats") != merge_key(t, "stats")
            failures["spread keeps the id"] += team_id(other) == team_id(t)
        item = changed(item=lambda m: r.choice([x for x in u.items if x not in {y["item"] for y in t["mons"]}]))
        failures["item keeps the stats key"] += merge_key(item, "stats") == merge_key(t, "stats")
        failures["item changes the items key"] += merge_key(item, "items") != merge_key(t, "items")
        mon = changed(species=lambda m: r.choice([x for x in u.species if x not in {y["species"] for y in t["mons"]}]))
        failures["species keeps a key"] += any(merge_key(mon, lv) == merge_key(t, lv) for lv in LEVELS)
    return sum(failures.values()) <= T["C5"]["max_failures"], {"teams": n, "failures": failures}


def c19(fast: bool):
    n = sizes("C19", fast)["teams"]
    u = real_universe()
    count = ("const {Teams} = require('pokemon-showdown'); const {poolEntry} = require('./engine/src/teamgen/spreads');"
             "const t = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
             "console.log(JSON.stringify(t.map(p => Teams.unpack(p).filter(s => !poolEntry(s.species || s.name)).length)))")
    with NodePool() as pool:
        rows, _ = random_teams(u, n, "c19", pool.validate)
        service = [r["outside_judge_pool"] for r in pool.validate([r.team for r in rows])]
        inside, _ = random_teams(u, n, "c19-judge", pool.validate, pool="judge")
    p = subprocess.run(["node", "-e", count], cwd=ROOT, input=json.dumps([r.packed for r in rows]), text=True,
                       capture_output=True, check=True)
    want = json.loads(p.stdout)
    m = {"teams": n, "mismatches": sum(not (u.outside(r.team) == s == w) for r, s, w in zip(rows, service, want, strict=True)),
         "mean_outside": sum(want) / n, "outside_with_pool_judge": sum(u.outside(r.team) for r in inside)}
    return m["mismatches"] <= T["C19"]["max_mismatches"] and m["outside_with_pool_judge"] == 0, m


# id, what it proves, the check (None: a later build phase)
CHECKS = {
    "C1": ("The legal list is complete and stable", c1),
    "C2": ("Random teams are legal and cover everything", c2),
    "C3": ("Each mutation makes only its own small change", c3),
    "C4": ("Exports are real Showdown teams", c4),
    "C5": ("Team identity and merge keys are right", c5),
    "C6": ("The Elo fit recovers known strengths", None),
    "C7": ("The search finds a known best team", None),
    "C8": ("The search works at real scale and with a noisy judge", None),
    "C9": ("Merging does what was decided, and variety is reported correctly", None),
    "C10": ("Runs are reproducible and resumable", None),
    "C11": ("The preview estimate is wired correctly to the real model", None),
    "C12": ("The judge sees at preview exactly what it sees when it plays", None),
    "C13": ("Real games run on any legal team", None),
    "C14": ("The calibration verdict means what it says", None),
    "C15": ("The tournament simulator is right", None),
    "C16": ("The whole pipeline runs end to end on real model code", None),
    "C17": ("Speed is as planned", None),
    "C18": ("Nothing existing changed", None),
    "C19": ("The untrained-Pokemon flags and the pool filter are right", c19),
    "C20": ("The judge is swappable with no code change", None),
}


def list_checks() -> list[str]:
    return [f"{i}  {title}{'' if fn else '  (not built yet)'}" for i, (title, fn) in CHECKS.items()]


def run(only=None, fast: bool = False, out=None) -> tuple[list[dict], int]:
    ids = list(only or CHECKS)
    unknown = [i for i in ids if i not in CHECKS]
    if unknown:
        raise ValueError(f"unknown checks: {', '.join(unknown)}")
    out = Path(out) if out else OUT.with_name("verify-fast.json") if fast else OUT
    rows = []
    for i in ids:
        t0 = time.monotonic()
        fn = CHECKS[i][1]
        try:
            passed, measured = fn(fast) if fn else (False, {"error": "not built yet"})
        except Exception as e:                      # a check that raises is a failed check, and the rest still run
            traceback.print_exc()
            passed, measured = False, {"error": f"{type(e).__name__}: {e}"}
        row = {"id": i, "pass": bool(passed), "measured": plain(measured), "threshold": plain(T[i])}
        row["measured"]["seconds"] = round(time.monotonic() - t0, 1)
        rows.append(row)
        print(f"{i} {'PASS' if passed else 'FAIL'} {json.dumps(row['measured'])}", file=sys.stderr, flush=True)
        stored = {r["id"]: r for r in json.loads(out.read_text())} if out.exists() else {}
        stored[i] = row
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps([stored[c] for c in CHECKS if c in stored], indent=1) + "\n")
    return rows, 0 if all(r["pass"] for r in rows) else 1
