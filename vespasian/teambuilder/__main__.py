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
    pack       the last generation, mutations of it and random teams as one checked file -> OUT/pack.json.gz
               --teams FILE in place of --run: the teams of a JSONL file, which no judge rated (pack.build_import)
    verify     the cloud checks -> runs/teambuilder/verify.json; exit 0 only if all pass

search, all, pack and calibrate take --settings models/<name>.json: the values of its `builder` block, and the judge's own
inputs from the settings of the model that `builder.judge` names. A flag beside it wins, for a trial; a pack made that way
is not the one the settings describe, and a real run refuses it.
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
                "trial", "per_six", "niche_keep", "niche_children", "niche_screen", "niche_pass", "six_keep")
PACK_SIZES = ("top", "coverage", "mutants", "legal", "heldout_share", "form_cap")
PACK_DEFAULTS = {"mutants": 16000, "legal": 8000, "heldout_share": 0.1}        # top and coverage: what the search kept

SIZE_HELP = {"niche_keep": "each form's best teams that stay beside the global best (default 0: no niches)",
             "niche_children": "children a generation for each form, made from those teams (default 0)",
             "niche_screen": "opponents a form's children meet before the best are chosen (default 0: no choice)",
             "niche_pass": "how many of a form's children are rated after that",
             "per_six": "the same as --six-keep",
             "six_keep": "at most this many of the global best with the same six Pokemon (default 0: no limit)"}

SCREEN_SIZES = ("teams", "guessed", "guess_ratio", "batch", "bank", "panel_from", "panel")


def ids(text: str) -> list[str]:
    return [x for x in text.split(",") if x]


def judge_options(p, required: bool = True) -> None:
    p.add_argument("--judge", required=required, default=None, help=JUDGE_HELP)
    p.add_argument("--judge-settings", metavar="FILE", default=None,
                   help="the judge model's own settings file, for its inputs (default: the one --settings names; else V1's inputs)")
    p.add_argument("--judge-sheets", choices=("open", "closed"), default=None, help="the sheets it judges with (default open)")


def search_options(p) -> None:
    judge_options(p)
    p.add_argument("--settings", metavar="FILE", default=None, help="a model's settings file: take the values of its builder block")
    p.add_argument("--seed", type=int, default=None, help="default 1")
    p.add_argument("--resume", action="store_true", help="go on from the last finished generation")
    p.add_argument("--matchups", choices=("preview", "games"), default=None,
                   help="rate teams by the preview estimate, or by real games when that fails its calibration")
    p.add_argument("--dedup", choices=LEVELS, default=None, help="what counts as the same team (default stats)")
    p.add_argument("--pool", choices=("all", "judge"), default=None, help="which Pokemon to use (default all)")
    p.add_argument("--uncounted", action="store_true",
                   help="also use what the builder avoids, such as Illusion (see the guide)")
    p.add_argument("--judge-pool", default=None, help="which Pokemon the judge trained on: default, all or a file")
    for name in SEARCH_SIZES:
        p.add_argument(f"--{name.replace('_', '-')}", type=int, default=None, help=SIZE_HELP.get(name))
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
                   help="also use what the builder avoids, such as Illusion (see the guide)")
    for name in SCREEN_SIZES:
        s.add_argument(f"--{name.replace('_', '-')}", type=int, default=None)
    s.set_defaults(settings=None, judge_settings=None, judge_sheets=None)          # its judge reads V1's inputs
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

    k = sub.add_parser("pack", help="the team pack for training")
    source = k.add_mutually_exclusive_group(required=True)
    source.add_argument("--run", help="the folder of a finished search")
    source.add_argument("--teams", metavar="FILE", help='a file of teams, one a line: {"packed": ..., "weight": ..., "source": ...}')
    k.add_argument("--skip-invalid", action="store_true", help="with --teams: leave out teams that are not legal or there twice")
    k.add_argument("--out", required=True, help="the pack's folder; its name is the pack's name")
    k.add_argument("--settings", metavar="FILE", default=None, help="a model's settings file: take its builder.pack and seed")
    k.add_argument("--top", type=int, default=None, help="how many of the global best (default: all the search kept)")
    k.add_argument("--coverage", type=int, default=None, help="each form's best teams (default: the search's niche_keep)")
    k.add_argument("--mutants", type=int, default=None, help="default 16000")
    k.add_argument("--legal", type=int, default=None, help="random legal teams (default 8000)")
    k.add_argument("--heldout-share", type=float, default=None, help="one in a whole number (default 0.1)")
    k.add_argument("--form-cap", type=float, default=None,
                   help="no Pokemon in more than this share of the drawn top teams (default 0.5)")
    k.add_argument("--seed", type=int, default=None, help="default 1")
    k.add_argument("--test", action="store_true", help="a small pack for tests: lower floors, and refused by a real run")

    c = sub.add_parser("calibrate", help="measure the preview estimate against real games")
    judge_options(c)
    c.add_argument("--settings", metavar="FILE", default=None, help="a model's settings file: its judge's inputs and pool")
    c.add_argument("--out", required=True, help="a folder; use the run's folder, so that its report can read it")
    c.add_argument("--teams", type=int, default=40)
    c.add_argument("--games", type=int, default=10, help="real games per pair of teams")
    c.add_argument("--strata", type=ids, default=["random", "pool"], help="random, pool or both")
    c.add_argument("--finalists-of", default=None, help="also measure on the top teams of this run")
    c.add_argument("--shuffle-spread", action="store_true", help="also measure how much the order of a team matters")
    c.add_argument("--judge-pool", default=None, help="which Pokemon the judge trained on: default, all or a file")
    c.add_argument("--seed", type=int, default=1)
    v = sub.add_parser("verify", help="run the checks")
    v.add_argument("--list", action="store_true", help="print the checks and stop")
    v.add_argument("--only", type=ids, default=None, help="comma-separated check ids")
    v.add_argument("--fast", action="store_true", help="small sizes: a smoke test, never a formal result")
    judge_options(v, required=False)        # used in C11, C12, C13 and C17
    return ap


@contextmanager
def tools(spec: str, settings, stage: str = "search", judge=None):
    """(universe, matchup provider, validator, NodePool or None) for the judge named by `spec` and a search's Settings.
    judge: it, when it is loaded already."""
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
    judge = judge or load_judge(spec)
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
    judge = told_judge(config["judge"]["spec"], config["judge"].get("name"), config["judge"].get("inputs"))
    with tools(config["judge"]["spec"], settings, "final", judge) as made:
        now, then = (d.get("weights_sha256") for d in (made[1].judge.describe(), config["judge"]))
        if now != then:
            raise ValueError(f"{config['judge']['spec']} is not the file this run was made with: weights {now}, not {then}")
        yield settings, *made


def told_judge(spec: str, name: str | None, inputs: dict | None):
    """The judge with its name and inputs; None for a made-up one, which tools() makes with its universe."""
    from vespasian.teambuilder.judge import load_judge
    return None if spec.startswith("synthetic:") else load_judge(spec, name=name, inputs=inputs)


def asked_judge(a, builder: dict):
    """The judge of the command line and the settings, refused when it is another model than they name."""
    from vespasian import models
    from vespasian.league.export import schema_number
    from vespasian.teambuilder.judge import fits, inputs_of
    sheets = a.judge_sheets or builder.get("judge_sheets") or "open"
    file = a.judge_settings or (models.sibling(a.settings, builder["judge"]) if builder else None)
    if file is None:
        judge = told_judge(a.judge, None, None)
        real = judge is not None and (judge.meta.get("training_step") or 0) > 0
        if sheets == "closed" or (real and schema_number(judge.meta) != 1):
            raise ValueError(f"{a.judge} does not read V1's inputs, or is to judge closed sheets: name its settings file with "
                             "--judge-settings, or use --settings")
        return judge
    judge = told_judge(a.judge, models.load(file)["name"], inputs_of(file, sheets))
    if judge is None:
        return None
    fits(judge, file)
    want = builder.get("judge_weights_sha256")
    if want and judge.weights_sha256 != want:
        raise ValueError(f"{a.judge} has weights {judge.weights_sha256}, but {a.settings} says builder.judge_weights_sha256 {want}")
    return judge


def builder_of(file, imported: bool = False) -> dict:
    """The builder block of a settings file ({} without one). imported: whether a file of teams is wanted, not a search."""
    from vespasian import models
    if file is None:
        return {}
    block = models.load(file)["builder"]
    if block is None:
        raise ValueError(f"{file}: builder is null, so it does not say how to make teams")
    if models.is_import(block) != imported:
        raise ValueError(f"{file}: builder describes " + ("a search with a judge, not a file of teams: use pack --run" if imported else
                                                          "a pack from a file of teams, so there is no search: use pack --teams FILE"))
    return block


def run_screen(a) -> None:
    from vespasian.teambuilder.evolve import Settings
    from vespasian.teambuilder.screen import Sizes, screen
    sizes = Sizes(**{k: getattr(a, k) for k in SCREEN_SIZES if getattr(a, k) is not None})
    with tools(a.judge, Settings(pool=a.pool, fast=True, uncounted=a.uncounted), judge=asked_judge(a, {})) as (universe, provider, validate, _):
        print(screen(a.run, universe, provider, validate, sizes, a.seed, pool=a.pool, resume=a.resume))


def run_search(a) -> None:
    from vespasian import models
    from vespasian.teambuilder.evolve import Settings, search, start_teams
    k, n = map(int, a.part.split("/"))
    start = None if a.start is None else start_teams(a.start, (k, n))
    builder = builder_of(a.settings)
    judge = asked_judge(a, builder)
    flags = {k: getattr(a, k) for k in ("dedup", "pool", "judge_pool", *SEARCH_SIZES)} | {"uncounted": a.uncounted or None}
    if builder:             # as the settings say, also whether the fast judge is used
        base = models.search_settings(builder, a.matchups)
        settings = type(base)(**{**vars(base), **{k: v for k, v in flags.items() if v is not None}})
    else:
        matchups = a.matchups or "preview"
        fast = matchups == "preview" and not a.slow and getattr(judge, "inputs", None) is None      # fast.py knows V1's inputs only
        settings = Settings.for_mode(matchups, **({"fast": True, "share": 24} if fast else {}), **flags)
    seed = a.seed if a.seed is not None else builder.get("seed", 1)
    with tools(a.judge, settings, judge=judge) as (universe, provider, validate, _):
        search(a.run, universe, provider, settings, seed, validate, resume=a.resume, start=start)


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
    builder = builder_of(a.settings)
    settings = Settings(judge_pool=a.judge_pool or builder.get("judge_pool", "default"), uncounted=builder.get("uncounted", False))
    with tools(a.judge, settings, judge=asked_judge(a, builder)) as (universe, provider, validate, _):
        calibrate(provider.judge, provider, universe, validate, a.out, teams=a.teams, games=a.games, strata=a.strata,
                  finalists_of=a.finalists_of, seed=a.seed, shuffle_spread=a.shuffle_spread)
    print((Path(a.out) / "calibration.md").read_text())


def run_pack(a) -> int:
    import tempfile

    from vespasian.teambuilder import pack as pk
    from vespasian.teambuilder import universe as un
    from vespasian.teambuilder.nodeproc import NodePool
    if a.teams is not None:
        return run_pack_import(a)
    if a.skip_invalid:
        raise ValueError("--skip-invalid is for --teams")
    file = Path(a.run) / "universe.json"
    universe = un.load(file)
    builder = builder_of(a.settings)
    kept = json.loads((Path(a.run) / "config.json").read_text())["settings"]
    sizes = {"top": kept["survivors"], "coverage": kept.get("niche_keep", 0), **PACK_DEFAULTS, **builder.get("pack", {}),
             **{k: getattr(a, k) for k in PACK_SIZES if getattr(a, k) is not None}}
    seed = a.seed if a.seed is not None else builder.get("seed", 1)
    with tempfile.TemporaryDirectory() as d:
        today = un.load(un.build(Path(d) / "universe.json"))
        now = today.sha256
    if universe.sha256 != now and not un.same_list(universe, today):
        raise ValueError(f"{file} is not today's legal list ({now}): made-up, or from another Showdown")
    with NodePool() as pool:
        made = pk.build(a.run, universe, pool.validate, **sizes, seed=seed, name=Path(a.out).resolve().name, test=a.test)
        return finish_pack(a, made, builder, universe, pool, file)


def run_pack_import(a) -> int:
    import tempfile

    from vespasian.teambuilder import pack as pk
    from vespasian.teambuilder import universe as un
    from vespasian.teambuilder.nodeproc import NodePool
    if a.top is not None or a.coverage is not None:
        raise ValueError("--top and --coverage are for a search: every team of --teams is used")
    builder = builder_of(a.settings, imported=True)
    sizes = {**PACK_DEFAULTS, **builder.get("pack", {}), **{k: getattr(a, k) for k in PACK_SIZES if getattr(a, k) is not None}}
    seed = a.seed if a.seed is not None else builder.get("seed", 1)
    with tempfile.TemporaryDirectory() as d, NodePool() as pool:
        file = un.build(Path(d) / "universe.json")
        universe = un.load(file)
        made = pk.build_import(a.teams, universe, pk.packed_reader(pool.import_texts), pool.validate, **sizes, seed=seed,
                               name=Path(a.out).resolve().name, test=a.test, skip_invalid=a.skip_invalid)
        if a.skip_invalid:
            print(json.dumps({"teams": made["builder"]["teams"], "skipped": made["builder"]["skipped"]}))
        if builder and builder["teams_sha256"] is None:         # `stamp` takes it from this pack
            builder = {**builder, "teams_sha256": made["builder"]["teams_sha256"]}
        return finish_pack(a, made, builder, universe, pool, file)


def finish_pack(a, made: dict, builder: dict, universe, pool, file) -> int:
    """Print what the pack is like, check it, and write it when it has no problem."""
    from vespasian import models
    from vespasian.teambuilder import pack as pk
    for line in pk.summary(made):
        print(json.dumps(line))
    print(json.dumps({"training_games": pk.games(made)}))
    print(json.dumps({"heldout_top_nearest_train_team": pk.nearest(made)}))
    if builder:
        for key, why in models.pack_differences(builder, made):
            print(f"pack: a real run with {a.settings} will refuse this pack: {key}: {why}", file=sys.stderr)
    problems = pk.check(made, universe, pool.import_texts)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        print(f"pack: {len(problems)} problems; nothing was written", file=sys.stderr)
        return 1
    out = pk.write(made, a.out, file)
    print(json.dumps({"out": str(out), "sha256": pk.sha256_of(out), "bytes": out.stat().st_size, "counts": made["counts"]}))
    return 0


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
            return verify.run(a.only, a.fast, judge=a.judge, judge_settings=a.judge_settings,
                              judge_sheets=a.judge_sheets or "open")[1]
    return 0


if __name__ == "__main__":
    sys.exit(main())
