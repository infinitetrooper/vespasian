"""python -m vespasian.odds <command>

    build  --pack P --out DIR [--settings MODEL.json] [--smoothing X]    writes buckets.json.gz and sets.json.gz
           --settings: take the section shares (teams.mix) from a model's settings file; without it, the generator's own
           --smoothing: made-up teams of unknown sets added to every form (sets.py)
    check  --pack P --dir DIR                                            exit code 1 and the problems if there are any
    report --dir DIR --stats data/stats-table.json.gz --out FILE.md      how far the odds are from Showdown usage

build and check read universe.json beside the pack; --universe names another place. Both need Node.
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path

from vespasian import odds
from vespasian.odds import report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.odds", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    b, c, r = sub.add_parser("build"), sub.add_parser("check"), sub.add_parser("report")
    for p in (b, c):
        p.add_argument("--pack", required=True)
        p.add_argument("--universe")
    b.add_argument("--out", required=True)
    b.add_argument("--settings")
    b.add_argument("--smoothing", type=float)
    c.add_argument("--dir", required=True)
    r.add_argument("--dir", required=True)
    r.add_argument("--stats", required=True)
    r.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.command == "build":
        mix = json.loads(Path(a.settings).read_text())["teams"]["mix"] if a.settings else odds.MIX
        for path in odds.build(a.pack, a.out, mix=mix, smoothing=a.smoothing, universe=a.universe):
            print(path, path.stat().st_size, Path(f"{path}.sha256").read_text().split()[0])
        return 0
    if a.command == "check":
        problems = odds.check(a.pack, a.dir, a.universe)
        print("\n".join(problems) or "no problems")
        return 1 if problems else 0
    stats = json.loads(gzip.decompress(Path(a.stats).read_bytes()))
    text = report.make(odds.load(Path(a.dir) / odds.BUCKETS), odds.load(Path(a.dir) / odds.SETS), stats)
    Path(a.out).write_text(text)
    print(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
