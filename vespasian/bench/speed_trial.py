"""The speed switches of 2026-12-25 timed on the real system, one arm after the other, in one command. Started by hand on the
Mac, after its owner has paused the training (tools/speed/mac-trial.sh is this; docs/decisions.md, "Fewer GPU waits and
operations per chooser call").

    python -m vespasian.bench.speed_trial [--quick] [--arms ABCDEFG] [--minutes M] [--warmup-s S] [--wait-cool S]
        [--run RUN_FOLDER | --weights V9.pt --past V8.pt ...] [--out DIR] [--facts verify|production] [--dry-run] [--smoke]

The arms, each one a `vespasian.bench.chooser_trial run` with the same weights, past versions, teams and battle seeds:
    A   before: every switch of 2026-12-25 off (the event lookup, the wire blocks, the worked-out inputs, the GPU copies)
    B   the code's defaults: all of them on
    C   B and the learner's flat_adam
    D   C and the past versions' models on the processor
    E   C and the whole move chooser on the processor
    F   C and small GPU batches packed
    G   C and the past versions' rows held for up to 16 rows or 30 ms
A letter may come twice (--arms ABCDEFGA): two equal arms show how far the machine itself drifts. A and B, and C on the GPU,
learn and play the same; D to G change the last bits of some scores or when a position is answered. Which of them a real run
uses is its owner's decision: this only times them.

Times: 6 counted minutes per arm after 2 of warm-up, about 70 minutes for all seven; --quick: 2 after 1, about 30.

It only reads: the newest version file under RUN_FOLDER/versions (default: this folder's runs/final, else the main folder's) is
what the learner starts from, the four before it are the past versions. It refuses to start (exit 2) while anything of this
project trains, checks or benches here, and stops when such a process appears; it stops or changes no run itself.
DIR (default .cache/speed-trial/DATE-TIME) gets a folder per arm and table.txt, written again after every arm.
Exit 1: an arm did not run to its end; the table says which. Ctrl-C ends the arm that runs and prints the table so far.

    --smoke    tiny model, CPU, seconds per arm: tests the tool, measures nothing
"""
from __future__ import annotations

import argparse
import json
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from vespasian.bench import chooser_trial
from vespasian.bench.chooser_trial import EXIT_REFUSED, ROOT, Refused

MAIN = Path("/Users/akhilvarma/Developer/vespasian")
PAST = 4
FLAT = ("--learner", "flat_adam=on")
ON = ("--event-shortcut", "on")
# letter: (what it is, chooser_trial's switches)
ARMS = {
    "A": ("before (today's switches off)",
          ("--event-shortcut", "off", "--no-from-blocks", "--no-fast-end", "--no-merge-inputs", "--no-lean-play",
           "--no-cpu-inputs", "--no-one-copy", "--no-one-read", "--learner", "merge_inputs=off,inputs_once=off,lean_loss=off")),
    "B": ("new defaults", ON),
    "C": ("B + flat_adam", (*ON, *FLAT)),
    "D": ("C + past versions on the CPU", (*ON, *FLAT, "--past-device", "cpu")),
    "E": ("C + whole chooser on the CPU", (*ON, *FLAT, "--actor-device", "cpu")),
    "F": ("C + small batches packed", (*ON, *FLAT, "--pack-small")),
    "G": ("C + past rows held (16 / 30 ms)", (*ON, *FLAT, "--hold-rows", "16", "--hold-ms", "30")),
}
FULL = {"minutes": 6.0, "warmup_s": 120.0, "wait_cool": 45.0}
QUICK = {"minutes": 2.0, "warmup_s": 60.0, "wait_cool": 20.0}
SMOKE = {"minutes": 0.1, "warmup_s": 3.0, "wait_cool": 0.0}
START_S = 45                                        # a guess: loading, the first games and closing, per arm


def say(text: str = "") -> None:
    print(text, flush=True)


# ---------------------------------------------------------------------------------------------- what is timed
def arms_of(text: str) -> list:
    """"ABCA" or "A,B,C,A" -> [(folder name, letter)]: the second A's is "A2"."""
    out: list = []
    for x in re.sub(r"[\s,]", "", text).upper():
        if x not in ARMS:
            raise Refused(f"unknown arm {x!r} (known: {', '.join(ARMS)})")
        n = 1 + sum(y == x for _, y in out)
        out.append((x if n == 1 else f"{x}{n}", x))
    if not out:
        raise Refused("--arms names no arm")
    return out


def run_folder(given: str | None) -> Path:
    if given:
        return Path(given).resolve()
    found = [d / "runs" / "final" for d in (ROOT, MAIN)]
    return next((d for d in found if (d / "versions").is_dir()), found[0])


def version_files(run: Path) -> list:
    """The run's version files, newest first: the one to start from, then up to PAST to play against."""
    got = [(int(m[1]), f) for f in (run / "versions").glob("V*.pt") if (m := re.fullmatch(r"V(\d+)\.pt", f.name))]
    if not got:
        raise Refused(f"{run / 'versions'} holds no version file (V0.pt, V1.pt, ...): name the run's folder with --run, or "
                      f"the files with --weights and --past")
    return [f for _, f in sorted(got, reverse=True)[:1 + PAST]]


def _smoke_versions(folder: Path) -> list:
    from vespasian.league import model_api, versions

    folder.mkdir(parents=True)
    for v in (0, 1, 2):
        versions.save_version(folder / f"V{v}.pt", model_api.build(model_api.tiny_config(), seed=v), version=v, training_step=0)
    return version_files(folder.parent)


def command(name: str, letter: str, out: Path, files: list, a) -> list:
    cmd = [sys.executable, "-m", "vespasian.bench.chooser_trial", "run", "--out", out / name, "--name", name, "--weights", files[0]]
    if files[1:]:
        cmd += ["--past", *files[1:]]
    cmd += ["--minutes", a.minutes, "--warmup-s", a.warmup_s, "--wait-cool", a.wait_cool, "--facts", a.facts]
    return [str(x) for x in (*cmd, *(["--smoke"] if a.smoke else []), *ARMS[letter][1])]


# ---------------------------------------------------------------------------------------------- the table
COLUMNS = (("decisions/s", "decisions_per_s", 1), ("s/update", "wall_s_per_update", 1), ("learner s", "update_s", 1),
           ("rows/call", "passes.learner.rows_per_forward", 1), ("past rows/call", "passes.past.rows_per_forward", 1))
LEGEND = ("s/update: from one update's end to the next; learner s: what the learner itself worked on each.\n"
          "rows/call: positions per call of the learner's copy; past rows/call: of a past version.")


def table(out: Path, arms: list) -> str:
    """One line per arm that was started, in their order."""
    S = {n: json.loads(p.read_text()) for n, _ in arms if (p := out / n / "summary.json").is_file()}
    head = f"{'arm':<36}" + "".join(f"{c:>{len(c) + 2}}" for c, _, _ in COLUMNS) + f"{'against ' + arms[0][0]:>13}"
    lines, notes, first = [head, "-" * len(head)], [], (S.get(arms[0][0]) or {}).get("decisions_per_s")
    for n, letter in arms:
        label = f"{n:<3} {ARMS[letter][0]}"
        s = S.get(n)
        if s is None:
            lines.append(f"{label:<36}  not run")
            continue
        cells = [chooser_trial._get(s, path) for _, path, _ in COLUMNS]
        rate = s.get("decisions_per_s")
        lines.append(f"{label:<36}" + "".join(f"{'-' if v is None else f'{v:.{d}f}':>{len(c) + 2}}"
                                              for v, (c, _, d) in zip(cells, COLUMNS))
                     + f"{f'{100 * (rate / first - 1):+.1f}%' if first and rate else '-':>13}")
        if not s["complete"]:
            notes.append(f"! {n} did not run to its end: {s['error']}")
        notes += [f"! {n}: {k} {v}" for k, v in s.get("bad", {}).items() if v]
    twice = [(n, m) for i, (n, x) in enumerate(arms) for m, y in arms[i + 1:] if x == y and n in S and m in S]
    for n, m in twice:
        p, q = (S[k].get("decisions_per_s") for k in (n, m))
        if p and q:
            notes.append(f"{n} and {m} are the same arm and differ by {100 * (q / p - 1):+.1f}%: a gain no larger than that says nothing.")
    if not twice:
        notes.append("Arms this short differ by a few percent on their own; repeat the first (--arms A...A) to see by how much.")
    if any(s["settings"]["smoke"] for s in S.values()):
        notes.append("! a smoke run: it measures nothing")
    return "\n".join([*lines, "", LEGEND, *notes])


def write_table(out: Path, arms: list) -> str:
    text = table(out, arms)
    done = [out / n for n, _ in arms if (out / n / "summary.json").is_file()]
    more = "\n\nEverything measured:\n" + chooser_trial.compare(done) if done else ""
    (out / "table.txt").write_text(text + more + "\n", encoding="utf-8")
    return text


# ---------------------------------------------------------------------------------------------- the arms in turn
def _one(cmd: list) -> tuple:
    """-> (exit code, whether somebody asked to stop). The arm is always waited for: it closes its workers and its learner."""
    p, stopped = subprocess.Popen(cmd, cwd=ROOT), False
    while True:
        try:
            return p.wait(), stopped
        except KeyboardInterrupt:                    # (Ctrl-C reached the arm as well)
            if not stopped:
                say("stopping: waiting for this arm to close its processes")
            stopped = True


def _on_term(*_):
    raise KeyboardInterrupt


def run(a) -> int:
    arms = arms_of(a.arms)
    if a.minutes <= 0 or a.warmup_s < 0 or a.wait_cool < 0:
        raise Refused("--minutes must be above 0, --warmup-s and --wait-cool 0 or more")
    if a.past and not a.weights:
        raise Refused("--past needs --weights")
    out = Path(a.out).resolve() if a.out else ROOT / ".cache" / "speed-trial" / time.strftime("%Y%m%d-%H%M%S")
    if a.smoke and not a.weights:
        files = []
    elif a.weights:
        files = [Path(f).resolve() for f in (a.weights, *a.past)]
    else:
        files = version_files(run_folder(a.run))
    chooser_trial.refuse(out, files)
    about = len(arms) * (60 * a.minutes + a.warmup_s + a.wait_cool + (15 if a.smoke else START_S)) / 60
    if a.smoke and not files:
        files = [out / "smoke" / "versions" / f"V{v}.pt" for v in (2, 1, 0)]
        if not a.dry_run:
            files = _smoke_versions(out / "smoke" / "versions")
    say(f"{len(arms)} arms, {a.minutes:g} counted minutes each: about {about:.0f} minutes in all")
    say(f"starts from {files[0]}; past versions: {', '.join(f.name for f in files[1:]) or 'none'}")
    say(f"results: {out}")
    if a.dry_run:
        for n, x in arms:
            say(f"\n{n}  {ARMS[x][0]}\n    " + " ".join(command(n, x, out, files, a)[1:]))
        return 0
    out.mkdir(parents=True, exist_ok=True)
    code, stopped, term = 0, False, signal.signal(signal.SIGTERM, _on_term)
    try:
        for k, (n, x) in enumerate(arms):
            say(f"\n== arm {n} ({k + 1} of {len(arms)}): {ARMS[x][0]}")
            got, stopped = _one(command(n, x, out, files, a))
            write_table(out, arms)
            if got:
                code = got if got == EXIT_REFUSED else code or 1
            if stopped or got == EXIT_REFUSED:       # (a run was started meanwhile, or this machine cannot run the arms)
                break
    except KeyboardInterrupt:
        stopped = True
    finally:
        signal.signal(signal.SIGTERM, term)
    say("\n" + write_table(out, arms))
    say(f"\nwritten to {out / 'table.txt'}")
    return code or int(stopped)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tools/speed/mac-trial.sh", formatter_class=argparse.RawDescriptionHelpFormatter,
                                 description="Times the speed switches on the real system, one arm after the other.\n\narms:\n"
                                 + "\n".join(f"  {k}  {v[0]}" for k, v in ARMS.items()))
    ap.add_argument("--quick", action="store_true", help="2 counted minutes per arm after 1 of warm-up: about 30 minutes for all")
    ap.add_argument("--arms", default="".join(ARMS), help="the arms and their order, such as ABC or ABCA (default: all)")
    ap.add_argument("--minutes", type=float, help="counted minutes per arm (default 6)")
    ap.add_argument("--warmup-s", type=float, help="seconds before they are counted (default 120)")
    ap.add_argument("--wait-cool", type=float, help="seconds of rest before each arm, and up to as long again while the Mac is hot "
                                                    "(default 45)")
    ap.add_argument("--run", help="the run's folder, only read (default runs/final here, else in the main folder)")
    ap.add_argument("--weights", help="the version file to start from, instead of the run's newest")
    ap.add_argument("--past", nargs="+", default=[], help="the version files to play against")
    ap.add_argument("--out", help="a new folder for the results (default .cache/speed-trial/DATE-TIME)")
    ap.add_argument("--facts", choices=("verify", "production"), default="verify")
    ap.add_argument("--dry-run", action="store_true", help="show what would run")
    ap.add_argument("--smoke", action="store_true", help="tiny model, CPU, seconds per arm: tests the tool")
    return ap


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    for k, v in (SMOKE if a.smoke else QUICK if a.quick else FULL).items():
        if getattr(a, k) is None:
            setattr(a, k, v)
    try:
        return run(a)
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())
