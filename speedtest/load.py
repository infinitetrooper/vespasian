"""On the Mac, about 5 minutes: why is an update slower when the games and the chooser run beside it? The learner alone (full precision, V3's
settings), beside one process that only calculates, only reads and writes memory, or only multiplies matrices on the CPU's matrix unit.

    python load.py --pool flat.pkl.xz --weights I11.pt [--smoke]        (from the checkout's folder)
"""
import argparse, lzma, multiprocessing as mp, os, pickle, sys, time
from concurrent.futures import ThreadPoolExecutor
sys.dont_write_bytecode = True


def busy(kind, n, stop, did, smoke):
    import torch
    torch.set_num_threads(1)
    if kind == "calculates": a = torch.rand(4096); f = lambda: [torch.sin_(a.add_(0.1)) for _ in range(200)]; size = 200 * 4096 * 4 / 1e9
    elif kind == "memory": a, b = torch.zeros(16 << 20), torch.zeros(16 << 20); f = lambda: b.copy_(a); size = 2 * 4 * (16 << 20) / 1e9
    else: a, b = torch.rand(512, 512), torch.rand(512, 512); f = lambda: [a @ b for _ in range(5)]; size = 5 * 2 * 512 ** 3 / 1e9
    while not stop.value: f(); did[n] += size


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
    tr = ppo5.FastPPOTrainer(m.to(dev), ppo.PPOConfig(lr=1e-6, passes=1, minibatch=1024 if mps else 512, batch_size=n), device=dev, amp=False, seed=1)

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
    ctx = mp.get_context("spawn"); updates(1)
    for kinds in ([], ["matrix"], ["memory"], ["calculates"], ["calculates", "calculates"], ["matrix", "calculates"], []):
        stop, did = ctx.Value("i", 0), ctx.Array("d", 4); ps = [ctx.Process(target=busy, args=(x, i, stop, did, a.smoke)) for i, x in enumerate(kinds)]
        [p.start() for p in ps]; time.sleep(4 if ps else 0); d0, t0 = list(did), time.perf_counter()
        ms = updates(k); dt = time.perf_counter() - t0; rate = [round((y - x) / dt, 1) for x, y in zip(d0, did)][:len(kinds)]
        stop.value = 1; [p.join() for p in ps]
        print(f"beside {' and '.join(kinds) or 'nothing'}: {ms:.0f} ms an update; it did {rate} (memory: GB/s, matrix: billion sums and products a second)", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("--pool", required=True); p.add_argument("--weights"); p.add_argument("--smoke", action="store_true"); run(p.parse_args())
