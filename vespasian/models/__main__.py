"""python -m vespasian.models <command> SETTINGS

    check    say whether the settings file is right and which files still have to be stamped
    stamp    fill every sha256 from its file (after the pack and the odds are built); a pack that was not made with the
             values of the `builder` block, or by a stand-in judge, is refused
             --judge FILE: before the search, write the hash of the judge's weights and nothing else
    render   write the run configuration, and settings.json beside it

A real run is started with `python -m vespasian.ops.launch --model SETTINGS`, not with render. For a development run:
    render SETTINGS --dev --k 2 --out DIR/run-config.json   [--paths DIR with universe.json, pack.json.gz,
        buckets.json.gz and sets.json.gz] [--model tiny] [--gate-pairs N] [--dev-run '{"batch": 512}'] [--seed S]
Exit code 2: refused, with the reason and the key.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

from vespasian import models


def moved(settings: dict, folder) -> dict:
    """The settings with every pack and odds file taken from `folder` (same file names), stamped."""
    s = copy.deepcopy(settings)
    for key in models._files(s):
        if key != "start_from":
            models._put(s, key, str(Path(folder) / Path(models._get(s, key)).name))
    return models.stamped(s)


def small(settings: dict, pairs: int) -> dict:
    """The settings with `pairs` pairs in every check and no other evaluation games."""
    s = copy.deepcopy(settings)
    s["gate"].update(pairs=pairs, eval_pairs=pairs, rating_pairs=pairs, round_robin_pairs=0, top_choice=False)
    return s


def cmd_check(a) -> None:
    s = models.load(a.settings)
    models.render(s, run_seed=0, k_updates=1, dev=True)
    open_ = [k for k in models._files(s) if models._get(s, f"{k}_sha256") is None]
    if not open_:
        models.check_files(s)
    print(f"{s['name']}: valid, sha256 {models.settings_sha256(s)}; "
          + (f"not stamped yet: {', '.join(open_)}" if open_ else "every file matches, ready to launch"))


def cmd_stamp(a) -> None:
    s = models.stamp(a.settings, judge=a.judge)
    if a.judge is not None:
        print(f"builder.judge: {s['builder']['judge']} {s['builder']['judge_weights_sha256']}")
        return
    for k in models._files(s):
        print(f"{k}: {models._get(s, k)} {models._get(s, f'{k}_sha256')}")


def cmd_render(a) -> None:
    from vespasian.calc.seeds import fresh_run_seed
    from vespasian.ops import runcfg

    s = models.load(a.settings)
    for flag in ("paths", "model", "gate_pairs", "dev_run"):
        if getattr(a, flag) is not None and not a.dev:
            raise models.SettingsError(f"--{flag.replace('_', '-')} is for a development render: add --dev")
    if a.paths is not None:
        s = moved(s, Path(a.paths).resolve())
    if a.model is not None:
        s["model"]["config"] = a.model
    if a.gate_pairs is not None:
        s = small(s, a.gate_pairs)
    seed = a.seed if a.seed is not None else 1 if a.dev else fresh_run_seed()
    cfg = models.render(s, run_seed=seed, k_updates=a.k, dev=a.dev, dev_run=a.dev_run)
    out = runcfg.write(a.out, cfg)
    runcfg._atomic_text(out.with_name("settings.json"), models.dumps(s))
    print(f"{out}: {s['name']}, run seed {seed}, K {a.k}{', development' if a.dev else ''}; "
          f"{out.with_name('settings.json')} beside it")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.models", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    for name, run in (("check", cmd_check), ("stamp", cmd_stamp), ("render", cmd_render)):
        p = sub.add_parser(name)
        p.set_defaults(run=run)
        p.add_argument("settings", help="models/<name>.json")
        if name == "stamp":
            p.add_argument("--judge", metavar="FILE", help="the judge's version file")
    p.add_argument("--out", required=True, help="the run configuration to write; settings.json goes beside it")
    p.add_argument("--k", type=int, required=True, help="learner updates between two gate checks")
    p.add_argument("--seed", type=int, help="run seed (default: a fresh one; 1 with --dev)")
    p.add_argument("--dev", action="store_true", help="a development run: CPU, files may be missing")
    p.add_argument("--paths", metavar="DIR", help="(dev) take the pack and odds files from DIR")
    p.add_argument("--model", choices=("standard", "tiny"), help="(dev) the network size")
    p.add_argument("--gate-pairs", type=int, help="(dev) pairs in the gate, yardstick and rating games")
    p.add_argument("--dev-run", type=json.loads, metavar="JSON", help="(dev) options of ops/run's dev_run block")
    a = ap.parse_args(argv)
    try:
        a.run(a)
    except ValueError as e:                     # SettingsError and runcfg.ConfigError
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
