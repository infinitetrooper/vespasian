"""Is the team-preview estimate any good? (docs/team-builder-plan.md 4.9; checks C14, L2 and L3)

    calibrate(judge, provider, universe, validate, out, teams=40, games=10, strata=("random", "pool"),
              finalists_of=None, seed=1, shuffle_spread=False, log=print) -> the content of out/calibration.json
        In each stratum `teams` teams meet all play all: the provider's estimate for each pair, and `games` real games
        with the judge on both sides. Writes calibration.json and calibration.md; strata measured before with the same
        judge stay in the file.
            random      random legal teams
            pool        random legal teams of the Pokemon the judge trained on
            finalists   (finalists_of: a run) teams spread evenly through that run's top teams
    measure(ids, estimates, results) -> rank agreement, skill, calibration gap, the favourites' score
    verdict(rank, skill, gap) -> "PASS" | "WEAK" | "FAIL"
    Shuffled(provider)   the same estimates handed to the wrong pairs: what a useless judge looks like (C14)
"""
from __future__ import annotations

import itertools
import json
import statistics
from pathlib import Path

from vespasian.eval.calibration import calibration
from vespasian.teambuilder.elo import bt_fit, spearman
from vespasian.teambuilder.games import pair_games, play, tally
from vespasian.teambuilder.generate import fill, random_team
from vespasian.teambuilder.search import load_rows, read_rows, write
from vespasian.teambuilder.thresholds import THRESHOLDS as T
from vespasian.teambuilder.universe import rng_for

CLEAR = 0.10                # a pair has a favourite when its estimate is this far from 0.5
ADVICE = {"PASS": "The search can use the preview estimate.",
          "WEAK": "The search can use the preview estimate, but only to find candidates. Let the real games decide the "
                  "order: run `finalists` with `--finalists 600 --top 200`.",
          "FAIL": "Do not search by the preview estimate. Run `search` with `--matchups games`."}


class Shuffled:
    def __init__(self, provider):
        self.provider, self.judge, self.roster = provider, provider.judge, provider.roster

    def estimate(self, pairs):
        found = self.provider.estimate(pairs)
        rng_for(0, "shuffled-estimates").shuffle(found)
        return found


def verdict(rank: float, skill: float, gap: float) -> str:
    ok, weak = T["C14"]["pass"], T["C14"]["weak"]
    if rank >= ok["min_rank"] and skill > ok["min_skill"] and gap <= ok["max_gap"]:
        return "PASS"
    return "WEAK" if rank >= weak["min_rank"] and skill > weak["min_skill"] else "FAIL"


def measure(ids: list[str], estimates: dict, results: list[dict]) -> dict:
    scored = [r for r in results if r["score"] is not None]
    p, y = [estimates[r["a"], r["b"]] for r in scored], [r["score"] for r in scored]
    coin = sum((0.5 - b) ** 2 for b in y)
    index = {i: k for k, i in enumerate(ids)}
    a, b = ([index[pair[side]] for pair in estimates] for side in (0, 1))
    preview = bt_fit(len(ids), a, b, list(estimates.values()), [1.0] * len(a))
    won, played = tally(scored, ids)
    a, b = [k[0] for k in zip(*played.nonzero())], [k[1] for k in zip(*played.nonzero())]
    real = bt_fit(len(ids), a, b, won[a, b] / played[a, b], played[a, b])
    cal = calibration(p, y)
    clear = [r["score"] if q > 0.5 else 1 - r["score"] for r, q in zip(scored, p) if abs(q - 0.5) >= CLEAR]
    m = {"teams": len(ids), "games": len(scored), "unplayable": len(results) - len(scored),
         "rank_agreement": round(spearman(preview, real), 4),
         "skill": round(1 - sum((q - b) ** 2 for q, b in zip(p, y)) / coin, 6) if coin else 0.0,
         "gap": round(cal["avg_gap"], 6),
         "favourite": {"pairs": sum(abs(q - 0.5) >= CLEAR for q in estimates.values()), "games": len(clear),
                       "score": round(sum(clear) / len(clear), 6) if clear else None},
         "bins": cal["bins"]}
    return {"verdict": verdict(m["rank_agreement"], m["skill"], m["gap"]), **m}


def spread_evenly(rows: list, count: int) -> list:
    if len(rows) <= count:
        return list(rows)
    return [rows[round(k * (len(rows) - 1) / (count - 1))] for k in range(count)]


def shuffles_for(sd: float) -> int:
    return next(n for limit, n in T["L3"]["max_sd"] if limit is None or sd <= limit)


def calibrate(judge, provider, universe, validate, out, *, teams: int = 40, games: int = 10,
              strata=("random", "pool"), finalists_of=None, seed: int = 1, shuffle_spread: bool = False,
              log=print) -> dict:
    unknown = set(strata) - {"random", "pool"}
    if unknown:
        raise ValueError(f"no such stratum: {', '.join(sorted(unknown))} (random or pool; finalists: --finalists-of RUN)")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    file = out / "calibration.json"
    report = {"judge": judge.describe(), "strata": {}}
    if file.exists():
        old = json.loads(file.read_text())
        same = "weights_sha256" if "weights_sha256" in old["judge"] else "spec"
        if old["judge"][same] != report["judge"].get(same):
            raise ValueError(f"{file} was measured with another judge; choose another --out")
        report = {**old, **report, "strata": old["strata"]}

    def of_pool(name):
        return lambda i: (random_team(universe, rng_for(seed, f"calibrate-{name}", i),
                                      pool="judge" if name == "pool" else "all"), {})

    groups = {name: fill(teams, of_pool(name), validate, set())[0] for name in strata}
    if finalists_of:
        top = read_rows(Path(finalists_of) / "final" / "top.jsonl")
        groups["finalists"] = load_rows(spread_evenly(top, teams), validate)
    for name, rows in groups.items():
        roster = {r.id: r for r in rows}
        provider.roster.clear()
        provider.roster.update(roster)
        pairs = list(itertools.combinations(roster, 2))
        estimates = dict(zip(pairs, (m.score for m in provider.estimate(pairs)), strict=True))
        results = play(judge, [g for a, b in pairs for g in pair_games(a, b, range(games), seed, f"calibrate-{name}")],
                       roster, log_dir=out / "logs")
        report["strata"][name] = {**measure(list(roster), estimates, results), "games_per_pair": games}
        log(json.dumps({"stratum": name, **{k: report["strata"][name][k] for k in ("verdict", "rank_agreement", "skill",
                                                                                  "gap", "games")}}))
    if shuffle_spread:
        report["shuffle_spread"] = measure_shuffles(provider, universe, validate, seed)
        log(json.dumps({"shuffle_spread": report["shuffle_spread"]}))
    write(file, json.dumps(report, indent=1) + "\n")
    write(out / "calibration.md", as_text(report))
    return report


def measure_shuffles(provider, universe, validate, seed: int) -> dict:
    """How far the estimate of one pair moves with the order of the teams and their moves (L3)."""
    t = T["L3"]
    rows, _ = fill(2 * t["pairs"], lambda i: (random_team(universe, rng_for(seed, "calibrate-shuffles", i)), {}), validate, set())
    provider.roster.clear()
    provider.roster.update({r.id: r for r in rows})
    spreads = [statistics.pstdev((v_a + 1 - v_b) / 2 for v_a, v_b in views) for views in
               provider.views([(a.id, b.id) for a, b in zip(rows[0::2], rows[1::2])], t["shuffles"])]
    sd = statistics.median(spreads)
    return {"pairs": t["pairs"], "shuffles": t["shuffles"], "median_sd": round(sd, 6), "use_shuffles": shuffles_for(sd)}


def as_text(report: dict) -> str:
    lines = ["# Is the preview estimate any good?", "", f"Judge: `{report['judge']['spec']}`", ""]
    for name, s in report["strata"].items():
        clear = s["favourite"]
        lines += [f"## {name}: {s['verdict']}", "", ADVICE[s["verdict"]], "",
                  f"- {s['teams']} teams, {s['games']} real games, {s['unplayable']} games the engine could not play.",
                  f"- Rank agreement between preview and real games: {s['rank_agreement']:.2f} (1 is perfect, 0 is none).",
                  f"- Skill against a coin toss: {s['skill']:.3f} (above 0 is better than a coin toss).",
                  f"- Calibration gap: {s['gap']:.3f} (0 is perfect)."]
        if clear["games"]:
            lines.append(f"- In the {clear['pairs']} pairs with a clear favourite, the favourite scored {clear['score']:.0%}.")
        else:
            lines.append("- No pair had a clear favourite.")
        lines += ["", "| Preview said | Games | Mean preview | Real score |", "|---|---|---|---|"]
        lines += [f"| {b['lo']:.0%} to {b['hi']:.0%} | {b['n']} | {b['mean_pred']:.1%} | {b['mean_outcome']:.1%} |"
                  for b in s["bins"] if b["n"]] + [""]
    if "shuffle_spread" in report:
        s = report["shuffle_spread"]
        lines += ["## Team order", "", f"The estimate of one pair moves by {s['median_sd']:.3f} (median) when the order of "
                  f"the teams and moves changes. Use `--shuffles {s['use_shuffles']}` in the search.", ""]
    return "\n".join(lines)
