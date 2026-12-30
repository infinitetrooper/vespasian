"""The model's few operations that PyTorch runs badly on the Mac's GPU, as kernels of our own (net.FAST_GPU; decisions.md
"Our own GPU kernels for the learner"). The same maths as the PyTorch calls they stand for, gradients included; sums are taken in
fp32 in another order, so results agree to rounding, not to the bit.

    norm(x, w, b, half=False)        layer norm over rows x [..., D] (fp32 or fp16): fp32 inside, the result fp16 when `half`
                                     (what autocast makes of it anyway, one conversion less)
    attention(qkv, heads)            qkv [B, T, 3 D] -> [B, T, D]: softmax(q k^T / sqrt(d)) v for each head
    attention_some(qkv, heads, seg)  the same for positions of different lengths: qkv [P, 3 D], all their tokens in one list, seg
                                     Long[B, 2]: where each one's begin, and how many, 1 to 20 -> [P, D]; 0 for a row of none
    read_sum(x, idx, none=True)      x [R, D], idx Long[K, P] -> [P, D] in fp32: x[idx[0]] + ... + x[idx[K - 1]]. none: row 0 of x
                                     is "nothing", a constant, and gets no gradient (many places read it)
    wide(layer, x)                   layer(x) for a linear layer and any number of rows (WIDE)
    pairs(a, b, ix)                  a, b [B, S, 1 + r] (score | vector) of slot a's and b's options, ix [2, B, N] ->
                                     [3, B, N]: score of row i's option a, of its option b, and their vectors' product (0 for an
                                     index outside 0..S-1)

On any other device each is the PyTorch expression it stands for: that is the reference the kernels are tested against
(tests/phase5/test_metal5.py, the kernels themselves only on a Mac).

Why these (30 Dec 2026, M1, 1,024 positions a step, half precision; milliseconds of a step of about 780, now 570):
  - layer norm's backward pass goes through MPSGraph and took about 90, now about 40;
  - attention over 20 tokens is little arithmetic, but it took 11 kernels a layer with copies in between: about 110, now 19;
  - reading rows by index has a backward pass that adds number by number with atomic operations, in fp16 by compare-and-swap, into a
    table of zeros made for each read;
  - the option pairs were read by one-hot products, 20 million comparisons and then broadcast multiplications: about 50;
  - a matrix product over more than 2^15 rows (WIDE) runs at a fifth of the speed.
"""
from __future__ import annotations

from functools import lru_cache

import torch
import torch.nn.functional as F

EPS = 1e-5                      # nn.LayerNorm's
WIDE = 30720                    # rows one matrix product takes: past 2^15 the M1 falls to a fifth of its speed or less
CHUNKS = 64                     # layer norm's weight gradients: rows are added up in this many parts, then the parts

SOURCE = r"""
#include <metal_stdlib>
using namespace metal;

template <typename I, typename O>
kernel void norm_fw(device const I* x [[buffer(0)]], device const float* w [[buffer(1)]], device const float* b [[buffer(2)]],
                    device O* y [[buffer(3)]], device float* st [[buffer(4)]], constant uint& D [[buffer(5)]],
                    uint r [[thread_position_in_grid]]) {
    typedef vec<I, 4> I4;
    typedef vec<O, 4> O4;
    device const I4* p = (device const I4*)(x + r * D);
    device const float4* w4 = (device const float4*)w;
    device const float4* b4 = (device const float4*)b;
    device O4* q = (device O4*)(y + r * D);
    const uint n = D / 4;
    float4 s = 0;
    for (uint c = 0; c < n; c++) s += float4(p[c]);
    const float m = (s.x + s.y + s.z + s.w) / D;
    s = 0;
    for (uint c = 0; c < n; c++) { float4 d = float4(p[c]) - m; s += d * d; }
    const float k = 1.0f / sqrt((s.x + s.y + s.z + s.w) / D + EPS);
    for (uint c = 0; c < n; c++) q[c] = O4((float4(p[c]) - m) * k * w4[c] + b4[c]);
    st[2 * r] = m;
    st[2 * r + 1] = k;
}

template <typename I, typename O>
kernel void norm_bw(device const O* g [[buffer(0)]], device const I* x [[buffer(1)]], device const float* w [[buffer(2)]],
                    device const float* st [[buffer(3)]], device I* gx [[buffer(4)]], constant uint& D [[buffer(5)]],
                    uint r [[thread_position_in_grid]]) {
    typedef vec<I, 4> I4;
    typedef vec<O, 4> O4;
    device const O4* g4 = (device const O4*)(g + r * D);
    device const I4* p = (device const I4*)(x + r * D);
    device const float4* w4 = (device const float4*)w;
    device I4* out = (device I4*)(gx + r * D);
    const uint n = D / 4;
    const float m = st[2 * r], k = st[2 * r + 1];
    float4 s = 0, t = 0;
    for (uint c = 0; c < n; c++) {
        float4 e = float4(g4[c]) * w4[c];
        s += e;
        t += e * (float4(p[c]) - m) * k;
    }
    const float gm = (s.x + s.y + s.z + s.w) / D, gn = (t.x + t.y + t.z + t.w) / D;
    for (uint c = 0; c < n; c++) out[c] = I4(k * (float4(g4[c]) * w4[c] - gm - (float4(p[c]) - m) * k * gn));
}

// the weights' gradients: out [CHUNKS, 2, D], each part the sum over its share of the R rows
template <typename I, typename O>
kernel void norm_wb(device const O* g [[buffer(0)]], device const I* x [[buffer(1)]], device const float* st [[buffer(2)]],
                    device float* out [[buffer(3)]], constant uint& D [[buffer(4)]], constant uint& R [[buffer(5)]],
                    uint2 at [[thread_position_in_grid]]) {
    typedef vec<I, 4> I4;
    typedef vec<O, 4> O4;
    float4 gw = 0, gb = 0;
    for (uint r = at.y; r < R; r += CHUNKS) {
        float4 e = float4(*(device const O4*)(g + r * D + 4 * at.x));
        gb += e;
        gw += e * (float4(*(device const I4*)(x + r * D + 4 * at.x)) - st[2 * r]) * st[2 * r + 1];
    }
    *(device float4*)(out + 2 * at.y * D + 4 * at.x) = gw;
    *(device float4*)(out + (2 * at.y + 1) * D + 4 * at.x) = gb;
}

// shape: K, P, D, and whether row 0 is "none" (no gradient)
template <typename I>
kernel void read_fw(device const I* x [[buffer(0)]], device const long* idx [[buffer(1)]], device float* y [[buffer(2)]],
                    constant uint* shape [[buffer(3)]], uint2 at [[thread_position_in_grid]]) {
    typedef vec<I, 4> I4;
    const uint K = shape[0], P = shape[1], D = shape[2];
    float4 s = 0;
    for (uint k = 0; k < K; k++) s += float4(*(device const I4*)(x + uint(idx[k * P + at.y]) * D + 4 * at.x));
    *(device float4*)(y + at.y * D + 4 * at.x) = s;
}

kernel void read_bw(device const float* g [[buffer(0)]], device const long* idx [[buffer(1)]], device atomic_float* gx [[buffer(2)]],
                    constant uint* shape [[buffer(3)]], uint2 at [[thread_position_in_grid]]) {
    const uint K = shape[0], P = shape[1], D = shape[2];
    const float e = g[at.y * D + at.x];
    for (uint k = 0; k < K; k++) {
        const uint r = uint(idx[k * P + at.y]);
        if (r || !shape[3]) atomic_fetch_add_explicit(gx + r * D + at.x, e, memory_order_relaxed);
    }
}

// shape: S, N, B, 1 + r
kernel void pairs_fw(device const float* a [[buffer(0)]], device const float* b [[buffer(1)]], device const short* ix [[buffer(2)]],
                     device float* y [[buffer(3)]], constant uint* shape [[buffer(4)]], uint2 at [[thread_position_in_grid]]) {
    const uint S = shape[0], N = shape[1], B = shape[2], W = shape[3], o = at.y * N + at.x;
    const uint i = uint(ix[o]), j = uint(ix[B * N + o]);
    device const float* p = a + (at.y * S + i) * W;
    device const float* q = b + (at.y * S + j) * W;
    float s = 0;
    if (i < S && j < S)
        for (uint c = 1; c < W; c++) s += p[c] * q[c];
    y[o] = i < S ? p[0] : 0.0f;
    y[B * N + o] = j < S ? q[0] : 0.0f;
    y[2 * B * N + o] = s;
}

// backward in two steps. First each row's three gradients go where its options are: sums [B, 2, S], then products [B, S, S]
kernel void pairs_to(device const float* g [[buffer(0)]], device const short* ix [[buffer(1)]], device atomic_float* t [[buffer(2)]],
                     constant uint* shape [[buffer(3)]], uint2 at [[thread_position_in_grid]]) {
    const uint S = shape[0], N = shape[1], B = shape[2], o = at.y * N + at.x;
    const uint i = uint(ix[o]), j = uint(ix[B * N + o]);
    const float gi = g[o], gj = g[B * N + o], e = g[2 * B * N + o];
    device atomic_float* p = t + at.y * S * (S + 2);
    if (i < S && gi != 0) atomic_fetch_add_explicit(p + i, gi, memory_order_relaxed);
    if (j < S && gj != 0) atomic_fetch_add_explicit(p + S + j, gj, memory_order_relaxed);
    if (i < S && j < S && e != 0) atomic_fetch_add_explicit(p + (2 + i) * S + j, e, memory_order_relaxed);
}

// then every option (at.x) of position at.y and slot at.z collects from the other slot's vectors
kernel void pairs_bw(device const float* t [[buffer(0)]], device const float* a [[buffer(1)]], device const float* b [[buffer(2)]],
                     device float* ga [[buffer(3)]], device float* gb [[buffer(4)]], constant uint* shape [[buffer(5)]],
                     uint3 at [[thread_position_in_grid]]) {
    const uint S = shape[0], W = shape[3], o = at.x;
    device const float* p = t + at.y * S * (S + 2);
    device const float* other = (at.z ? a : b) + at.y * S * W;
    float s[WMAX];
    for (uint c = 1; c < W; c++) s[c] = 0;
    for (uint i = 0; i < S; i++) {
        const float e = at.z ? p[(2 + i) * S + o] : p[(2 + o) * S + i];
        if (e == 0) continue;
        for (uint c = 1; c < W; c++) s[c] += e * other[i * W + c];
    }
    device float* out = (at.z ? gb : ga) + (at.y * S + o) * W;
    out[0] = p[at.z * S + o];
    for (uint c = 1; c < W; c++) out[c] = s[c];
}
"""
# attention, one threadgroup of T threads per position at.z and head at.y: each thread copies its token's rows into the group's
# memory, so a row is read from the GPU's main memory once and not once per token. T tokens, 4 * n = d numbers per head; D: the
# model's width. Two kernels of it: att, for T tokens a position, and att_some, where a position's m tokens begin at row AT of the
# list. There the threads past the m-th only follow (the group's barriers want all of them) and write nothing.
ATTENTION = r"""
#define ROW(p, i, w) ((device const R4*)((p) + (AT + (i)) * (w) + at.y * d))
#define MINE (at.x < m)
template <typename R>
kernel void NAME_fw(device const R* qkv [[buffer(0)]], device R* a [[buffer(1)]], device R* y [[buffer(2)]],
                   constant uint& D [[buffer(3)]], SEG(4) uint3 at [[thread_position_in_grid]]) {
    typedef vec<R, 4> R4;
    threadgroup R4 k[T * n], v[T * n];
    const uint m = COUNT, i = min(at.x, m - 1);
    device const R4* row = ROW(qkv, i, 3 * D);
    R4 q[n];
    for (uint c = 0; c < n; c++) {
        q[c] = row[c];
        if (MINE) { k[i * n + c] = row[D / 4 + c]; v[i * n + c] = row[2 * (D / 4) + c]; }
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    const float scale = 1.0f / sqrt(float(d));
    float s[T];
    float top = -INFINITY;
    for (uint j = 0; j < m; j++) {
        float e = 0;
        for (uint c = 0; c < n; c++) e += dot(float4(q[c]), float4(k[j * n + c]));
        s[j] = e * scale;
        top = max(top, s[j]);
    }
    float sum = 0;
    for (uint j = 0; j < m; j++) { s[j] = exp(s[j] - top); sum += s[j]; }
    float4 o[n];
    for (uint c = 0; c < n; c++) o[c] = 0;
    device R* w = a + ((at.z * (D / d) + at.y) * T + i) * T;
    for (uint j = 0; j < m; j++) {
        const float p = s[j] / sum;
        if (MINE) w[j] = R(p);
        for (uint c = 0; c < n; c++) o[c] += p * float4(v[j * n + c]);
    }
    device R4* out = (device R4*)(y + (AT + i) * D + at.y * d);
    if (MINE) for (uint c = 0; c < n; c++) out[c] = R4(o[c]);
}

template <typename R>
kernel void NAME_bw(device const R* g [[buffer(0)]], device const R* qkv [[buffer(1)]], device const R* a [[buffer(2)]],
                   device R* gx [[buffer(3)]], constant uint& D [[buffer(4)]], SEG(5) uint3 at [[thread_position_in_grid]]) {
    typedef vec<R, 4> R4;
    threadgroup R4 q[T * n], k[T * n], v[T * n], e[T * n];
    threadgroup float p[T * T], ds[T * T];
    const uint m = COUNT, i = min(at.x, m - 1);
    device const R4* row = ROW(qkv, i, 3 * D);
    device const R4* gr = ROW(g, i, D);
    device const R* w = a + ((at.z * (D / d) + at.y) * T + i) * T;
    R4 mine[n];
    for (uint c = 0; c < n; c++) {
        mine[c] = gr[c];
        if (!MINE) continue;
        e[i * n + c] = gr[c];
        q[i * n + c] = row[c];
        k[i * n + c] = row[D / 4 + c];
        v[i * n + c] = row[2 * (D / 4) + c];
    }
    if (MINE) for (uint j = 0; j < m; j++) p[i * T + j] = float(w[j]);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    // the scores' gradients of token i's row, and its query's
    const float scale = 1.0f / sqrt(float(d));
    float s[T];
    float mean = 0;
    for (uint j = 0; j < m; j++) {
        float x = 0;
        for (uint c = 0; c < n; c++) x += dot(float4(mine[c]), float4(v[j * n + c]));
        s[j] = x;
        mean += x * p[i * T + j];
    }
    float4 o[n];
    for (uint c = 0; c < n; c++) o[c] = 0;
    for (uint j = 0; j < m; j++) {
        const float x = p[i * T + j] * (s[j] - mean) * scale;
        if (MINE) ds[i * T + j] = x;
        for (uint c = 0; c < n; c++) o[c] += x * float4(k[j * n + c]);
    }
    device R4* out = (device R4*)(gx + (AT + i) * 3 * D + at.y * d);
    if (MINE) for (uint c = 0; c < n; c++) out[c] = R4(o[c]);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    // token i as a key and as a value: summed over the tokens that looked at it
    float4 u[n];
    for (uint c = 0; c < n; c++) { o[c] = 0; u[c] = 0; }
    for (uint j = 0; j < m; j++) {
        const float x = ds[j * T + i], z = p[j * T + i];
        for (uint c = 0; c < n; c++) { o[c] += x * float4(q[j * n + c]); u[c] += z * float4(e[j * n + c]); }
    }
    if (MINE) for (uint c = 0; c < n; c++) { out[D / 4 + c] = R4(o[c]); out[2 * (D / 4) + c] = R4(u[c]); }
}
#undef ROW
#undef MINE
"""
_ALL = "#define AT (at.z * T)\n#define COUNT T\n#define SEG(k)\n"
_SOME = ("#define AT uint(seg[2 * at.z])\n#define COUNT uint(seg[2 * at.z + 1])\n"
         "#define SEG(k) device const long* seg [[buffer(k)]],\n")
_WMAX = 33                       # the widest option vector pairs() takes, its score included
TOKENS, HEAD = 20, 32           # attention: the trunk's tokens (12 Pokémon, field, 7 facts) and numbers per head
_NAME = {torch.float32: "float", torch.float16: "half"}


def _instances() -> str:
    """Metal wants every use of a template named."""
    def line(k, *t):
        use = f"{k}<{', '.join(t)}>"
        return f'template [[host_name("{"_".join((k, *t))}")]] [[kernel]] decltype({use}) {use};'

    types = tuple(_NAME.values())
    return "\n".join([line(k, i) for k in ("att_fw", "att_bw", "att_some_fw", "att_some_bw", "read_fw") for i in types]
                     + [line(k, i, o) for k in ("norm_fw", "norm_bw", "norm_wb") for i in types for o in types])


def source() -> str:
    head = f"#define EPS {EPS}f\n#define CHUNKS {CHUNKS}\n#define TOKENS {TOKENS}\n#define HEAD {HEAD}\n#define WMAX {_WMAX}\n"
    const = "constexpr constant uint T = TOKENS, d = HEAD, n = HEAD / 4;\n"
    att = [use + ATTENTION.replace("NAME", name) + "#undef AT\n#undef COUNT\n#undef SEG\n" for use, name in ((_ALL, "att"), (_SOME, "att_some"))]
    return head + SOURCE + const + "".join(att) + _instances()


@lru_cache(maxsize=1)
def _lib():
    return torch.mps.compile_shader(source())


def _run(name: str, *args, threads, group=None) -> None:
    getattr(_lib(), name)(*args, threads=threads, group_size=group, arg_casts="int32")


def _on(x: torch.Tensor) -> bool:
    return x.device.type == "mps"


# ------------------------------------------------------------------------------------------------------------- layer norm
class _Norm(torch.autograd.Function):
    @staticmethod
    def forward(ctx, x, w, b, half):
        x = x.contiguous()
        D = x.shape[-1]
        R = x.numel() // D
        y = torch.empty_like(x, dtype=torch.float16 if half else torch.float32)
        st = torch.empty(R, 2, device=x.device)
        _run(f"norm_fw_{_NAME[x.dtype]}_{_NAME[y.dtype]}", x, w, b, y, st, D, threads=R)
        ctx.save_for_backward(x, w, st)
        return y

    @staticmethod
    def backward(ctx, g):
        x, w, st = ctx.saved_tensors
        g = g.contiguous()
        D = x.shape[-1]
        R = x.numel() // D
        kind = f"{_NAME[x.dtype]}_{_NAME[g.dtype]}"
        gx, part = torch.empty_like(x), torch.empty(CHUNKS, 2, D, device=x.device)
        _run(f"norm_bw_{kind}", g, x, w, st, gx, D, threads=R)
        _run(f"norm_wb_{kind}", g, x, st, part, D, R, threads=(D // 4, CHUNKS))
        gw, gb = part.sum(0).unbind(0)
        return gx, gw, gb, None


def norm(x, w, b, half: bool = False):
    if _on(x) and x.shape[-1] % 4 == 0 and x.numel():
        return _Norm.apply(x, w, b, half)
    with torch.autocast(device_type=x.device.type, enabled=False):
        y = F.layer_norm(x.float(), (x.shape[-1],), w, b, EPS)
    return y.half() if half else y


# -------------------------------------------------------------------------------------------------------------- attention
class _Attention(torch.autograd.Function):
    @staticmethod
    def forward(ctx, qkv, heads):
        qkv = qkv.contiguous()
        B, T, D3 = qkv.shape
        a, y = qkv.new_empty(B, heads, T, T), qkv.new_empty(B, T, D3 // 3)
        _run(f"att_fw_{_NAME[qkv.dtype]}", qkv, a, y, D3 // 3, threads=(T, heads, B), group=(T, 1, 1))
        ctx.save_for_backward(qkv, a)
        return y

    @staticmethod
    def backward(ctx, g):
        qkv, a = ctx.saved_tensors
        gx = torch.empty_like(qkv)
        B, heads, T, _ = a.shape
        _run(f"att_bw_{_NAME[qkv.dtype]}", g.contiguous(), qkv, a, gx, g.shape[2], threads=(T, heads, B), group=(T, 1, 1))
        return gx, None


def attention(qkv, heads: int):
    B, T, D3 = qkv.shape
    d = D3 // 3 // heads
    if _on(qkv) and (T, d) == (TOKENS, HEAD) and B:
        return _Attention.apply(qkv, heads)
    q, k, v = qkv.view(B, T, 3, heads, d).permute(2, 0, 3, 1, 4)
    a = torch.softmax((q @ k.transpose(-1, -2)) * d ** -0.5, dim=-1).to(v.dtype) @ v
    return a.transpose(1, 2).reshape(B, T, heads * d)


class _AttentionSome(torch.autograd.Function):
    @staticmethod
    def forward(ctx, qkv, heads, seg):
        qkv, seg = qkv.contiguous(), seg.contiguous()
        P, D3 = qkv.shape
        B = seg.shape[0]
        a, y = qkv.new_empty(B, heads, TOKENS, TOKENS), qkv.new_zeros(P, D3 // 3)
        _run(f"att_some_fw_{_NAME[qkv.dtype]}", qkv, a, y, D3 // 3, seg, threads=(TOKENS, heads, B), group=(TOKENS, 1, 1))
        ctx.save_for_backward(qkv, a, seg)
        return y

    @staticmethod
    def backward(ctx, g):
        qkv, a, seg = ctx.saved_tensors
        gx = torch.zeros_like(qkv)
        B, heads, T, _ = a.shape
        _run(f"att_some_bw_{_NAME[qkv.dtype]}", g.contiguous(), qkv, a, gx, g.shape[1], seg, threads=(T, heads, B), group=(T, 1, 1))
        return gx, None, None


def attention_some(qkv, heads: int, seg, kernel: bool = True):
    P, D3 = qkv.shape
    d, B = D3 // 3 // heads, seg.shape[0]
    if kernel and _on(qkv) and d == HEAD and B:
        return _AttentionSome.apply(qkv, heads, seg)
    place = torch.arange(TOKENS, device=qkv.device)
    live = place < seg[:, 1:]                                                  # [B, 20]
    at = torch.where(live, seg[:, :1] + place, 0)
    q, k, v = qkv.index_select(0, at.reshape(-1)).view(B, TOKENS, 3, heads, d).permute(2, 0, 3, 1, 4)
    s = ((q @ k.transpose(-1, -2)) * d ** -0.5).masked_fill(~live[:, None, None], float("-inf"))
    y = (torch.softmax(s, dim=-1).to(v.dtype) @ v).transpose(1, 2).reshape(B * TOKENS, heads * d)
    return y.new_zeros(P + 1, heads * d).index_copy(0, torch.where(live, at, P).reshape(-1), y)[:P]


# -------------------------------------------------------------------------------------------------- linear layers, many rows
def wide(layer, x):
    """layer(x) with x [R, D] cut into parts of at most WIDE rows on the Mac's GPU. (For more than 2^15 rows torch 2.15 leaves
    Apple's matrix product for a plain loop in the backward pass, because Apple's gives wrong numbers there on an M1 or M2, and the
    forward one is slow too: 61,440 rows took 12.1 ms instead of 4.0, 40,960 wider ones 118 instead of 36.)"""
    if _on(x) and x.dim() == 2 and x.shape[0] > WIDE:
        return torch.cat([layer(p) for p in x.split(WIDE)])
    return layer(x)


# ------------------------------------------------------------------------------------------------------ rows read by index
class _ReadSum(torch.autograd.Function):
    @staticmethod
    def forward(ctx, x, idx, none):
        x, idx = x.contiguous(), idx.contiguous()
        K, P = idx.shape
        D = x.shape[1]
        y = torch.empty(P, D, device=x.device)
        _run(f"read_fw_{_NAME[x.dtype]}", x, idx, y, [K, P, D], threads=(D // 4, P))
        ctx.save_for_backward(idx)
        ctx.x = x.shape, x.dtype, int(none)
        return y

    @staticmethod
    def backward(ctx, g):
        (idx,), (shape, dtype, none) = ctx.saved_tensors, ctx.x
        gx = torch.zeros(shape, device=g.device)
        _run("read_bw", g.contiguous(), idx, gx, [*idx.shape, shape[1], none], threads=(shape[1], idx.shape[1]))
        return gx.to(dtype), None, None


def read_sum(x, idx, none: bool = True):
    if _on(x) and x.shape[1] % 4 == 0 and idx.numel():
        return _ReadSum.apply(x, idx, none)
    return x.float().index_select(0, idx.reshape(-1)).view(*idx.shape, x.shape[1]).sum(0)


# ----------------------------------------------------------------------------------------------------------- option pairs
class _Pairs(torch.autograd.Function):
    @staticmethod
    def forward(ctx, a, b, ix):
        a, b, ix = a.contiguous(), b.contiguous(), ix.to(torch.int16).contiguous()
        _, B, N = ix.shape
        shape = [a.shape[1], N, B, a.shape[2]]
        y = torch.empty(3, B, N, device=a.device)
        _run("pairs_fw", a, b, ix, y, shape, threads=(N, B))
        ctx.save_for_backward(a, b, ix)
        ctx.shape = shape
        return y

    @staticmethod
    def backward(ctx, g):
        a, b, ix = ctx.saved_tensors
        S, N, B, _ = ctx.shape
        t = torch.zeros(B, S * (S + 2), device=a.device)
        ga, gb = torch.empty_like(a), torch.empty_like(b)
        _run("pairs_to", g.contiguous(), ix, t, ctx.shape, threads=(N, B))
        _run("pairs_bw", t, a, b, ga, gb, ctx.shape, threads=(S, B, 2))
        return ga, gb, None


def pairs(a, b, ix):
    if _on(a) and a.shape[2] <= _WMAX and ix.numel():
        return _Pairs.apply(a, b, ix)
    S = a.shape[1]
    ix = ix.long()
    ra, rb = (t.gather(1, i.clamp(0, S - 1).unsqueeze(-1).expand(-1, -1, t.shape[2])) * ((i >= 0) & (i < S)).unsqueeze(-1)
              for t, i in zip((a, b), ix))
    return torch.stack([ra[..., 0], rb[..., 0], (ra[..., 1:] * rb[..., 1:]).sum(-1)])


__all__ = ["norm", "attention", "read_sum", "pairs", "wide", "WIDE", "source"]
