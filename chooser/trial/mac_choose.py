"""Choosing on the processor: torch against the Rust chooser, alone and beside a learner. About 15 minutes; nothing training.
    python mac_choose.py --repo <throwaway copy, built, with timers.py applied> --weights <iteration .pt> [--smoke] [--only a,b]
Prints seconds per 1,000 games. Its temporary folder is gone at the end; it starts nothing that outlives it."""
import argparse, json, os, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mac_bench as mb
LEARNED, CHOSEN = 1000 * mb.TRAINED, 1000 * mb.PLAYED

def learner(job):
    import torch
    from vespasian.model5 import net
    from vespasian.train import ppo5
    net.FAST_GPU = ppo5.SCALE_LOSS = job["dev"] == "mps"
    torch.set_num_threads(1)
    small = job["smoke"]     # (half precision on a cloud processor takes minutes a step)
    L = mb.V2Learner(mb.rollout(job, 512 if small else None), job["dev"], 128 if small else 1024, not small)
    if job["keep"] < 1:
        import dataclasses
        L.tr.cfg = dataclasses.replace(L.tr.cfg, keep=job["keep"], passes=1)
    owed = 0.0
    def step():
        nonlocal owed
        n = L.learn()
        owed += n * mb.PLAYED / mb.TRAINED * job["gpu_share"]
        while owed > 0:
            owed -= L.choose()
        return n
    ready(job, "learner")
    r = mb.timed(step, job["seconds"], job["dev"], 0.25)
    return {"per_s": r["late"], "heat": r["heat"]}

def chooser(job):
    import torch, pickle, ctypes
    T, K = job["threads"], job["rows"]
    if job["first"] and sys.platform == "darwin":        # QOS_CLASS_USER_INTERACTIVE: a fast core first
        ctypes.CDLL(None).pthread_set_qos_class_self_np(0x21, 0)
    torch.set_num_threads(T if job["how"] == "torch" else 1)
    if job["how"] == "torch":
        from vespasian.model5 import net
        mb.INFER_ROWS = K
        L = mb.V2Learner(mb.rollout(job, 1024 if job["smoke"] else None), "cpu", 1024, False)
        step = L.choose
    else:
        os.environ["CHUNK"] = str(job["chunk"])
        from vespasian.model5 import net
        from vespasian.model5.pack import unpack5_raw
        from vespasian.rschooser.chooser import Chooser
        bl, ns = [], []
        for p, _ in pickle.loads(Path(job["pool"]).read_bytes()):
            b, n = unpack5_raw(p)[:2]
            bl += b; ns += [int(x) for x in n]
        w = torch.load(job["weights"], map_location="cpu", weights_only=True)
        m = net.make_model5(1); m.load_state_dict(w.get("weights", w))
        c, kl = Chooser(m, job["half"]), None
        if job["half"]:                                  # the matrix unit's answers against full precision's
            (l, v), (h, u) = Chooser(m).run(bl[:512], ns[:512]), c.run(bl[:512], ns[:512])
            f, x, y = torch.isfinite(l), l.double().log_softmax(-1), h.double().log_softmax(-1)
            k = torch.where(f, x.exp() * (x - y), 0).sum(-1)
            kl = f"KL mean {k.mean():.1e} max {k.max():.1e}, win chance off {(u - v).abs().max():.1e}"
        def step():
            i = torch.randperm(len(bl))[:K].tolist()
            l, v = c.run([bl[x] for x in i], [ns[x] for x in i], T)
            torch.multinomial(l.softmax(-1), 1)
            return len(i)
    ready(job, "chooser")
    if job["how"] == "rust":
        c._lib.chooser_clock((ctypes.c_uint64 * 6)())
    r = mb.timed(step, job["seconds"], "cpu", 0.25)
    out = {"per_s": r["late"]}
    if job["how"] == "rust":
        out["kl"] = kl
        k = (ctypes.c_uint64 * 6)()
        c._lib.chooser_clock(k)
        out["share"] = {n: round(k[i] / k[0], 3) for i, n in enumerate(("whole", "products", "gelu", "norms", "attention", "half layers"))}
    return out

def ready(job, me):
    f = Path(job["folder"]); (f / f"{me}.ready").touch()
    end = time.time() + 300
    while not all((f / f"{x}.ready").exists() for x in job["who"]):
        if time.time() > end or os.getppid() == 1: sys.exit("the other process never got ready")
        time.sleep(0.02)

JOBS = {"learner": learner, "chooser": chooser, "prepare": mb.job_prepare}

def main():
    a = argparse.ArgumentParser()
    a.add_argument("--repo"); a.add_argument("--weights"); a.add_argument("--smoke", action="store_true"); a.add_argument("--job"); a.add_argument("--only", default="solo,both")
    a = a.parse_args()
    repo = Path(a.repo).resolve()
    sys.path.insert(0, str(repo)); os.chdir(repo); sys.dont_write_bytecode = True
    if a.job:
        job = json.loads(Path(a.job).read_text())
        signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))
        Path(job["result"]).write_text(json.dumps(JOBS[job["kind"]](job)))
        return
    if live := mb.training_here(repo): sys.exit("something is training:\n" + "\n".join(live))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))
    folder = Path(tempfile.mkdtemp(prefix="v3-choose-"))
    base = {"repo": str(repo), "folder": str(folder), "pool": str(folder / "pool.pkl"), "calls": str(folder / "calls.jsonl"),
            "dev": "cpu" if a.smoke else "mps", "smoke": a.smoke, "weights": a.weights}
    mine = []
    def start(kind, **more):
        f = folder / f"{kind}.json"; (folder / f"{kind}.out").unlink(missing_ok=True)
        f.write_text(json.dumps({**base, **more, "kind": kind, "result": str(folder / f"{kind}.out")}))
        p = subprocess.Popen([sys.executable, __file__, "--repo", str(repo), "--job", str(f)], start_new_session=True,
                             stdout=open(folder / f"{kind}.log", "w"), stderr=subprocess.STDOUT)
        mine.append(p); return p
    def finish(kind, p):
        if p.wait(timeout=600) or not (folder / f"{kind}.out").exists():
            raise RuntimeError(f"{kind} failed:\n" + (folder / f"{kind}.log").read_text()[-1500:])
        return json.loads((folder / f"{kind}.out").read_text())
    def arm(name, games=0, learn=True, gpu=0.0, keep=1.0, half=False, how=None, T=1, K=1024, chunk=64, secs=40, first=False):
        K = 64 if a.smoke else K
        secs = 5 if a.smoke else secs
        who = (["learner"] if learn else []) + (["chooser"] if how else [])
        for f in folder.glob("*.ready"): f.unlink()
        calcs, rate = mb.start_calcs(base, games, False) if games else [], 0
        mine.extend(calcs)
        try:
            ps = ([("learner", start("learner", gpu_share=gpu, keep=keep, who=who, seconds=secs))] if learn else []) + \
                 ([("chooser", start("chooser", how=how, half=half, threads=T, rows=K, chunk=chunk, first=first, who=who, seconds=secs))] if how else [])
            time.sleep(0.6 * secs)
            busy = subprocess.run(["ps", "-Arc" if sys.platform == "darwin" else "-A", "-o", "%cpu=,comm="], capture_output=True, text=True).stdout.splitlines()
            out = {k: finish(k, p) for k, p in ps}
        finally:
            rate = sum(mb.stop_calcs(calcs)) if calcs else 0
        l = LEARNED / out["learner"]["per_s"] if learn else None
        c = CHOSEN * (1 - gpu) / out["chooser"]["per_s"] if how else None
        print(f"{name:36s} | GPU {l and round(l, 2)} | choosing {c and round(c, 2)} | calculator {rate and round(CHOSEN / rate, 1)} | "
              f"{out.get('learner', {}).get('heat', '')} {out.get('chooser', {}).get('share', '')} {out.get('chooser', {}).get('kl') or ''}", flush=True)
        print("     busy:", "; ".join(" ".join(x.split()) for x in busy[:8]), flush=True)
        return c
    began = time.time()
    try:
        print("seconds per 1,000 games" + (" (SMOKE: means nothing)" if a.smoke else ""), flush=True)
        finish("prepare", start("prepare"))
        only = a.only.split(",")
        h = dict(how="rust", half=True)
        if "solo" in only:
            arm("full precision, alone", learn=False, how="rust", secs=8)
            for again in ("", " again"): arm("half precision, alone" + again, learn=False, secs=8, **h)
            arm("half precision, 2 threads, alone", learn=False, secs=8, T=2, **h)
        if "both" in only:
            arm("2 calculators alone", 2, learn=False, secs=20)
            arm("2 calculators, half precision", 2, learn=False, secs=20, **h)
            half = dict(games=2, keep=0.5)
            arm("half learned +0, half precision", keep=0.5, **h)
            for again in ("", " again"): arm("half learned +1, half precision" + again, 1, keep=0.5, **h)
            arm("half learned +1, full precision", 1, keep=0.5, how="rust")
            for again in ("", " again"): arm("half learned +2, half precision" + again, **half, **h)
            arm("half learned +2, half precision 3/4", gpu=0.25, **half, **h)
            arm("half learned +2, full precision", how="rust", **half)
        print(f"took {(time.time() - began) / 60:.0f} minutes", flush=True)
    finally:
        for p in mine:
            if p.poll() is None: p.kill(); p.wait()
        shutil.rmtree(folder, ignore_errors=True)

if __name__ == "__main__":
    main()
