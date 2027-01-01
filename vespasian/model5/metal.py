"""The model's few operations that PyTorch runs badly on the Mac's GPU, as kernels of our own (net.FAST_GPU; decisions.md
"Our own GPU kernels for the learner"). The same maths as the PyTorch calls they stand for, gradients included; sums are taken in
fp32 in another order, so results agree to rounding, not to the bit.

    norm(x, w, b, half=False)        layer norm over rows x [..., D] (fp32 or fp16): fp32 inside, the result fp16 when `half`
    norm_and(x, w, b, half=False)    the same, and x: what adds x back later should add this one, so that both gradients come in one pass
                                     (what autocast makes of it anyway, one conversion less)
    attention(qkv, heads)            qkv [B, T, 3 D] -> [B, T, D]: softmax(q k^T / sqrt(d)) v for each head
    read_sum(x, idx, none=True)      x [R, D], idx Long[K, P] -> [P, D] in fp32: x[idx[0]] + ... + x[idx[K - 1]]. none: row 0 of x
                                     is "nothing", a constant, and gets no gradient (many places read it)
    linear(layer, x)                 layer(x) for a linear layer, its weights' gradient made in PARTS parts of the rows
    wide(layer, x)                   layer(x) for a linear layer and any number of rows (WIDE)
    pairs(a, b, ix)                  a, b [B, S, 1 + r] (score | vector) of slot a's and b's options, ix [2, B, N] ->
                                     [3, B, N]: score of row i's option a, of its option b, and their vectors' product (0 for an
                                     index outside 0..S-1)
    scorer_read(...), scorer_sum(...)    the option scorer's input: what comes before its one matrix product, and what after it, the
                                     layer norm included (net.SCORER_KERNEL)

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

// The option scorer's input. First one row for its matrix product: [move rows added up | two fact rows added up | description |
// numbers | zeros]. shape: the widths D, F, S, N of the four and W of the whole (a multiple of 4), and K, the moves per option.
// Row 0 of the moves and of the facts is "none". An option's moves are named by their places in mv_at, which holds the rows
template <typename I>
kernel void scorer_read(device const float* moves [[buffer(0)]], device const float* facts [[buffer(1)]],
                        device const I* desc [[buffer(2)]], device const float* num [[buffer(3)]],
                        device const long* mv_at [[buffer(4)]], device const long* mv [[buffer(5)]],
                        device const long* f1 [[buffer(6)]], device const long* f2 [[buffer(7)]],
                        device const long* text [[buffer(8)]], device float* x [[buffer(9)]], constant uint* shape [[buffer(10)]],
                        uint2 at [[thread_position_in_grid]]) {
    typedef vec<I, 4> I4;
    const uint D = shape[0], F = shape[1], S = shape[2], N = shape[3], W = shape[4], K = shape[5], r = at.y, c = 4 * at.x;
    float4 s = 0;
    if (c < D) {
        for (uint k = 0; k < K; k++) s += *(device const float4*)(moves + uint(mv_at[uint(mv[r * K + k])]) * D + c);
    } else if (c < D + F) {
        const uint j = c - D;
        s = *(device const float4*)(facts + uint(f1[r]) * F + j) + *(device const float4*)(facts + uint(f2[r]) * F + j);
    } else if (c < D + F + S) {
        s = float4(*(device const I4*)(desc + uint(text[r]) * S + (c - D - F)));
    } else {
        const uint j = c - D - F - S;
        for (uint q = 0; q < 4; q++)
            if (j + q < N) s[q] = num[r * N + j + q];
    }
    *(device float4*)(x + r * W + c) = s;
}

kernel void scorer_read_bw(device const float* g [[buffer(0)]], device atomic_float* moves [[buffer(1)]],
                           device atomic_float* facts [[buffer(2)]], device atomic_float* desc [[buffer(3)]],
                           device const long* mv_at [[buffer(4)]], device const long* mv [[buffer(5)]],
                           device const long* f1 [[buffer(6)]], device const long* f2 [[buffer(7)]],
                           device const long* text [[buffer(8)]], constant uint* shape [[buffer(9)]],
                           uint2 at [[thread_position_in_grid]]) {
    const uint D = shape[0], F = shape[1], S = shape[2], W = shape[4], K = shape[5], r = at.y, c = at.x;
    const float e = g[r * W + c];
    if (c < D) {
        for (uint k = 0; k < K; k++) {
            const uint i = uint(mv_at[uint(mv[r * K + k])]);
            if (i) atomic_fetch_add_explicit(moves + i * D + c, e, memory_order_relaxed);
        }
    } else if (c < D + F) {
        const uint i = uint(f1[r]), j = uint(f2[r]);
        if (i) atomic_fetch_add_explicit(facts + i * F + (c - D), e, memory_order_relaxed);
        if (j) atomic_fetch_add_explicit(facts + j * F + (c - D), e, memory_order_relaxed);
    } else {
        atomic_fetch_add_explicit(desc + uint(text[r]) * S + (c - D - F), e, memory_order_relaxed);
    }
}

// Then that product e, with what has the model's width already added to it: three token rows (1 + the row, 0 for "none"), the move's
// name x a gain, the position's summary x a gain; and the layer norm of it. e is written over with the sum. shape: P, D
template <typename I>
kernel void scorer_sum(device float* e [[buffer(0)]], device const I* toks [[buffer(1)]], device const float* names [[buffer(2)]],
                       device const I* pos [[buffer(3)]], device const long* tok [[buffer(4)]], device const long* move [[buffer(5)]],
                       device const long* of [[buffer(6)]], device const float* name_gain [[buffer(7)]],
                       device const float* pos_gain [[buffer(8)]], device const float* w [[buffer(9)]],
                       device const float* b [[buffer(10)]], device float* y [[buffer(11)]], device float* st [[buffer(12)]],
                       constant uint* shape [[buffer(13)]], uint r [[thread_position_in_grid]]) {
    typedef vec<I, 4> I4;
    const uint P = shape[0], D = shape[1], n = D / 4;
    const uint t0 = uint(tok[r]), t1 = uint(tok[P + r]), t2 = uint(tok[2 * P + r]);
    device float4* p = (device float4*)(e + r * D);
    device const I4* t4 = (device const I4*)toks;
    device const float4* m4 = (device const float4*)(names + uint(move[r]) * D);
    device const I4* c4 = (device const I4*)(pos + uint(of[r]) * D);
    device const float4* mg = (device const float4*)name_gain;
    device const float4* cg = (device const float4*)pos_gain;
    device const float4* w4 = (device const float4*)w;
    device const float4* b4 = (device const float4*)b;
    device float4* q = (device float4*)(y + r * D);
    float4 s = 0;
    for (uint c = 0; c < n; c++) {
        float4 v = p[c] + m4[c] * mg[c] + float4(c4[c]) * cg[c];
        if (t0) v += float4(t4[(t0 - 1) * n + c]);
        if (t1) v += float4(t4[(t1 - 1) * n + c]);
        if (t2) v += float4(t4[(t2 - 1) * n + c]);
        p[c] = v;
        s += v;
    }
    const float m = (s.x + s.y + s.z + s.w) / D;
    s = 0;
    for (uint c = 0; c < n; c++) { float4 d = p[c] - m; s += d * d; }
    const float k = 1.0f / sqrt((s.x + s.y + s.z + s.w) / D + EPS);
    for (uint c = 0; c < n; c++) q[c] = (p[c] - m) * k * w4[c] + b4[c];
    st[2 * r] = m;
    st[2 * r + 1] = k;
}

// Back from the sum's gradient g (norm_bw makes it): to the rows that were read, and the gains' gradients added up by LANES rows, as
// norm_bw does: out [group, 2, D], the names' gain, then the summary's
template <typename I>
kernel void scorer_sum_bw(device const float* g [[buffer(0)]], device const float* names [[buffer(1)]],
                          device const I* pos [[buffer(2)]], device const long* tok [[buffer(3)]],
                          device const long* move [[buffer(4)]], device const long* of [[buffer(5)]],
                          device const float* name_gain [[buffer(6)]], device const float* pos_gain [[buffer(7)]],
                          device atomic_float* gt [[buffer(8)]], device atomic_float* gm [[buffer(9)]],
                          device atomic_float* gc [[buffer(10)]], device float4* out [[buffer(11)]],
                          constant uint* shape [[buffer(12)]], uint r [[thread_position_in_grid]],
                          uint at [[threadgroup_position_in_grid]], uint lane [[thread_index_in_threadgroup]]) {
    typedef vec<I, 4> I4;
    const uint P = shape[0], D = shape[1], n = D / 4;
    const uint t0 = uint(tok[r]), t1 = uint(tok[P + r]), t2 = uint(tok[2 * P + r]), i = uint(move[r]) * D, j = uint(of[r]) * D;
    device const float4* g4 = (device const float4*)(g + r * D);
    device const float4* m4 = (device const float4*)(names + i);
    device const I4* c4 = (device const I4*)(pos + j);
    device const float4* mg = (device const float4*)name_gain;
    device const float4* cg = (device const float4*)pos_gain;
    for (uint c = 0; c < n; c++) {
        const float4 e = g4[c], em = e * mg[c], ec = e * cg[c];
        const float4 a = simd_sum(e * m4[c]), b = simd_sum(e * float4(c4[c]));
        if (lane == 0) {
            out[2 * at * n + c] = a;
            out[(2 * at + 1) * n + c] = b;
        }
        for (uint q = 0; q < 4; q++) {
            const uint o = 4 * c + q;
            if (t0) atomic_fetch_add_explicit(gt + (t0 - 1) * D + o, e[q], memory_order_relaxed);
            if (t1) atomic_fetch_add_explicit(gt + (t1 - 1) * D + o, e[q], memory_order_relaxed);
            if (t2) atomic_fetch_add_explicit(gt + (t2 - 1) * D + o, e[q], memory_order_relaxed);
            atomic_fetch_add_explicit(gm + i + o, em[q], memory_order_relaxed);
            atomic_fetch_add_explicit(gc + j + o, ec[q], memory_order_relaxed);
        }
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
_WMAX = 33                       # the widest option vector pairs() takes, its score included
PARTS, MANY = 32, 8192          # linear: the parts its weights' gradient is added up in, and from how many rows on
TOKENS, HEAD = 20, 32           # attention: the trunk's tokens (12 Pokémon, field, 7 facts) and numbers per head
_NAME = {torch.float32: "float", torch.float16: "half"}


def _instances() -> str:
    """Metal wants every use of a template named."""
    def line(k, *t):
        use = f"{k}<{', '.join(t)}>"
        return f'template [[host_name("{"_".join((k, *t))}")]] [[kernel]] decltype({use}) {use};'

    types = tuple(_NAME.values())
    return "\n".join([line(k, i) for k in ("att_fw", "att_bw", "read_fw", "part_sum", "scorer_read", "scorer_sum", "scorer_sum_bw")
                      for i in types]
                     + [line(k, i, o) for k in ("norm_fw",) for i in types for o in types]
                     + [line("norm_bw", i, o, add) for i in types for o in types for add in ("false", "true")])


def source() -> str:
    head = f"#define EPS {EPS}f\n#define TOKENS {TOKENS}\n#define HEAD {HEAD}\n#define WMAX {_WMAX}\n"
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
    return _product(x, layer.weight, layer.bias)


def _product(x, w, b):
    if not (_on(x) and torch.is_grad_enabled() and MANY <= x.numel() // x.shape[-1] <= WIDE):
        return F.linear(x, w, b)
    y = x.reshape(-1, x.shape[-1])
    if torch.is_autocast_enabled(x.device.type):
        y, w, b = y.half(), w.half(), None if b is None else b.half()
    return _Linear.apply(y, w, b).view(*x.shape[:-1], -1)


def wide(layer, x):
    return wide_product(x, layer.weight, layer.bias)


def wide_product(x, w, b):
    """F.linear(x, w, b) with x [R, D] cut into parts of at most WIDE rows on the Mac's GPU. (For more than 2^15 rows torch 2.15 leaves
    Apple's matrix product for a plain loop in the backward pass, because Apple's gives wrong numbers there on an M1 or M2, and the
    forward one is slow too: 61,440 rows took 12.1 ms instead of 4.0, 40,960 wider ones 118 instead of 36.)"""
    if _on(x) and x.dim() == 2 and x.shape[0] > WIDE:
        return torch.cat([_product(p, w, b) for p in x.split(WIDE)])
    return _product(x, w, b)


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


# -------------------------------------------------------------------------------------------------- the option scorer's input
class _ScorerRead(torch.autograd.Function):
    @staticmethod
    def forward(ctx, moves, facts, desc, num, *at):
        moves, facts, desc, num, *at = (t.contiguous() for t in (moves, facts, desc, num, *at))
        (P, N), D, F_, S = num.shape, moves.shape[1], facts.shape[1], desc.shape[1]
        W = -(-(D + F_ + S + N) // 4) * 4
        shape = [D, F_, S, N, W, at[1].numel() // P]
        x = torch.empty(P, W, device=num.device)
        _run(f"scorer_read_{_NAME[desc.dtype]}", moves, facts, desc, num, *at, x, shape, threads=(W // 4, P))
        ctx.save_for_backward(*at)
        ctx.shape, ctx.tables, ctx.dtype = shape, (moves.shape, facts.shape, desc.shape), desc.dtype
        return x

    @staticmethod
    def backward(ctx, g):
        gm, gf, gd = (torch.zeros(s, device=g.device) for s in ctx.tables)
        _run("scorer_read_bw", g.contiguous(), gm, gf, gd, *ctx.saved_tensors, ctx.shape, threads=(sum(ctx.shape[:3]), g.shape[0]))
        return gm, gf, gd.to(ctx.dtype), *[None] * 6


def scorer_read(moves, facts, desc, num, mv_at, mv, f1, f2, text):
    """The rows [P, W] of the option scorer's one matrix product, in fp32: moves[mv_at[mv]] (mv Long[P], or [P, K] for the sum of K) |
    facts[f1] + facts[f2] | desc[text] | num [P, N] | zeros up to a multiple of 4. Row 0 of moves and facts is "none"."""
    moves, facts, num = moves.float(), facts.float(), num.float()
    if _on(num) and not any(t.shape[1] % 4 for t in (moves, facts, desc)) and num.numel():
        return _ScorerRead.apply(moves, facts, desc, num, mv_at, mv, f1, f2, text)
    parts = [read_sum(moves, mv_at.index_select(0, mv.reshape(-1)).view(mv.shape[0], -1).t()), read_sum(facts, torch.stack([f1, f2])),
             read_sum(desc, text.unsqueeze(0), none=False), num]
    return F.pad(torch.cat(parts, dim=1), (0, -sum(t.shape[1] for t in parts) % 4))


class _ScorerSum(torch.autograd.Function):
    @staticmethod
    def forward(ctx, e, toks, names, pos, name_gain, pos_gain, w, b, *at):
        toks, names, pos, *at = (t.contiguous() for t in (toks, names, pos, *at))
        y, st = torch.empty_like(e), torch.empty(e.shape[0], 2, device=e.device)
        _run(f"scorer_sum_{_NAME[toks.dtype]}", e, toks, names, pos, *at, name_gain, pos_gain, w, b, y, st, list(e.shape),
             threads=e.shape[0])
        ctx.save_for_backward(e, st, w, names, pos, name_gain, pos_gain, *at)
        ctx.toks = toks.shape
        return y

    @staticmethod
    def backward(ctx, g):
        e, st, w, names, pos, name_gain, pos_gain, *at = ctx.saved_tensors
        g = g.contiguous()
        R, D = e.shape
        P = -(-R // LANES)
        ge, part, wb, gains = torch.empty_like(e), e.new_empty(P, 2, D), e.new_empty(2, D), e.new_empty(2, D)
        _run("norm_bw_float_float_false", g, e, w, st, ge, part, D, e, threads=R, group=LANES)
        _run("part_sum_float", part, wb, P, 2 * D, threads=D // 2)
        gt, gm, gc = (torch.zeros(s, device=e.device) for s in (ctx.toks, names.shape, pos.shape))
        part = torch.empty_like(part)
        _run(f"scorer_sum_bw_{_NAME[pos.dtype]}", ge, names, pos, *at, name_gain, pos_gain, gt, gm, gc, part, [R, D], threads=R,
             group=LANES)
        _run("part_sum_float", part, gains, P, 2 * D, threads=D // 2)
        return ge, gt.to(pos.dtype), gm, gc.to(pos.dtype), *gains.unbind(0), *wb.unbind(0), None, None, None


def scorer_sum(e, toks, names, pos, name_gain, pos_gain, w, b, tok, move, of):
    """Layer norm (w, b) of e [P, D] + toks' rows tok Long[3, P] (1 + the row; 0: none) + (names * name_gain)[move] +
    (pos * pos_gain)[of], in fp32. e must be a product nothing else reads: the kernel writes the sum over it."""
    if _on(e) and e.shape[1] % 4 == 0 and e.numel():
        return _ScorerSum.apply(e, toks, names, pos.to(toks.dtype), name_gain, pos_gain, w, b, tok, move, of)
    e = (e + read_sum(torch.cat([toks.new_zeros(1, toks.shape[1]), toks]), tok)
         + read_sum(names * name_gain, move.unsqueeze(0), none=False) + (pos * pos_gain).index_select(0, of))
    return norm(e, w, b)


__all__ = ["norm", "norm_and", "linear", "attention", "read_sum", "pairs", "wide", "wide_product", "scorer_read", "scorer_sum", "WIDE",
           "source"]
