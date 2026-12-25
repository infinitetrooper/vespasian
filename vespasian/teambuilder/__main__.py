"""python -m vespasian.teambuilder <command> (docs/team-builder-plan.md, 3.6)

    universe   write the legal list (universe.json)
    screen     a quick look at a million random teams and more -> DIR/top.jsonl, for search --start
    search     make, rate and improve teams -> DIR/gen-*
    finalists  the final round robin and the top teams -> DIR/final
    games      real games between the top teams -> DIR/games
    calibrate  the preview estimate against real games -> DIR/calibration.json and calibration.md
    tournament simulated tournaments between the top teams -> DIR/tournament
    report     DIR/report.md, report.json and the teams in Showdown's export format
    all        search, finalists, games, tournament and report, in this order
    verify     the cloud checks -> runs/teambuilder/verify.json; exit 0 only if all pass
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from vespasian.teambuilder.team import LEVELS

JUDGE_HELP = "a version file, golden, fresh:<seed> or synthetic:<seed>"
SEARCH_SIZES = ("survivors", "children", "immigrants", "opponents", "refresh", "panel", "generations", "shuffles", "trialled",
                "trial")

SCREEN_SIZES = ("teams", "guessed", "guess_ratio", "batch", "bank", "panel_from", "panel")


def ids(text: str) -> list[str]:
    return [x for x in text.split(",") if x]


def search_options(p) -> None:
    p.add_argument("--judge", required=True, help=JUDGE_HELP)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--resume", action="store_true", help="go on from the last finished generation")
    p.add_argument("--matchups", choices=("preview", "games"), default="preview",
                   help="rate teams by the preview estimate, or by real games when that fails its calibration")
    p.add_argument("--dedup", choices=LEVELS, default=None, help="what counts as the same team (default stats)")
    p.add_argument("--pool", choices=("all", "judge"), default=None, help="which Pokemon to use (default all)")
    p.add_argument("--uncounted", action="store_true",
                   help="also use what the calculator can't work out, such as Illusion (see the guide)")
    p.add_argument("--judge-pool", default=None, help="which Pokemon the judge trained on: default, all or a file")
    for name in SEARCH_SIZES:
        p.add_argument(f"--{name}", type=int, default=None)
    p.add_argument("--per-six", type=int, default=None, help="at most this many survivors with the same six (default any)")
    p.add_argument("--start", type=ids, default=None, help="start from these files of teams or run folders, comma-separated")
    p.add_argument("--part", default="0/1", help="with --start: k/n takes every n-th team from the k-th on")
    p.add_argument("--slow", action="store_true", help="judge every matchup from scratch, without fast.py")


def finalist_options(p, shuffles: str) -> None:
    p.add_argument("--finalists", type=int, default=None, help="default 300, or 150 with --matchups games")
    p.add_argument("--top", type=int, default=100)
    p.add_argument(shuffles, dest="final_shuffles", type=int, default=1)


def game_options(p) -> None:
    p.add_argument("--games-per-pair", type=int, default=8)
    p.add_argument("--top-up", type=int, default=24, help="more games for each team's 3 worst matchups")
    p.add_argument("--prior", choices=("auto", "preview", "flat"), default="auto",
                   help="what a few games are pulled towards: the preview estimate or 0.5 (default: by calibration)")


def tournament_options(p) -> None:
    p.add_argument("--n", type=int, default=10_000, help="how many tournaments")
    p.add_argument("--field-size", type=int, default=512)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m vespasian.teambuilder", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("universe", help="write the legal list")
    u.add_argument("--out", default="runs/teambuilder/universe.json")

    def of_run(name, help):
        p = sub.add_parser(name, help=help)
        p.add_argument("--run", required=True, help="the run's folder")
        return p

    s = of_run("screen", "a quick look at very many random teams")
    s.add_argument("--judge", required=True, help=JUDGE_HELP)
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--resume", action="store_true", help="go on from the last finished batch")
    s.add_argument("--pool", choices=("all", "judge"), default="all", help="which Pokemon to use (default all)")
    s.add_argument("--uncounted", action="store_true",
                   help="also use what the calculator can't work out, such as Illusion (see the guide)")
    for name in SCREEN_SIZES:
        s.add_argument(f"--{name.replace('_', '-')}", type=int, default=None)
    search_options(of_run("search", "make, rate and improve teams"))
    f = of_run("finalists", "the final round robin and the top teams")
    finalist_options(f, "--shuffles")
    f.add_argument("--dedup", choices=LEVELS, default=None, help="default: the search's level")
    game_options(of_run("games", "real games between the top teams"))
    t = of_run("tournament", "simulated tournaments between the top teams")
    t.add_argument("--source", choices=("games", "preview", "both"), default="both")
    tournament_options(t)
    of_run("report", "the report and the teams to import")
    a = of_run("all", "search, finalists, games, tournament and report")
    search_options(a)
    finalist_options(a, "--final-shuffles")
    game_options(a)
    tournament_options(a)
    a.set_defaults(source="both")

    c = sub.add_parser("calibrate", help="measure the preview estimate against real games")
    c.add_argument("--judge", required=True, help=JUDGE_HELP)
    c.add_argument("--out", required=True, help="a folder; use the run's folder, so that its report can read it")
    c.add_argument("--teams", type=int, default=40)
    c.add_argument("--games", type=int, default=10, help="real games per pair of teams")
    c.add_argument("--strata", type=ids, default=["random", "pool"], help="random, pool or both")
    c.add_argument("--finalists-of", default=None, help="also measure on the top teams of this run")
    c.add_argument("--shuffle-spread", action="store_true", help="also measure how much the order of a team matters")
    c.add_argument("--judge-pool", default="default", help="which Pokemon the judge trained on: default, all or a file")
    c.add_argument("--seed", type=int, default=1)
    v = sub.add_parser("verify", help="run the checks")
    v.add_argument("--list", action="store_true", help="print the checks and stop")
    v.add_argument("--only", type=ids, default=None, help="comma-separated check ids")
    v.add_argument("--fast", action="store_true", help="small sizes: a smoke test, never a formal result")
    v.add_argument("--judge", default=None, help="use this judge in C11, C12, C13 and C17: " + JUDGE_HELP)
    return ap


@contextmanager
def tools(spec: str, settings, stage: str = "search"):
    """(universe, matchup provider, validator, NodePool or None) for the judge named by `spec` and a search's Settings."""
    import tempfile

    from vespasian.teambuilder import universe as un
    from vespasian.teambuilder.fast import FastPreview
    from vespasian.teambuilder.generate import accept_all
    from vespasian.teambuilder.judge import load_judge, synthetic_universe
    from vespasian.teambuilder.matchups import GameMatchups, PreviewMatchups, SyntheticMatchups
    from vespasian.teambuilder.nodeproc import NodePool
    if spec.startswith("synthetic:"):
        universe = synthetic_universe(int(spec.split(":", 1)[1]))
        judge = load_judge(spec, universe)
        yield universe, (GameMatchups(judge, games_per_pair=settings.games_per_pair, stage=stage)
                         if settings.matchups == "games" else SyntheticMatchups(judge)), accept_all, None
        return
    judge = load_judge(spec)
    with tempfile.TemporaryDirectory() as d:
        universe = un.load(un.build(Path(d) / "universe.json"), settings.judge_pool, counted=not settings.uncounted)
    with NodePool() as pool:
        yield universe, (GameMatchups(judge, games_per_pair=settings.games_per_pair, stage=stage)
                         if settings.matchups == "games" else FastPreview(judge, pool, exact=stage == "final")
                         if settings.fast and settings.shuffles == 1 else
                         PreviewMatchups(judge, pool, shuffles=settings.shuffles)
                         ), pool.validate, pool


@contextmanager
def run_tools(run, shuffles: int = 1):
    """tools() for the steps after the search, with the judge and the settings the run was made with."""
    from vespasian.teambuilder.evolve import Settings
    config = json.loads((Path(run) / "config.json").read_text())
    settings = Settings(**{**config["settings"], "shuffles": shuffles})
    with tools(config["judge"]["spec"], settings, "final") as made:
        now, then = (d.get("weights_sha256") for d in (made[1].judge.describe(), config["judge"]))
        if now != then:
            raise ValueError(f"{config['judge']['spec']} is not the file this run was made with: weights {now}, not {then}")
        yield settings, *made


def run_screen(a) -> None:
    from vespasian.teambuilder.evolve import Settings
    from vespasian.teambuilder.screen import Sizes, screen
    sizes = Sizes(**{k: getattr(a, k) for k in SCREEN_SIZES if getattr(a, k) is not None})
    with tools(a.judge, Settings(pool=a.pool, fast=True, uncounted=a.uncounted)) as (universe, provider, validate, _):
        print(screen(a.run, universe, provider, validate, sizes, a.seed, pool=a.pool, resume=a.resume))


def run_search(a) -> None:
    from vespasian.teambuilder.evolve import Settings, search, start_teams
    k, n = map(int, a.part.split("/"))
    start = None if a.start is None else start_teams(a.start, (k, n))
    settings = Settings.for_mode(a.matchups, dedup=a.dedup, pool=a.pool, judge_pool=a.judge_pool,
                                 per_six=a.per_six, uncounted=a.uncounted, **({"fast": True, "share": 24} if a.matchups == "preview" and not a.slow else {}),
                                 **{k: getattr(a, k) for k in SEARCH_SIZES})
    with tools(a.judge, settings) as (universe, provider, validate, _):
        search(a.run, universe, provider, settings, a.seed, validate, resume=a.resume, start=start)


def run_finalists(a) -> None:
    from vespasian.teambuilder.finalists import finalists
    with run_tools(a.run, a.final_shuffles) as (settings, universe, provider, validate, _):
        count = a.finalists or (300 if settings.matchups == "preview" else 150)
        rows = finalists(a.run, universe, provider, validate, count=count, top=a.top, level=a.dedup)
    print(f"{len(rows)} teams -> {Path(a.run) / 'final' / 'top.jsonl'}")


def run_games(a) -> None:
    from vespasian.teambuilder.games import real_games
    with run_tools(a.run) as (_, _, provider, validate, _):
        print(real_games(a.run, provider.judge, validate, per_pair=a.games_per_pair, top_up=a.top_up, prior=a.prior))


def run_tournament(a) -> None:
    from vespasian.teambuilder.report import tournaments
    print(tournaments(a.run, a.source, a.n, a.field_size))


def run_report(a) -> None:
    from vespasian.teambuilder.report import report
    with run_tools(a.run) as (_, universe, _, validate, pool):
        print(report(a.run, universe, validate, pool))


def run_calibrate(a) -> None:
    from vespasian.teambuilder.calibrate import calibrate
    from vespasian.teambuilder.evolve import Settings
    with tools(a.judge, Settings(judge_pool=a.judge_pool)) as (universe, provider, validate, _):
        calibrate(provider.judge, provider, universe, validate, a.out, teams=a.teams, games=a.games, strata=a.strata,
                  finalists_of=a.finalists_of, seed=a.seed, shuffle_spread=a.shuffle_spread)
    print((Path(a.out) / "calibration.md").read_text())


STEPS = {"screen": run_screen, "search": run_search, "finalists": run_finalists, "games": run_games, "tournament": run_tournament}


def run_step(name: str, a) -> None:
    """One step of a run, with its time kept for the report (a resumed search adds up)."""
    from vespasian.teambuilder.evolve import write
    t0 = time.monotonic()
    STEPS[name](a)
    file = Path(a.run) / "timings.json"
    times = json.loads(file.read_text()) if file.exists() else {}
    before = times.get(name, 0) if name in ("screen", "search") and a.resume else 0
    write(file, json.dumps({**times, name: round(before + time.monotonic() - t0, 1)}) + "\n")


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    try:
        return command(a)
    except (ValueError, FileNotFoundError) as e:
        print(f"{a.cmd}: {e}", file=sys.stderr)
        return 2


def command(a) -> int:
    if a.cmd in STEPS:
        run_step(a.cmd, a)
    elif a.cmd == "report":
        run_report(a)
    elif a.cmd == "all":
        for name in ("search", "finalists", "games", "tournament"):
            run_step(name, a)
        run_report(a)
    elif a.cmd == "calibrate":
        run_calibrate(a)
    elif a.cmd == "universe":
        from vespasian.teambuilder.universe import build, load
        print(json.dumps({"out": a.out, "sha256": load(build(a.out)).sha256}))
    elif a.cmd == "verify":
        from vespasian.teambuilder import verify
        if a.list:
            print("\n".join(verify.list_checks()))
        else:
            return verify.run(a.only, a.fast, judge=a.judge)[1]
    return 0


if __name__ == "__main__":
    sys.exit(main())
