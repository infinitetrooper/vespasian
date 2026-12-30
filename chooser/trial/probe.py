"""How fast is Accelerate's matrix product here, for the model's shapes, on 1 and 2 threads? Under a minute."""
import ctypes, threading, time
import numpy as np
A = ctypes.CDLL("/System/Library/Frameworks/Accelerate.framework/Accelerate")
P, I, F = ctypes.c_void_p, ctypes.c_int, ctypes.c_float
A.cblas_sgemm.argtypes = [I, I, I, I, I, I, F, P, I, P, I, F, P, I]
def go(m, k, n, secs, out, tb=111):
    a, b, c = np.random.rand(m, k).astype("f4"), np.random.rand(k, n).astype("f4"), np.zeros((m, n), "f4")
    if tb == 112: b = np.ascontiguousarray(b.T)
    t, r = time.perf_counter(), 0
    while time.perf_counter() - t < secs:
        for _ in range(5):
            A.cblas_sgemm(101, 111, tb, m, n, k, 1.0, a.ctypes.data, k, b.ctypes.data, n if tb == 111 else k, 1.0, c.ctypes.data, n)
        r += 5
    out.append(2e-9 * m * k * n * r / (time.perf_counter() - t))
for T in (1, 2):
    for k, n in ((224, 672), (224, 224), (224, 896), (896, 224)):
        row = []
        for m in (160, 320, 640, 1280, 2560):
            out = []
            ts = [threading.Thread(target=go, args=(m, k, n, 0.4, out)) for _ in range(T)]
            [t.start() for t in ts]; [t.join() for t in ts]
            row.append(f"{sum(out):6.0f}")
        out = []
        go(1280, k, n, 0.3, out, 112)
        print(f"{T} threads, {k:4d}x{n:4d}, GFLOPS at 160/320/640/1280/2560 rows:", *row, "| turned", f"{out[0]:.0f}", flush=True)
out = []
go(20, 32, 20, 0.3, out); print("20x32x20 small:", round(out[0]))
