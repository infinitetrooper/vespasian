"""python -m vespasian.teambuilder <command> (docs/team-builder-plan.md, 3.6)

    verify   the cloud checks -> runs/teambuilder/verify.json; exit 0 only if all pass
"""
from __future__ import annotations

import argparse
import sys


def ids(text: str) -> list[str]:
    return [x for x in text.split(",") if x]


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m vespasian.teambuilder", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify", help="run the checks")
    v.add_argument("--list", action="store_true", help="print the checks and stop")
    v.add_argument("--only", type=ids, default=None, help="comma-separated check ids")
    v.add_argument("--fast", action="store_true", help="small sizes: a smoke test, never a formal result")
    return ap


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    if a.cmd == "verify":
        from vespasian.teambuilder import verify
        if a.list:
            print("\n".join(verify.list_checks()))
            return 0
        try:
            return verify.run(a.only, a.fast)[1]
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
