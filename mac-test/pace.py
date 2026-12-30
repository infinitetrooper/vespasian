"""One system's real trainer, timed over a number of games: V2 (its pinned code and settings) or V3 (this branch).

    python pace.py v3 --run /path/to/runs/md-v2 --games 250000 --out FILE.json [--set '{"threads": 3}'] [--self-test 400]

Run from the top folder of the code it should time. Both sides start from V2's best iteration and its past iterations, which are
only read. It works in a temporary folder and removes it. Prints a line per slice, and at the end seconds per 1,000 games without
the first quarter (warm-up).
"""
import argparse, json, os, shutil, statistics, subprocess, sys, tempfile, time
from pathlib import Path

sys.path.insert(0, os.getcwd())
sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
os.environ.setdefault("VESPASIAN_CALC_VERIFY", "1")
V3 = {"threads": 2, "in_flight": 2048, "device": "mps", "half": True, "amp": True, "teams_batch": 4096, "batch": 8192, "minibatch": 1024,
      "keep": 0.5, "learner_threads": 1, "past_share": 0.5, "past": 10, "slices": 10, "actor": {}, "room": 0}


def memory_mb(pids) -> float:
    out = subprocess.run(["ps", "-o", "rss=", "-p", ",".join(map(str, pids))], capture_output=True, text=True).stdout
    return round(sum(int(x) for x in out.split()) / 1024)


def swap() -> str:
    p = subprocess.run("sysctl -n vm.swapusage", shell=True, capture_output=True, text=True)
    return p.stdout.strip()


def heat() -> str:
    p = subprocess.run("pmset -g therm", shell=True, capture_output=True, text=True)
    return " ".join(p.stdout.split())[-160:]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("side", choices=("v2", "v3")); ap.add_argument("--run", required=True); ap.add_argument("--games", type=int, required=True)
    ap.add_argument("--out", required=True); ap.add_argument("--set", default="{}"); ap.add_argument("--self-test", type=int, default=0)
    ap.add_argument("--weights-only", action="store_true", help="no league.json in --run: every I*.pt or V*.pt in it")
    args = ap.parse_args()
    a = {**V3, **json.loads(args.set)}
    import vespasian
    assert Path(vespasian.__file__).resolve().is_relative_to(Path.cwd().resolve()), vespasian.__file__
    from vespasian.league import model_api, play, schedule, trainer5, versions

    run = Path(args.run).resolve()
    if args.weights_only:
        files = {int(p.stem[1:]): p for p in run.glob("[IV]*.pt") if p.stem[1:].isdecimal()}
        best = max(files)
    else:
        league = json.loads((run / "league.json").read_text())
        files = {int(r["version"]): run / r["path"] if not os.path.isabs(r["path"]) else Path(r["path"]) for r in league["records"]}
        best = int(league["best"])
    past = {v: files[v] for v in sorted(files) if files[v].exists()}
    past = dict(list(past.items())[-a["past"]:])
    d = Path(tempfile.mkdtemp(prefix="pace-"))
    if args.side == "v2":
        from vespasian.ops import run as run_module, runcfg
        options = run_module.trainer_options(runcfg.load(run / "run-config.json"))
        shown = {k: str(v)[:300] for k, v in options.items() if k not in ("profile", "model_config")}
    else:
        from vespasian import models
        from vespasian.train.ppo import PPOConfig
        gpu = a["device"] != "cpu"
        options = dict(
            model_config=model_api.standard_config(), pool="pack:data/packs/md-v2/pack.json.gz", max_in_flight=a["in_flight"],
            device=a["device"], amp=a["amp"] and gpu, actor_device="cpu", actor_options={"rust": True, "half": a["half"], **a["actor"]},
            teams_batch=a["teams_batch"], learner_threads=a["learner_threads"],
            learner_options={"flat_adam": True, **({"fast_gpu": True, "scale_loss": True} if gpu else {})},
            ppo=PPOConfig(lr=2.6e-5, entropy_coef=0.01, batch_size=a["batch"], gae_lambda=0.95, passes=1, minibatch=a["minibatch"], keep=a["keep"]),
            sheets={"closed_share": 0.5}, profile=models.profile(models.load("models/md-v2.json")),
            opponent_mix={"past_share": a["past_share"], "weighting": "struggle", "max_loaded": 4}, rust_game_threads=a["threads"])
        shown = a
    result = {"side": args.side, "code": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
              "settings": shown, "best": best, "slices": []}
    tr = None
    try:
        tr = trainer5.Trainer5(d, 5, **options)
        model, _ = versions.load_version(files[best])
        adam = versions.load_optimizer_state(files[best]) if args.side == "v2" else None    # with it V2 keeps its small learning rate
        if args.side == "v2" and adam is None and not args.weights_only:
            raise SystemExit("V2's best iteration has no optimiser state beside it")
        tr.load(model.state_dict(), adam)
        for v, p in past.items():
            tr.add_opponent(v, p)
        tr.resume()
        ahead = {"ahead": 1} if args.side == "v3" else {}
        if args.side == "v3" and a["room"]:              # so many decisions more than a full batch before no move is chosen
            full, tr.ring.backlog = tr.ring.backlog, lambda: full() - a["room"]
        size, rows = args.games / a["slices"], []
        t0 = at = time.monotonic()
        g = u = 0
        started = tr.games
        while tr.games - started < args.games:
            tr.train_updates(1, **ahead)
            if tr.games - started - g >= size or tr.games - started >= args.games:
                now = time.monotonic()
                games, ups = tr.games - started - g, tr.updates - u
                pids = [os.getpid(), *[p for ps in tr.pids().values() for p in ps]]
                s = {"games": games, "updates": ups, "seconds": round(now - at, 1), "s_per_1000": round((now - at) / games * 1000, 3),
                     "memory_mb": memory_mb(sorted(set(pids))), "heat": heat(), "swap": swap()}
                w = d / "trainer/waits.jsonl"
                if w.exists():
                    from vespasian.league import waits
                    all_rows = [json.loads(x) for x in w.read_text().splitlines()]
                    s["jobs"] = waits.summary(all_rows[len(rows):]); rows = all_rows
                result["slices"].append(s)
                print(json.dumps(s), flush=True)
                at, g, u = now, tr.games - started, tr.updates
        if ahead:
            tr.settle()
        kept = result["slices"][max(1, a["slices"] // 4 + (a["slices"] % 4 > 0)):] or result["slices"]
        result["s_per_1000"] = round(sum(s["seconds"] for s in kept) / sum(s["games"] for s in kept) * 1000, 3)
        result["days_for_100M"] = round(result["s_per_1000"] * 1e5 / 86400, 2)
        t = time.monotonic(); tr.pause(); result["pause_s"] = round(time.monotonic() - t, 1)
        t = time.monotonic(); tr.snapshot(); result["save_s"] = round(time.monotonic() - t, 1)
        if args.self_test:
            other, _ = versions.load_version(files[best])
            extra = {"rust_threads": 4} if args.side == "v3" else {}
            prof = options["profile"]
            t = time.monotonic()
            play.play_games(tr.model, other, schedule.schedule(5, "gate", 1, pairs=args.self_test // 2), max_in_flight=512, pool=options["pool"],
                            inputs={"A": prof, "B": prof}, rules=lambda g: ("open", "closed")[g["pair"] % 2], **extra)
            result["self_test_s_per_1000"] = round((time.monotonic() - t) / args.self_test * 1000, 1)
        result["ok"] = True
    finally:
        if tr is not None:
            tr.close()
        shutil.rmtree(d, ignore_errors=True)
        Path(args.out).write_text(json.dumps(result, indent=1))
        print(json.dumps({k: v for k, v in result.items() if k != "slices"}, indent=1), flush=True)


if __name__ == "__main__":
    main()
