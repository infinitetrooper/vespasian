"""python -m vespasian.verify phase-1 [--list | --only ids | --out DIR | --fast | --seed N | --cooldown-s S | --exit-check]
python -m vespasian.verify fast [--list]

  phase-1 --list        every check id, one per line, in report order
  phase-1               every check at its formal count -> runs/phase-1/verify.json (exit 0 only if all pass)
  phase-1 --only a,b    just those checks, merged into DIR/verify.json; an unknown id is an error (exit 2)
  phase-1 --fast        small counts: a smoke test of this entry point, not the formal run
  phase-1 --exit-check  after cleanup: runs/phase-1/ is gone and git status is clean (prints JSON, writes nothing)
  fast [--list]         the fast suite: pytest, node --test engine/test showdown-live/tests,
                        tools/phase0/verify_phase0.py
                        -> runs/phase-1/fast.json, with the time against the 5-minute target

python -m vespasian.verify phase-2 [--list | --only ids | --out DIR | --fast | --seed N | --exit-check]
  the checks of Phase 2 that are not part of a training attempt, the same way as phase-1 ->
  runs/phase-2/verify.json (the 2.3 diagnostic included: about 60 minutes at formal counts)
python -m vespasian.verify phase-2-attempt K [--config FILE] [--out DIR] [--seed N] [--profile formal|smoke]
  the proof command: one 2.4 attempt (K = 1-3) -> runs/phase-2/attempt-K/, its checks merged into
  runs/phase-2/verify.json. The config holds menu knobs only (lr, entropy_coef, batch_size, gae_lambda,
  snapshot_share, width); attempt 1 needs none (ATTEMPT_1). Refused (exit 2, nothing written): K outside 1-3, a
  key off the menu, attempt K-1 missing or passed, or attempt K-1 showing the c9 trigger (stop and ask).
python -m vespasian.verify phase-3 [--list | --dev | --only ids | --out DIR | --seed N | --preflight | --write-manifest | --exit-check | --hunt]
  phase-3               every Phase 3 check run by `verify` at its formal count, fresh seeds, the current build
                        -> runs/phase-3/verify.json (refused, exit 2: stale build, reused seed, attempts used up, or
                        the preflight gate: a check judged in minutes, such as 3.20a, 3.1c or reg, would fail).
                        A failure stops the call at the next 100,000-situation checkpoint (a capped quantity: only
                        above 1.5x its cap); 3.7 runs once, at the end, only after every other check passed
  phase-3 --hunt        the bug hunt (vespasian/verify/hunt.py): every check but 3.7/3.8/3.18 in slices on fresh
                        seeds, until stopped (SIGTERM) -> runs/phase-3/hunt/ (status.json, problems.jsonl); fixes
                        are landed with `python -m vespasian.verify.hunt_land <worktree>`; never a formal result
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
python -m vespasian.verify phase-5 [--list | --dev | --only ids | --out DIR | --seed N | --soak DIR | --exit-check]
  phase-5               every Phase 5 check that is not part of a proof run, at its formal count, fresh seeds ->
                        runs/phase-5/verify.json; refused (exit 2) without calc/manifest.json, on a reused seed, when
                        a check's attempts are used up, or (5.4) while the machine is not quiet. 5.3a-c are judged
                        from the soak's hour 2 (--soak DIR, default runs/phase-9/soak; user decision 2026-12-21)
  phase-5 --dev         development counts and seeds -> runs/phase-5/dev/verify.json (never formal); seeds registered
                        in runs/phase-5/seeds-dev.jsonl and VESPASIAN_DEV_SEED_REGISTER; 5.3 and 5.4 only with --only
  phase-5 --only a,b    just those checks; an unknown id is an error (exit 2)
  phase-5 --exit-check  after cleanup: runs/phase-5/ is gone and git status is clean
python -m vespasian.verify phase-5-attempt K [--config FILE] [--dev] [--out DIR] [--seed N]
  the 5.5 learning proof (5.5-5.9, c9, curves), attempt K (no cap since 2026-12-22) -> runs/phase-5/attempt-K/. The
  config holds Phase 5 menu values only (lr, entropy_coef, batch_size, gae_lambda, width, depth, lr_schedule, target_kl,
  lr_min, lr_max; snapshot_share is fixed at 0.2).
  --dev = the tiny development version (minutes; never an attempt) -> runs/phase-5/dev/attempt-K/
python -m vespasian.verify phase-5-fullpool K [--config FILE] [--dev] [--out DIR] [--seed N]
  the 5.10 full-pool check and 5.11 (K), attempt K of 3 -> runs/phase-5/fullpool-K/; attempt 1 uses 5.5's passing
  settings (5.10b)
python -m vespasian.verify phase-6 [--list | --dev | --only ids | --out DIR | --seed N | --exit-check]
  phase-6               every Phase 6 check at its formal count, fresh seeds -> runs/phase-6/verify.json; refused
                        (exit 2) while the model is the stand-in, without calc/manifest.json, without K from 5.11,
                        on a reused seed, or when a check's attempts are used up
  phase-6 --dev         development counts and seeds -> runs/phase-6/dev/verify.json (never formal); its seeds are
                        registered in runs/phase-6/seeds-dev.jsonl and in VESPASIAN_DEV_SEED_REGISTER when set
  phase-6 --only a,b    just those checks; an unknown id is an error (exit 2)
  phase-6 --exit-check  after cleanup: runs/phase-6/ is gone and git status is clean
python -m vespasian.verify phase-7 [--list | --dev | --only ids | --out DIR | --seed N | --exit-check]
  phase-7               every Phase 7 check at its formal count -> runs/phase-7/verify.json; refused (exit 2) while
                        the model is the stand-in, without calc/manifest.json, without K, on a reused seed, or when a
                        check's attempts are used up
  phase-7 --dev         development counts and seeds -> runs/phase-7/dev/verify.json (never formal)
  phase-7 --exit-check  runs/phase-7/ gone, git status clean, no process Phase 7 recorded still alive
python -m vespasian.verify phase-8 [--list | --dev | --only ids | --out DIR | --seed N | --exit-check]
  phase-8               every Phase 8 check at its formal count, fresh seeds -> runs/phase-8/verify.json; refused
                        (exit 2) while the bot's model source is the stand-in (Phase 6 not joined), without
                        calc/manifest.json, on a reused seed, when a check's attempts are used up, or (8.7a) while the
                        machine is not quiet
  phase-8 --dev         development counts and seeds -> runs/phase-8/dev/verify.json (never formal); seeds registered
                        in runs/phase-8/seeds-dev.jsonl and the main checkout's register; 8.7a and 8.7b only with --only
  phase-8 --only a,b    just those checks; an unknown id is an error (exit 2)
  phase-8 --exit-check  after cleanup: runs/phase-8/ is gone and git status is clean
python -m vespasian.verify phase-9 [--list | --dev [--scripted] | --only ids | --out DIR | --seed N | --rejudge |
                                    --clean-start | --exit-check]
  phase-9               the 8-hour soak in the final configuration and every check judged on it (9.1-9.9, 9.11,
                        9.12, and 6.6a, 6.8, 6.13d, 6.15e, 7.2a-d, 7.8a moved into it) -> runs/phase-9/verify.json;
                        refused (exit 2) while the model is the stand-in, without calc/manifest.json, without K, while
                        config/final-run-config.json is a draft in anything but its run seed, on a reused seed, or
                        when the soak's 3 attempts are used up
  phase-9 --dev         the same driver on the tiny model for 10 minutes -> runs/phase-9/dev/verify.json (information
                        only); with --scripted the scripted trainer and player, 40 s, no engine
  phase-9 --rejudge     judge the soak already in DIR again, no new soak (9.5 after Phase 7's 7.7d: --only 9.5)
  phase-9 --clean-start 9.10 after the cleanup: runs/ empty, no model files, kept tables match, the final
                        configuration and hash committed, the launch dry run passes (prints JSON, writes nothing)
  phase-9 --exit-check  runs/phase-9/ gone, git status clean, no process Phase 9 recorded still alive
"""
from __future__ import annotations

import argparse
import json
import sys

from vespasian.calc import mode as calc_mode
from vespasian.verify import fast as fast_suite
from vespasian.verify import phase1, phase2
from vespasian.verify import phase3
from vespasian.verify import phase4
from vespasian.verify import phase5
from vespasian.verify import phase6
from vespasian.verify import phase7

# the phases whose checks load the calculator the way a real run does: refused, unless --dev, under the development switch
FORMAL_CALC = ("phase-4", "phase-5", "phase-6", "phase-7", "phase-8", "phase-9")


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
    p2 = sub.add_parser("phase-2", help="Phase 2 checks that are not part of a training attempt")
    p2.add_argument("--list", action="store_true", help="print every check id in report order")
    p2.add_argument("--only", action="append", default=None, help="comma-separated check ids")
    p2.add_argument("--out", default=None, help="output folder (default runs/phase-2/)")
    p2.add_argument("--fast", action="store_true", help="small counts (smoke test, not the formal run)")
    p2.add_argument("--seed", type=int, default=None, help="run seed (default: fresh, recorded in verify.json)")
    p2.add_argument("--exit-check", action="store_true", help="check `exit`: runs/phase-2/ gone, git status clean")
    pa = sub.add_parser("phase-2-attempt", help="the proof command: one Phase 2 learning-proof attempt (2.4)")
    pa.add_argument("k", help="attempt number, 1-3")
    pa.add_argument("--config", default=None,
                    help="JSON file with menu knobs only (lr, entropy_coef, batch_size, gae_lambda, snapshot_share, "
                         "width); default: attempt 1's values")
    pa.add_argument("--out", default=None, help="output folder (default runs/phase-2/)")
    pa.add_argument("--seed", type=int, default=None, help="attempt seed (default: fresh, recorded)")
    pa.add_argument("--profile", default="formal", choices=("formal", "smoke"),
                    help="formal (the real attempt) or smoke (seconds-long test of the command)")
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
    p3.add_argument("--hunt", action="store_true", help="the bug hunt until stopped -> runs/phase-3/hunt/")
    p3b = sub.add_parser("phase-3-bot", help="check 3.8, after every other formal Phase 3 check passed")
    p3b.add_argument("--out", default=None, help="folder holding verify.json (default runs/phase-3/)")
    p4 = sub.add_parser("phase-4", help="Phase 4 checks (team generator, dictionary, encoder)")
    p4.add_argument("--list", action="store_true", help="print every check id in report order")
    p4.add_argument("--dev", action="store_true", help="development counts and seeds (never a formal result)")
    p4.add_argument("--only", action="append", default=None, help="comma-separated check ids")
    p4.add_argument("--out", default=None, help="output folder (default runs/phase-4/, with --dev runs/phase-4/dev/)")
    p4.add_argument("--seed", type=int, default=None, help="run seed (default: fresh, recorded in verify.json)")
    p4.add_argument("--exit-check", action="store_true", help="check `exit`: runs/phase-4/ gone, git status clean")
    p5 = sub.add_parser("phase-5", help="Phase 5 checks that are not part of a proof run")
    p5.add_argument("--list", action="store_true", help="print every check id in report order")
    p5.add_argument("--dev", action="store_true", help="development counts and seeds (never a formal result)")
    p5.add_argument("--only", action="append", default=None, help="comma-separated check ids")
    p5.add_argument("--out", default=None, help="output folder (default runs/phase-5/, with --dev runs/phase-5/dev/)")
    p5.add_argument("--seed", type=int, default=None, help="run seed (default: fresh, recorded in verify.json)")
    p5.add_argument("--soak", default=None,
                    help="the soak folder 5.3a-c are judged from (its hour 2; user decision 2026-12-21); default "
                         "runs/phase-9/soak, with --dev runs/phase-9/dev/soak")
    p5.add_argument("--exit-check", action="store_true", help="check `exit`: runs/phase-5/ gone, git status clean")
    for name, what, kk in (("phase-5-attempt", "the 5.5 learning proof (5.5-5.9, c9, curves): attempt K (no cap)",
                            "attempt number, 1 or more"),
                           ("phase-5-fullpool", "the 5.10 full-pool check and 5.11 (K): attempt K of 3",
                            "attempt number, 1-3")):
        pp = sub.add_parser(name, help=what)
        pp.add_argument("k", help=kk)
        pp.add_argument("--config", default=None,
                        help="JSON file with Phase 5 menu values only (lr, entropy_coef, batch_size, gae_lambda, width, "
                             "depth, lr_schedule, target_kl, lr_min, lr_max); default: attempt 1's values (full-pool: 5.5's passing settings)")
        pp.add_argument("--dev", action="store_true", help="the tiny development version (minutes; never an attempt)")
        pp.add_argument("--out", default=None, help="output folder (default runs/phase-5/, with --dev runs/phase-5/dev/)")
        pp.add_argument("--seed", type=int, default=None, help="attempt seed (default: fresh, recorded)")
    p6 = sub.add_parser("phase-6", help="Phase 6 checks (league, gate, yardsticks, rating, plateau)")
    p6.add_argument("--list", action="store_true", help="print every check id in report order")
    p6.add_argument("--dev", action="store_true", help="development counts and seeds (never a formal result)")
    p6.add_argument("--only", action="append", default=None, help="comma-separated check ids")
    p6.add_argument("--out", default=None, help="output folder (default runs/phase-6/, with --dev runs/phase-6/dev/)")
    p6.add_argument("--seed", type=int, default=None, help="run seed (default: fresh, recorded in verify.json)")
    p6.add_argument("--exit-check", action="store_true", help="check `exit`: runs/phase-6/ gone, git status clean")
    p7 = sub.add_parser("phase-7", help="Phase 7 checks (checkpoints, resume, supervisor, alerts, disk, monitoring)")
    p7.add_argument("--list", action="store_true", help="print every check id in report order")
    p7.add_argument("--dev", action="store_true", help="development counts and seeds (never a formal result)")
    p7.add_argument("--only", action="append", default=None, help="comma-separated check ids")
    p7.add_argument("--out", default=None, help="output folder (default runs/phase-7/, with --dev runs/phase-7/dev/)")
    p7.add_argument("--seed", type=int, default=None, help="run seed (default: fresh, recorded in verify.json)")
    p7.add_argument("--exit-check", action="store_true",
                    help="check `exit`: runs/phase-7/ gone, git status clean, no recorded process alive")
    p8 = sub.add_parser("phase-8", help="Phase 8 checks (the Showdown bot and local mode)")
    p8.add_argument("--list", action="store_true", help="print every check id in report order")
    p8.add_argument("--dev", action="store_true", help="development counts and seeds (never a formal result)")
    p8.add_argument("--only", action="append", default=None, help="comma-separated check ids")
    p8.add_argument("--out", default=None, help="output folder (default runs/phase-8/, with --dev runs/phase-8/dev/)")
    p8.add_argument("--seed", type=int, default=None, help="run seed (default: fresh, recorded in verify.json)")
    p8.add_argument("--exit-check", action="store_true", help="check `exit`: runs/phase-8/ gone, git status clean")
    p9 = sub.add_parser("phase-9", help="Phase 9: the soak and launch readiness")
    p9.add_argument("--list", action="store_true", help="print every check id in report order")
    p9.add_argument("--dev", action="store_true", help="development scale (never a formal result)")
    p9.add_argument("--scripted", action="store_true", help="with --dev: the scripted trainer and player, no engine")
    p9.add_argument("--only", action="append", default=None, help="comma-separated check ids")
    p9.add_argument("--out", default=None, help="output folder (default runs/phase-9/, with --dev runs/phase-9/dev/)")
    p9.add_argument("--seed", type=int, default=None, help="run seed (default: fresh, recorded in verify.json)")
    p9.add_argument("--rejudge", action="store_true", help="judge the soak already there again (no new soak)")
    p9.add_argument("--clean-start", action="store_true", help="check 9.10 after the cleanup")
    p9.add_argument("--exit-check", action="store_true",
                    help="check `exit`: runs/phase-9/ gone, git status clean, no recorded process alive")
    f = sub.add_parser("fast", help="the fast suite (all earlier phases' fast tests)")
    f.add_argument("--list", action="store_true", help="print the suites' commands")
    a = ap.parse_args(argv)

    if a.cmd.startswith(FORMAL_CALC) and not (a.dev or getattr(a, "list", False) or getattr(a, "exit_check", False)):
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

    if a.cmd in ("phase-3", "phase-3-bot"):
        return _phase3(a)

    if a.cmd == "phase-4":
        return _phase4(a)
    if a.cmd == "phase-6":
        return _phase6(a)
    if a.cmd == "phase-7":
        return _phase7(a)

    if a.cmd in ("phase-5", "phase-5-attempt", "phase-5-fullpool"):
        return _phase5(a)

    if a.cmd == "phase-8":
        return _phase8(a)

    if a.cmd == "phase-9":
        return _phase9(a)

    if a.cmd == "phase-2-attempt":
        try:
            r, code = phase2.attempt(a.k, config=a.config, out_dir=a.out, seed=a.seed, profile=a.profile)
        except phase2.AttemptRefused as e:
            print(f"refused: {e}", file=sys.stderr)
            return 2
        print(json.dumps({"attempt": r.get("attempt"), "profile": r.get("profile"), "passed": r.get("passed"),
                          "c9": r.get("c9"), "checks": {c: x.get("status") for c, x in (r.get("checks") or {}).items()}},
                         indent=1))
        return code

    if a.cmd == "phase-2":
        if a.list:
            print("\n".join(phase2.CHECK_IDS))
            return 0
        if a.exit_check:
            r, code = phase2.exit_check()
            print(json.dumps(r, indent=1, default=str))
            return code
        try:
            only = phase2.parse_only(a.only)
            v, code = phase2.run(only=only, out_dir=a.out, fast=a.fast, run_seed=a.seed)
        except phase2.NotAVerifyCheck as e:
            print(f"not a verify check: {e} (run by the proof command `verify phase-2-attempt K`)", file=sys.stderr)
            return 2
        except phase2.UnknownCheck as e:
            print(f"unknown check id: {e}", file=sys.stderr)
            return 2
        s = v["summary"]
        for cid in s["this_call"]["ran"]:
            print(f"{cid:6} {v['checks'][cid]['status']}")
        print(f"pass {s['pass']}, fail {s['fail']}, error {s['error']}, not run {s['not_run']}")
        return code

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


def _phase3(a) -> int:
    try:
        if a.cmd == "phase-3-bot":
            r, code = phase3.bot(out_dir=a.out)
            print(json.dumps({c: x.get("status") for c, x in r.items()}, indent=1))
            return code
        if a.list:
            print("\n".join(phase3.CHECK_IDS))
            return 0
        if getattr(a, "hunt", False):
            if a.dev or a.only or a.out or a.preflight or a.write_manifest or a.exit_check:
                print("refused: --hunt takes no other option but --seed", file=sys.stderr)
                return 2
            from vespasian.verify import hunt
            return hunt.run_hunt(seed=a.seed)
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


def _phase5(a) -> int:
    if a.cmd in ("phase-5-attempt", "phase-5-fullpool"):
        fn = phase5.attempt if a.cmd == "phase-5-attempt" else phase5.fullpool
        try:
            r, code = fn(a.k, config=a.config, out_dir=a.out, seed=a.seed, dev=a.dev)
        except phase5.Refused as e:
            print(f"refused: {e}", file=sys.stderr)
            return 2
        print(json.dumps({"attempt": r.get("attempt"), "kind": r.get("kind"), "formal": r.get("formal"),
                          "passed": r.get("passed"), "c9": r.get("c9"),
                          "checks": {c: x.get("status") for c, x in (r.get("checks") or {}).items()}}, indent=1))
        return code
    if a.list:
        print("\n".join(phase5.CHECK_IDS))
        return 0
    if a.exit_check:
        r, code = phase5.exit_check()
        print(json.dumps(r, indent=1, default=str))
        return code
    try:
        v, code = phase5.run(only=a.only, out_dir=a.out, dev=a.dev, run_seed=a.seed, soak_dir=a.soak)
    except phase5.UnknownCheck as e:
        print(f"unknown check id: {e}", file=sys.stderr)
        return 2
    except phase5.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    s = v["summary"]
    for cid in s["this_call"]["ran"]:
        print(f"{cid:6} {v['checks'][cid]['status']}")
    print(f"pass {s['pass']}, fail {s['fail']}, error {s['error']}, not run {s['not_run']}")
    return code


def _phase6(a) -> int:
    if a.list:
        print("\n".join(phase6.CHECK_IDS))
        return 0
    if a.exit_check:
        r, code = phase6.exit_check()
        print(json.dumps(r, indent=1, default=str))
        return code
    try:
        v, code = phase6.run(only=a.only, out_dir=a.out, dev=a.dev, run_seed=a.seed)
    except phase6.UnknownCheck as e:
        print(f"unknown check id: {e}", file=sys.stderr)
        return 2
    except phase6.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    s = v["summary"]
    for cid in s["this_call"]["ran"]:
        x = v["checks"][cid]
        print(f"{cid:6} {x['status']}" + (" (information only in a dev call)" if x.get("info_only") else ""))
    print(f"pass {s['pass']}, fail {s['fail']}, error {s['error']}, judged in phase-9 "
          f"{len(s.get('judged_in_phase9', []))}, not run {s['not_run']}")
    return code


def _phase7(a) -> int:
    if a.list:
        print("\n".join(phase7.CHECK_IDS))
        return 0
    if a.exit_check:
        r, code = phase7.exit_check()
        print(json.dumps(r, indent=1, default=str))
        return code
    try:
        v, code = phase7.run(only=a.only, out_dir=a.out, dev=a.dev, run_seed=a.seed)
    except phase7.UnknownCheck as e:
        print(f"unknown check id: {e}", file=sys.stderr)
        return 2
    except phase7.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    s = v["summary"]
    for cid in s["this_call"]["ran"]:
        x = v["checks"][cid]
        print(f"{cid:6} {x['status']}" + (" (information only in a dev call)" if x.get("info_only") else ""))
    print(f"pass {s['pass']}, fail {s['fail']}, error {s['error']}, not applicable {len(s['not_applicable'])}, "
          f"judged in phase-9 {len(s.get('judged_in_phase9', []))}, not run {s['not_run']}")
    return code


def _phase8(a) -> int:
    from vespasian.verify import phase8   # imported here: its check list is read from the Phase 8 report
    if a.list:
        print("\n".join(phase8.CHECK_IDS))
        return 0
    if a.exit_check:
        r, code = phase8.exit_check()
        print(json.dumps(r, indent=1, default=str))
        return code
    try:
        v, code = phase8.run(only=a.only, out_dir=a.out, dev=a.dev, run_seed=a.seed)
    except phase8.UnknownCheck as e:
        print(f"unknown check id: {e}", file=sys.stderr)
        return 2
    except phase8.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    s = v["summary"]
    for cid in s["this_call"]["ran"]:
        x = v["checks"][cid]
        print(f"{cid:6} {x['status']}" + (" (not built yet)" if x.get("not_built") else ""))
    print(f"pass {s['pass']}, fail {s['fail']}, error {s['error']}, not run {s['not_run']}, "
          f"not built {len(s['not_built'])}")
    return code



def _phase9(a) -> int:
    from vespasian.verify import phase9
    if a.list:
        print("\n".join(phase9.CHECK_IDS))
        return 0
    if a.exit_check or a.clean_start:
        r, code = phase9.exit_check() if a.exit_check else phase9.clean_start()
        print(json.dumps(r, indent=1, default=str))
        return code
    try:
        v, code = phase9.run(only=a.only, out_dir=a.out, dev=a.dev, run_seed=a.seed, scripted=a.scripted,
                             rejudge=a.rejudge)
    except phase9.UnknownCheck as e:
        print(f"unknown check id: {e}", file=sys.stderr)
        return 2
    except phase9.Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    s = v["summary"]
    for cid in s["this_call"]["ran"]:
        x = v["checks"][cid]
        print(f"{cid:6} {x['status']}" + (" (information only in a dev call)" if x.get("info_only") else ""))
    print(f"pass {s['pass']}, fail {s['fail']}, error {s['error']}, not run {s['not_run']}")
    return code


if __name__ == "__main__":
    sys.exit(main())
