"""The team builder's cloud checks C1 to C20 (docs/team-builder-plan.md, section 2.1).

    run(only=None, fast=False, out=OUT, judge=None, judge_settings=None, judge_sheets="open") -> (rows, exit_code)
        judge: a judge to use in place of the built-in ones in the JUDGED checks (L1: V1 on the Mac); only those
        run then, and the result goes to verify-judge.json.
        rows = [{"id", "pass", "measured", "threshold"}], one per check asked for, merged by id into `out`.
        exit_code is 0 only if every one of them passed.

A check is a function of `fast` returning (passed, measured); its marks come from thresholds.py. `fast` uses the small
sizes: a smoke test, never a formal result, written to verify-fast.json instead. A check that raises has failed.
"""
from __future__ import annotations

import functools
import gzip
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter
from pathlib import Path

import numpy as np
import torch

from vespasian.eval.stats import chisquare_p
from vespasian.league import model_api, versions
from vespasian.model5.batch import collate5
from vespasian.rsenc import wire
from vespasian.teambuilder import mutate as mu
from vespasian.teambuilder import evolve as se
from vespasian.teambuilder import tournament as to
from vespasian.teambuilder import universe as un
from vespasian.teambuilder.calibrate import Shuffled, calibrate
from vespasian.teambuilder.elo import bt_fit, spearman
from vespasian.teambuilder.finalists import finalists
from vespasian.teambuilder.games import play_packed
from vespasian.teambuilder.generate import Row, accept_all, fill, random_spread, random_team
from vespasian.teambuilder.judge import GOLDEN, SyntheticJudge, load_judge, synthetic_universe
from vespasian.teambuilder.matchups import PreviewMatchups, SyntheticMatchups
from vespasian.teambuilder.nodeproc import NodePool
from vespasian.teambuilder.report import round_trip, variety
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


# ---- rating and search -------------------------------------------------------------------------------------------

def c6(fast: bool):
    t = T["C6"]
    n = t["teams"]
    worst = {"full_max_error": 0.0, "sparse_max_error": 0.0, "sampled_min_spearman": 1.0}
    same, sparse_errors = True, []
    for draw in range(t["draws"]):
        r = np.random.default_rng([SEED, draw])
        true = r.normal(0, t["strength_sd"], n)
        true += 1500 - true.mean()

        def p(i, j):
            return 1 / (1 + 10 ** ((true[j] - true[i]) / 400))

        i, j = np.triu_indices(n, 1)
        full = bt_fit(n, i, j, p(i, j), np.ones(len(i)))
        i = np.repeat(np.arange(n), t["opponents"])
        j = np.concatenate([r.choice(np.delete(np.arange(n), k), t["opponents"], replace=False) for k in range(n)])
        sparse = bt_fit(n, i, j, p(i, j), np.ones(len(i)))
        played = r.binomial(t["games"], p(i, j)) / t["games"]
        sampled = bt_fit(n, i, j, played, np.full(len(i), t["games"]))
        same &= sampled.tobytes() == bt_fit(n, i, j, played, np.full(len(i), t["games"])).tobytes()
        worst["full_max_error"] = max(worst["full_max_error"], float(np.abs(full - true).max()))
        sparse_errors.append(round(float(np.abs(sparse - true).max()), 2))
        worst["sparse_max_error"] = max(sparse_errors)
        worst["sampled_min_spearman"] = min(worst["sampled_min_spearman"], spearman(sampled, true))
    ok = (same and worst["full_max_error"] <= t["full_max_error"] and worst["sparse_max_error"] <= t["sparse_max_error"]
          and worst["sampled_min_spearman"] >= t["sampled_min_spearman"])
    return ok, {**{k: round(v, 4) for k, v in worst.items()}, "sparse_error_per_draw": sparse_errors,
                "same_bits": same}


def quiet(line: str) -> None:
    pass


_folders = []           # the C7 runs, kept for C9 until the process ends


@functools.cache
def c7_run(seed: int, fast: bool):
    """(universe, judge, run folder) of one C7 search."""
    t, size = T["C7"], sizes("C7", fast)
    u = un.SyntheticUniverse(seed, t["species"], t["moves"], t["learn"], t["items"])
    judge = SyntheticJudge(u, seed)
    _folders.append(tempfile.TemporaryDirectory())
    run = Path(_folders[-1].name) / "run"
    settings = se.Settings(**{k: size[k] for k in ("survivors", "children", "generations")})
    se.search(run, u, SyntheticMatchups(judge), settings, seed, accept_all, log=quiet)
    return u, judge, run


def survivors_of(run: Path, generation: int) -> list[dict]:
    return [d["team"] for d in se.read_rows(se.folder(run, generation) / "population.jsonl") if d["survivor"]]


def c7(fast: bool):
    t = T["C7"]
    out = []
    for seed in sizes("C7", fast)["seeds"]:
        u, judge, run = c7_run(seed, fast)
        last = se.last_generation(run)
        teams = survivors_of(run, last)
        low = float(np.mean([judge.theta(random_team(u, rng_for(seed, "c7", i))) for i in range(t["random_teams"])]))
        high = judge.upper_bound()
        best = max(judge.theta(x) for x in teams)
        out.append({"seed": seed, "generations": last, "random_mean": round(low, 3), "upper_bound": round(high, 3),
                    "top_ranked": round(judge.theta(teams[0]), 3), "best": round(best, 3),
                    # judged on the team the search itself puts first, not on the best that is somewhere among them
                    "gap_share": round((judge.theta(teams[0]) - low) / (high - low), 4)})
    return all(x["gap_share"] >= t["min_gap_share"] for x in out), {"seeds": out}


def c8(fast: bool):
    t, size = T["C8"], sizes("C8", fast)
    u = synthetic_universe(t["judge_seed"])
    judge = SyntheticJudge(u, t["judge_seed"], noise=t["noise"])
    settings = se.Settings(**{k: size[k] for k in ("survivors", "children", "generations")})
    with tempfile.TemporaryDirectory() as d:
        run = Path(d) / "run"
        se.search(run, u, SyntheticMatchups(judge), settings, SEED, accept_all, log=quiet)
        last = se.last_generation(run)
        means = [round(float(np.mean([judge.theta(x) for x in survivors_of(run, g)[:100]])), 3) for g in range(last + 1)]
        progress = json.loads((se.folder(run, t["progress_generation"]) / "progress.json").read_text())["new_against_old"]
    best = max(judge.theta(random_team(u, rng_for(SEED, "c8", i))) for i in range(size["random_teams"]))
    m = {"generations": last, "top100_mean": means[-1], "best_random": round(best, 3), "new_against_old": progress,
         "first_generation_beyond_random": next((g for g, x in enumerate(means) if x > best), None), "means": means}
    return last == size["generations"] and means[-1] > best and progress > t["min_progress"], m


def variety_fixture() -> tuple[list[dict], un.Universe, dict]:
    """Twelve teams over 10 made-up Pokemon (j is outside the judge's pool), and their variety counted by hand."""
    data = {"species": [{"id": s, "name": s, "base": s, "in_default_judge_pool": s != "j"} for s in "abcdefghij"],
            "items": [], "natures": [], "sp_total": 66, "sp_max": 32, "sha256": ""}

    def team(six, **first):
        mon = {"item": "i", "ability": "x", "moves": ["m", "n"], "nature": "q", "sp": [0] * 6}
        return {"mons": [{**mon, "species": s, **(first if k == 0 else {})} for k, s in enumerate(six)]}

    teams = [team("abcdef"), team("abcdef", nature="r"), team("abcdef", sp=[1] * 6),      # one team at `stats`
             team("abcdef", item="k"), team("abcdef", item="l"),                          # items differ
             team("abcdef", moves=["m", "o"]), team("abcdef", moves=["m", "o"], item="k"),  # moves differ
             team("abcdef", ability="y"),                                                 # ability differs
             team("abcdeg"), team("abcdeg", item="k"), team("efghij"), team("efghij", ability="y")]
    # 8 teams of abcdef, 2 of abcdeg, 2 of efghij. Shared by pair: 28 x 6, 16 x 5, 16 x 2 (e, f), 1 x 6, 4 x 2 (e, g),
    # 1 x 6 = 300 over 66 pairs
    want = {"distinct": {"stats": 10, "items": 6, "moves": 5, "six": 3}, "pokemon": 10,
            "counts": {"e": 12, "a": 10, "b": 10, "c": 10, "d": 10, "f": 10, "g": 4, "h": 2, "i": 2, "j": 2},
            "mean_shared": 300 / 66, "teams_outside_judge_pool": 2}
    return teams, un.Universe(data), want


def c9(fast: bool):
    m = {"shared_keys": 0, "finalists": {}}
    for seed in sizes("C7", fast)["seeds"]:
        u, judge, run = c7_run(seed, fast)
        for level in LEVELS:
            rows = finalists(run, u, SyntheticMatchups(judge), accept_all, level=level, out=run.parent / f"final-{level}")
            m["shared_keys"] += len(rows) - len({merge_key(r["team"], level) for r in rows})
            m["finalists"][f"{seed} {level}"] = {"teams": len(rows), **variety([r["team"] for r in rows], u)["distinct"]}
    teams, u, want = variety_fixture()
    got = variety(teams, u)
    m["fixture"] = "equal" if got == want and list(got["counts"]) == list(want["counts"]) else {"got": got, "want": want}
    return m["shared_keys"] <= T["C9"]["max_shared_keys"] and m["fixture"] == "equal", m


def run_hashes(run: Path) -> dict:
    """The sha256 of every population, matchup and finalist file."""
    files = [*run.glob("gen-*/population.jsonl"), *run.glob("gen-*/matchups.jsonl.gz"), *run.glob("final/*")]
    return {str(f.relative_to(run)): hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(files)}


def c10(fast: bool):
    t = T["C10"]
    sizes_ = [x for k, v in t["sizes"].items() for x in (f"--{k}", str(v))]
    tb = [sys.executable, "-m", "vespasian.teambuilder"]

    def command(run, *more):
        return [*tb, "search", "--judge", "synthetic:1", "--run", str(run), "--seed", "7", *sizes_, *more]

    def call(argv):
        subprocess.run(argv, cwd=ROOT, check=True, stdout=subprocess.DEVNULL)

    with tempfile.TemporaryDirectory() as d:
        runs = [Path(d) / name for name in ("once", "again", "killed")]
        call(command(runs[0]))
        call(command(runs[1]))
        p = subprocess.Popen(command(runs[2]), cwd=ROOT, stdout=subprocess.DEVNULL)
        while not (se.folder(runs[2], t["kill_after_generation"]) / "DONE").exists() and p.poll() is None:
            time.sleep(0.005)
        p.kill()
        p.wait()
        killed_at = se.last_generation(runs[2])
        call(command(runs[2], "--resume"))
        for run in runs:
            call([*tb, "finalists", "--run", str(run), "--finalists", "40", "--top", "20"])
        hashes = [run_hashes(run) for run in runs]
    m = {"files": len(hashes[0]), "killed_after_generation": killed_at, "again_same": hashes[1] == hashes[0],
         "resumed_same": hashes[2] == hashes[0]}
    interrupted = t["kill_after_generation"] <= killed_at < t["sizes"]["generations"]
    return m["again_same"] and m["resumed_same"] and interrupted and m["files"] == 2 * (t["sizes"]["generations"] + 1) + 4, m


# ---- the judge on the real model ---------------------------------------------------------------------------------

_judge: str | None = None       # verify --judge
_told: dict = {}                # its name and inputs, from --judge-settings
JUDGED = ("C11", "C12", "C13", "C17")


def judges(*built_in: str) -> list:
    return [load_judge(spec, **_told) for spec in ([_judge] if _judge else built_in)]


def newcomer_team(u, validate):
    """One valid team of six of the Pokemon Showdown's generator has no set for."""
    only = un.Universe({**u.data, "species": [s for s in u.data["species"] if s["id"] in T["C1"]["newcomers"]]})
    return random_teams(only, 1, "newcomers", validate)[0][0]


def judge_teams(u, count: int, purpose: str, validate) -> list:
    """`count` valid random teams for the model checks, the first of them six newcomers."""
    return [newcomer_team(u, validate), *random_teams(u, count - 1, purpose, validate)[0]]


def c11(fast: bool):
    t = T["C11"]
    u = real_universe()
    n = t["pairs"]
    m = {"pairs": n}
    ok = True
    with NodePool() as pool:
        rows = judge_teams(u, n, "c11", pool.validate)
        pairs = [(rows[i], rows[(i + 1) % n]) for i in range(n)]
        m["pairs_with_outsiders"] = sum(u.outside(a.team) + u.outside(b.team) > 0 for a, b in pairs)

        def blocks(pairs, seed=0):
            return [x for chunk in pool.preview([(a.packed, b.packed, None) for a, b in pairs], seed, _told.get("inputs"))
                    for x in chunk]

        def respread(row, i):
            r = rng_for(SEED, "c11-spread", i)
            return {"mons": [{**x, "nature": r.choice(u.natures), "sp": random_spread(u, r)} for x in row.team["mons"]]}

        spread = [Row(b.team, {}, reply["packed"], b.id) for (_, b), reply in
                  zip(pairs, pool.validate([respread(b, i) for i, (_, b) in enumerate(pairs)]), strict=True)]
        first = blocks(pairs)
        m["blocks_changed"] = {
            "a_view_by_b_spread": sum(x[0] != y[0] for x, y in
                                      zip(first, blocks([(a, s) for (a, _), s in zip(pairs, spread)]), strict=True)),
            "by_seat": sum(x != y[::-1] for x, y in zip(first, blocks([(b, a) for a, b in pairs]), strict=True)),
            "by_battle_seed": sum(x != y for x, y in zip(first, blocks(pairs, seed=12345), strict=True))}
        ok &= not any(m["blocks_changed"].values())
        for judge in judges("golden", "fresh:1"):
            provider = PreviewMatchups(judge, pool, {r.id: r for r in rows})
            there = provider.estimate([(a.id, b.id) for a, b in pairs])
            back = provider.estimate([(b.id, a.id) for a, b in pairs])
            direct = []
            for x in first:
                positions = [wire.decode(b) for b in x]
                for p in positions:
                    p.n = 90
                with torch.no_grad():
                    direct.append(model_api.forward(judge.model, collate5(positions))[1].float().cpu().tolist())
            values = [v for x in there for v in (x.score, x.v_a, x.v_b)]
            r = {"in_range": all(np.isfinite(v) and 0 <= v <= 1 for v in values),
                 "worst_sum": max(abs(x.score + y.score - 1) for x, y in zip(there, back, strict=True)),
                 "worst_against_direct": max(abs(v - w) for x, y in zip(there, direct, strict=True)
                                             for v, w in zip((x.v_a, x.v_b), y, strict=True)),
                 "value_range": [min(x.v_a for x in there), max(x.v_a for x in there)],
                 "self_gap": round(sum(abs(x.v_a + x.v_b - 1) for x in there) / n, 4)}
            m[judge.spec] = r
            ok &= r["in_range"] and max(r["worst_sum"], r["worst_against_direct"]) <= t["tolerance"]
    m["errors"] = 0             # any error of the engine, the encoder or the model has raised by now
    return ok and m["pairs_with_outsiders"] >= t["min_outside_share"] * n, m


def packed_schedule(rows, count: int, purpose: str) -> tuple[list[dict], dict]:
    """`count` games, each between two neighbours of `rows` with the seats taking turns -> (schedule, teams)."""
    n = len(rows)
    schedule = [{"team_seed": {"A": k % n, "B": (k + 1 + k // n) % n},
                 "seat_of": {"A": "p1", "B": "p2"} if k % 2 == 0 else {"A": "p2", "B": "p1"},
                 "battle_seed": rng_for(SEED, purpose, k).getrandbits(32)} for k in range(count)]
    return schedule, {k: r.packed for k, r in enumerate(rows)}


def c12(fast: bool):
    t = T["C12"]
    judge = judges("golden")[0]
    seen = {}

    def watch(msgs, player):
        for x in msgs:
            if x["kind"] == "preview":
                seen[player.games[str(x["g"])].index, x["s"]] = bytes(x["enc"])

    with NodePool() as pool:
        schedule, teams = packed_schedule(judge_teams(real_universe(), t["games"], "c12", pool.validate), t["games"], "c12")
        play_packed(judge.model, judge.model, schedule, teams, watch=watch, inputs=judge.inputs)
        pairs = []
        for g in schedule:
            seat = {v: teams[g["team_seed"][k]] for k, v in g["seat_of"].items()}
            pairs.append((seat["p1"], seat["p2"], g["battle_seed"]))
        ours = [x for chunk in pool.preview(pairs, inputs=judge.inputs) for x in chunk]
    same = sum(seen.get((k, side)) == block for k, x in enumerate(ours) for side, block in zip(("p1", "p2"), x))
    return same == len(seen) == t["blocks"], {"games": len(schedule), "blocks_seen": len(seen), "identical": same}


def play_checked(judge, count: int, purpose: str) -> dict:
    """`count` real games between valid random teams, six newcomers among them, and what C13 asks of them."""
    with NodePool() as pool:
        rows = judge_teams(real_universe(), min(count, 200), purpose, pool.validate)
    with tempfile.TemporaryDirectory() as d:
        r = play_packed(judge.model, judge.model, *packed_schedule(rows, count, purpose), log_dir=d, inputs=judge.inputs)
        said = Counter(re.sub(r"^worker \d+: game \w+: ", "", line) for f in Path(d).iterdir()
                       for line in f.read_text().splitlines() if " discarded (" not in line)
    return {"games": len(r["games"]), "reasons": Counter(g["reason"] for g in r["games"]),
            "teams_ok": sum(g["teams_ok"] is True for g in r["games"]), "tainted": r["tainted"], "discarded": r["discarded"],
            "one_pass_share": r["one_pass_share"], "seconds": r["seconds"],
            "games_per_s": round(len(r["games"]) / r["seconds"], 2),
            "mean_turns": round(sum(g["turns"] or 0 for g in r["games"]) / len(r["games"]), 1), "engine_said": said}


def c13(fast: bool):
    t = T["C13"]
    m = play_checked(judges("golden")[0], t["games"], "c13")
    ok = (m["games"] == m["teams_ok"] == t["games"] and set(m["reasons"]) <= {"win", "tie", "turncap"} and
          m["tainted"] <= t["max_tainted"] and m["discarded"] <= t["max_discarded"] and
          m["one_pass_share"] >= t["one_pass_share"])
    m["play_seconds"] = m.pop("seconds")
    return ok, m


def c17(fast: bool):
    t = T["C17"]
    judge = judges("fresh:1")[0]
    m = {"judge": judge.spec, "preview": preview_speed(judge, 10 if fast else t["preview_seconds"]),
         "games": play_checked(judge, t["games"], "c17-games")}
    return (m["preview"]["pairs_per_s"] >= t["min_pairs_per_s"] and
            m["games"]["games_per_s"] >= t["min_games_per_s"]), m


def c14(fast: bool):
    t, size = T["C14"], sizes("C14", fast)
    u = synthetic_universe(t["judge_seed"])
    truth, noisy = (SyntheticJudge(u, t["judge_seed"], noise=x) for x in (0.0, t["noise"]))
    m = {}
    with tempfile.TemporaryDirectory() as d:
        for name, provider in (("noisy", SyntheticMatchups(noisy)), ("shuffled", Shuffled(SyntheticMatchups(noisy)))):
            r = calibrate(truth, provider, u, accept_all, Path(d) / name, **size, strata=("random",), log=quiet)
            m[name] = r["strata"]["random"]
        out = Path(d) / "golden"
        t0 = time.monotonic()
        subprocess.run([sys.executable, "-m", "vespasian.teambuilder", "calibrate", "--judge", "golden", "--out", str(out),
                        "--teams", str(size["teams"]), "--games", str(size["games"])], cwd=ROOT, check=True,
                       stdout=subprocess.DEVNULL)
        written = json.loads((out / "calibration.json").read_text())["strata"]
        m["golden"] = {"seconds": round(time.monotonic() - t0, 1), "text": (out / "calibration.md").exists(), **written}
    for x in (m["noisy"], m["shuffled"], *written.values()):
        del x["bins"]
    return (m["noisy"]["verdict"] == "PASS" and m["shuffled"]["verdict"] == "FAIL" and m["golden"]["text"] and
            set(written) == {"random", "pool"}), m


# the first round of each top cut, written by hand from the usual seeding: the seeds of a pair add up to the bracket's
# size plus one, and seeds 1 and 2 can only meet in the final
BRACKETS = {5: [(1, None), (4, 5), (2, None), (3, None)],
            8: [(1, 8), (4, 5), (2, 7), (3, 6)],
            11: [(1, None), (8, 9), (4, None), (5, None), (2, None), (7, 10), (3, None), (6, 11)],
            16: [(1, 16), (8, 9), (4, 13), (5, 12), (2, 15), (7, 10), (3, 14), (6, 11)]}


def against(teams: int, chances: dict) -> np.ndarray:
    """A matrix of 0.5 but for {(a, b): a's chance}."""
    m = np.full((teams, teams), 0.5)
    for (a, b), p in chances.items():
        m[a, b], m[b, a] = p, 1 - p
    return m


def round_robin_elo(m: np.ndarray) -> np.ndarray:
    a, b = np.triu_indices(len(m), 1)
    return bt_fit(len(m), a, b, m[a, b], np.ones(len(a)))


def c15(fast: bool):
    t = T["C15"]
    m, ok = {}, {}

    x = t["best_of_three"]
    chance = to.set_chances(against(2, {(0, 1): x["p"]}))[0, 1]
    rng = rng_for(SEED, "c15-sets")
    m["best_of_three"] = sum(rng.random() < chance for _ in range(x["sets"])) / x["sets"]
    games = [sum(rng.random() < x["p"] for _ in range(3)) >= 2 for _ in range(x["sets"])]      # played out, not by formula
    m["best_of_three_by_games"] = sum(games) / x["sets"]
    ok["best_of_three"] = all(abs(m[k] - x["expected"]) <= x["tolerance"] for k in ("best_of_three", "best_of_three_by_games"))

    x = t["fair_field"]
    n = x["entries"]
    r = to.simulate(against(n, {}), n=x["tournaments"], field_size=n, seed=SEED)
    day2 = float(np.mean([y["day2"] for y in r["teams"]]))
    wins = [round(y["win"] * y["entries"]) for y in r["teams"]]
    m["fair_field"] = {"day2_share": round(day2, 5), "wins": sum(wins),
                       "chi_square_p": round(chisquare_p(wins, [x["tournaments"] / n] * n), 5)}
    ok["fair_field"] = (abs(day2 - x["day2_share"]) <= x["tolerance"] and m["fair_field"]["chi_square_p"] > x["min_p"] and
                        sum(wins) == x["tournaments"])

    x = t["cycle"]                                  # rock, paper, scissors
    matrix = against(3, {(0, 2): x["p"], (2, 1): x["p"], (1, 0): x["p"]})
    elo = round_robin_elo(matrix)
    cut = [y["cut"] for y in to.simulate(matrix, n=x["tournaments"], copies=x["field"], seed=SEED)["teams"]]
    m["cycle"] = {"elo_gap": round(float(np.ptp(elo)), 6), "cut_rate_r_p_s": cut}
    ok["cycle"] = (np.ptp(elo) <= x["max_elo_gap"] and cut[2] > cut[1] > cut[0] and
                   max(abs(a - b) for a, b in zip(cut, x["cut_rates"])) <= x["tolerance"])

    x = t["bad_matchup"]                            # 0 is X, 1 is Y, 2 is Z, the rest are average; X against Y is even
    teams = 3 + x["average_teams"]
    average = range(3, teams)
    matrix = against(teams, {(0, 2): 0.05, (1, 2): 0.58, **{(0, k): 0.62 for k in average}, **{(1, k): 0.58 for k in average}})
    elo = round_robin_elo(matrix)
    rates = []
    for z in x["copies"]:
        rest = x["field"] - 2 - z
        copies = [1, 1, z, *(rest // len(average) + (k < rest % len(average)) for k in range(len(average)))]
        rates.append([y["cut"] for y in to.simulate(matrix, n=x["tournaments"], copies=copies, seed=SEED)["teams"][:2]])
    m["bad_matchup"] = {"elo_x": round(float(elo[0]), 1), "elo_y": round(float(elo[1]), 1), "cut_rates_x_y": rates}
    ok["bad_matchup"] = elo[0] > elo[1] and rates[0][0] > rates[1][0] > rates[2][0] and rates[2][1] > rates[2][0]

    x = t["odd_field"]
    n = x["entries"]
    s = to.set_chances(against(1, {})).tolist()
    byes_wrong = champions = 0
    for k in range(x["tournaments"]):
        r = to.play_one([0] * n, s, rng_for(SEED, "c15-odd", k))
        day1 = [e for rnd, e in r["byes"] if rnd < to.DAY1_ROUNDS]
        byes_wrong += [rnd for rnd, _ in r["byes"]][:to.DAY1_ROUNDS] != list(range(to.DAY1_ROUNDS)) or len(set(day1)) != 8
        champions += r["champion"] in range(n)
    m["odd_field"] = {"tournaments": x["tournaments"], "with_wrong_byes": byes_wrong, "champions": champions}
    ok["odd_field"] = byes_wrong == 0 and champions == x["tournaments"]

    m["brackets_equal"] = {q: to.bracket(q) == BRACKETS[q] for q in t["bracket"]["qualifiers"]}
    byes = {q: sorted(a for a, b in BRACKETS[q] if b is None) for q in BRACKETS}
    ok["bracket"] = all(m["brackets_equal"].values()) and all(b == list(range(1, 2 * len(BRACKETS[q]) - q + 1))
                                                             for q, b in byes.items())

    x = t["speed"]
    r = np.random.default_rng(SEED)
    k = x["teams"]
    matrix = against(k, {(a, b): r.uniform(0.3, 0.7) for a in range(k) for b in range(a + 1, k)})
    t0 = time.monotonic()
    first = to.simulate(matrix, n=x["tournaments"], field_size=x["field"], seed=SEED)
    m["tournaments_per_s"] = round(x["tournaments"] / (time.monotonic() - t0), 1)
    ok["speed"] = m["tournaments_per_s"] >= x["min_per_s"]
    ok["same_seed"] = to.simulate(matrix, n=x["tournaments"], field_size=x["field"], seed=SEED) == first
    m["mean_top_cut"] = first["mean_cut"]
    m["cases"] = {k: bool(v) for k, v in ok.items()}
    return all(ok.values()), m


TINY = ("--survivors", "10", "--children", "20", "--immigrants", "4", "--opponents", "4", "--panel", "8")


def c20(fast: bool):
    specs = ["golden", "fresh:1", "synthetic:1"]
    m = {}
    with tempfile.TemporaryDirectory() as d:
        stored = Path(d) / "stored-version.pt"
        model = model_api.build(model_api.golden_config(), 5)
        meta = versions.save_version(stored, model, version=7, training_step=0)       # random weights: no training made them
        for k, spec in enumerate([*specs, str(stored)]):
            run = Path(d) / f"run-{k}"
            subprocess.run([sys.executable, "-m", "vespasian.teambuilder", "search", "--judge", spec, "--run", str(run),
                            "--generations", "2", *TINY], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
            m["stored version" if k == 3 else spec] = {"generations": se.last_generation(run),
                                                       **json.loads((run / "config.json").read_text())["judge"]}
    m["stored version"]["spec_is_the_path"] = m["stored version"]["spec"] == str(stored)
    m["finished"] = sum(x["generations"] == 2 for x in m.values() if "generations" in x)
    ok = (m["finished"] == T["C20"]["judges"] and all(m[s]["spec"] == s for s in specs) and
          m["stored version"]["spec_is_the_path"] and m["stored version"]["weights_sha256"] == meta["weights_sha256"] and
          m["stored version"]["meta"]["version"] == 7 and m["golden"]["meta"] == versions.read_meta(GOLDEN) and
          len(m["fresh:1"]["weights_sha256"]) == 64)
    return ok, m


def preview_speed(judge, seconds: float) -> dict:
    """Pairs a second over at least `seconds`, Node and the model together, as the search asks for them."""
    u = real_universe()
    with NodePool() as pool:
        rows = judge_teams(u, 1_000, "c17", pool.validate)
        provider = PreviewMatchups(judge, pool, {r.id: r for r in rows})
        r, pairs, t0 = rng_for(SEED, "c17-pairs"), 0, time.monotonic()
        while (took := time.monotonic() - t0) < seconds:
            provider.estimate([tuple(x.id for x in r.sample(rows, 2)) for _ in range(4_000)])
            pairs += 4_000
    return {"pairs": pairs, "seconds": round(took, 1), "pairs_per_s": round(pairs / took, 1)}


# every file a run leaves behind (3.7, 6); gen-* and teams/ are counted apart
RUN_FILES = ("config.json", "universe.json", "final/candidates.jsonl", "final/matrix_preview.npy", "final/elo_preview.json",
             "final/top.jsonl", "games/results.jsonl", "games/matrix_games.npy", "games/counts.npy", "games/elo_games.json",
             "tournament/summary_games.json", "tournament/summary_preview.json", "calibration.json", "calibration.md",
             "report.md", "report.json", "teams/all-teams.txt")
GEN_FILES = ("population.jsonl", "matchups.jsonl.gz", "progress.json", "DONE")
SECTIONS = ("Verdicts first", "The top teams", "Elo against tournaments", "Variety", "How the search went",
            "Settings and caveats")


def c16(fast: bool):
    t = T["C16"]
    survivors, immigrants = t["teams"] // 3, t["teams"] // 15
    tb = [sys.executable, "-m", "vespasian.teambuilder"]
    with tempfile.TemporaryDirectory() as d:
        run = Path(d) / "run"
        t0 = time.monotonic()
        subprocess.run([*tb, "calibrate", "--judge", "golden", "--out", str(run), "--teams", "4", "--games", "2"], cwd=ROOT,
                       check=True, stdout=subprocess.DEVNULL)
        subprocess.run([*tb, "all", "--judge", "golden", "--run", str(run), "--survivors", str(survivors), "--children",
                        str(t["teams"] - survivors - immigrants), "--immigrants", str(immigrants), "--generations",
                        str(t["generations"]), "--finalists", str(t["finalists"]), "--top", str(t["top"]),
                        "--games-per-pair", str(t["games_per_pair"]), "--n", str(t["tournaments"]), "--field-size",
                        str(t["field"])], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        minutes = (time.monotonic() - t0) / 60
        missing = [f for f in RUN_FILES if not (run / f).is_file()]
        missing += [f"gen-{g:04d}/{f}" for g in range(t["generations"] + 1) for f in GEN_FILES
                    if not (se.folder(run, g) / f).is_file()]
        report = json.loads((run / "report.json").read_text())
        text = (run / "report.md").read_text()
        exported = sorted((run / "teams").glob("rank-*.txt"))
        with NodePool() as pool:                # the files themselves, not what the report command had in memory
            back = pool.import_texts([f.read_text() for f in exported])
        same = sum(b["ok"] and canonical(b["team"]) == canonical(x["team"]) for b, x in zip(back, report["teams"]))
        m = {"minutes": round(minutes, 2), "missing_files": missing, "teams_exported": len(exported), "round_trips": same,
             "missing_sections": [s for s in SECTIONS if f"## {s}" not in text],
             "real_games": report["real_games"]["reasons"], "timings": report["timings"]}
    return (minutes < t["max_minutes"] and not missing and not m["missing_sections"] and
            len(exported) == same == t["top"]), m


# id, what it proves, the check (None: a later build phase)
CHECKS = {
    "C1": ("The legal list is complete and stable", c1),
    "C2": ("Random teams are legal and cover everything", c2),
    "C3": ("Each mutation makes only its own small change", c3),
    "C4": ("Exports are real Showdown teams", c4),
    "C5": ("Team identity and merge keys are right", c5),
    "C6": ("The Elo fit recovers known strengths", c6),
    "C7": ("The search finds a known best team", c7),
    "C8": ("The search works at real scale and with a noisy judge", c8),
    "C9": ("Merging does what was decided, and variety is reported correctly", c9),
    "C10": ("Runs are reproducible and resumable", c10),
    "C11": ("The preview estimate is wired correctly to the real model", c11),
    "C12": ("The judge sees at preview exactly what it sees when it plays", c12),
    "C13": ("Real games run on any legal team", c13),
    "C14": ("The calibration verdict means what it says", c14),
    "C15": ("The tournament simulator is right", c15),
    "C16": ("The whole pipeline runs end to end on real model code", c16),
    "C17": ("Speed is as planned", c17),
    "C18": ("Nothing existing changed", None),
    "C19": ("The untrained-Pokemon flags and the pool filter are right", c19),
    "C20": ("The judge is swappable with no code change", c20),
}


def list_checks() -> list[str]:
    return [f"{i}  {title}{'' if fn else '  (not built yet)'}" for i, (title, fn) in CHECKS.items()]


def run(only=None, fast: bool = False, out=None, judge: str | None = None, judge_settings=None,
        judge_sheets: str = "open") -> tuple[list[dict], int]:
    global _judge, _told
    ids = list(only or (JUDGED if judge else CHECKS))
    unknown = [i for i in ids if i not in CHECKS]
    if unknown:
        raise ValueError(f"unknown checks: {', '.join(unknown)}")
    if judge and not set(ids) <= set(JUDGED):
        raise ValueError(f"--judge is for {', '.join(JUDGED)} only")
    _judge, _told = judge, {}
    if judge_settings:
        from vespasian import models
        from vespasian.teambuilder.judge import fits, inputs_of
        if not judge:
            raise ValueError("--judge-settings needs --judge")
        fits(load_judge(judge), judge_settings)
        _told = {"name": models.load(judge_settings)["name"], "inputs": inputs_of(judge_settings, judge_sheets)}
    out = Path(out) if out else OUT.with_name("verify-fast.json" if fast else "verify-judge.json" if judge else OUT.name)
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
