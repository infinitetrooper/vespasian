"""Two stored versions against each other, each with or without a look-ahead (docs/think-ahead-plan.md, LA4).

    python -m vespasian.league.compare --a FILE --b FILE --pairs N --seed S --out DIR
        [--look-ahead-a depth=1,my_width=6,...] [--look-ahead-b ...] [--teams full|top25|pack:PATH] [--in-flight N]

    --a, --b           version files (vespasian.league.versions), of any size; --b may also be random or maxdamage. The same
                       file on both sides is the usual question: does looking ahead make this model stronger?
    --look-ahead-*     settings of look_ahead.play (docs/think-ahead-plan.md 4.1) as key=value,...; left out: depth 0
    --pairs, --seed    N team-swapped pairs (2 N games) of the league's schedule for the seed; open sheets, trimmed sampling
    --in-flight        games at once (default 32)

The model runs on the Mac's GPU when there is one, else on the CPU. While it runs, a line every 30 s; at the end:

    DIR/result.json    the settings, the score with its interval, the counts of the look-ahead, the one-pass report (5.12)
    DIR/games.jsonl    a line per game as it ends: index, pair, score of A, seeds, seats, result, replay record
    DIR/looks.jsonl    a line per look-ahead: candidates, tables, the policy made from them, the move, why there was none

    score(results) -> {"pairs", "games", "score", "low", "high"}    results: {game index: A's score}, games 2 k and 2 k + 1 a
        pair; only whole pairs count. The interval is mean +- 1.96 standard errors of the pairs' means.
    parse_look(text) -> look_ahead.play block or None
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


def parse_look(text: str | None) -> dict | None:
    from vespasian.lookahead import settings

    block = {}
    for part in filter(None, (text or "").split(",")):
        key, eq, value = (x.strip() for x in part.partition("="))
        if not eq or key in block:
            raise ValueError(f"look-ahead settings are key=value,... with each key once, got {part!r}")
        try:
            block[key] = json.loads(value)              # a number
        except ValueError:
            block[key] = value
    return settings.play({"play": block})               # SettingsError names a wrong key or value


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
            in_flight: int = 32, say=print) -> dict:
    from vespasian.league import play, schedule, versions

    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out} is not empty")
    out.mkdir(parents=True, exist_ok=True)
    bot = str(b) if str(b) in play.BOTS else None
    model_a, meta_a = versions.load_version(a)
    if bot:
        model_b, meta_b = bot, None
    elif Path(b).resolve() == Path(a).resolve():
        model_b, meta_b = model_a, meta_a
    else:
        model_b, meta_b = versions.load_version(b)
    sched = schedule.schedule(seed, "final", 0, pairs)
    games, looks = _Lines(out / "games.jsonl"), _Lines(out / "looks.jsonl")
    done: dict = {}
    t0 = time.monotonic()

    def on_result(i: int, r: dict) -> None:
        done[i] = r["score"]
        games.append({"index": i, "pair": sched[i]["pair"], **r})

    def progress(n: int, of: int) -> None:
        say(f"{n} of {of} games, {time.monotonic() - t0:.0f} s: {_text(score(done))}; {looks.n} look-aheads")
    r = play.play_games(model_a, model_b, sched, max_in_flight=in_flight, pool=teams, record=True, log_dir=out / "workers",
                        look_ahead={"A": look_a, "B": look_b}, keep=looks, on_result=on_result, progress=progress,
                        progress_every_s=EVERY_S)
    look = r.get("look_ahead")
    side = lambda path, meta, cfg: {"file": str(path), "weights_sha256": meta and meta["weights_sha256"],  # noqa: E731
                                    "model_config": meta and meta["model_config"], "look_ahead": cfg}
    res = {"a": side(a, meta_a, look_a), "b": side(b, meta_b, look_b), "seed": seed, "teams": teams, "in_flight": in_flight,
           "schedule": schedule.fingerprint(sched), **score(done), "look_ahead": look,
           **{k: r[k] for k in ("seconds", "device", "decisions", "one_pass_share", "onepass", "replays", "tainted", "bridge")},
           "looked_per_s": look and look["looked"] / r["seconds"]}
    (out / "result.json").write_text(json.dumps(res, indent=1) + "\n")
    say(_text(res))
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
    ap.add_argument("--look-ahead-a", default="", metavar="KEY=VALUE,...", help="for example depth=1,my_width=6")
    ap.add_argument("--look-ahead-b", default="", metavar="KEY=VALUE,...")
    ap.add_argument("--pairs", type=int, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--teams", default="full", help="full, top25 or pack:PATH")
    ap.add_argument("--in-flight", type=int, default=32)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        looks = parse_look(a.look_ahead_a), parse_look(a.look_ahead_b)
        r = compare(a.a, a.b, look_a=looks[0], look_b=looks[1], pairs=a.pairs, seed=a.seed, out=a.out, teams=a.teams,
                    in_flight=a.in_flight, say=lambda s: print(s, flush=True))
    except (ValueError, OSError) as e:                  # settings, files (VersionMismatch is a ValueError)
        ap.error(str(e))
    return 0 if r["onepass"]["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
