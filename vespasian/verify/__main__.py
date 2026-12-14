"""python -m vespasian.verify phase-1 [--list | --only ids | --out DIR | --fast | --seed N | --cooldown-s S | --exit-check]
python -m vespasian.verify fast [--list]

  phase-1 --list        every check id, one per line, in report order
  phase-1               every check at its formal count -> runs/phase-1/verify.json (exit 0 only if all pass)
  phase-1 --only a,b    just those checks, merged into DIR/verify.json; an unknown id is an error (exit 2)
  phase-1 --fast        small counts: a smoke test of this entry point, not the formal run
  phase-1 --exit-check  after cleanup: runs/phase-1/ is gone and git status is clean (prints JSON, writes nothing)
  fast [--list]         the fast suite: pytest, node --test engine/test, tools/phase0/verify_phase0.py
                        -> runs/phase-1/fast.json, with the time against the 5-minute target
"""
from __future__ import annotations

import argparse
import json
import sys

from vespasian.verify import fast as fast_suite
from vespasian.verify import phase1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.verify", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("phase-1", help="Phase 1 checks")
    p.add_argument("--list", action="store_true", help="print the check ids in report order")
    p.add_argument("--only", action="append", default=None, help="comma-separated check ids")
    p.add_argument("--out", default=None, help="output folder (default runs/phase-1/)")
    p.add_argument("--fast", action="store_true", help="small counts (smoke test, not the formal run)")
    p.add_argument("--seed", type=int, default=None, help="run seed (default: fresh, recorded in verify.json)")
    p.add_argument("--cooldown-s", type=float, default=None, help="idle seconds before the 1.7 run")
    p.add_argument("--exit-check", action="store_true", help="check `exit`: runs/phase-1/ gone, git status clean")
    f = sub.add_parser("fast", help="the fast suite (all earlier phases' fast tests)")
    f.add_argument("--list", action="store_true", help="print the suites' commands")
    a = ap.parse_args(argv)

    if a.cmd == "fast":
        if a.list:
            print("\n".join(fast_suite.list_suites()))
            return 0
        r = fast_suite.run()
        print(json.dumps({"passed": r["passed"], "seconds": r["seconds"], "target_s": r["target_s"],
                          "within_target": r["within_target"], "path": r.get("path"),
                          "suites": [{k: s[k] for k in ("name", "passed", "seconds", "summary")} for s in r["suites"]]},
                         indent=1))
        return 0 if r["passed"] else 1

    if a.list:
        print("\n".join(phase1.CHECK_IDS))
        return 0
    if a.exit_check:
        r, code = phase1.exit_check()
        print(json.dumps(r, indent=1, default=str))
        return code
    try:
        only = phase1.parse_only(a.only)
    except phase1.UnknownCheck as e:
        print(f"unknown check id: {e}", file=sys.stderr)
        return 2
    v, code = phase1.run(only=only, out_dir=a.out, fast=a.fast, run_seed=a.seed, cooldown_s=a.cooldown_s)
    s = v["summary"]
    for cid in s["this_call"]["ran"]:
        print(f"{cid:6} {v['checks'][cid]['status']}")
    print(f"pass {s['pass']}, fail {s['fail']}, error {s['error']}, not run {s['not_run']}")
    return code


if __name__ == "__main__":
    sys.exit(main())
