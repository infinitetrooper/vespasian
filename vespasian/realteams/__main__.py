"""python -m vespasian.realteams <command>: see the package's own text."""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path

from vespasian.realteams import build, knowledge, sources
from vespasian.teambuilder import universe as universe_module
from vespasian.teambuilder.team import merge_key

FORMATS = ("gen9championsvgc2026regmdbo3", "gen9championsvgc2026regmd")


def load_universe(data: Path):
    path = data / "universe.json"
    if not path.exists():
        universe_module.build(path)
    return universe_module.load(path)


def read_detail(path) -> list[dict]:
    return [json.loads(line) for line in Path(f"{path}.detail").read_text().splitlines()]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vespasian.realteams", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("fetch", help="download usage files and public replays into DATA")
    p.add_argument("data", type=Path)
    p.add_argument("--months", nargs="+", required=True, help="months of usage files, such as 2026-11 2026-10 2026-09")
    p.add_argument("--pages", type=int, default=3000, help="pages of 50 replays to go back, for each format")
    p.add_argument("--since", required=True, help="tournaments from this date on, such as 2026-12-01")
    p = sub.add_parser("knowledge", help="DATA/knowledge.json from the downloads")
    p.add_argument("data", type=Path)
    p = sub.add_parser("batch", help="a batch of new teams")
    p.add_argument("data", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--count", type=int, required=True)
    p.add_argument("--floor", type=int, required=True, help="every form is in at least this many teams")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--known", nargs="*", default=[], type=Path, help="earlier batches; none of their teams or sixes is made again")
    p = sub.add_parser("check", help="the marks of a batch")
    p.add_argument("data", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--floor", type=int, required=True)
    args = parser.parse_args(argv)

    if args.command == "fetch":
        files = sources.fetch_usage(args.data / "usage", args.months)
        found = sources.fetch_replays(args.data / "replays", FORMATS, args.pages)
        events = sources.fetch_tournaments(args.data / "tournaments", args.since)
        print(f"{len(files)} usage files, {found} replays listed, {events} tournaments")
        return 0
    universe = load_universe(args.data)
    if args.command == "knowledge":
        sides = itertools.chain(sources.read_sides(args.data / "replays"), sources.read_entries(args.data / "tournaments"))
        known = knowledge.build(universe, args.data / "usage", sides)
        (args.data / "knowledge.json").write_text(json.dumps(known))
        print(f"{len(known['teams'])} real teams with open sheets, {len(known['sixes'])} real sixes, "
              f"{sum(bool(x['library']) for x in known['forms'].values())} forms with sets from sheets, "
              f"{sum(not x['library'] and not x['variants'] for x in known['forms'].values())} forms without their own data")
        return 0
    if args.command == "batch":
        from vespasian.teambuilder.nodeproc import NodePool
        old = [r for path in args.known for r in read_detail(path)]
        builder = build.Builder(universe, json.loads((args.data / "knowledge.json").read_text()), args.seed)
        with NodePool() as pool:
            rows = build.batch(builder, pool.validate, args.count, args.floor, {r["id"] for r in old}, {r["six"] for r in old},
                               {merge_key(r["team"], "stats") for r in old})
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text("".join(json.dumps({k: r[k] for k in ("packed", "weight", "source")}) + "\n" for r in rows))
        Path(f"{args.out}.detail").write_text("".join(json.dumps(r) + "\n" for r in rows))
    rows = read_detail(args.out)
    found = build.marks(rows, universe, args.floor)
    from vespasian.teambuilder.nodeproc import NodePool
    with NodePool() as pool:                # the file as it is handed over, read back by the validator
        replies = pool.import_texts([json.loads(line)["packed"] for line in args.out.read_text().splitlines()])
    refused = [r["problems"] for r in replies if not r["ok"]]
    if refused or len(replies) != len(rows):
        found["problems"].append(f"{len(refused)} of {len(replies)} packed teams are refused by the validator: {refused[:1]}")
    found["validated"] = len(replies) - len(refused)
    print(json.dumps({k: v for k, v in found.items() if k != "count"}, indent=1))
    return 1 if found["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
