"""python -m vespasian.teambuilder <command> (docs/team-builder-plan.md, 3.6)

    universe   write the legal list (universe.json)
    search     make, rate and improve teams -> DIR/gen-*
    finalists  the final round robin and the top teams -> DIR/final
    games      real games between the top teams -> DIR/games
    calibrate  the preview estimate against real games -> DIR/calibration.json and calibration.md
    tournament simulated tournaments between the top teams -> DIR/tournament
    report     DIR/report.md, report.json and the teams in Showdown's export format
    all        search, finalists, games, tournament and report, in this order
    pack       the last generation, mutations of it and random teams as one checked file -> OUT/pack.json.gz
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
SEARCH_SIZES = ("survivors", "children", "immigrants", "opponents", "refresh", "panel", "generations", "shuffles",
                "niche_keep", "niche_children")

SIZE_HELP = {"niche_keep": "each form's best teams that stay beside the global best (default 0: no niches)",
             "niche_children": "children a generation for each form, made from those teams (default 0)"}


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
    p.add_argument("--judge-pool", default=None, help="which Pokemon the judge trained on: default, all or a file")
    for name in SEARCH_SIZES:
        p.add_argument(f"--{name.replace('_', '-')}", type=int, default=None, help=SIZE_HELP.get(name))


def finalist_options(p, shuffles: str) -> None:
    p.add_argument("--finalists", type=int, default=None, help="default 300, or 150 with --matchups games")
    p.add_argument("--top", type=int, default=100)
    p.add_argument(shuffles, dest="final_shuffles", type=int, default=4)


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

    k = of_run("pack", "the team pack for training")
    k.add_argument("--out", required=True, help="the pack's folder; its name is the pack's name")
    k.add_argument("--top", type=int, default=2000, help="how many of the best teams, beside each form's best")
    k.add_argument("--coverage", type=int, default=8, help="each form's best teams (never fewer than 2)")
    k.add_argument("--mutants", type=int, default=16000)
    k.add_argument("--legal", type=int, default=8000, help="random legal teams")
    k.add_argument("--heldout-share", type=float, default=0.1, help="one in a whole number")
    k.add_argument("--seed", type=int, default=1)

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
        universe = un.load(un.build(Path(d) / "universe.json"), settings.judge_pool)
    with NodePool() as pool:
        yield universe, (GameMatchups(judge, games_per_pair=settings.games_per_pair, stage=stage)
                         if settings.matchups == "games" else PreviewMatchups(judge, pool, shuffles=settings.shuffles)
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


def run_search(a) -> None:
    from vespasian.teambuilder.evolve import Settings, search
    settings = Settings.for_mode(a.matchups, dedup=a.dedup, pool=a.pool, judge_pool=a.judge_pool,
                                 **{k: getattr(a, k) for k in SEARCH_SIZES})
    with tools(a.judge, settings) as (universe, provider, validate, _):
        search(a.run, universe, provider, settings, a.seed, validate, resume=a.resume)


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


def run_pack(a) -> int:
    import tempfile

    from vespasian.teambuilder import pack as pk
    from vespasian.teambuilder import universe as un
    from vespasian.teambuilder.nodeproc import NodePool
    file = Path(a.run) / "universe.json"
    universe = un.load(file)
    with tempfile.TemporaryDirectory() as d:
        now = un.load(un.build(Path(d) / "universe.json")).sha256
    if universe.sha256 != now:
        raise ValueError(f"{file} is not today's legal list ({now}): made-up, or from another Showdown")
    with NodePool() as pool:
        made = pk.build(a.run, universe, pool.validate, top=a.top, coverage=a.coverage, mutants=a.mutants, legal=a.legal,
                        heldout_share=a.heldout_share, seed=a.seed, name=Path(a.out).resolve().name)
        problems = pk.check(made, universe, pool.import_texts)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        print(f"pack: {len(problems)} problems; nothing was written", file=sys.stderr)
        return 1
    out = pk.write(made, a.out, file)
    print(json.dumps({"out": str(out), "sha256": pk.sha256_of(out), "bytes": out.stat().st_size, "counts": made["counts"]}))
    return 0


STEPS = {"search": run_search, "finalists": run_finalists, "games": run_games, "tournament": run_tournament}


def run_step(name: str, a) -> None:
    """One step of a run, with its time kept for the report (a resumed search adds up)."""
    from vespasian.teambuilder.evolve import write
    t0 = time.monotonic()
    STEPS[name](a)
    file = Path(a.run) / "timings.json"
    times = json.loads(file.read_text()) if file.exists() else {}
    before = times.get(name, 0) if name == "search" and a.resume else 0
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
        for name in STEPS:
            run_step(name, a)
        run_report(a)
    elif a.cmd == "pack":
        return run_pack(a)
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
