"""The Mac's proof of what makes V3's training faster, at equal clock time: with against without. A development trial, never V3's real training.

    python night.py --repo CLONE --out DIR --arms arms.json --minutes 75 [--until 09:45] [--tiny]        night.sh calls it, on the Mac, DIR in the repo's tmp/

arms.json: what each arm changes in models/md-v3.json (main ce22238: keep 0.75, adaptive rate with a floor of 1e-4). Pairs run in the order plain fast, fast plain, plain fast, so
that a Mac getting warmer or cooler favours neither. A pair starts only if both its runs can end by --until. A run is DIR/run-NN: final.pt, a copy every 62,500 games
(part62, part125, ...; the equal-games reading), metrics.jsonl, done.json.
"""
import argparse, datetime, json, os, shutil, subprocess, sys, threading, time
from pathlib import Path

EVERY, ORDER = 62_500, ("plain", "fast", "fast", "plain", "plain", "fast")


def options(change: dict, tiny: bool) -> dict:
    """Trainer5's options from V3's own settings file, as its launch makes them, with the arm's changes."""
    import dataclasses
    from vespasian import models
    from vespasian.league import model_api
    from vespasian.ops import run
    s = models.load("models/md-v3.json")
    for block, values in change.items(): s[block].update(values)
    if tiny: s["speed"] = {"actor_device": "cpu", "games_in_flight": 64, "rust_game_threads": 1, "learner": {"flat_adam": True}, **({"end_decided": s["speed"]["end_decided"]} if "end_decided" in s["speed"] else {})}
    cfg = models.render(s, run_seed=1, k_updates=2000, dev=True, dev_run={"max_in_flight": 256}); assert cfg["dev"] is True
    cfg["trainer"].update(lockstep=False)
    if not tiny: cfg["trainer"].update(device="mps", amp=False)                 # (as V3 learns today: full precision; choosing in half, by the settings file)
    o = run.trainer_options(cfg)
    if tiny: o.update(device="cpu", model_config=model_api.tiny_config(), ppo=dataclasses.replace(o["ppo"], batch_size=1024, minibatch=512))
    return o


def memory(to: Path, tr, stop: threading.Event) -> None:
    """Once a minute: the time, the update, and the resident MB of this process and of each process it started (the learner is the largest of them)."""
    while not stop.wait(60):
        got = {int(p): (int(q), int(r) // 1024) for p, q, r in (x.split()[:3] for x in subprocess.run(["ps", "-axo", "pid=,ppid=,rss="], capture_output=True, text=True).stdout.splitlines())}
        me = os.getpid(); mine = sorted((r for q, r in got.values() if q == me), reverse=True)
        with to.open("a") as f: f.write(json.dumps({"at": round(time.time()), "update": tr.updates, "games": tr.games, "main_mb": got[me][1], "learner_mb": mine[0] if mine else 0, "others_mb": sum(mine[1:])}) + "\n")


def one(out: Path, name: str, arm: str, seed: int, change: dict, seconds: float, tiny: bool) -> None:
    from vespasian.league import model_api, versions
    from vespasian.league.trainer5 import Trainer5
    d = out / name; shutil.rmtree(d, ignore_errors=True); d.mkdir(parents=True)
    o = options(change, tiny); every = 200 if tiny else EVERY; tr = Trainer5(d, seed, **o)

    def copy(n: int, file: str) -> None:
        m = model_api.build(tr.config, seed=0); m.load_state_dict(dict(tr.snapshot()["weights"])); versions.save_version(d / file, m, version=n, training_step=tr.updates)

    stop = threading.Event(); threading.Thread(target=memory, args=(d / "memory.jsonl", tr, stop), daemon=True).start()
    try:
        copy(0, "P0.pt"); tr.add_opponent(0, d / "P0.pt"); tr.resume(); t0 = told = time.monotonic(); n = 0; at = []
        while time.monotonic() - t0 < seconds:                                # (the copies and pauses count: a real run has them too)
            tr.train_updates(1, ahead=1)
            if tr.games >= every * (n + 1):
                n += 1; copy(n, f"part{n * every // 1000 if not tiny else n}.pt"); tr.add_opponent(n, d / f"part{n * every // 1000 if not tiny else n}.pt"); at.append([tr.games, round(time.monotonic() - t0)])
                tr.resume()
            if tr.skipped > 2: raise SystemExit(f"{name}: {tr.skipped} updates were undone")
            if time.monotonic() - told > 300: told = time.monotonic(); print(f"{name} {arm}: {tr.games} games, {(told - t0) / 60:.0f} min, {(told - t0) / tr.games * 1000:.2f} s per 1,000 games", flush=True)
        took = time.monotonic() - t0; copy(n + 1, "final.pt"); tr.pause()
        rows = [json.loads(x) for x in (d / "trainer/metrics.jsonl").read_text().splitlines()]; shutil.copy(d / "trainer/metrics.jsonl", d / "metrics.jsonl")
        (d / "done.json").write_text(json.dumps({"name": name, "arm": arm, "start": "zero", "seed": seed, "switches": {"fast": arm == "fast"}, "change": change, "games": tr.games, "updates": tr.updates, "seconds": took,
                                                 "s_per_1000_games": took / tr.games * 1000, "learned": sum(r["samples"] for r in rows), "copies": at, "skipped": tr.skipped, "lr_last": rows[-1]["lr_next"]}, indent=1))
        print(f"{name} {arm}: done, {tr.games} games in {took / 60:.1f} min", flush=True)
    finally:
        stop.set(); tr.close()
    shutil.rmtree(d / "trainer", ignore_errors=True)


def main() -> None:
    A = argparse.ArgumentParser(); A.add_argument("--repo", required=True); A.add_argument("--out", required=True); A.add_argument("--arms", required=True); A.add_argument("--minutes", type=float, required=True)
    A.add_argument("--until", help="HH:MM, the Mac's clock"); A.add_argument("--tiny", action="store_true"); a = A.parse_args()
    out, arms = Path(a.out).resolve(), json.loads(Path(a.arms).read_text()); sys.path.insert(0, str(Path(a.repo).resolve())); os.chdir(a.repo); end = None
    if a.until:
        h, m = map(int, a.until.split(":")); now = datetime.datetime.now(); end = now.replace(hour=h, minute=m, second=0); end += datetime.timedelta(days=end <= now)
    from vespasian.ops import ctl
    for i, arm in enumerate(ORDER):
        name = f"run-{i + 1:02d}"
        if (out / name / "done.json").is_file(): continue
        first = i % 2 == 0
        if end and datetime.datetime.now() + datetime.timedelta(minutes=(a.minutes + 4) * (2 if first else 1)) > end: print(f"no time left for {name}", flush=True); break
        if live := ctl.processes(): sys.exit(f"a training run is going on this computer: {live}")
        one(out, name, arm, 83_001 + i // 2, arms[arm], a.minutes * 60, a.tiny)
        if not a.tiny: time.sleep(120)


if __name__ == "__main__":
    main()
