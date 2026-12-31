"""On the Mac, about a minute: the weight gradient g.T @ x with its long side (20,480 rows) cut into P stacks: P products, then their sum.
The block's four products at steps of 1,024. ms each, median of 3 turns. python mm2.py [--smoke]"""
import statistics, sys, time
import torch, torch.nn.functional as F
smoke = "--smoke" in sys.argv; dev = "cpu" if smoke else "mps"; sync = (lambda: None) if smoke else torch.mps.synchronize
N, D, reps = (640, 32, 1) if smoke else (20480, 224, 12)
for name, i, o in (("qkv", D, 3 * D), ("proj", D, D), ("ff1", D, 4 * D), ("ff2", 4 * D, D)):
    for kind in (torch.float32,) if smoke else (torch.float32, torch.float16):
        torch.manual_seed(0); x, w, g = torch.randn(N, i, device=dev, dtype=kind), torch.randn(o, i, device=dev, dtype=kind), torch.randn(N, o, device=dev, dtype=kind) * 0.01
        cut = lambda P: lambda: torch.bmm(g.view(P, -1, o).transpose(1, 2), x.view(P, -1, i)).sum(0)
        W = {"forward": lambda: F.linear(x, w), "whole": lambda: g.t() @ x, **{f"cut in {P}": cut(P) for P in (2, 4, 8, 16, 32, 64)}, "x.T @ g, in 16": lambda: torch.bmm(x.view(16, -1, i).transpose(1, 2), g.view(16, -1, o)).sum(0)}
        t = {k: [] for k in W}
        assert (W["cut in 16"]().float() - W["whole"]().float()).abs().max() < 0.05 * W["whole"]().float().abs().max()
        for _ in range(3):
            for k, f in W.items():
                f(); sync(); s = time.perf_counter()
                for _ in range(reps): f()
                sync(); t[k].append(1000 * (time.perf_counter() - s) / reps)
        print(f"{name} {i}x{o} {str(kind)[6:]}: " + " | ".join(f"{k} {statistics.median(v):.2f}" for k, v in t.items()), flush=True)
