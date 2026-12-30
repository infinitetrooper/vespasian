"""V3's three jobs at once on the Mac: the GPU learns, one core chooses moves, and V3's own game maker plays. About 12 minutes.
    python mac_mix.py --repo <chooser code, built> --learner <learner code> --games <game maker code, built> --weights <iteration .pt> [--smoke]
Prints seconds per 1,000 games. A paced arm holds every job to a set pace: if all keep it, the mix can train at that pace.
The jobs don't hand work to each other: this measures what they cost each other, not a whole trainer."""
import argparse, json, os, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mac_bench as mb
LEARNED, CHOSEN = 1000 * mb.TRAINED, 1000 * mb.PLAYED

def paced(step, per_1000, job):
    """step(), held to job["pace"] seconds per 1,000 games when that is set."""
    if not job["pace"]:
        return step
    t0, done = None, 0
    def go():
        nonlocal t0, done
        t0 = t0 or time.perf_counter()
        n = step()
        done += n
        time.sleep(max(0.0, t0 + done / per_1000 * job["pace"] - time.perf_counter()))
        return n
    return go

def games(job):
    """V3's game maker (vespasian/rsbattles/bench.py), on job["threads"] threads."""
    from vespasian.rsbattles import bench
    class Paced(bench.Pool):
        t0, done = None, 0
        def step(self, *a):
            self.t0 = self.t0 or time.perf_counter()
            b = super().step(*a)
            self.done += len(b.rows)
            if job["pace"]:
                time.sleep(max(0.0, self.t0 + self.done / CHOSEN * job["pace"] - time.perf_counter()))
            return b
    bench.Pool = Paced
    ready(job, "games")
    d = bench.run(job["threads"], None, job["seconds"] * 0.8)
    return {"per_s": d["decisions"] / d["seconds"]}

def learner(job):
    import torch
    from vespasian.model5 import net
    from vespasian.train import ppo5
    net.FAST_GPU = ppo5.SCALE_LOSS = job["dev"] == "mps"
    torch.set_num_threads(2)
    small = job["smoke"]     # (half precision on a cloud processor takes minutes a step)
    L = mb.V2Learner(mb.rollout(job, 512 if small else None), job["dev"], 128 if small else 1024, not small)
    if job["keep"] < 1:
        import dataclasses
        L.tr.cfg = dataclasses.replace(L.tr.cfg, keep=job["keep"], passes=1, minibatch=128 if small else 1024)
    owed = 0.0
    def step():
        nonlocal owed
        n = L.learn()
        owed += n * mb.PLAYED / mb.TRAINED * job["gpu_share"]
        while owed > 0:
            owed -= L.choose()
        return n
    ready(job, "learner")
    r = mb.timed(paced(step, LEARNED, job), job["seconds"], job["dev"], 0.25)
    return {"per_s": r["late"], "heat": r["heat"]}

def chooser(job):
    import torch, pickle, ctypes
    T, K = job["threads"], job["rows"]
    if job["slow"] and sys.platform == "darwin":         # QOS_CLASS_BACKGROUND: the slow cores
        ctypes.CDLL(None).pthread_set_qos_class_self_np(0x09, 0)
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
        m = net.make_model5(1, {"skip_empty": True} if job["skip"] else None); m.load_state_dict(w.get("weights", w))
        c, kl = Chooser(m, job["half"]), None
        if job["half"]:                                  # the matrix unit's answers against full precision's
            (l, v), (h, u) = Chooser(m).run(bl[:2048], ns[:2048]), c.run(bl[:2048], ns[:2048])
            f, x, y = torch.isfinite(l), l.double().log_softmax(-1), h.double().log_softmax(-1)
            k = torch.where(f, x.exp() * (x - y), 0).sum(-1)
            kl = f"KL mean {k.mean():.1e} max {k.max():.1e}, win chance off {(u - v).abs().max():.1e}"
        def step():
            i = torch.randperm(len(bl))[:K].tolist()
            l, v = c.run([bl[x] for x in i], [ns[x] for x in i], T)
            torch.multinomial(l.softmax(-1), 1)
            return len(i)
    ready(job, "chooser")
    r = mb.timed(paced(step, CHOSEN, job), job["seconds"], "cpu", 0.25)
    return {"per_s": r["late"], "kl": kl}

def ready(job, me):
    f = Path(job["folder"]); (f / f"{me}.ready").touch()
    end = time.time() + 300
    while not all((f / f"{x}.ready").exists() for x in job["who"]):
        if time.time() > end or os.getppid() == 1: sys.exit("the other process never got ready")
        time.sleep(0.02)

JOBS = {"learner": learner, "chooser": chooser, "games": games, "prepare": mb.job_prepare}

def main():
    a = argparse.ArgumentParser()
    a.add_argument("--repo"); a.add_argument("--games"); a.add_argument("--old"); a.add_argument("--learner"); a.add_argument("--weights"); a.add_argument("--smoke", action="store_true"); a.add_argument("--job")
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
    folder = Path(tempfile.mkdtemp(prefix="v3-mix-"))
    base = {"repo": str(repo), "folder": str(folder), "pool": str(folder / "pool.pkl"), "calls": str(folder / "calls.jsonl"),
            "dev": "cpu" if a.smoke else "mps", "smoke": a.smoke, "weights": a.weights}
    mine = []
    def start(kind, repo=repo, **more):
        f = folder / f"{kind}.json"; (folder / f"{kind}.out").unlink(missing_ok=True)
        f.write_text(json.dumps({**base, **more, "repo": str(repo), "kind": kind, "result": str(folder / f"{kind}.out")}))
        p = subprocess.Popen([sys.executable, __file__, "--repo", str(repo), "--job", str(f)], start_new_session=True,
                             stdout=open(folder / f"{kind}.log", "w"), stderr=subprocess.STDOUT)
        mine.append(p); return p
    def finish(kind, p):
        if p.wait(timeout=600) or not (folder / f"{kind}.out").exists():
            raise RuntimeError(f"{kind} failed:\n" + (folder / f"{kind}.log").read_text()[-1500:])
        return json.loads((folder / f"{kind}.out").read_text())
    def arm(name, threads=0, both=True, secs=40, pace=0, code=None, T=1, slow=False, skip=False):
        secs = 5 if a.smoke else secs
        who = (["learner"] if both else []) + (["chooser"] if code else []) + (["games"] if threads else [])
        for f in folder.glob("*.ready"): f.unlink()
        more = {"who": who, "seconds": secs, "pace": pace * (20 if a.smoke else 1)}
        ps = []
        if both:
            ps = [("learner", start("learner", repo=Path(a.learner).resolve(), gpu_share=0, keep=0.5, **more))]
        if code:
            ps += [("chooser", start("chooser", repo=code, how="rust", half=True, threads=T, rows=64 if a.smoke else 1024, chunk=64, slow=slow, skip=skip, **more))]
        if threads:
            ps.append(("games", start("games", repo=Path(a.games).resolve(), threads=threads, **more)))
        time.sleep(0.6 * secs)
        busy = subprocess.run(["ps", "-Arc" if sys.platform == "darwin" else "-A", "-o", "%cpu=,comm="], capture_output=True, text=True).stdout.splitlines()
        out = {k: finish(k, p) for k, p in ps}
        v = {k: round((LEARNED if k == "learner" else CHOSEN) / x["per_s"], 2) for k, x in out.items()}
        print(f"{name:34s} | GPU learning {v.get('learner')} | choosing {v.get('chooser')} | making games {v.get('games')} | "
              f"slowest {max(v.values())} | {out.get('learner', {}).get('heat', '')} {out.get('chooser', {}).get('kl') or ''}", flush=True)
        print("     busy:", "; ".join(" ".join(x.split()) for x in busy[:7]), flush=True)
        if not a.smoke: time.sleep(8)
    began = time.time()
    try:
        print("seconds per 1,000 games" + (" (SMOKE: means nothing)" if a.smoke else ""), flush=True)
        import lzma
        Path(base["pool"]).write_bytes(lzma.decompress((HERE / "pool.xz").read_bytes()))    # real decisions of I11, played in the cloud
        two = (("new", repo), ("old", Path(a.old).resolve()))
        for again in ("", " again"):
            for n, code in two: arm(f"{n} chooser alone{again}", both=False, secs=10, code=code)
            arm(f"new, no empty slots, alone{again}", both=False, secs=10, code=repo, skip=True)
        arm("new chooser alone, slow core", both=False, secs=10, code=repo, slow=True)
        for again in ("", " again"):
            for n, code in two: arm(f"all three, 2 for games, {n}{again}", 2, code=code)
            arm(f"all three, 2 for games, no empty slots{again}", 2, code=repo, skip=True)
            arm(f"held to 5.5, 2 for games, new{again}", 2, pace=5.5, secs=60, code=repo)
            arm(f"all three, 2 for games, new, 2 choosing{again}", 2, code=repo, T=2)
        arm("held to 5.5, 2 for games, new, 2 choosing", 2, pace=5.5, secs=60, code=repo, T=2)
        arm("all three, 2 for games, new, slow core", 2, code=repo, slow=True)
        print(f"took {(time.time() - began) / 60:.0f} minutes", flush=True)
    finally:
        for p in mine:
            if p.poll() is None: p.kill(); p.wait()
        shutil.rmtree(folder, ignore_errors=True)

if __name__ == "__main__":
    main()
