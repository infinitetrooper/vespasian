"""The panel, the trial, and the table (python -m vespasian.score; docs/scoring.md).

    panel(folder, out, pairs, jobs)     plays the members of folder/panel.json against each other and writes folder/strengths.json
    run(trial, folder, out, ...)        scores every final.pt and part*.pt of the trial's runs -> {"run/final": its scores}, also in
                                        out/scores.json, out/scores.md, and out/units.npz (what every team pair and every fixed game adds)
    compare(out, plus, minus)           the mean of some models less the mean of others, with two ranges

panel.json: {"anchor", "rating": the anchor's, "reference": the member that judges beside the models, "seed", "members": {name: {"file", "sheets":
"both" | "open"}}}. Beside it: positions-*.npz (score/positions.py) and finished.npz. Games are kept in out/games by the weights that played
them, so a stopped command goes on where it was.
"""
from __future__ import annotations

import json
import multiprocessing as mp
from functools import lru_cache, partial
from itertools import combinations
from pathlib import Path

import numpy as np
import torch

from vespasian import models
from vespasian.league import export, model_api, play, schedule, versions
from vespasian.score import games, measure, positions, rating

CHUNK = 125                     # team pairs in one job
Z = 1.959963984540054


# ------------------------------------------------------------------------------------------------ jobs
_load = lru_cache(maxsize=4)(games.load)
_read = lru_cache(maxsize=1)(positions.read)


def _match(a, b, first, last, seed, closed, reference) -> dict:
    return {"rows": games.match(_load(a), _load(b), first, last, seed=seed, closed=closed, reference=reference and _load(reference))}


def _fixed(a, file) -> dict:
    return {"rows": positions.scored(_load(a), _read(file))}


def _finished(a, file) -> dict:
    value, wins, finishes = positions.finished(_load(a), file)
    return {"rows": measure.judge_error(value, wins, finishes)}


def _bot(a, pairs, seed) -> dict:
    s = models.load(games.SETTINGS)
    rows = schedule.schedule(seed, "final", 0, pairs)
    r = play.play_games(_load(a), "maxdamage", rows, max_in_flight=64, pool=play.pack_pool(s["teams"], s["odds"]),
                        rules=lambda g: "closed" if g["pair"] // 2 % 2 else "open", inputs={"A": models.profile(s)}, device="cpu")
    return {"rows": np.array(r["scores"])}


def _one_core() -> None:
    torch.set_num_threads(1)


def _do(job) -> None:
    file, work = job
    got = work()
    part = file.with_suffix(".part")
    with open(part, "wb") as f:
        np.savez_compressed(f, **got)
    part.replace(file)


def _done(todo: dict, jobs: int) -> dict:
    """{key: rows}, each made once. todo: {key: (its file, the work)}"""
    left = [j for j in todo.values() if not j[0].exists()]
    if left:
        with mp.get_context("spawn").Pool(min(jobs, len(left)), _one_core) as pool:
            for i, _ in enumerate(pool.imap_unordered(_do, left), 1):
                if i % 20 == 0 or i == len(left):
                    print(f"{i} of {len(left)} jobs", flush=True)
    out = {}
    for key, (file, _) in todo.items():
        with np.load(file) as f:
            out[key] = f["rows"]
    return out


@lru_cache(maxsize=None)
def _sha(path) -> str:
    path = Path(path)
    return (export.load_model_file(path)[1] if path.suffix == ".safetensors" else versions.read_meta(path))["weights_sha256"]


def _matches(out: Path, asked: list, seed: int) -> dict:
    """asked: (key, a, b, pairs, closed, reference) -> the jobs, {(key, first pair): ...}"""
    todo = {}
    for key, a, b, pairs, closed, reference in asked:
        for first in range(0, pairs, CHUNK):
            last = min(first + CHUNK, pairs)
            name = "-".join([_sha(a)[:12], _sha(b)[:12], str(seed), "both" if closed else "open", str(first), str(last)] + ([_sha(reference)[:12]] if reference else []))
            todo[key, first] = out / "games" / f"{name}.npz", partial(_match, a, b, first, last, seed, closed, reference)
    return todo


def _joined(got: dict, key) -> np.ndarray:
    return np.concatenate([got[k] for k in sorted(k for k in got if k[0] == key)])


# ------------------------------------------------------------------------------------------------ the panel
def _panel(folder: Path) -> dict:
    p = json.loads((folder / "panel.json").read_text())
    for m in p["members"].values():
        m["path"] = str(folder / m["file"])
    return p


def _both(p: dict, a: str, b: str) -> bool:
    return "open" not in (p["members"][a]["sheets"], p["members"][b]["sheets"])


def panel(folder, out, pairs: int, jobs: int) -> dict:
    folder, out = Path(folder), Path(out)
    (out / "games").mkdir(parents=True, exist_ok=True)
    p, m = _panel(folder), _panel(folder)["members"]
    todo = _matches(out, [((a, b), m[a]["path"], m[b]["path"], pairs, _both(p, a, b), None) for a, b in combinations(m, 2)], p["seed"])
    got = _done(todo, jobs)
    cells = {ab: _joined(got, ab)[:, 0] for ab in combinations(m, 2)}
    s = rating.strengths({ab: (float(x.sum()), len(x)) for ab, x in cells.items()}, p["anchor"], p["rating"])
    (folder / "strengths.json").write_text(json.dumps(s, indent=1) + "\n")
    for (a, b), x in cells.items():
        print(f"{a} against {b}: {100 * x.mean():.1f}%, the strengths say {100 * rating.expected(s[a], [s[b]])[0]:.1f}%")
    return s


def unseen(folder, members: dict, runs: list[dict]) -> dict:
    """The members that no run trained against, by their weights."""
    met = {sha for r in runs for sha in r.get("past_opponents", ())}
    out = {k: m for k, m in members.items() if _sha(str(Path(folder) / m["file"])) not in met}
    if not out:
        raise ValueError("no member of the panel is left that these runs didn't train against")
    return out


# ------------------------------------------------------------------------------------------------ a trial
_SUMS = {**{f"guess_{k}": (f"{a}_{b}", f"{a}_n") for k, a, b in (("turn", "turn", "hit"), ("mon", "mon", "hit"), ("excess", "turn", "excess"),
                                                                ("loss", "turn", "loss"), ("preview", "preview", "hit"))}}
_BATTLE = range(1, len(measure.BANDS))


def _column(rows: np.ndarray, name: str) -> np.ndarray:
    return rows[:, measure.AT[name]]


def _judged(rows: np.ndarray, column: str, bands=_BATTLE) -> np.ndarray:
    return sum(_column(rows, f"judge{b}_{column}") for b in bands)


def _measures(rows: np.ndarray, unit: np.ndarray) -> dict:
    """{name: (value, influence of each unit)}; unit: what each row belongs to."""
    size = int(unit.max()) + 1

    def of(num, den):
        return measure.ratio(np.bincount(unit, num, size), np.bincount(unit, den, size))
    out = {k: of(_column(rows, a), _column(rows, n)) for k, (a, n) in _SUMS.items()}
    for sheets, which in (("open", 0), ("closed", 1)):
        on = _column(rows, "closed") == which
        if on.any():
            out[f"guess_turn_{sheets}"] = of(_column(rows, "turn_hit") * on, _column(rows, "turn_n") * on)
    out["judge"] = of(_judged(rows, "sq"), _judged(rows, "n"))
    for b, name in enumerate(measure.BANDS):
        out[f"judge {name}"] = of(_column(rows, f"judge{b}_sq"), _column(rows, f"judge{b}_n"))
    if _judged(rows, "ref_n").any():
        out["judge_less_reference"] = of(_judged(rows, "ref_sq") - _judged(rows, "ref_other"), _judged(rows, "ref_n"))
        out["said_less_won"] = of(_judged(rows, "said") - _column(rows, "score") * _judged(rows, "n"), _judged(rows, "n"))
    return out


def _ranged(value: float, influence: np.ndarray) -> dict:
    half = Z * float(np.sqrt((influence ** 2).sum()))
    return {"value": value, "low": value - half, "high": value + half}


def run(trial, folder, out, *, pairs: int, part_pairs: int, between: int, bot_pairs: int, jobs: int) -> dict:
    trial, folder, out = Path(trial), Path(folder), Path(out)
    (out / "games").mkdir(parents=True, exist_ok=True)
    runs = {d.parent.name: json.loads(d.read_text()) for d in sorted(trial.glob("*/done.json"))}
    files = {f"{r}/{f.stem}": str(f) for r in runs for f in sorted([*(trial / r).glob("final.pt"), *(trial / r).glob("part*.pt")])}
    finals = [k for k in files if k.endswith("/final")]
    if not finals:
        raise ValueError(f"{trial} holds no finished run (<run>/done.json with final.pt)")
    p, strength = _panel(folder), json.loads((folder / "strengths.json").read_text())
    members = unseen(folder, p["members"], list(runs.values()))
    if out_of := set(p["members"]) - set(members):
        print(f"left out, because a run trained against them: {', '.join(sorted(out_of))}")
    reference = p["members"][p["reference"]]["path"]
    count = lambda k: pairs if k in finals else part_pairs                                                   # noqa: E731
    todo = _matches(out, [((k, m), f, members[m]["path"], count(k), members[m]["sheets"] == "both", reference) for k, f in files.items() for m in members], p["seed"])
    rivals = list(combinations(finals, 2))
    if between and len(finals) > 1:
        todo |= _matches(out, [((a, b), files[a], files[b], between, True, None) for a, b in rivals], p["seed"] + 1)
    sets = sorted(folder.glob("positions-*.npz"))
    for k, f in files.items():
        for s in sets:
            todo[(k, "fixed"), s.stem] = out / "games" / f"{_sha(f)[:12]}-{s.stem}.npz", partial(_fixed, f, str(s))
        if (folder / "finished.npz").exists():
            todo[(k, "finished"), 0] = out / "games" / f"{_sha(f)[:12]}-finished.npz", partial(_finished, f, str(folder / "finished.npz"))
    got = _done(todo, jobs)
    if bot_pairs:                                   # (its workers use every core, so one at a time)
        got |= _done({((k, "bot"), 0): (out / "games" / f"{_sha(files[k])[:12]}-maxdamage-{bot_pairs}.npz", partial(_bot, files[k], bot_pairs, p["seed"])) for k in finals}, 1)

    result, units = {}, {}
    for k in files:
        rows = np.stack([_joined(got, (k, m)) for m in members])                                # member, game, column
        points = rows[:, :, 0].reshape(len(members), -1, 2).mean(2).T                          # team pair, member
        fixed_at = [strength[m] for m in members]
        r, z = rating.rated(points, fixed_at, 2)
        found = {"rating": (r, z)} | _measures(rows.reshape(-1, rows.shape[2]), np.tile(np.arange(rows.shape[1]) // 2, len(members)))
        if sets:
            by_set = {s.stem: got[(k, "fixed"), s.stem] for s in sets}
            every = np.concatenate(list(by_set.values()))
            found |= {f"fixed_{n}": v for n, v in _measures(every, np.arange(len(every))).items()}
            whose = np.concatenate([[s.split("-")[1]] * len(x) for s, x in by_set.items()])
            for name in sorted(set(whose)):
                on = whose == name
                found[f"fixed_judge_{name}"] = measure.ratio(_judged(every, "sq") * on, _judged(every, "n") * on)
                found[f"fixed_guess_turn_{name}"] = measure.ratio(_column(every, "turn_hit") * on, _column(every, "turn_n") * on)
        if ((k, "finished"), 0) in got:
            e = got[(k, "finished"), 0]
            found["judge_error"] = measure.ratio(e, np.ones(len(e)))
        if ((k, "bot"), 0) in got:
            x = got[(k, "bot"), 0].reshape(-1, 2).mean(1)
            found["maxdamage"] = measure.ratio(x, np.ones(len(x)))
        result[k] = {"games": rows.shape[0] * rows.shape[1], "file": files[k], "weights_sha256": _sha(files[k]), "run": runs[k.split("/")[0]],
                     "members": {m: {"score": float(points[:, i].mean()), "expected": float(rating.expected(r, [fixed_at[i]])[0])} for i, m in enumerate(members)},
                     **{n: _ranged(*v) for n, v in found.items()}}
        units[k] = {n: v[1] for n, v in found.items()}
    if between and len(finals) > 1:
        cells = {ab: _joined(got, ab)[:, 0] for ab in rivals}
        s = rating.strengths({ab: (float(x.sum()), len(x)) for ab, x in cells.items()}, finals[0], 0.0)
        for k in finals:                            # (its games were half with other finals: no range of its own)
            result[k]["between"] = s[k] - float(np.mean(list(s.values())))
    (out / "scores.json").write_text(json.dumps(result, indent=1) + "\n")
    with open(out / "units.npz", "wb") as f:
        np.savez_compressed(f, **{f"{k}|{n}": z for k, of in units.items() for n, z in of.items()})
    (out / "scores.md").write_text(table(result))
    return json.loads((out / "scores.json").read_text())


SHOWN = (("rating", "Rating", 1, 0), ("guess_turn", "Guess, turn %", 100, 1), ("guess_mon", "Guess, each Pokémon %", 100, 1), ("guess_excess", "Guess, loss above a perfect reader", 1, 3),
         ("fixed_guess_turn", "Fixed: guess, turn %", 100, 1), ("fixed_guess_mon", "Fixed: guess, each Pokémon %", 100, 1), ("fixed_guess_loss", "Fixed: guess loss", 1, 3),
         ("fixed_judge", "Fixed: judge's miss", 1, 4), ("judge_error", "Judge error without luck", 1, 4), ("judge_less_reference", "Judge's miss less the reference's", 1, 4),
         ("said_less_won", "Said less won, points", 100, 1), ("maxdamage", "Wins against max-damage %", 100, 0))


def table(result: dict) -> str:
    shown = [s for s in SHOWN if any(s[0] in r for r in result.values())]
    line = lambda cells: "| " + " | ".join(cells) + " |"                                                     # noqa: E731
    out = ["Brackets: 95% range each way, from luck in the games only.", "", line(["Model", *(s[1] for s in shown), "Against each other"]), line(["---"] * (len(shown) + 2))]
    for k, r in sorted(result.items(), key=lambda kr: -kr[1]["rating"]["value"]):
        cell = lambda n, by, d: f"{by * r[n]['value']:.{d}f} ({by * (r[n]['high'] - r[n]['value']):.{d}f})" if n in r else ""  # noqa: E731, B023
        out.append(line([k, *(cell(n, by, d) for n, _, by, d in shown), f"{r['between']:+.0f}" if "between" in r else ""]))
    names = list(next(iter(result.values()))["members"])
    out += ["", "Wins against each member, % (what the rating expects)", "", line(["Model", *names]), line(["---"] * (len(names) + 1))]
    for k, r in result.items():
        out.append(line([k, *(f"{100 * r['members'][m]['score']:.1f} ({100 * r['members'][m]['expected']:.1f})" for m in names)]))
    return "\n".join(out) + "\n"


def compare(out, plus: list[str], minus: list[str]) -> dict:
    """{measure: {"difference", "games": its 95% range each way from luck in the games, "runs": the same from how far the models of each side lie
    apart (needs two on each side), which holds luck in training too}}"""
    result = json.loads((Path(out) / "scores.json").read_text())
    found = {}
    with np.load(Path(out) / "units.npz") as units:
        for n in [n for n, v in result[plus[0]].items() if isinstance(v, dict) and "low" in v]:
            if any(n not in result[k] for k in (*plus, *minus)):
                continue
            side = lambda names: np.array([result[k][n]["value"] for k in names])                             # noqa: E731, B023
            z = sum(units[f"{k}|{n}"] / len(plus) for k in plus) - sum(units[f"{k}|{n}"] / len(minus) for k in minus)
            a, b = side(plus), side(minus)
            spread = Z * np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b)) if min(len(a), len(b)) > 1 else None
            found[n] = {"difference": float(a.mean() - b.mean()), "games": Z * float(np.sqrt((z ** 2).sum())), "runs": spread and float(spread)}
    return found
