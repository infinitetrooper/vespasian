"""On the Mac: the whole trainer with V3's settings (half precision for learning, one game thread, 20% past games). Seconds per 1,000 games, first 15
updates left out, with the decisions a game and the waits (waits_learner: how long the chooser waits for the learner).

    python joined5.py --paces --repo MAIN --weights I11.pt              V3's two phases at V2's strength: learning from 50%, then from 75%, 12 minutes each
    python joined5.py --repo TRIAL --weights I11.pt [--shapes CHECKOUT]     round 4's ideas, 6 minutes each: C D; with a checkout whose Rust chooser knows the
                                                                    shapes also none, A, and B from fresh weights
"""
import argparse, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
sys.dont_write_bytecode = True


def joined_one(a):
    sys.path.insert(0, os.getcwd())
    from vespasian import models
    from vespasian.league import model_api, trainer5, versions, waits
    from vespasian.train.ppo import PPOConfig
    d = Path(tempfile.mkdtemp(prefix="joined-")); gpu = a["device"] != "cpu"
    try:
        tr = trainer5.Trainer5(
            d, 5, model_config={**model_api.standard_config(), **({"ff": a["ff"]} if a["ff"] else {})}, pool="pack:data/packs/md-v2/pack.json.gz",
            max_in_flight=a["in_flight"], device=a["device"], amp=gpu, actor_device="cpu", actor_options={"rust": True, "half": gpu}, teams_batch=4096,
            learner_threads=1, learner_options={"flat_adam": True, **({"fast_gpu": True, "scale_loss": True} if gpu else {})},
            ppo=PPOConfig(lr=1e-6, entropy_coef=0.01, batch_size=8192 if gpu else 1024, gae_lambda=0.95, passes=1, minibatch=1024, keep=a["keep"], **({"below_share": a["below"], "policy_share": a["policy"]} if min(a["below"], a["policy"]) < 1 else {})),
            sheets={"closed_share": 0.5}, profile=models.profile(models.load("models/md-v2.json")),
            opponent_mix={"past_share": 0.2, "weighting": "struggle"}, rust_game_threads=1)
        try:
            if a["weights"]:
                import torch
                sd = torch.load(a["weights"], map_location="cpu", weights_only=True); sd = sd.get("weights", sd.get("model", sd))
                tr.load(sd, tr.snapshot()["optimizer"])
            for v in range(3):
                versions.save_version(d / f"V{v}.pt", tr.model, version=v, training_step=0, optimizer_state=tr.snapshot()["optimizer"])
                tr.add_opponent(v, d / f"V{v}.pt")
            tr.resume(); tr.train_updates(a["updates"])
            rows = [json.loads(x) for x in (d / "trainer/waits.jsonl").read_text().splitlines()]
            skip = min(15, len(rows) // 4)
            got = waits.summary(rows[skip:])
            m = [json.loads(x) for x in (d / "trainer/metrics.jsonl").read_text().splitlines()]; m = m[skip:]
            got |= {k: round(sum(r[k] for r in m) / len(m), 3) for k in ("update_s", "wait_s", "wait_data_s", "batch_s")}
            seen = sum(r["samples"] for r in m)
            got |= {"learned a game": round(seen / sum(r["games"] for r in rows[skip:]), 2), "chosen a game": round(sum(r["decisions"] for r in rows[skip:]) / got["games"], 2)}
            got["wall by fifths"] = [waits.summary(rows[skip:][len(rows[skip:]) * i // 5:len(rows[skip:]) * (i + 1) // 5])["wall"] for i in range(5)] if len(rows) > 30 else []
            print("GOT " + json.dumps(got), flush=True)
        finally:
            tr.close()
    finally:
        shutil.rmtree(d)


MIXES = {"none": ("", 1.0, 1.0), "A": ("split", 1.0, 1.0), "B": ("mons", 1.0, 1.0), "C D": ("", 0.5, 0.5), "A B C D": ("both", 0.5, 0.5)}
if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("--one"); p.add_argument("--repo"); p.add_argument("--shapes"); p.add_argument("--weights")
    p.add_argument("--paces", action="store_true"); p.add_argument("--smoke", action="store_true"); a = p.parse_args()
    if a.one:
        joined_one(json.loads(a.one)); sys.exit()
    w = a.weights and str(Path(a.weights).resolve())             # name, mix, checkout, weights, keep, updates
    if a.paces: arms = [("V3's long phase, learning from 50%", "none", a.repo, w, 0.5, 200), ("V3's first phase, learning from 75%", "none", a.repo, w, 0.75, 150)]
    else: arms = [(m, m, a.shapes, None, 0.75, 60) for m in ("none", "A", "B") if a.shapes] + [("C D", "C D", a.repo, w, 0.75, 60)]
    for name, mix, repo, weights, keep, updates in arms[:1] if a.smoke else arms:
        ff, below, policy = MIXES[mix]
        spec = {"ff": ff, "below": below, "policy": policy, "keep": keep, "updates": 3 if a.smoke else updates, "device": "cpu" if a.smoke else "mps", "in_flight": 128 if a.smoke else 2048, "weights": weights}
        t = time.time()
        r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--one", json.dumps(spec)], cwd=repo, capture_output=True, text=True, env={**os.environ, "VESPASIAN_CALC_VERIFY": "1"})
        line = [x for x in r.stdout.splitlines() if x.startswith("GOT ")]
        print(f"{name}, {'V2 I11' if weights else 'fresh weights'}: {line[0][4:] if line else 'FAILED ' + r.stderr[-1500:]}  ({time.time() - t:.0f} s)", flush=True)
