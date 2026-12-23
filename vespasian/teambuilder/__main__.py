"""python -m vespasian.teambuilder <command> (docs/team-builder-plan.md, 3.6)

    universe   write the legal list (universe.json)
    search     make, rate and improve teams -> DIR/gen-*
    finalists  the final round robin and the top teams -> DIR/final
    verify     the cloud checks -> runs/teambuilder/verify.json; exit 0 only if all pass
"""
from __future__ import annotations

import argparse
import json
import sys
from contextlib import contextmanager
from pathlib import Path

from vespasian.teambuilder.team import LEVELS

JUDGE_HELP = "a version file, golden, fresh:<seed> or synthetic:<seed>"
SEARCH_SIZES = ("survivors", "children", "immigrants", "opponents", "refresh", "panel", "generations", "shuffles")


def ids(text: str) -> list[str]:
    return [x for x in text.split(",") if x]


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m vespasian.teambuilder", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("universe", help="write the legal list")
    u.add_argument("--out", default="runs/teambuilder/universe.json")
    s = sub.add_parser("search", help="make, rate and improve teams")
    s.add_argument("--judge", required=True, help=JUDGE_HELP)
    s.add_argument("--run", required=True, help="the run's folder")
    s.add_argument("--seed", type=int, default=1)
    s.add_argument("--resume", action="store_true", help="go on from the last finished generation")
    s.add_argument("--matchups", choices=("preview", "games"), default="preview")
    s.add_argument("--dedup", choices=LEVELS, default=None, help="what counts as the same team (default stats)")
    s.add_argument("--pool", choices=("all", "judge"), default=None, help="which Pokemon to use (default all)")
    s.add_argument("--judge-pool", default=None, help="which Pokemon the judge trained on: default, all or a file")
    for name in SEARCH_SIZES:
        s.add_argument(f"--{name}", type=int, default=None)
    f = sub.add_parser("finalists", help="the final round robin and the top teams")
    f.add_argument("--run", required=True)
    f.add_argument("--finalists", type=int, default=None)
    f.add_argument("--top", type=int, default=100)
    f.add_argument("--shuffles", type=int, default=4)
    f.add_argument("--dedup", choices=LEVELS, default=None, help="default: the search's level")
    v = sub.add_parser("verify", help="run the checks")
    v.add_argument("--list", action="store_true", help="print the checks and stop")
    v.add_argument("--only", type=ids, default=None, help="comma-separated check ids")
    v.add_argument("--fast", action="store_true", help="small sizes: a smoke test, never a formal result")
    v.add_argument("--judge", default=None, help="use this judge in C11, C12, C13 and C17: " + JUDGE_HELP)
    return ap


@contextmanager
def tools(spec: str, judge_pool: str, matchups: str, shuffles: int):
    """(universe, matchup provider, validator) for the judge named by `spec`."""
    import tempfile

    from vespasian.teambuilder import universe as un
    from vespasian.teambuilder.generate import accept_all
    from vespasian.teambuilder.judge import load_judge, synthetic_universe
    from vespasian.teambuilder.matchups import PreviewMatchups, SyntheticMatchups
    from vespasian.teambuilder.nodeproc import NodePool
    if spec.startswith("synthetic:"):
        universe = synthetic_universe(int(spec.split(":", 1)[1]))
        yield universe, SyntheticMatchups(load_judge(spec, universe)), accept_all
        return
    judge = load_judge(spec)
    with tempfile.TemporaryDirectory() as d:
        universe = un.load(un.build(Path(d) / "universe.json"), judge_pool)
    with NodePool() as pool:
        yield universe, PreviewMatchups(judge, pool, shuffles=shuffles), pool.validate


def run_search(a) -> int:
    from vespasian.teambuilder.search import Settings, search
    settings = Settings.for_mode(a.matchups, dedup=a.dedup, pool=a.pool, judge_pool=a.judge_pool,
                                 **{k: getattr(a, k) for k in SEARCH_SIZES})
    with tools(a.judge, settings.judge_pool, settings.matchups, settings.shuffles) as (universe, provider, validate):
        search(a.run, universe, provider, settings, a.seed, validate, resume=a.resume)
    return 0


def run_finalists(a) -> int:
    from vespasian.teambuilder.finalists import finalists
    config = json.loads((Path(a.run) / "config.json").read_text())
    s = config["settings"]
    count = a.finalists or (300 if s["matchups"] == "preview" else 150)
    with tools(config["judge"]["spec"], s["judge_pool"], s["matchups"], a.shuffles) as (universe, provider, validate):
        rows = finalists(a.run, universe, provider, validate, count=count, top=a.top, level=a.dedup)
    print(f"{len(rows)} teams -> {Path(a.run) / 'final' / 'top.jsonl'}")
    return 0


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    try:
        return command(a)
    except (ValueError, FileNotFoundError) as e:
        print(f"{a.cmd}: {e}", file=sys.stderr)
        return 2


def command(a) -> int:
    if a.cmd == "universe":
        from vespasian.teambuilder.universe import build, load
        print(json.dumps({"out": a.out, "sha256": load(build(a.out)).sha256}))
        return 0
    if a.cmd == "search":
        return run_search(a)
    if a.cmd == "finalists":
        return run_finalists(a)
    if a.cmd == "verify":
        from vespasian.teambuilder import verify
        if a.list:
            print("\n".join(verify.list_checks()))
            return 0
        return verify.run(a.only, a.fast, judge=a.judge)[1]
    raise ValueError(f"no command {a.cmd}")


if __name__ == "__main__":
    sys.exit(main())
