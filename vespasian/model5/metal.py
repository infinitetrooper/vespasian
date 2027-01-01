"""The model's few operations that PyTorch runs badly on the Mac's GPU, as kernels of our own (net.FAST_GPU; decisions.md
"Our own GPU kernels for the learner"). The same maths as the PyTorch calls they stand for, gradients included; sums are taken in
fp32 in another order, so results agree to rounding, not to the bit.

    norm(x, w, b, half=False)        layer norm over rows x [..., D] (fp32 or fp16): fp32 inside, the result fp16 when `half`
    norm_and(x, w, b, half=False)    the same, and x: what adds x back later should add this one, so that both gradients come in one pass
                                     (what autocast makes of it anyway, one conversion less)
    attention(qkv, heads)            qkv [B, T, 3 D] -> [B, T, D]: softmax(q k^T / sqrt(d)) v for each head
    read_sum(x, idx, none=True)      x [R, D], idx Long[K, P] -> [P, D] in fp32: x[idx[0]] + ... + x[idx[K - 1]]. none: row 0 of x
                                     is "nothing", a constant, and gets no gradient (many places read it)
    add_rows(x, key, R)              x [P, D], key Long[P] -> [R, D] in fp32: row r is the sum of the rows of x whose key is r
    names(table, gain, idx, cols, base)   idx Long[P, K] -> [P, D]: the sum over k of row r of table times row cols[k] of gain, where
                                     idx[:, k] = (cols[k] - base) * len(table) + r
    read_norm(h, tables, places, w, b)   layer norm over h [P, FACT] plus the rows that places [..., P] name in each table; row 0 of
                                     the last table is "nothing", as in read_sum
    linear(layer, x)                 layer(x) for a linear layer, its weights' gradient made in PARTS parts of the rows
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
And since 31 Dec 2026: the weights' gradient of a matrix product, g^T x, took twice the time of the product itself over 20,480 rows
(224 to 672 numbers, full precision: 8.2 ms against 3.6; 6.5 in 32 parts).
Since 1 Jan 2027 the fact rows (68,000 a step) get what they read and their norm in one pass, and the names are read without a table
of every name times every gain. Going back, threads of one SIMD group that add to the same row add up among themselves first (ADD_UP):
neighbours often read the same row, "none" above all, and would wait for each other's atomic operations.
"""
from __future__ import annotations

from functools import lru_cache

import torch
import torch.nn.functional as F

EPS = 1e-5                      # nn.LayerNorm's
WIDE = 30720                    # rows one matrix product takes: past 2^15 the M1 falls to a fifth of its speed or less
LANES = 32                      # threads of one SIMD group: layer norm's weight gradients are added up over so many rows, then over the parts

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

// Back, with the weights' gradients in the same pass over the rows. ADD: rest, the gradient of x's other use, is added to x's.
// One group of LANES threads, a row each, adds its rows up in out [group, 2, D]: w's gradient, then b's
template <typename I, typename O, bool ADD>
kernel void norm_bw(device const O* g [[buffer(0)]], device const I* x [[buffer(1)]], device const float* w [[buffer(2)]],
                    device const float* st [[buffer(3)]], device I* gx [[buffer(4)]], device float4* out [[buffer(5)]],
                    constant uint& D [[buffer(6)]], device const I* rest [[buffer(7)]], uint r [[thread_position_in_grid]],
                    uint at [[threadgroup_position_in_grid]], uint lane [[thread_index_in_threadgroup]]) {
    typedef vec<I, 4> I4;
    typedef vec<O, 4> O4;
    device const O4* g4 = (device const O4*)(g + r * D);
    device const I4* p = (device const I4*)(x + r * D);
    device const I4* more = (device const I4*)(rest + r * D);
    device const float4* w4 = (device const float4*)w;
    device I4* q = (device I4*)(gx + r * D);
    const uint n = D / 4;
    const float m = st[2 * r], k = st[2 * r + 1];
    float4 s = 0, t = 0;
    for (uint c = 0; c < n; c++) {
        const float4 e = float4(g4[c]), z = (float4(p[c]) - m) * k;
        const float4 gw = simd_sum(e * z), gb = simd_sum(e);
        if (lane == 0) {
            out[2 * at * n + c] = gw;
            out[(2 * at + 1) * n + c] = gb;
        }
        s += e * w4[c];
        t += e * w4[c] * z;
    }
    const float gm = (s.x + s.y + s.z + s.w) / D, gn = (t.x + t.y + t.z + t.w) / D;
    for (uint c = 0; c < n; c++) {
        float4 y = k * (float4(g4[c]) * w4[c] - gm - (float4(p[c]) - m) * k * gn);
        if (ADD) y += float4(more[c]);
        q[c] = I4(y);
    }
}

// N numbers of each of P parts added up
template <typename I>
kernel void part_sum(device const vec<I, 4>* p [[buffer(0)]], device vec<I, 4>* out [[buffer(1)]], constant uint& P [[buffer(2)]],
                     constant uint& N [[buffer(3)]], uint i [[thread_position_in_grid]]) {
    float4 s = 0;
    for (uint c = 0; c < P; c++) s += float4(p[c * (N / 4) + i]);
    out[i] = vec<I, 4>(s);
}

// attention, one threadgroup of T threads per position b and head h: each thread copies its token's rows into the group's memory, so a
// row is read from the GPU's main memory once and not once per token. T tokens, 4 * n = d numbers per head; D: the model's width
constexpr constant uint T = TOKENS, d = HEAD, n = HEAD / 4;
#define ROW(p, i, w) ((device const R4*)((p) + (at.z * T + (i)) * (w) + at.y * d))
template <typename R>
kernel void att_fw(device const R* qkv [[buffer(0)]], device R* a [[buffer(1)]], device R* y [[buffer(2)]],
                   constant uint& D [[buffer(3)]], uint3 at [[thread_position_in_grid]]) {
    typedef vec<R, 4> R4;
    threadgroup R4 k[T * n], v[T * n];
    const uint i = at.x;
    device const R4* row = ROW(qkv, i, 3 * D);
    R4 q[n];
    for (uint c = 0; c < n; c++) {
        q[c] = row[c];
        k[i * n + c] = row[D / 4 + c];
        v[i * n + c] = row[2 * (D / 4) + c];
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    const float scale = 1.0f / sqrt(float(d));
    float s[T];
    float top = -INFINITY;
    for (uint j = 0; j < T; j++) {
        float e = 0;
        for (uint c = 0; c < n; c++) e += dot(float4(q[c]), float4(k[j * n + c]));
        s[j] = e * scale;
        top = max(top, s[j]);
    }
    float sum = 0;
    for (uint j = 0; j < T; j++) { s[j] = exp(s[j] - top); sum += s[j]; }
    float4 o[n];
    for (uint c = 0; c < n; c++) o[c] = 0;
    device R* w = a + ((at.z * (D / d) + at.y) * T + i) * T;
    for (uint j = 0; j < T; j++) {
        const float p = s[j] / sum;
        w[j] = R(p);
        for (uint c = 0; c < n; c++) o[c] += p * float4(v[j * n + c]);
    }
    device R4* out = (device R4*)(y + (at.z * T + i) * D + at.y * d);
    for (uint c = 0; c < n; c++) out[c] = R4(o[c]);
}

template <typename R>
kernel void att_bw(device const R* g [[buffer(0)]], device const R* qkv [[buffer(1)]], device const R* a [[buffer(2)]],
                   device R* gx [[buffer(3)]], constant uint& D [[buffer(4)]], uint3 at [[thread_position_in_grid]]) {
    typedef vec<R, 4> R4;
    threadgroup R4 q[T * n], k[T * n], v[T * n], e[T * n];
    threadgroup float p[T * T], ds[T * T];
    const uint i = at.x;
    device const R4* row = ROW(qkv, i, 3 * D);
    device const R4* gr = ROW(g, i, D);
    device const R* w = a + ((at.z * (D / d) + at.y) * T + i) * T;
    R4 mine[n];
    for (uint c = 0; c < n; c++) {
        mine[c] = gr[c];
        e[i * n + c] = gr[c];
        q[i * n + c] = row[c];
        k[i * n + c] = row[D / 4 + c];
        v[i * n + c] = row[2 * (D / 4) + c];
    }
    for (uint j = 0; j < T; j++) p[i * T + j] = float(w[j]);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    // the scores' gradients of token i's row, and its query's
    const float scale = 1.0f / sqrt(float(d));
    float s[T];
    float mean = 0;
    for (uint j = 0; j < T; j++) {
        float x = 0;
        for (uint c = 0; c < n; c++) x += dot(float4(mine[c]), float4(v[j * n + c]));
        s[j] = x;
        mean += x * p[i * T + j];
    }
    float4 o[n];
    for (uint c = 0; c < n; c++) o[c] = 0;
    for (uint j = 0; j < T; j++) {
        const float x = p[i * T + j] * (s[j] - mean) * scale;
        ds[i * T + j] = x;
        for (uint c = 0; c < n; c++) o[c] += x * float4(k[j * n + c]);
    }
    device R4* out = (device R4*)(gx + (at.z * T + i) * 3 * D + at.y * d);
    for (uint c = 0; c < n; c++) out[c] = R4(o[c]);
    threadgroup_barrier(mem_flags::mem_threadgroup);
    // token i as a key and as a value: summed over the tokens that looked at it
    float4 u[n];
    for (uint c = 0; c < n; c++) { o[c] = 0; u[c] = 0; }
    for (uint j = 0; j < T; j++) {
        const float x = ds[j * T + i], z = p[j * T + i];
        for (uint c = 0; c < n; c++) { o[c] += x * float4(q[j * n + c]); u[c] += z * float4(e[j * n + c]); }
    }
    for (uint c = 0; c < n; c++) { out[D / 4 + c] = R4(o[c]); out[2 * (D / 4) + c] = R4(u[c]); }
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

// Every thread of a group of LANES adds its row E (an expression in c, numbers 4 c to 4 c + 3) to row `place` of `to`, if `live`. In each
// of ROUNDS rounds the threads with the lowest place left add up first and one of them writes; the rest then write on their own
#define ADD_UP(place, live, E, to, n) { \
    const uint at_ = (place); \
    bool left_ = (live); \
    for (uint t_ = 0; t_ < ROUNDS && simd_any(left_); t_++) { \
        const uint low_ = simd_min(left_ ? at_ : 0xFFFFFFFFu); \
        const bool mine_ = left_ && at_ == low_; \
        for (uint c = 0; c < (n); c++) { \
            const float4 v_ = simd_sum(mine_ ? float4(E) : float4(0.0f)); \
            if (lane == 0) PUT(to, low_ * 4 * (n) + 4 * c, v_) \
        } \
        left_ = left_ && !mine_; \
    } \
    if (left_) for (uint c = 0; c < (n); c++) { const float4 v_ = float4(E); PUT(to, at_ * 4 * (n) + 4 * c, v_) } \
}
#define PUT(to, o, v) for (uint j_ = 0; j_ < 4; j_++) atomic_fetch_add_explicit((to) + (o) + j_, (v)[j_], memory_order_relaxed);

kernel void add_rows(device const float* x [[buffer(0)]], device const long* key [[buffer(1)]], device atomic_float* y [[buffer(2)]],
                     constant uint& D [[buffer(3)]], uint r [[thread_position_in_grid]], uint lane [[thread_index_in_threadgroup]]) {
    device const float4* p = (device const float4*)(x + r * D);
    ADD_UP(uint(key[r]), true, p[c], y, D / 4)
}

// shape: K, P, D, V, the gain the index counts from
kernel void names_fw(device const float* x [[buffer(0)]], device const float* gain [[buffer(1)]], device const long* idx [[buffer(2)]],
                     device const int* cols [[buffer(3)]], device float* y [[buffer(4)]], constant uint* shape [[buffer(5)]],
                     uint2 at [[thread_position_in_grid]]) {
    const uint K = shape[0], D = shape[2], V = shape[3];
    float4 s = 0;
    for (uint k = 0; k < K; k++) {
        const uint col = uint(cols[k]), r = uint(idx[at.y * K + k]) - (col - shape[4]) * V;
        s += *(device const float4*)(x + r * D + 4 * at.x) * *(device const float4*)(gain + col * D + 4 * at.x);
    }
    *(device float4*)(y + at.y * D + 4 * at.x) = s;
}

// out [group, K, D]: the gradient of each column's gain
kernel void names_bw(device const float* g [[buffer(0)]], device const float* x [[buffer(1)]], device const float* gain [[buffer(2)]],
                     device const long* idx [[buffer(3)]], device const int* cols [[buffer(4)]], device atomic_float* gx [[buffer(5)]],
                     device float4* out [[buffer(6)]], constant uint* shape [[buffer(7)]], uint p [[thread_position_in_grid]],
                     uint at [[threadgroup_position_in_grid]], uint lane [[thread_index_in_threadgroup]]) {
    const uint K = shape[0], D = shape[2], V = shape[3], n = D / 4;
    device const float4* e = (device const float4*)(g + p * D);
    for (uint k = 0; k < K; k++) {
        const uint col = uint(cols[k]), r = uint(idx[p * K + k]) - (col - shape[4]) * V;
        device const float4* w = (device const float4*)(x + r * D);
        device const float4* m = (device const float4*)(gain + col * D);
        for (uint c = 0; c < n; c++) {
            const float4 s = simd_sum(e[c] * w[c]);
            if (lane == 0) out[(at * K + k) * n + c] = s;
        }
        ADD_UP(r, true, e[c] * m[c], gx, n)
    }
}

// what fact row r adds up, before its norm: h's row and one row each of tables a and b, two of c
#define FACT_ROW \
    typedef vec<I, 4> I4; \
    typedef vec<J, 4> J4; \
    const uint n = FACT / 4, ia = uint(pa[r]), ib = uint(pb[r]), ic = uint(pc[r]), id = uint(pc[P + r]); \
    device const I4* p0 = (device const I4*)(h + r * FACT); \
    device const J4* p1 = (device const J4*)(a + ia * FACT); \
    device const J4* p2 = (device const J4*)(b + ib * FACT); \
    device const J4* p3 = (device const J4*)(t + ic * FACT); \
    device const J4* p4 = (device const J4*)(t + id * FACT); \
    float4 v[FACT / 4]; \
    for (uint c = 0; c < n; c++) v[c] = float4(p0[c]) + float4(p1[c]) + float4(p2[c]) + (float4(p3[c]) + float4(p4[c]));

template <typename I, typename J>
kernel void fact_fw(device const I* h [[buffer(0)]], device const J* a [[buffer(1)]], device const J* b [[buffer(2)]],
                    device const J* t [[buffer(3)]], device const long* pa [[buffer(4)]], device const long* pb [[buffer(5)]],
                    device const long* pc [[buffer(6)]], device const float4* w [[buffer(7)]], device const float4* bias [[buffer(8)]],
                    device float4* y [[buffer(9)]], device float* st [[buffer(10)]], constant uint& P [[buffer(11)]],
                    uint r [[thread_position_in_grid]]) {
    FACT_ROW
    float4 s = 0;
    for (uint c = 0; c < n; c++) s += v[c];
    const float m = (s.x + s.y + s.z + s.w) / FACT;
    s = 0;
    for (uint c = 0; c < n; c++) { v[c] = v[c] - m; s += v[c] * v[c]; }
    const float k = 1.0f / sqrt((s.x + s.y + s.z + s.w) / FACT + EPS);
    for (uint c = 0; c < n; c++) y[r * n + c] = v[c] * k * w[c] + bias[c];
    st[2 * r] = m;
    st[2 * r + 1] = k;
}

// the norm's way back (norm_bw) and, in the same pass, each row's gradient to h and to the rows it read
template <typename I, typename J>
kernel void fact_bw(device const float4* g [[buffer(0)]], device const I* h [[buffer(1)]], device const J* a [[buffer(2)]],
                    device const J* b [[buffer(3)]], device const J* t [[buffer(4)]], device const long* pa [[buffer(5)]],
                    device const long* pb [[buffer(6)]], device const long* pc [[buffer(7)]], device const float4* w [[buffer(8)]],
                    device const float* st [[buffer(9)]], device vec<I, 4>* gh [[buffer(10)]], device atomic_float* ga [[buffer(11)]],
                    device atomic_float* gb [[buffer(12)]], device atomic_float* gt [[buffer(13)]], device float4* out [[buffer(14)]],
                    constant uint& P [[buffer(15)]], uint r [[thread_position_in_grid]], uint at [[threadgroup_position_in_grid]],
                    uint lane [[thread_index_in_threadgroup]]) {
    FACT_ROW
    const float m = st[2 * r], k = st[2 * r + 1];
    float4 s = 0, u = 0;
    for (uint c = 0; c < n; c++) {
        v[c] = (v[c] - m) * k;
        const float4 e = g[r * n + c], gw = simd_sum(e * v[c]), gs = simd_sum(e);
        if (lane == 0) {
            out[2 * at * n + c] = gw;
            out[(2 * at + 1) * n + c] = gs;
        }
        s += e * w[c];
        u += e * w[c] * v[c];
    }
    const float gm = (s.x + s.y + s.z + s.w) / FACT, gn = (u.x + u.y + u.z + u.w) / FACT;
    for (uint c = 0; c < n; c++) {
        v[c] = k * (g[r * n + c] * w[c] - gm - v[c] * gn);
        gh[r * n + c] = I4(v[c]);
    }
    ADD_UP(ia, true, v[c], ga, n)
    ADD_UP(ib, true, v[c], gb, n)
    ADD_UP(ic, ic != 0, v[c], gt, n)
    ADD_UP(id, id != 0, v[c], gt, n)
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
_WMAX = 33                       # the widest option vector pairs() takes, its score included
PARTS, MANY = 32, 8192          # linear: the parts its weights' gradient is added up in, and from how many rows on
FACT = 64                       # read_norm: a fact row's numbers (net.FACT_WIDTH)
ROUNDS = 1                      # ADD_UP
TOKENS, HEAD = 20, 32           # attention: the trunk's tokens (12 Pokémon, field, 7 facts) and numbers per head
_NAME = {torch.float32: "float", torch.float16: "half"}


def _instances() -> str:
    """Metal wants every use of a template named."""
    def line(k, *t):
        use = f"{k}<{', '.join(t)}>"
        return f'template [[host_name("{"_".join((k, *t))}")]] [[kernel]] decltype({use}) {use};'

    types = tuple(_NAME.values())
    return "\n".join([line(k, i) for k in ("att_fw", "att_bw", "read_fw", "part_sum") for i in types]
                     + [line(k, i, o) for k in ("norm_fw",) for i in types for o in types]
                     + [line(k, i, j) for k in ("fact_fw", "fact_bw") for i in types for j in types]
                     + [line("norm_bw", i, o, add) for i in types for o in types for add in ("false", "true")])


def source() -> str:
    head = f"#define EPS {EPS}f\n#define TOKENS {TOKENS}\n#define HEAD {HEAD}\n#define WMAX {_WMAX}\n#define FACT {FACT}\n#define ROUNDS {ROUNDS}u\n"
    return head + SOURCE + _instances()


@lru_cache(maxsize=1)
def _lib():
    return torch.mps.compile_shader(source())


def _run(name: str, *args, threads, group=None) -> None:
    getattr(_lib(), name)(*args, threads=threads, group_size=group, arg_casts="int32")


def _on(x: torch.Tensor) -> bool:
    return x.device.type == "mps"


# ------------------------------------------------------------------------------------------------------------- layer norm
class _Norm(torch.autograd.Function):
    """-> the normed rows, and x again for its other use (the way round a block): the two gradients come back in one pass."""
    @staticmethod
    def forward(ctx, x, w, b, half):
        ctx.set_materialize_grads(False)
        rows = x.contiguous()
        D = x.shape[-1]
        R = x.numel() // D
        y = torch.empty_like(rows, dtype=torch.float16 if half else torch.float32)
        st = torch.empty(R, 2, device=x.device)
        _run(f"norm_fw_{_NAME[x.dtype]}_{_NAME[y.dtype]}", rows, w, b, y, st, D, threads=R)
        ctx.save_for_backward(rows, w, st)
        return y, x.view_as(x)

    @staticmethod
    def backward(ctx, g, rest):
        if g is None:
            return rest, None, None, None
        x, w, st = ctx.saved_tensors
        g = g.contiguous()
        D = x.shape[-1]
        R = x.numel() // D
        P = -(-R // LANES)
        gx, part, out = torch.empty_like(x), torch.empty(P, 2, D, device=x.device), torch.empty(2, D, device=x.device)
        add = rest is not None
        _run(f"norm_bw_{_NAME[x.dtype]}_{_NAME[g.dtype]}_{'true' if add else 'false'}", g, x, w, st, gx, part, D,
             rest.contiguous() if add else x, threads=R, group=LANES)
        _run("part_sum_float", part, out, P, 2 * D, threads=D // 2)
        return gx, *out.unbind(0), None


def norm(x, w, b, half: bool = False):
    return norm_and(x, w, b, half)[0]


def norm_and(x, w, b, half: bool = False):
    """norm(x), and x for what else reads it."""
    if _on(x) and x.shape[-1] % 4 == 0 and x.numel():
        return _Norm.apply(x, w, b, half)
    with torch.autocast(device_type=x.device.type, enabled=False):
        y = F.layer_norm(x.float(), (x.shape[-1],), w, b, EPS)
    return (y.half() if half else y), x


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


# -------------------------------------------------------------------------------------------------- linear layers, many rows
class _Linear(torch.autograd.Function):
    """F.linear over rows x [R, I]. Going back, g^T x is PARTS products of R / PARTS rows, then their sum."""
    @staticmethod
    def forward(ctx, x, w, b):
        ctx.save_for_backward(x, w)
        ctx.bias = b is not None
        return F.linear(x, w, b)

    @staticmethod
    def backward(ctx, g):
        x, w = ctx.saved_tensors
        (R, I), O = x.shape, w.shape[0]
        n = R // PARTS
        k = n * PARTS
        part = torch.bmm(g[:k].reshape(PARTS, n, O).transpose(1, 2), x[:k].reshape(PARTS, n, I))
        if _on(part) and I * O % 4 == 0:
            gw = torch.empty(O, I, device=part.device, dtype=part.dtype)
            _run(f"part_sum_{_NAME[part.dtype]}", part, gw, PARTS, I * O, threads=I * O // 4)
        else:
            gw = part.sum(0)
        if k < R:
            gw = gw + g[k:].t() @ x[k:]
        return g @ w, gw, g.sum(0) if ctx.bias else None


def linear(layer, x):
    if not (_on(x) and torch.is_grad_enabled() and MANY <= x.numel() // x.shape[-1] <= WIDE):
        return layer(x)
    w, b = layer.weight, layer.bias
    y = x.reshape(-1, x.shape[-1])
    if torch.is_autocast_enabled(x.device.type):
        y, w, b = y.half(), w.half(), None if b is None else b.half()
    return _Linear.apply(y, w, b).view(*x.shape[:-1], -1)


def wide(layer, x):
    """layer(x) with x [R, D] cut into parts of at most WIDE rows on the Mac's GPU. (For more than 2^15 rows torch 2.15 leaves
    Apple's matrix product for a plain loop in the backward pass, because Apple's gives wrong numbers there on an M1 or M2, and the
    forward one is slow too: 61,440 rows took 12.1 ms instead of 4.0, 40,960 wider ones 118 instead of 36.)"""
    if _on(x) and x.dim() == 2 and x.shape[0] > WIDE:
        return torch.cat([linear(layer, p) for p in x.split(WIDE)])
    return linear(layer, x)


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


class _AddRows(torch.autograd.Function):
    @staticmethod
    def forward(ctx, x, key, R):
        ctx.save_for_backward(key)
        y = torch.zeros(R, x.shape[1], device=x.device)
        _run("add_rows", x.contiguous(), key.contiguous(), y, x.shape[1], threads=x.shape[0], group=LANES)
        return y

    @staticmethod
    def backward(ctx, g):
        key, = ctx.saved_tensors
        P, D = key.shape[0], g.shape[1]
        gx = torch.empty(P, D, device=g.device)
        _run("read_fw_float", g.contiguous(), key, gx, [1, P, D], threads=(D // 4, P))
        return gx, None, None


def add_rows(x, key, R: int):
    if _on(x) and x.shape[1] % 4 == 0 and key.numel():
        return _AddRows.apply(x.float(), key, R)
    return torch.zeros(R, x.shape[1], device=x.device).index_add(0, key, x.float())


class _Names(torch.autograd.Function):
    @staticmethod
    def forward(ctx, x, gain, idx, cols, base):
        idx, cols = idx.contiguous(), cols.to(torch.int32)
        (P, K), (V, D) = idx.shape, x.shape
        y = torch.empty(P, D, device=x.device)
        ctx.shape = [K, P, D, V, base]
        _run("names_fw", x, gain, idx, cols, y, ctx.shape, threads=(D // 4, P))
        ctx.save_for_backward(x, gain, idx, cols)
        return y

    @staticmethod
    def backward(ctx, g):
        x, gain, idx, cols = ctx.saved_tensors
        K, P, D = ctx.shape[:3]
        n = -(-P // LANES)
        gx, part, out = torch.zeros_like(x), torch.empty(n, K, D, device=x.device), torch.empty(K, D, device=x.device)
        _run("names_bw", g.contiguous(), x, gain, idx, cols, gx, part, ctx.shape, threads=P, group=LANES)
        _run("part_sum_float", part, out, n, K * D, threads=K * D // 4)
        return gx, torch.zeros_like(gain).index_add_(0, cols, out), None, None, None


def names(table, gain, idx, cols, base: int):
    if _on(table) and table.shape[1] % 4 == 0 and idx.numel():
        return _Names.apply(table, gain, idx, cols, base)
    return sum(table.index_select(0, idx[:, k] - (c - base) * table.shape[0]) * gain[c] for k, c in enumerate(cols.tolist()))


class _ReadNorm(torch.autograd.Function):
    @staticmethod
    def forward(ctx, h, a, b, t, pa, pb, pc, w, bias):
        P = h.shape[0]
        y, st = torch.empty(P, FACT, device=h.device), torch.empty(P, 2, device=h.device)
        args = [v.contiguous() for v in (h, a, b, t, pa, pb, pc)]
        _run(f"fact_fw_{_NAME[h.dtype]}_{_NAME[a.dtype]}", *args, w, bias, y, st, P, threads=P)
        ctx.save_for_backward(*args, w, st)
        return y

    @staticmethod
    def backward(ctx, g):
        h, a, b, t, *_ = ctx.saved_tensors
        P = h.shape[0]
        n = -(-P // LANES)
        gh, part, out = torch.empty_like(h), torch.empty(n, 2, FACT, device=h.device), torch.empty(2, FACT, device=h.device)
        gs = [torch.zeros(v.shape, device=h.device) for v in (a, b, t)]
        _run(f"fact_bw_{_NAME[h.dtype]}_{_NAME[a.dtype]}", g.contiguous(), *ctx.saved_tensors, gh, *gs, part, P, threads=P, group=LANES)
        _run("part_sum_float", part, out, n, 2 * FACT, threads=FACT // 2)
        return gh, *(v.to(a.dtype) for v in gs), None, None, None, *out.unbind(0)


def read_norm(h, tables, places, w, b):
    a, d, t = tables
    pa, pd, pt = places                             # pt [2 * P]: each row's first place, then each one's second
    if _on(h) and h.shape[1] == FACT and h.shape[0]:
        if not a.dtype == d.dtype == t.dtype:
            a, d, t = a.float(), d.float(), t.float()
        return _ReadNorm.apply(h, a, d, t, pa, pd, pt, w, b)
    return norm(h + read_sum(a, pa.unsqueeze(0), none=False) + read_sum(d, pd.unsqueeze(0), none=False) + read_sum(t, pt.view(2, -1)), w, b)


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


__all__ = ["norm", "norm_and", "linear", "attention", "read_sum", "add_rows", "names", "read_norm", "pairs", "wide", "WIDE", "source"]
