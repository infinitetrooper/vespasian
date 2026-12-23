"""What the owner reads (docs/team-builder-plan.md 5.5, 6).

    report(run, universe, validate, pool) -> run/report.md
        Writes report.json, report.md (the same numbers in plain English) and, with a NodePool, teams/: one Showdown
        export a team, best first, and all-teams.txt with every one. Refuses to finish if an exported team does not come
        back from Showdown unchanged. Teams are ranked by real-game Elo, or by preview Elo while there are no games.
    final_teams(run) -> the lines of final/top.jsonl; real_results(run, top) -> what `games` found for exactly these teams
    tournaments(run, source="both", n=10_000, field_size=512) -> run/tournament/summary_games.json, summary_preview.json
    variety(teams, universe) -> {"distinct": {level: n}, "pokemon": n, "counts": {species: teams holding it, most
        first}, "mean_shared": mean number of Pokemon two teams share, "teams_outside_judge_pool": n}
    round_trip(pool, rows) -> the teams that do not survive export, import and the validator unchanged (C4)
    disagreements(teams) -> the teams whose tournament rank and Elo rank are 20 or more places apart
    judge_fooled(preview, won, played, elo_preview, elo_games) -> check L5: did the search only fool the judge?
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import numpy as np

from vespasian.teambuilder import tournament as to
from vespasian.teambuilder.elo import spearman
from vespasian.teambuilder.games import UNPLAYABLE, applies
from vespasian.teambuilder.search import folder, last_generation, load_rows, read_rows, write
from vespasian.teambuilder.team import LEVELS, canonical, merge_key
from vespasian.teambuilder.thresholds import THRESHOLDS as T

FORMAT = "gen9championsvgc2026regmd"
RANKS_APART = 20
OPTIMISM_TOP = 10
LEVEL_TEXT = {"stats": "Different when stat points and natures do not count", "items": "... and items do not count",
              "moves": "... and moves do not count", "six": "Different sets of six Pokémon"}


def variety(teams: list[dict], universe) -> dict:
    n = len(teams)
    counts = Counter(m["species"] for t in teams for m in t["mons"])
    pairs = n * (n - 1) / 2
    return {"distinct": {lv: len({merge_key(t, lv) for t in teams}) for lv in LEVELS},
            "pokemon": len(counts),
            "counts": dict(sorted(counts.items(), key=lambda x: (-x[1], x[0]))),
            # a species held by c teams is shared by c(c-1)/2 pairs of teams
            "mean_shared": sum(c * (c - 1) / 2 for c in counts.values()) / pairs if pairs else 0.0,
            "teams_outside_judge_pool": sum(universe.outside(t) > 0 for t in teams)}


def round_trip(pool, rows) -> list[dict]:
    back = pool.import_texts(pool.export([r.packed for r in rows]))
    return [{"id": r.id, "problems": b["problems"]} for r, b in zip(rows, back, strict=True)
            if not (b["ok"] and b["packed"] == r.packed and canonical(b["team"]) == canonical(r.team))]


# ---- what the steps left behind -----------------------------------------------------------------------------------

def _json(path: Path):
    return json.loads(path.read_text()) if path.exists() else None


def final_teams(run: Path) -> list[dict]:
    path = run / "final" / "top.jsonl"
    if not path.exists():
        raise ValueError(f"{run} has no final teams yet; run finalists first")
    return read_rows(path)


def real_results(run: Path, top: list[dict]) -> dict | None:
    """elo_games.json with the matrix and the score sums and counts, or None before `games` has run."""
    elo = _json(run / "games" / "elo_games.json")
    if elo is None:
        return None
    ids = [d["id"] for d in top]
    if sorted(r["id"] for r in elo["ratings"]) != sorted(ids):
        raise ValueError("the real games are of other final teams; run games again")
    return {**elo, **{k: np.load(run / "games" / f"{name}.npy") for k, name in
                     (("matrix", "matrix_games"), ("won", "scores"), ("played", "counts"))}}


def tournaments(run, source: str = "both", n: int = 10_000, field_size: int = 512) -> Path:
    run = Path(run)
    top = final_teams(run)
    config = _json(run / "config.json")
    if source == "both":        # in a run by real games alone there is no preview estimate to compare with
        sources = ["games", "preview"] if config["settings"]["matchups"] == "preview" else ["games"]
    else:
        sources = [source]
    out = run / "tournament"
    out.mkdir(exist_ok=True)
    for name in sources:
        if name == "games":
            real = real_results(run, top)
            if real is None:
                raise ValueError("there are no real games yet; run games first, or use --source preview")
            matrix = real["matrix"]
        else:
            matrix = np.load(run / "final" / "matrix_preview.npy")
        summary = to.simulate(matrix, n=n, field_size=field_size, seed=config["seed"])
        for d, t in zip(top, summary["teams"], strict=True):
            t["id"] = d["id"]
        write(out / f"summary_{name}.json", json.dumps(summary, indent=1) + "\n")
    return out


def _tournament(run: Path, name: str, ids: list[str]) -> dict:
    """{team id: its numbers}, with the summary's own under None; empty before `tournament` has run."""
    s = _json(run / "tournament" / f"summary_{name}.json")
    if s is None:
        return {}
    if [t["id"] for t in s["teams"]] != ids:
        raise ValueError("the tournaments are of other final teams; run tournament again")
    return {None: {k: v for k, v in s.items() if k != "teams"}, **{t["id"]: t for t in s["teams"]}}


# ---- what to say about them ---------------------------------------------------------------------------------------

def disagreements(teams: list[dict]) -> list[dict]:
    """`teams` in Elo order, each with "win"."""
    by_win = sorted(range(len(teams)), key=lambda k: (-teams[k]["win"], k))
    place = {k: n for n, k in enumerate(by_win, 1)}
    return [{**t, "rank": k + 1, "tournament_rank": place[k]} for k, t in enumerate(teams)
            if abs(place[k] - k - 1) >= RANKS_APART]


def judge_fooled(preview, won, played, elo_preview, elo_games) -> dict:
    """The preview estimate minus the real score against the same teams, for the preview's own favourites."""
    t = T["L5"]
    favourites = sorted(range(len(preview)), key=lambda k: -elo_preview[k])[:OPTIMISM_TOP]
    gaps = [np.mean([preview[a][b] - won[a][b] / played[a][b] for b in range(len(preview)) if played[a][b]])
            for a in favourites]
    r = {"spearman": round(spearman(elo_preview, elo_games), 4), "optimism": round(float(np.mean(gaps)), 6)}
    return {**r, "miss": not (r["spearman"] >= t["min_spearman"] and r["optimism"] <= t["max_optimism"])}


def gather(run: Path, universe) -> dict:
    config = _json(run / "config.json")
    by_preview = config["settings"]["matchups"] == "preview"
    top = final_teams(run)
    ids = [d["id"] for d in top]
    real = real_results(run, top)
    cups = {name: _tournament(run, name, ids) for name in ("games", "preview")}
    main = "games" if real else "preview"
    elo_real = {r["id"]: r["elo"] for r in real["ratings"]} if real else {}
    matrix = real["matrix"] if real else np.load(run / "final" / "matrix_preview.npy")
    worst = to.worst_matchups(matrix, *((real["won"], real["played"]) if real else ()))
    teams = []
    for d, w in zip(top, worst, strict=True):
        cup, other = cups[main].get(d["id"], {}), cups["preview"].get(d["id"], {})
        teams.append({
            "id": d["id"], "pokemon": [universe.species[m["species"]]["name"] for m in d["team"]["mons"]],
            "team": d["team"], "elo_games": elo_real.get(d["id"]), "elo_preview": d["elo"], "rank_preview": d["rank"],
            **{k: cup.get(k) for k in ("day2", "cut", "win", "day2_x", "cut_x", "win_x", "day1_wins")},
            "cut_preview": other.get("cut"), "win_preview": other.get("win"),
            "worst_matchup": {**w, "opponent": ids[w["opponent"]]}, "outside_judge_pool": d["outside_judge_pool"]})
    if real:
        teams.sort(key=lambda t: (-t["elo_games"], t["id"]))
    calibration = _json(run / "calibration.json")
    if calibration:
        stratum, verdict = applies(calibration, config["settings"])
        calibration = {**{name: {k: s[k] for k in ("verdict", "rank_agreement", "skill", "gap")}
                          for name, s in calibration["strata"].items()}, "applies": {"stratum": stratum, "verdict": verdict}}
    fooled = (judge_fooled(np.load(run / "final" / "matrix_preview.npy"), real["won"], real["played"],
                           [d["elo"] for d in top], [elo_real[i] for i in ids]) if real and by_preview and len(ids) > 2 else None)
    generations = [_json(folder(run, g) / "progress.json") for g in range(last_generation(run) + 1)]
    return {
        "judge": config["judge"], "config": config, "ranked_by": main, "calibration": calibration, "judge_fooled": fooled,
        "teams": teams, "tournaments": {k: v.get(None) for k, v in cups.items()},
        "disagreements": [{k: x[k] for k in ("id", "rank", "tournament_rank", "worst_matchup")}
                          for x in (disagreements(teams) if cups[main] else [])],
        "variety": variety([d["team"] for d in top], universe),
        "real_games": real and {k: real[k] for k in ("games", "per_pair", "top_up", "prior", "p1_score_rate", "mean_turns",
                                                     "reasons", "unplayable_teams")},
        "generations": generations, "final_round": {k: v for k, v in _json(run / "final" / "elo_preview.json").items()
                                                    if k != "ratings"},
        "timings": _json(run / "timings.json")}


def _table(head: list[str], rows) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(map(str, r)) + " |" for r in rows), ""]


def _share(x) -> str:
    return "" if x is None else f"{x:.1%}"


def _verdicts(d: dict) -> list[str]:
    judge, cal, fooled, real = d["judge"], d["calibration"], d["judge_fooled"], d["real_games"]
    by_preview = d["config"]["settings"]["matchups"] == "preview"
    version = judge.get("meta", {}).get("version")
    out = [f"- **Judge:** `{judge['spec']}`" + (f", version {version}" if version is not None else "") +
           (f", weights `{judge['weights_sha256']}`" if "weights_sha256" in judge else "") + "."]
    if fooled and fooled["miss"]:
        out.append(f"- **Warning: the preview estimate and the real games disagree about these teams.** Their rank agreement "
                   f"is {fooled['spearman']:.2f} (it should be at least {T['L5']['min_spearman']:.2f}). The preview was "
                   f"{fooled['optimism']:+.1%} too hopeful about its own top {OPTIMISM_TOP} (it should be at most "
                   f"{T['L5']['max_optimism']:.0%}). Trust the real-game ranking.")
    elif fooled:
        out.append(f"- The preview estimate and the real games agree about these teams (rank agreement "
                   f"{fooled['spearman']:.2f}).")
    if not by_preview:
        out.append("- **The search used real games only.** The preview estimate was not used.")
    elif cal is None:
        out.append("- **The preview estimate was not measured.** Run `calibrate` with this run's folder as `--out`.")
    else:
        for name, s in cal.items():
            if name != "applies":
                out.append(f"- **Preview estimate on {name} teams: {s['verdict']}.** Rank agreement {s['rank_agreement']:.2f}, "
                           f"skill {s['skill']:.3f}, calibration gap {s['gap']:.3f}.")
        if cal.get("random", {}).get("verdict") == "FAIL" and cal.get("pool", {}).get("verdict") == "PASS":
            out.append("- **The judge can only be trusted on the Pokémon it trained on.** A run with `--pool judge` is "
                       "the safer choice.")
    out.append("- **The teams are ranked by real games.** The judge played both sides." if real else
               "- **No real games were played yet.** The teams are ranked by the final round robin of estimates.")
    if real and real["unplayable_teams"]:
        out.append(f"- **The engine could not play {real['reasons'][UNPLAYABLE]} of the {real['games']} games.** They count "
                   f"for nothing. Teams in them: {', '.join(f'`{i}`' for i in real['unplayable_teams'])}.")
    return [*out, ""]


def as_text(d: dict) -> str:
    teams, real, v = d["teams"], d["real_games"], d["variety"]
    names = {t["id"]: k for k, t in enumerate(teams, 1)}
    s = d["config"]["settings"]
    n = len(teams)

    def matchup(w):
        text = f"rank {names[w['opponent']]}, {w['p']:.0%}"
        return text + (f" ({w['games']} games, {w['interval'][0]:.0%} to {w['interval'][1]:.0%})" if w.get("interval") else "")

    final_elo = "Preview Elo" if s["matchups"] == "preview" else "Search Elo"
    out = ["# Team builder report", "", "## Verdicts first", "", *_verdicts(d), "## The top teams", "",
           f"These are the best {n} teams. Elo is relative to this final field. It says nothing about other teams. "
           "\"Untrained\" is the number of Pokémon the judge never trained on. The worst matchup is the opponent this team "
           "does worst against. The range beside it is where the true number probably lies.", "",
           *_table(["Rank", "Team", "Real Elo", final_elo, "Top cut", "Wins", "Worst matchup", "Untrained"],
                   ([k, ", ".join(t["pokemon"]), "" if t["elo_games"] is None else f"{t['elo_games']:.0f}",
                     f"{t['elo_preview']:.0f}", _share(t["cut"]), _share(t["win"]), matchup(t["worst_matchup"]),
                     t["outside_judge_pool"]] for k, t in enumerate(teams, 1))),
           "## Elo against tournaments", ""]
    cup = d["tournaments"][d["ranked_by"]]
    if cup is None:
        out += ["No tournaments were run yet.", ""]
    else:
        out += [f"{cup['n']:,} tournaments were simulated with {cup['field_size']} entries each. The average top cut had "
                f"{cup['mean_cut']:.1f} entries. An average entry wins {1 / cup['field_size']:.2%} of the time.", ""]
        if d["disagreements"]:
            out += [f"These teams rank {RANKS_APART} or more places apart by Elo and by tournament wins:", "",
                    *_table(["Elo rank", "Tournament rank", "Worst matchup"],
                            ([x["rank"], x["tournament_rank"], matchup(x["worst_matchup"])] for x in d["disagreements"]))]
        else:
            out += [f"No team ranks {RANKS_APART} or more places apart by Elo and by tournament wins.", ""]
    if d["ranked_by"] == "games" and d["tournaments"]["preview"]:
        out += ["The same tournaments on the preview estimate gave these numbers for the first ten teams:", "",
                *_table(["Rank", "Top cut", "Wins", "Top cut by preview", "Wins by preview"],
                        ([k, _share(t["cut"]), _share(t["win"]), _share(t["cut_preview"]), _share(t["win_preview"])]
                         for k, t in enumerate(teams[:10], 1)))]
    applied = (d["calibration"] or {}).get("applies", {})
    verdict = f"The calibration verdict for them is {applied['verdict']} ({applied['stratum']} teams)." if applied.get(
        "verdict") else "The preview estimate was not measured on such teams."
    out += ["## Variety", "", *_table(["How teams are compared", f"Different teams among the {n}"],
                                      ([LEVEL_TEXT[lv], x] for lv, x in v["distinct"].items())),
            f"The {n} teams use {v['pokemon']} different Pokémon. Two teams share {v['mean_shared']:.1f} Pokémon on average.",
            "", f"{v['teams_outside_judge_pool']} of the {n} teams hold at least one Pokémon the judge never trained on. "
            f"{verdict}", "", *_table(["Pokémon", "Teams"], ([d["species_names"][i], c] for i, c in v["counts"].items())),
            "## How the search went", "",
            "\"New against old\" is how the best teams do against the best teams of five generations earlier. 50% means no "
            "progress.", "",
            *_table(["Generation", "New against old", "New pairs", "Redrawn teams", "Seconds"],
                    ([g["generation"], _share(g["new_against_old"]), g["pairs"], sum(g["redrawn"].values()), g["seconds"]]
                     for g in d["generations"]))]
    gaps = [g["judge_self_gap"] for g in d["generations"] if g["judge_self_gap"] is not None]
    if gaps:
        out += [f"The two sides' own estimates of one game miss each other by {gaps[-1]:.1%} on average.", ""]
    if real:
        out += [f"{real['games']:,} real games were played: {real['per_pair']} a pair, and {real['top_up']} more for each "
                f"team's three worst matchups. They took {real['mean_turns']} turns on average. The first seat scored "
                f"{real['p1_score_rate']:.1%} (it should be near 50%).", ""]
    if d["timings"]:
        out += [*_table(["Step", "Minutes"], ([k, f"{x / 60:.1f}"] for k, x in d["timings"].items()))]
    out += ["## Settings and caveats", "",
            "- Elo is relative to this final field.",
            "- The tournaments assume a field made only of these teams, each entered equally often. A real field is not "
            "like that.",
            "- The judge plays both sides in every game. A team that only this player handles well will look strong here.",
            f"- {'The real-game win chances lean a little on the preview estimate.' if real and real['prior'] == 'preview' else 'Win chances from few games lean a little towards 50%.'}"
            if real else "- All numbers here are estimates. No game was played.",
            f"- Finalists: {d['final_round']['field']} teams of generation {d['final_round']['generation']}, merged at the "
            f"level `{d['final_round']['dedup']}`.", "",
            *_table(["Setting", "Value"], [["seed", d["config"]["seed"]], *s.items()])]
    return "\n".join(out)


def report(run, universe, validate, pool) -> Path:
    run = Path(run)
    d = gather(run, universe)
    d["species_names"] = {i: universe.species[i]["name"] for i in d["variety"]["counts"]}
    if pool is not None:
        rows = load_rows([{"team": t["team"], "origin": {}, "id": t["id"]} for t in d["teams"]], validate)
        bad = round_trip(pool, rows)
        if bad:
            raise RuntimeError(f"exported teams that Showdown does not read back unchanged: {bad[:3]}")
        out = run / "teams"
        out.mkdir(exist_ok=True)
        for old in out.glob("rank-*.txt"):
            old.unlink()
        texts = [x.strip() + "\n" for x in pool.export([r.packed for r in rows])]
        for k, (r, text) in enumerate(zip(rows, texts, strict=True), 1):
            write(out / f"rank-{k:03d}-{r.id}.txt", text)
        write(out / "all-teams.txt", "\n".join(f"=== [{FORMAT}] Rank {k:03d} ===\n\n{text}" for k, text in enumerate(texts, 1)))
    write(run / "report.json", json.dumps(d, indent=1) + "\n")
    write(run / "report.md", as_text(d))
    return run / "report.md"
