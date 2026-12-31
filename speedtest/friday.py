"""On the Mac, about 8 minutes: an update of the learner alone (V3's settings, every decision) from three checkouts, in half and in full precision.

    python friday.py --pool flat.pkl.xz --weights I11.pt --arms MAIN PARTS BOTH      (absolute paths; the commits: main, and the two of friday.bundle)
"""
import argparse, lzma, os, subprocess, pickle, sys, time
from concurrent.futures import ThreadPoolExecutor
sys.dont_write_bytecode = True


def run(a):
    sys.path.insert(0, os.getcwd())
    import torch
    from vespasian.league import model_api
    from vespasian.model5 import net as net5
    from vespasian.selfplay import learner
    from vespasian.train import ppo, ppo5
    mps = not a.smoke; dev = "mps" if mps else "cpu"; n = 8192 if mps else 1024; k = 4 if mps else 1
    ppo5.FLAT_ADAM = True; net5.FAST_GPU = mps; torch.set_num_threads(1)
    pay = pickle.loads(lzma.open(a.pool, "rb").read()); at = [0]; m = model_api.build(model_api.standard_config() if mps else model_api.tiny_config(), seed=1)
    if mps:
        sd = torch.load(a.weights, map_location="cpu", weights_only=True); m.load_state_dict(sd.get("weights", sd.get("model", sd)))
    tr = ppo5.FastPPOTrainer(m.to(dev), ppo.PPOConfig(lr=1e-6, passes=1, minibatch=1024 if mps else 512, batch_size=n), device=dev, amp=a.half, seed=1)

    def made():
        raw = []
        while len(raw) < n: raw += learner.samples5(pay[at[0] % len(pay)]); at[0] += 1
        return tr.prepare(learner.rollout5_from_raw(raw[:n], later=False)[0])

    def updates(k):
        with ThreadPoolExecutor(1) as pool:
            box = [pool.submit(made)]
            tr.while_gpu_works = lambda: box[0].result().send(tr.device) if box[0] is not None and box[0].done() else None
            for i in range(k + 1):
                now = box[0].result(); box[0] = pool.submit(made) if i < k else None
                if i == 1: t = time.perf_counter()
                tr.update(now)
                if mps: torch.mps.synchronize()
        return 1000 * (time.perf_counter() - t) / k
    updates(2); print(round(updates(k)), flush=True)


def arms(a):
    """Three checkouts, each turn in its own process, there and back: main, + the 32 parts, + the norm's way back in one pass."""
    got = {}
    for amp in ("--half", ""):
        for turn in (0, 1):
            for at in (a.arms if not turn else a.arms[::-1]):
                r = subprocess.run([sys.executable, os.path.abspath(__file__), "--pool", a.pool, "--weights", a.weights, *([amp] if amp else [])], cwd=at, capture_output=True, text=True)
                got.setdefault((amp or "--full", at), []).append(r.stdout.strip() or r.stderr[-1500:]); print(amp or "--full", at, got[amp or "--full", at][-1], flush=True)
    for (amp, at), v in got.items(): print("ms an update,", amp[2:], "precision:", at, *v)


if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("--pool", required=True); p.add_argument("--weights"); p.add_argument("--smoke", action="store_true"); p.add_argument("--half", action="store_true"); p.add_argument("--arms", nargs="+")
    a = p.parse_args(); arms(a) if a.arms else run(a)
