"""On the Mac, under a minute: a layer's sum and the next layer norm in one kernel, against the two apart, at the size the learner has
(20,480 rows of 224) and a tenth of it. The sum is kept, as the way round the next layer needs it. From the checkout's folder: python sumnorm.py"""
import os, sys, time; sys.path.insert(0, os.getcwd()); sys.dont_write_bytecode = True
import torch
from vespasian.model5 import metal

K = """#include <metal_stdlib>
using namespace metal;
template <typename F, typename O>
kernel void both(device const float* x [[buffer(0)]], device const F* f [[buffer(1)]], device const float* w [[buffer(2)]], device const float* b [[buffer(3)]],
                 device float* z [[buffer(4)]], device O* y [[buffer(5)]], device float* st [[buffer(6)]], constant uint& D [[buffer(7)]], uint r [[thread_position_in_grid]]) {
    device const float4* p = (device const float4*)(x + r * D); device const vec<F, 4>* q = (device const vec<F, 4>*)(f + r * D);
    device float4* s4 = (device float4*)(z + r * D); device vec<O, 4>* o = (device vec<O, 4>*)(y + r * D);
    device const float4* w4 = (device const float4*)w; device const float4* b4 = (device const float4*)b;
    const uint n = D / 4; float4 v[MOST], s = 0;
    for (uint c = 0; c < n; c++) { v[c] = p[c] + float4(q[c]); s4[c] = v[c]; s += v[c]; }
    const float m = (s.x + s.y + s.z + s.w) / D; s = 0;
    for (uint c = 0; c < n; c++) { v[c] -= m; s += v[c] * v[c]; }
    const float k = 1.0f / sqrt((s.x + s.y + s.z + s.w) / D + 1e-5f);
    for (uint c = 0; c < n; c++) o[c] = vec<O, 4>(v[c] * k * w4[c] + b4[c]);
    st[2 * r] = m; st[2 * r + 1] = k;
}
template [[host_name("half")]] [[kernel]] decltype(both<half, half>) both<half, half>;
template [[host_name("full")]] [[kernel]] decltype(both<float, float>) both<float, float>;
""".replace("MOST", "56")


def main():
    lib, D = torch.mps.compile_shader(K), 224
    for R in (2048, 20480):
        for name, t in (("half", torch.float16), ("full", torch.float32)):
            x, f, w, b = torch.randn(R, D, device="mps"), torch.randn(R, D, device="mps", dtype=t), torch.randn(D, device="mps"), torch.randn(D, device="mps")
            def apart():
                z = x + f; y, st = torch.empty(R, D, device="mps", dtype=t), torch.empty(R, 2, device="mps")
                metal._run(f"norm_fw_float_{metal._NAME[t]}", z, w, b, y, st, D, threads=R); return z, y
            def joined():
                z, y, st = torch.empty_like(x), torch.empty(R, D, device="mps", dtype=t), torch.empty(R, 2, device="mps")
                getattr(lib, name)(x, f, w, b, z, y, st, D, threads=R, arg_casts="int32"); return z, y
            off = max(float((p.float() - q.float()).abs().max()) for p, q in zip(apart(), joined())); got = {apart: [], joined: []}; n = 200 if R < 5000 else 40
            for turn in range(6):
                for g in ((apart, joined) if turn % 2 else (joined, apart)):
                    torch.mps.synchronize(); s = time.perf_counter()
                    for _ in range(n): g()
                    torch.mps.synchronize(); got[g].append(1000 * (time.perf_counter() - s) / n)
            print(f"{R} rows, {name}: apart {sorted(got[apart])[2]:.3f} ms, joined {sorted(got[joined])[2]:.3f} ms (largest difference {off:.1e})", flush=True)


main()
