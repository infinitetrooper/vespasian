"""Are smaller or cleaner training steps better, late in a run? Three copies of a stopped run train on from its newest save,
one after the other, and then play each other. The owner's page is docs/step-trial.md.

    python -m vespasian.bench.step_trial RUN_DIR [--decisions N] [--pairs N] [--out DIR] [--dry-run]

    A   the run's own settings
    B   smaller steps: target_kl 0.005 and an entropy bonus of 0.003 (MD V2: 0.015 and 0.01). The adaptive rule stays
    C   more games per step: twice the decisions per update, and twice as many averaged in every optimiser step, so an update
        still has as many steps. With only the first, each step would be as noisy as before

Every copy starts with the save's weights, optimiser state, learning rate, shuffle state, opponents and game number, so all
three are asked to play the same games. Each learns from the same number of decisions (N, about 3 hours on the Mac), so C makes half as many
updates and a Mac that slows down costs time, not learning.

Then 2 x `pairs` games each, on the run's held-out teams and its mix of sheets: B and C against A, which decides, and A, B and
C against the save they started from, for the record. The verdict was fixed before any result:
    BETTER   at least 53% against A, and the 95% interval above 50%
    WORSE    the interval below 50%
    SAME     anything else
The intervals cover the luck of the games, not that of a training run: each copy trains once.

RUN_DIR is only read. DIR (default .cache/step-trial) gets everything: plan.json, start.pt, past/, a folder per copy, table.txt
and summary.json. The same command goes on where a stopped trial ended (a copy from its last save, at most 20 minutes back).
It refuses to start, and stops, while a training run is going on this computer. The Showdown bot may play.
Exit codes: 0 done, 1 stopped, 2 refused.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import shutil
import signal
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / ".cache" / "step-trial"
ARMS = {"A": "today's settings", "B": "smaller steps", "C": "more games per step"}
MATCHES = (("B", "A"), ("C", "A"), ("A", "start"), ("B", "start"), ("C", "start"))
DECISIONS, PAIRS = 432 * 8192, 1000
SAVE_EVERY_S, WATCH_EVERY_S = 1200.0, 60.0
MORE = 0.53
SCHEDULE = 900                          # "final" schedules a run does not use (its round robin has 100 and up)
DECISIONS_PER_S, GAME_S = 330, 0.1      # guesses for the plan's time: MD V2's rate, and a self-test's


class Refused(RuntimeError):
    pass


def say(text: str = "") -> None:
    print(text, flush=True)


# ---------------------------------------------------------------------------------------------- the plan
def arm_ppo(ppo, arm: str):
    """The run's PPOConfig with what the copy changes, and nothing else."""
    if arm == "B":
        return dataclasses.replace(ppo, target_kl=0.005, entropy_coef=0.003)
    if arm == "C":
        return dataclasses.replace(ppo, batch_size=2 * ppo.batch_size, accumulate=2 * ppo.accumulate)
    return ppo


def refuse_live() -> None:
    from vespasian.ops import ctl

    if live := ctl.processes():
        raise Refused("a training run is going on this computer: " + ", ".join(f"{kind} {pid} of {d}" for kind, pid, d in live))


def options_of(out: Path) -> tuple[dict, dict]:
    """(the run's configuration, Trainer5's options from it), checked as the run itself checks them."""
    from vespasian.ops import run, runcfg

    cfg = runcfg.load(out / "run-config.json")
    try:
        run.check_settings(cfg)
    except run.Refused as e:
        raise Refused(str(e)) from None
    return cfg, run.trainer_options(cfg)


def make_plan(out: Path, decisions: int, pairs: int) -> dict:
    ppo = options_of(out)[1]["ppo"]
    arms = {a: dataclasses.asdict(arm_ppo(ppo, a)) for a in ARMS}
    most = max(p["batch_size"] for p in arms.values())
    if decisions < most or decisions % most or pairs < 1:
        raise Refused(f"--decisions must be a multiple of {most:,} (C's update), --pairs 1 or more")
    return {"decisions": decisions, "pairs": pairs, "arms": arms}


def prepare(run_dir: Path, out: Path) -> None:
    """Copies of all the trial needs from the run: its configuration, newest save, past iterations and added teams."""
    from vespasian.league import guard, teampool
    from vespasian.ops.ckpt import NoValidCheckpoint, RollingStore

    try:
        meta, payload = RollingStore(run_dir / "rolling").latest()
    except NoValidCheckpoint as e:
        raise Refused(str(e)) from None
    tr = payload["trainer"]
    (out / "past").mkdir(parents=True)
    paths = {}
    for v, p in tr["state"]["paths"].items():
        src = Path(p) if Path(p).is_file() else run_dir / Path(p).parent.name / Path(p).name
        paths[v] = str(shutil.copy(src, out / "past" / src.name))
    if (run_dir / teampool.FOLDER).is_dir():
        shutil.copytree(run_dir / teampool.FOLDER, out / teampool.FOLDER)
    guard.atomic_torch_save({"weights": tr["weights"], "optimizer": tr["optimizer"], "shuffle": tr["shuffle"],
                             "state": {**tr["state"], "paths": paths}, "seq": meta["seq"], "done": 0, "seconds": 0.0, "rows": 0},
                            out / "start.pt")


def show_plan(plan: dict) -> None:
    n = plan["decisions"]
    say(f"three copies, {n:,} decisions each (about {n / DECISIONS_PER_S / 3600:.1f} hours at {DECISIONS_PER_S} a second)")
    for a, p in plan["arms"].items():
        say(f"  {a}  {ARMS[a]:<20} {n // p['batch_size']:>4} updates of {p['batch_size']:,}, {512 * p['accumulate']:,} a step, "
            f"KL target {p['target_kl']}, entropy bonus {p['entropy_coef']}")
    say(f"then {len(MATCHES)} matches of {2 * plan['pairs']:,} games")
    hours = (3 * n / DECISIONS_PER_S + len(MATCHES) * 2 * plan["pairs"] * GAME_S) / 3600
    say(f"about {hours:.1f} hours in all, a guess")


# ---------------------------------------------------------------------------------------------- training a copy
def _load(path: Path) -> dict:
    import torch

    return torch.load(path, map_location="cpu", weights_only=True)


def _rows(path: Path) -> list:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.is_file() else []


def _version(path: Path, config: dict, weights: dict, step: int) -> None:
    from vespasian.league import model_api, versions

    m = model_api.build(config, seed=0)
    m.load_state_dict(weights)
    versions.save_version(path, m, version=0, training_step=step)


def train(out: Path, plan: dict, arm: str) -> None:
    from vespasian.league import guard, teampool
    from vespasian.league.loop import _jsonable
    from vespasian.league.trainer5 import Trainer5, _remove_stale_ring

    cfg, opts = options_of(out)
    opts["ppo"] = arm_ppo(opts["ppo"], arm)
    target = plan["decisions"] // opts["ppo"].batch_size
    d = out / arm
    save, log = d / "save.pt", d / "trainer" / "metrics.jsonl"
    if not save.is_file():                              # nothing of an earlier try is kept
        _remove_stale_ring(d / "trainer" / "ring.json")  # (the shared memory of a try that was killed)
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir()
        if (out / teampool.FOLDER).is_dir():
            shutil.copytree(out / teampool.FOLDER, d / teampool.FOLDER)
    at = _load(save if save.is_file() else out / "start.pt")
    if log.is_file():                                   # updates made after the save are made again
        log.write_text("".join(x + "\n" for x in log.read_text().splitlines()[:at["rows"]]))
    say(f"\n== {arm}, {ARMS[arm]}: {at['done']} of {target} updates done")
    tr = Trainer5(d, cfg["run_seed"], **opts)
    try:
        tr.load(at["weights"], at["optimizer"], at["shuffle"])
        tr.restore(at["state"])
        done, seconds = at["done"], at["seconds"]

        def keep() -> None:
            snap = tr.snapshot()
            guard.atomic_torch_save({"weights": guard._cpu(snap["weights"]), "optimizer": guard._cpu(snap["optimizer"]),
                                     "shuffle": snap["shuffle"], "state": _jsonable(tr.state()), "done": done,
                                     "seconds": seconds, "rows": len(_rows(log))}, save)

        tr.resume()
        t = saved = watched = time.monotonic()
        while done < target:
            done += tr.train_updates(1)["updates"]
            now = time.monotonic()
            seconds, t = seconds + now - t, now
            if done % 10 == 0 or done == target:
                r = tr.losses
                say(f"{seconds / 60:6.1f} min: update {done}, rate {r['lr']:.2e}, KL {r['approx_kl']:.4f}, value loss {r['value']:.4f}")
            if now - watched > WATCH_EVERY_S:
                watched = now
                refuse_live()
            if now - saved > SAVE_EVERY_S and done < target:
                keep()
                saved = now
        tr.pause()
        keep()
        _version(d / "final.pt", tr.config, tr.snapshot()["weights"], done)
    finally:
        tr.close()


# ---------------------------------------------------------------------------------------------- the games and the table
def verdict(rate: float, ci) -> str:
    return "WORSE" if ci[1] < 0.5 else "BETTER" if rate >= MORE and ci[0] > 0.5 else "SAME"


def play_match(out: Path, plan: dict, a: str, b: str) -> dict:
    from vespasian.eval.stats import summarize
    from vespasian.league import mix_rules, play, schedule, versions
    from vespasian.ops import run

    cfg, opts = options_of(out)
    models = [versions.load_version(out / "start-version.pt" if x == "start" else out / x / "final.pt")[0] for x in (a, b)]
    games = schedule.schedule(cfg["run_seed"], "final", SCHEDULE + (b == "start"), pairs=plan["pairs"])
    more = run.evaluation_options(cfg)
    if more:
        more["inputs"] = dict.fromkeys("AB", more["inputs"]["A"])
    r = play.play_games(*models, games, max_in_flight=opts["max_in_flight"], pool=opts["pool"], log_dir=out / "workers",
                        progress=lambda *_: refuse_live(), **more)
    s = {**summarize(r["scores"]), "a": a, "b": b, "seconds": r["seconds"]}
    if more:
        s["slices"] = mix_rules.slices([{**g, "pair": x["pair"]} for x, g in zip(games, r["games"])], r["scores"])
    return s


def results(out: Path, plan: dict) -> dict:
    got = {"plan": plan, "arms": {}, "matches": {}}
    for a, p in plan["arms"].items():
        if not (out / a / "final.pt").is_file():
            continue
        rows, at = _rows(out / a / "trainer" / "metrics.jsonl"), _load(out / a / "save.pt")
        last = rows[-max(1, len(rows) // 10):]
        mean = {k: sum(r[k] for r in last) / len(last) for k in ("approx_kl", "entropy", "value_loss", "pred_acc")
                if all(r[k] is not None for r in last)}
        got["arms"][a] = {"what": ARMS[a], "updates": at["done"], "skipped": sum(bool(r["skipped"]) for r in rows),
                          "hours": at["seconds"] / 3600, "decisions_per_s": plan["decisions"] / at["seconds"],
                          "lr_next": rows[-1]["lr_next"], **mean}
    for a, b in MATCHES:
        if (f := out / f"{a}-vs-{b}.json").is_file():
            m = json.loads(f.read_text())
            got["matches"][f"{a}-vs-{b}"] = {**m, **({"verdict": verdict(m["rate"], m["ci"])} if b == "A" else {})}
    return got


def table(got: dict) -> str:
    def score(name):
        m = got["matches"].get(name)
        return "-" if m is None else f"{100 * m['rate']:.1f}% ({100 * m['ci'][0]:.1f}-{100 * m['ci'][1]:.1f})"

    def num(v, form):
        return "-" if v is None else format(v, form)

    lines = ["| Copy | Updates | Hours | Decisions/s | Learning rate | KL | Entropy | Value loss | Foe guess | vs the save | vs A | Verdict |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for a, r in got["arms"].items():
        cells = [f"{a}: {r['what']}", r["updates"], f"{r['hours']:.2f}", f"{r['decisions_per_s']:.0f}", f"{r['lr_next']:.2e}",
                 num(r.get("approx_kl"), ".4f"), num(r.get("entropy"), ".3f"), num(r.get("value_loss"), ".4f"),
                 num(r.get("pred_acc"), ".1%"), score(f"{a}-vs-start"), score(f"{a}-vs-A"),
                 got["matches"].get(f"{a}-vs-A", {}).get("verdict", "-")]
        lines.append("| " + " | ".join(map(str, cells)) + " |")
    lines += ["", "KL to foe guess: means over the last tenth of the updates. Scores: 95% interval in brackets, for the luck of the",
              "games only. Each copy trained once."]
    return "\n".join(lines + [f"! {a} skipped {r['skipped']} updates" for a, r in got["arms"].items() if r["skipped"]])


# ---------------------------------------------------------------------------------------------- the command
def go(a) -> int:
    from vespasian.ops.procs import atomic_json

    run_dir, out = Path(a.run_dir).resolve(), Path(a.out).resolve()
    if out.is_relative_to(run_dir):
        raise Refused(f"{out} is inside the run's folder, which is only read")
    if not (run_dir / "run-config.json").is_file():
        raise Refused(f"{run_dir} is not a run folder")
    if a.dry_run:
        show_plan(make_plan(run_dir, a.decisions, a.pairs))
        return 0
    refuse_live()
    if not (out / "plan.json").is_file():               # written last: without it nothing in the folder counts
        if out.exists() and any(out.iterdir()) and not (out / "run-config.json").is_file():
            raise Refused(f"{out} holds something else")
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        shutil.copy(run_dir / "run-config.json", out)
        plan = make_plan(out, a.decisions, a.pairs)
        prepare(run_dir, out)
        start = _load(out / "start.pt")
        _version(out / "start-version.pt", options_of(out)[1]["model_config"], start["weights"], start["state"]["updates"])
        atomic_json(out / "plan.json", {**plan, "run": str(run_dir)})
    plan = json.loads((out / "plan.json").read_text())
    if plan != {**make_plan(out, a.decisions, a.pairs), "run": str(run_dir)}:
        raise Refused(f"{out} holds a trial with other settings: name another folder with --out, or remove it")
    show_plan(plan)
    for arm in ARMS:
        if not (out / arm / "final.pt").is_file():
            train(out, plan, arm)
    for x, y in MATCHES:
        if not (f := out / f"{x}-vs-{y}.json").is_file():
            say(f"\n== {x} against {y}")
            atomic_json(f, play_match(out, plan, x, y))
    got = results(out, plan)
    atomic_json(out / "summary.json", got)
    (out / "table.txt").write_text(table(got) + "\n")
    say(f"\n{table(got)}\n\nwritten to {out / 'table.txt'}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.bench.step_trial", description=__doc__.split("\n\n")[0])
    ap.add_argument("run_dir", help="the stopped run, such as runs/md-v2")
    ap.add_argument("--decisions", type=int, default=DECISIONS, help=f"decisions each copy learns from (default {DECISIONS:,})")
    ap.add_argument("--pairs", type=int, default=PAIRS, help=f"pairs of games per match (default {PAIRS:,})")
    ap.add_argument("--out", default=str(OUT), help="the trial's folder (default .cache/step-trial)")
    ap.add_argument("--dry-run", action="store_true", help="show the plan only")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        return go(ap.parse_args(argv))
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("stopped; the same command goes on from the last save", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
