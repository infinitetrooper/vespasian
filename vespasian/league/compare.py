"""Two stored versions against each other, each with or without a look-ahead (docs/think-ahead-plan.md, LA4).

    python -m vespasian.league.compare --a FILE --b FILE --pairs N --seed S --out DIR
        [--settings-a models/md-v2.json] [--settings-b ...] [--rules open|closed]
        [--look-ahead-a depth=1,my_width=6,...] [--look-ahead-b ...] [--teams full|top25|pack|pack:PATH] [--in-flight N]

    --a, --b           version files (vespasian.league.versions), of any size; --b may also be random or maxdamage. The same
                       file on both sides is the usual question: does looking ahead make this model stronger?
    --settings-*       the model settings file of a side: its inputs (spread odds, set odds, how it plays closed sheets) and
                       its look_ahead.play. Both sides need one, or neither: then both have version 1's inputs
    --rules            the sheets of every game (default open)
    --look-ahead-*     settings of look_ahead.play (docs/think-ahead-plan.md 4.1) as key=value,..., laid over those of the settings
                       file; depth=0 switches it off. Without either: depth 0
    --teams            full and top25: version 1's generator; pack:PATH: a team pack; pack: the pack of --settings-a with its
                       own shares
    --pairs, --seed    N team-swapped pairs (2 N games) of the league's schedule for the seed; trimmed sampling
    --in-flight        games at once (default 32)

The model runs on the Mac's GPU when there is one, else on the CPU. While it runs, a line every 30 s; at the end:

    DIR/result.json    the settings, each side's depth and inputs, the sheets, the score with its interval, the counts of the look-ahead, the one-pass report (5.12)
    DIR/games.jsonl    a line per game as it ends: index, pair, score of A, seeds, seats, result, replay record
    DIR/looks.jsonl    a line per look-ahead: candidates, tables, the policy made from them, the move, why there was none

    score(results) -> {"pairs", "games", "score", "low", "high"}    results: {game index: A's score}, games 2 k and 2 k + 1 a
        pair; only whole pairs count. The interval is mean +- 1.96 standard errors of the pairs' means.
    parse_look(text, model=None) -> look_ahead.play block or None      model: a model settings object to lay it over
    compare(a, b, *, ...) -> result.json's content
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

EVERY_S = 30.0


def parse_look(text: str | None, model: dict | None = None) -> dict | None:
    from vespasian.lookahead import settings

    block: dict = {}
    for part in filter(None, (text or "").split(",")):
        key, eq, value = (x.strip() for x in part.partition("="))
        if not eq or key in block:
            raise ValueError(f"look-ahead settings are key=value,... with each key once, got {part!r}")
        try:
            block[key] = json.loads(value)              # a number
        except ValueError:
            block[key] = value
    own = ((model or {}).get("look_ahead") or {}).get("play") or {}
    return settings.play({"play": {**own, **block}})    # SettingsError names a wrong key or value


def _load(path, settings: dict | None) -> tuple:
    """(the model, its meta, its input profile or None)"""
    from vespasian.league import benchmark, versions

    if settings is None:
        return *versions.load_version(path), None
    model, seat = benchmark._seat(path, settings)       # refuses a model that these settings did not make
    return model, seat, seat["profile"]


def score(results: dict) -> dict:
    pairs = [(results[i] + results[i + 1]) / 2 for i in sorted(results) if i % 2 == 0 and i + 1 in results]
    n = len(pairs)
    out = {"pairs": n, "games": 2 * n, "score": sum(pairs) / n if n else None, "low": None, "high": None}
    if n > 1:
        half = 1.96 * math.sqrt(sum((x - out["score"]) ** 2 for x in pairs) / (n - 1) / n)
        out.update(low=out["score"] - half, high=out["score"] + half)
    return out


def _text(s: dict) -> str:
    if s["score"] is None:
        return "no pair finished yet"
    ci = "" if s["low"] is None else f" (95% interval {100 * s['low']:.1f} to {100 * s['high']:.1f})"
    return f"A scores {100 * s['score']:.1f}%{ci} over {s['pairs']} pairs"


class _Lines:
    """A list that only goes to a file, one JSON line an entry."""

    def __init__(self, path: Path):
        self.f = open(path, "w")
        self.n = 0

    def append(self, row: dict) -> None:
        self.f.write(json.dumps(row, separators=(",", ":")) + "\n")
        self.f.flush()
        self.n += 1


def compare(a, b, *, look_a: dict | None = None, look_b: dict | None = None, pairs: int, seed: int, out, teams: str = "full",
            in_flight: int = 32, rules: str = "open", settings_a: dict | None = None, settings_b: dict | None = None,
            say=print) -> dict:
    from vespasian.league import play, schedule

    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out} is not empty")
    bot = str(b) if str(b) in play.BOTS else None
    if (settings_a is None) != (settings_b is None) and not bot:
        raise ValueError("give a settings file for both sides or for neither: each side plays with its own inputs")
    if bot and settings_b is not None:
        raise ValueError(f"side B is the bot {bot}: it has no settings file")
    pool = teams
    if teams == "pack":
        if settings_a is None or settings_a["teams"]["source"] != "pack":
            raise ValueError("--teams pack is the pack of --settings-a, and it names none")
        pool = play.pack_pool(settings_a["teams"], settings_a["odds"])
    model_a, meta_a, profile_a = _load(a, settings_a)
    if bot:
        model_b, meta_b, profile_b = bot, None, None
    elif Path(b).resolve() == Path(a).resolve() and settings_b == settings_a:
        model_b, meta_b, profile_b = model_a, meta_a, profile_a
    else:
        model_b, meta_b, profile_b = _load(b, settings_b)
    if profile_a and profile_b and profile_a["name"] == profile_b["name"] and profile_a != profile_b:
        raise ValueError(f"both sides' inputs are called {profile_a['name']}, but they are not the same")
    inputs = None if profile_a is None else {"A": profile_a} if bot else {"A": profile_a, "B": profile_b}
    out.mkdir(parents=True, exist_ok=True)
    sched = schedule.schedule(seed, "final", 0, pairs)
    games, looks = _Lines(out / "games.jsonl"), _Lines(out / "looks.jsonl")
    done: dict = {}
    t0 = time.monotonic()

    def on_result(i: int, r: dict) -> None:
        done[i] = r["score"]
        games.append({"index": i, "pair": sched[i]["pair"], **r})

    def progress(n: int, of: int) -> None:
        say(f"{n} of {of} games, {time.monotonic() - t0:.0f} s: {_text(score(done))}; {looks.n} look-aheads")
    r = play.play_games(model_a, model_b, sched, max_in_flight=in_flight, pool=pool, record=True, log_dir=out / "workers",
                        rules=rules, inputs=inputs,
                        look_ahead={"A": look_a, "B": look_b}, keep=looks, on_result=on_result, progress=progress,
                        progress_every_s=EVERY_S)
    look = r.get("look_ahead")

    def side(label: str, path, meta, cfg, settings, profile) -> dict:
        return {"file": str(path), "weights_sha256": meta and meta["weights_sha256"], "model_config": meta and meta["model_config"],
                "settings": settings and settings["name"], "inputs": profile, "depth": r["depth"][label], "look_ahead": cfg}
    res = {"a": side("A", a, meta_a, look_a, settings_a, profile_a), "b": side("B", b, meta_b, look_b, settings_b, profile_b),
           "rules": rules, "seed": seed, "teams": teams, "in_flight": in_flight,
           "schedule": schedule.fingerprint(sched), **score(done), "look_ahead": look,
           **{k: r[k] for k in ("seconds", "device", "decisions", "one_pass_share", "onepass", "replays", "tainted", "bridge")},
           "looked_per_s": look and look["looked"] / r["seconds"]}
    (out / "result.json").write_text(json.dumps(res, indent=1) + "\n")
    say(f"{_text(res)}; {rules} sheets, look-ahead depth {r['depth']['A']} against {r['depth']['B']}")
    if look:
        skipped = ", ".join(f"{k} {n}" for k, n in sorted(look["skipped"].items())) or "none"
        say(f"{look['looked']} of {look['decisions']} turn decisions looked ahead; not looked ahead: {skipped}")
        if look["looked"]:
            say(f"{look['ms_mean']:.0f} ms mean, {look['ms_p90']:.0f} ms at the 90th percentile per look-ahead with {in_flight} "
                f"games at once; {res['looked_per_s']:.1f} look-aheads a second")
    say(f"{r['seconds']:.0f} s on {r['device']}, {r['replays']} games replayed; one-pass check "
        f"{'passed' if r['onepass']['passed'] else 'FAILED'}; {out / 'result.json'}")
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.league.compare", description=__doc__.splitlines()[0])
    ap.add_argument("--a", required=True, help="version file of side A")
    ap.add_argument("--b", required=True, help="version file of side B, or random or maxdamage")
    ap.add_argument("--settings-a", metavar="FILE", help="model settings file of side A, for example models/md-v2.json")
    ap.add_argument("--settings-b", metavar="FILE")
    ap.add_argument("--rules", choices=("open", "closed"), default="open", help="the sheets of every game")
    ap.add_argument("--look-ahead-a", default="", metavar="KEY=VALUE,...", help="for example depth=1,my_width=6")
    ap.add_argument("--look-ahead-b", default="", metavar="KEY=VALUE,...")
    ap.add_argument("--pairs", type=int, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--teams", default="full", help="full, top25, pack:PATH or pack (that of --settings-a)")
    ap.add_argument("--in-flight", type=int, default=32)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        from vespasian import models

        own = [None if f is None else models.load(f) for f in (a.settings_a, a.settings_b)]
        looks = parse_look(a.look_ahead_a, own[0]), parse_look(a.look_ahead_b, own[1])
        r = compare(a.a, a.b, look_a=looks[0], look_b=looks[1], pairs=a.pairs, seed=a.seed, out=a.out, teams=a.teams,
                    in_flight=a.in_flight, rules=a.rules, settings_a=own[0], settings_b=own[1], say=lambda s: print(s, flush=True))
    except (ValueError, OSError) as e:                  # settings, files (VersionMismatch is a ValueError)
        ap.error(str(e))
    return 0 if r["onepass"]["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
