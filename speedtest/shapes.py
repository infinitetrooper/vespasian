"""On the Mac, about 5 minutes: an update of the learner alone, V3's settings (learning from 75%, half precision), for round 4's mixes. Fresh weights, V2's own
decisions. From the checkout of the trial switches (round4/switches.bundle).    python shapes.py --pool flat.pkl.xz [--smoke]
"""
import argparse, lzma, os, subprocess, pickle, sys, time
from concurrent.futures import ThreadPoolExecutor
sys.dont_write_bytecode = True


def one(a, ff, below, policy):
    sys.path.insert(0, os.getcwd())
    import torch
    from vespasian.league import model_api
    from vespasian.model5 import net as net5
    from vespasian.selfplay import learner
    from vespasian.train import ppo, ppo5
    mps = not a.smoke; dev = "mps" if mps else "cpu"; n = 8192 if mps else 1024; k = 4 if mps else 1
    ppo5.FLAT_ADAM = True; net5.FAST_GPU = mps; ppo5.SCALE_LOSS = True; torch.set_num_threads(1)
    pay = pickle.loads(lzma.open(a.pool, "rb").read()); at = [0]
    m = model_api.build({**(model_api.standard_config() if mps else model_api.tiny_config()), **({"ff": ff} if ff else {})}, seed=1)
    cfg = ppo.PPOConfig(lr=1e-6, passes=1, minibatch=1024 if mps else 512, batch_size=n, keep=0.75, below_share=below, policy_share=policy)
    tr = ppo5.FastPPOTrainer(m.to(dev), cfg, device=dev, amp=True, seed=1)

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
    updates(1); return updates(k)


MIXES = {"none": ("", 1.0, 1.0), "A": ("split", 1.0, 1.0), "B": ("mons", 1.0, 1.0), "A B": ("both", 1.0, 1.0), "C D": ("", 0.5, 0.5), "A B C D": ("both", 0.5, 0.5)}
if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("--pool", required=True); p.add_argument("--smoke", action="store_true"); a = p.parse_args(); got = {}
    for turn in range(1 if a.smoke else 2):
        for name in list(MIXES)[::-1 if turn else 1]: got.setdefault(name, []).append(round(one(a, *MIXES[name]))); print(name, got[name][-1], flush=True)
    print("ms an update alone, learning from 75%, half precision:", got)
