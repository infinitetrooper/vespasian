"""The calculator's and the model inputs' checks (Phases 3 and 4 of the build), kept for a new calculator build or a new
Showdown commit (docs/setup.md, "Updating Showdown"; vespasian/verify/phase3_focused.py). The other phases' checks are gone
from the code since 2026-12-27; their reports are docs/verification/phase-*.md.

python -m vespasian.verify fast [--list]
  the fast suite: pytest, node --test engine/test showdown-live/tests -> runs/phase-1/fast.json, with the time against the
  5-minute target
python -m vespasian.verify phase-3 [--list | --dev | --only ids | --out DIR | --seed N | --preflight | --write-manifest | --exit-check]
  phase-3               every Phase 3 check run by `verify` at its formal count, fresh seeds, the current build
                        -> runs/phase-3/verify.json (refused, exit 2: stale build, reused seed, attempts used up, or
                        the preflight gate: a check judged in minutes, such as 3.20a, 3.1c or reg, would fail).
                        A failure stops the call at the next 100,000-situation checkpoint (a capped quantity: only
                        above 1.5x its cap); 3.7 runs once, at the end, only after every other check passed
  phase-3 --preflight   only the formal call's preflight gate -> runs/phase-3/preflight/preflight.json (exit 0 if
                        the formal call would start; records no formal result and no attempt)
  phase-3 --dev         development counts and seeds -> runs/phase-3/dev/verify.json (never formal)
  phase-3 --only a,b    just those checks; an unknown id is an error (exit 2); 3.8 is run by phase-3-bot
  phase-3 --write-manifest   writes calc/manifest.json, only after one full formal call passed (3.19c)
  phase-3 --exit-check  after cleanup: runs/phase-3/ is gone and git status is clean
python -m vespasian.verify phase-3-bot [--out DIR]
  check 3.8, only after every other formal Phase 3 check passed on the current build
python -m vespasian.verify phase-4 [--list | --dev | --only ids | --out DIR | --seed N | --exit-check]
  phase-4               every Phase 4 check at its formal count, fresh seeds -> runs/phase-4/verify.json; refused
                        (exit 2) without calc/manifest.json (Phase 3's formal pass writes it), on a reused seed, or
                        when a check's attempts are used up
  phase-4 --dev         development counts and seeds -> runs/phase-4/dev/verify.json (never formal); its seeds are
                        registered in runs/phase-4/seeds-dev.jsonl and in VESPASIAN_DEV_SEED_REGISTER when set;
                        4.16 is left out unless asked with --only (then refused without calc/manifest.json)
  phase-4 --only a,b    just those checks; an unknown id is an error (exit 2)
  phase-4 --exit-check  after cleanup: runs/phase-4/ is gone and git status is clean
"""
from __future__ import annotations

import argparse
import json
import sys

from vespasian.calc import mode as calc_mode
from vespasian.verify import fast as fast_suite
from vespasian.verify import phase3
from vespasian.verify import phase4


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.verify", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p3 = sub.add_parser("phase-3", help="Phase 3 checks (the verified damage calculator)")
    p3.add_argument("--list", action="store_true", help="print every check id in report order")
    p3.add_argument("--dev", action="store_true", help="development counts and seeds (never a formal result)")
    p3.add_argument("--only", action="append", default=None, help="comma-separated check ids")
    p3.add_argument("--out", default=None, help="output folder (default runs/phase-3/, with --dev runs/phase-3/dev/)")
    p3.add_argument("--seed", type=int, default=None, help="run seed (default: fresh, recorded in verify.json)")
    p3.add_argument("--preflight", action="store_true",
                    help="run only the formal call's preflight gate (no formal result, no attempt, no seed used)")
    p3.add_argument("--write-manifest", action="store_true",
                    help="write calc/manifest.json from a full passing formal call (3.19c)")
    p3.add_argument("--exit-check", action="store_true", help="check `exit`: runs/phase-3/ gone, git status clean")
    p3b = sub.add_parser("phase-3-bot", help="check 3.8, after every other formal Phase 3 check passed")
    p3b.add_argument("--out", default=None, help="folder holding verify.json (default runs/phase-3/)")
    p4 = sub.add_parser("phase-4", help="Phase 4 checks (team generator, dictionary, encoder)")
    p4.add_argument("--list", action="store_true", help="print every check id in report order")
    p4.add_argument("--dev", action="store_true", help="development counts and seeds (never a formal result)")
    p4.add_argument("--only", action="append", default=None, help="comma-separated check ids")
    p4.add_argument("--out", default=None, help="output folder (default runs/phase-4/, with --dev runs/phase-4/dev/)")
    p4.add_argument("--seed", type=int, default=None, help="run seed (default: fresh, recorded in verify.json)")
    p4.add_argument("--exit-check", action="store_true", help="check `exit`: runs/phase-4/ gone, git status clean")
    f = sub.add_parser("fast", help="the fast suite (all earlier phases' fast tests)")
    f.add_argument("--list", action="store_true", help="print the suites' commands")
    a = ap.parse_args(argv)

    # Phase 4 loads the calculator the way a real run does: refused, unless --dev, under the development switch
    if a.cmd == "phase-4" and not (a.dev or a.list or a.exit_check):
        why = calc_mode.refusal("a formal check")
        if why:
            print(f"refused: {why}", file=sys.stderr)
            return 2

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

    return _phase4(a) if a.cmd == "phase-4" else _phase3(a)


def _phase3(a) -> int:
    try:
        if a.cmd == "phase-3-bot":
            r, code = phase3.bot(out_dir=a.out)
            print(json.dumps({c: x.get("status") for c, x in r.items()}, indent=1))
            return code
        if a.list:
            print("\n".join(phase3.CHECK_IDS))
            return 0
        if a.exit_check:
            r, code = phase3.exit_check()
            print(json.dumps(r, indent=1, default=str))
            return code
        if a.write_manifest:
            if a.dev or a.only:
                print("refused: --write-manifest takes no --dev or --only (only a full formal call writes it)",
                      file=sys.stderr)
                return 2
            r, code = phase3.write_manifest_cmd(out_dir=a.out)
            print(json.dumps(r, indent=1))
            return code
        if a.preflight:
            r, code = phase3.run(only=a.only, out_dir=a.out, dev=a.dev, run_seed=a.seed, preflight_only=True)
            for k, x in r["items"].items():
                print(f"{k:22} {x['status']}" + (f"  ({x['why']})" if x.get("why") else ""))
            print(f"preflight {'passed: the formal call would start' if r['ok'] else 'FAILED: the formal call would be refused'}"
                  f" ({r['seconds']} s)")
            return code
        v, code = phase3.run(only=a.only, out_dir=a.out, dev=a.dev, run_seed=a.seed)
    except phase3.BotOnly as e:
        print(f"not a verify check: {e} (run by `verify phase-3-bot`)", file=sys.stderr)
        return 2
    except phase3.UnknownCheck as e:
        print(f"unknown check id: {e}", file=sys.stderr)
        return 2
    except phase3.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    s = v["summary"]
    for cid in s["this_call"]["ran"]:
        x = v["checks"][cid]
        print(f"{cid:6} {x['status']}" + (" (not built yet)" if x.get("not_built") else ""))
    print(f"pass {s['pass']}, fail {s['fail']}, error {s['error']}, not run {s['not_run']}, "
          f"not built {len(s['not_built'])}")
    return code


def _phase4(a) -> int:
    if a.list:
        print("\n".join(phase4.CHECK_IDS))
        return 0
    if a.exit_check:
        r, code = phase4.exit_check()
        print(json.dumps(r, indent=1, default=str))
        return code
    try:
        v, code = phase4.run(only=a.only, out_dir=a.out, dev=a.dev, run_seed=a.seed)
    except phase4.UnknownCheck as e:
        print(f"unknown check id: {e}", file=sys.stderr)
        return 2
    except phase4.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    s = v["summary"]
    for cid in s["this_call"]["ran"]:
        x = v["checks"][cid]
        print(f"{cid:6} {x['status']}" + (" (not built yet)" if x.get("not_built") else ""))
    print(f"pass {s['pass']}, fail {s['fail']}, error {s['error']}, not run {s['not_run']}, "
          f"not built {len(s['not_built'])}")
    return code


if __name__ == "__main__":
    sys.exit(main())
