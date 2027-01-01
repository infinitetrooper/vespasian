// The transformer's layers, and the feed-forwards around them, in half precision, for one core of an Apple M1: the matrix products
// on its matrix unit, the rest on the ordinary vector unit. model.rs calls half_layers and half_mlp; what is left of the model stays
// in full precision.
//
// Token rows lie on their side: x[feature][token], so that 32 tokens of a feature are read at once. PLACES positions go through all
// layers together (they stay in the cache). A row is STRIDE long: reads and writes of 32 tokens may run past the last one.
// A product's bias is one more input row, of ones.
//
// The matrix unit's instructions are Apple's own and undocumented (github.com/corsix/amx describes them); M4 and later do not have
// them. Everywhere but on a Mac a plain-C stand-in does what they do, for the tests.
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

enum { D = 224, TOK = 20, HEADS = 7, HD = 32, PLACES = 16, STRIDE = PLACES * TOK + 32, WIDE = 4 * D, SOME = PLACES * TOK };
typedef _Float16 half;
typedef half h8 __attribute__((vector_size(16), aligned(2)));
typedef short s8 __attribute__((vector_size(16), aligned(2)));
typedef float f4 __attribute__((vector_size(16)));
typedef float f8 __attribute__((vector_size(32)));
typedef float u8 __attribute__((vector_size(32), aligned(4)));

#if defined(__APPLE__) && defined(__aarch64__)
#define OP(op, gpr) __asm__ volatile(".word (0x201000 + (" #op " << 5) + 0%0 - ((0%0 >> 4) * 6))" : : "r"((uint64_t)(gpr)) : "memory")
#define SET() __asm__ volatile("nop\nnop\nnop\n.word (0x201000 + (17 << 5) + 0)" : : : "memory")
#define CLR() __asm__ volatile("nop\nnop\nnop\n.word (0x201000 + (17 << 5) + 1)" : : : "memory")
#else
static _Thread_local struct { half x[8][32], y[8][32], z[64][32]; } U;
static void unit(int op, uint64_t g) {
    char *p = (char *)(uintptr_t)(g & 0xFFFFFFFFFFFFull);
    int r = (int)(g >> 56 & 63), pair = (int)(g >> 62 & 1);
    if (pair && (uintptr_t)p % 128) abort();
    if (op == 0) memcpy(U.x[r & 7], p, 64 << pair);
    else if (op == 1) memcpy(U.y[r & 7], p, 64 << pair);
    else if (op == 5) memcpy(p, U.z[r], 64);
    else {
        half x[32], y[32];
        memcpy(y, (char *)U.y + (g & 511), 64);
        memcpy(x, (char *)U.x + (g >> 10 & 511), 64);
        for (int j = 0; j < 32; j++) {
            half *z = U.z[(g >> 20 & 1) + 2 * j];
            for (int i = 0; i < 32; i++) z[i] = (half)((g >> 27 & 1 ? 0.0f : (float)z[i]) + (float)x[i] * (float)y[j]);
        }
    }
}
#define OP(op, gpr) unit(op, (uint64_t)(gpr))
#define SET()
#define CLR()
#endif
#define LDX(p) OP(0, p)
#define LDY(p) OP(1, p)
#define STZ(p, row) OP(5, (uint64_t)(p) | (uint64_t)(row) << 56)
#define FMA(gpr) OP(15, gpr)           // z[2j + tile][i] += x[i] * y[j]
#define PAIR (1ull << 62)              // two registers' worth
#define FRESH (1ull << 27)             // forget what z holds
#define TILE (1ull << 20)              // the second of z's two tiles
#define Y1 64ull                       // y from its second register
#define X1 (64ull << 10)
#define R1 (1ull << 56)                // load into the second register

typedef struct { half *w; int k, f; } Product;             // panels of 64 features: [k + 1][64], the bias last
typedef struct { half w[D], b[D]; } Norm;
typedef struct { Norm ln1, ln2; Product q, k, v, proj, ff1, ff2; } Layer;
typedef struct { int layers; Layer *l; Norm last; } Half;
typedef struct { int d, before, after; Norm first, ln, out; Product fc1, fc2; } Mlp;      // d -> 2d -> d, with a norm before or after it

static void *room(size_t n) {
    void *p;
    if (posix_memalign(&p, 16384, n)) abort();
    memset(p, 0, n);
    return p;
}

// ---------------------------------------------------------------- products
// out[f][t] = sum_k w[k][f] x[k][t] + bias
static void product(const Product *m, int T, const half *x, half *out) {
    const int K = m->k, F = m->f;                           // (kept in registers: the unit's instructions make the compiler read m again)
    const half *W = m->w;
    for (int f = 0; f < F; f += 64) {
        const half *w = W + (size_t)f * (K + 1);
        int two = F - f > 32;
        if (!two) {                                         // a lone panel of 32: two runs of tokens at once, one in each tile
            for (int t = 0; t < T; t += 64) {
                int both = t + 32 < T;
                half *o = out + (size_t)f * STRIDE + t;
                uint64_t fresh = FRESH;
                for (int k = 0; k <= K; k++) {
                    LDX(x + (size_t)k * STRIDE + t);
                    if (both) LDX((uint64_t)(x + (size_t)k * STRIDE + t + 32) | R1);
                    LDY(w + (size_t)k * 64);
                    FMA(fresh);
                    if (both) FMA(fresh | TILE | X1);
                    fresh = 0;
                }
                for (int j = 0; j < 32; j++) {
                    STZ(o + j * STRIDE, 2 * j);
                    if (both) STZ(o + j * STRIDE + 32, 2 * j + 1);
                }
            }
            continue;
        }
        for (int t = 0; t < T; t += 32) {
            half *o = out + (size_t)f * STRIDE + t;
            uint64_t fresh = FRESH;
            for (int k = 0; k <= K; k++) {
                LDX(x + (size_t)k * STRIDE + t);
                LDY((uint64_t)(w + (size_t)k * 64) | PAIR);
                FMA(fresh);
                if (two) FMA(fresh | TILE | Y1);
                fresh = 0;
            }
            for (int j = 0; j < 32; j++) {
                STZ(o + j * STRIDE, 2 * j);
                if (two) STZ(o + (32 + j) * STRIDE, 2 * j + 1);
            }
        }
    }
}

// the same, upright: out[t][f], rows of 256
static void upright(const Product *m, int T, const half *x, half *out) {
    const int K = m->k, F = m->f;                           // (kept in registers: the unit's instructions make the compiler read m again)
    const half *W = m->w;
    for (int f = 0; f < F; f += 64) {
        const half *w = W + (size_t)f * (K + 1);
        int two = F - f > 32;
        if (!two) {
            for (int t = 0; t < T; t += 64) {
                int both = t + 32 < T;
                uint64_t fresh = FRESH;
                for (int k = 0; k <= K; k++) {
                    LDY(x + (size_t)k * STRIDE + t);
                    if (both) LDY((uint64_t)(x + (size_t)k * STRIDE + t + 32) | R1);
                    LDX(w + (size_t)k * 64);
                    FMA(fresh);
                    if (both) FMA(fresh | TILE | Y1);
                    fresh = 0;
                }
                for (int j = 0; j < 32; j++) {
                    STZ(out + (size_t)(t + j) * 256 + f, 2 * j);
                    if (both) STZ(out + (size_t)(t + 32 + j) * 256 + f, 2 * j + 1);
                }
            }
            continue;
        }
        for (int t = 0; t < T; t += 32) {
            uint64_t fresh = FRESH;
            for (int k = 0; k <= K; k++) {
                LDY(x + (size_t)k * STRIDE + t);
                LDX((uint64_t)(w + (size_t)k * 64) | PAIR);
                FMA(fresh);
                if (two) FMA(fresh | TILE | X1);
                fresh = 0;
            }
            for (int j = 0; j < 32; j++) {
                STZ(out + (size_t)(t + j) * 256 + f, 2 * j);
                if (two) STZ(out + (size_t)(t + j) * 256 + f + 32, 2 * j + 1);
            }
        }
    }
}

// ---------------------------------------------------------------- number by number
#if defined(__aarch64__)
#include <arm_neon.h>
#define WIDE_FMA(lo, hi, a, b) (lo = (f4)vfmlalq_low_f16((float32x4_t)lo, (float16x8_t)a, (float16x8_t)b), \
                                hi = (f4)vfmlalq_high_f16((float32x4_t)hi, (float16x8_t)a, (float16x8_t)b))
#else
static inline f8 wide(h8 x) { return __builtin_convertvector(x, f8); }
#define WIDE_FMA(lo, hi, a, b) do { f8 p_ = wide(a) * wide(b); lo += __builtin_shufflevector(p_, p_, 0, 1, 2, 3); \
                                    hi += __builtin_shufflevector(p_, p_, 4, 5, 6, 7); } while (0)
#endif
static inline h8 all(float x) { half v = (half)x; return (h8){v, v, v, v, v, v, v, v}; }
static inline h8 bigger(h8 a, h8 b) { return __builtin_elementwise_max(a, b); }
static inline h8 smaller(h8 a, h8 b) { return __builtin_elementwise_min(a, b); }

// layer norm of every token (a column of `width` features) of x into y
static void norm(const Norm *n, int width, int T, const half *x, half *y) {
    for (int t = 0; t < T; t += 32) {
        f4 one[8] = {0}, two[8] = {0};
        h8 ones = all(1), mean[4], s[4];
        for (int d = 0; d < width; d++) {
            const h8 *r = (const h8 *)(x + (size_t)d * STRIDE + t);
            for (int i = 0; i < 4; i++) {
                h8 v = r[i];
                WIDE_FMA(one[2 * i], one[2 * i + 1], v, ones);
                WIDE_FMA(two[2 * i], two[2 * i + 1], v, v);
            }
        }
        for (int i = 0; i < 4; i++) {
            half m[8], q[8];
            for (int j = 0; j < 8; j++) {
                float a = one[2 * i + j / 4][j % 4] / width, b = two[2 * i + j / 4][j % 4] / width;
                m[j] = (half)a;
                q[j] = (half)(1.0f / __builtin_sqrtf(b - a * a + 1e-5f));
            }
            memcpy(&mean[i], m, 16);
            memcpy(&s[i], q, 16);
        }
        for (int d = 0; d < width; d++) {
            const h8 *r = (const h8 *)(x + (size_t)d * STRIDE + t);
            h8 *o = (h8 *)(y + (size_t)d * STRIDE + t);
            h8 w = all(n->w[d]), b = all(n->b[d]);
            for (int i = 0; i < 4; i++) o[i] = (r[i] - mean[i]) * (s[i] * w) + b;
        }
    }
}

// z += x (after the product and not inside it: each of its many sums would be rounded to what z holds)
static void join(int width, int T, const half *x, half *z) {
    for (int d = 0; d < width; d++)
        for (int t = 0; t < T; t += 8) *(h8 *)(z + (size_t)d * STRIDE + t) += *(const h8 *)(x + (size_t)d * STRIDE + t);
}

// x Phi(x) = max(x, 0) - |x| (1 - Phi(|x|)), the last part by a polynomial on [0, 4] (error at most 3e-5 before rounding)
static void gelu(int rows, int T, half *x) {
    static const float C[] = {0.02532f, 0.0189314f, -0.141558f, 0.0221062f, 0.286384f, -0.30425f, 0.0004054f, 0.217846f, -0.170488f, 0.0454652f};
    enum { N = sizeof C / sizeof *C };
    h8 c[N];
    for (int i = 0; i < N; i++) c[i] = all(C[i]);
    h8 zero = all(0), four = all(4), unit = all(1), by = all(0.5f);
    for (int f = 0; f < rows; f++) {
        h8 *r = (h8 *)(x + (size_t)f * STRIDE);
        for (int i = 0; i < T / 8; i++) {
            h8 v = r[i], u = smaller(__builtin_elementwise_abs(v), four) * by - unit, p = c[0];
            for (int j = 1; j < N; j++) p = p * u + c[j];
            r[i] = bigger(v, zero) - p;
        }
    }
}

// e^x for x <= 0, 0 below -9.7
static inline h8 fall(h8 x) {
    h8 low = all(-9.7f), v = bigger(x, low);
    s8 n = __builtin_convertvector(v * all(1.442695f) - all(0.5f), s8);
    h8 k = __builtin_convertvector(n, h8);
    h8 r = (v - k * all(0.69287109375f)) - k * all(0.00027609f);
    h8 p = (((all(1 / 24.0f) * r + all(1 / 6.0f)) * r + all(0.5f)) * r + all(1)) * r + all(1);
    return (h8)(((s8)p + (n << 10)) & (s8)(x > low));
}

// s[a][q]: position by position, softmax over the 20 tokens a that q looks at
static void shares(half s[TOK][32]) {
    for (int i = 0; i < 3; i++) {
        h8 top = *(h8 *)&s[0][8 * i], sum = all(0);
        for (int a = 1; a < TOK; a++) top = bigger(top, *(h8 *)&s[a][8 * i]);
        for (int a = 0; a < TOK; a++) {
            h8 *p = (h8 *)&s[a][8 * i];
            *p = fall(*p - top);
            sum += *p;
        }
        h8 by = all(1) / sum;
        for (int a = 0; a < TOK; a++) *(h8 *)&s[a][8 * i] *= by;
    }
}

// one head: q and k on their side, v upright; out on its side
static void attend(int n, const half *q, const half *k, const half *v, half *out, half s[PLACES][TOK][32]) {
    for (int p = 0; p < n; p += 2) {
        uint64_t fresh = FRESH;
        for (int d = 0; d < HD; d++) {
            const half *x = q + d * STRIDE + p * TOK, *y = k + d * STRIDE + p * TOK;
            LDX(x);
            LDY(y);
            LDX((uint64_t)(x + TOK) | R1);
            LDY((uint64_t)(y + TOK) | R1);
            FMA(fresh);
            FMA(fresh | TILE | X1 | Y1);
            fresh = 0;
        }
        for (int a = 0; a < TOK; a++) {
            STZ(s[p][a], 2 * a);
            STZ(s[p + 1][a], 2 * a + 1);
        }
    }
    for (int p = 0; p < n; p++) shares(s[p]);
    for (int p = 0; p < n; p += 2) {
        uint64_t fresh = FRESH;
        for (int a = 0; a < TOK; a++) {
            LDX((uint64_t)s[p][a]);
            LDY(v + (p * TOK + a) * 256);
            LDX((uint64_t)s[p + 1][a] | R1);
            LDY((uint64_t)(v + ((p + 1) * TOK + a) * 256) | R1);
            FMA(fresh);
            FMA(fresh | TILE | X1 | Y1);
            fresh = 0;
        }
        for (int d = 0; d < HD; d++) {                      // (the first writes over the second's place, which then puts its own there)
            STZ(out + d * STRIDE + p * TOK, 2 * d);
            STZ(out + d * STRIDE + (p + 1) * TOK, 2 * d + 1);
        }
    }
}

// ---------------------------------------------------------------- in and out
static inline void turn(h8 r[8]) {                          // 8 rows of 8, transposed
    h8 a[8], b[8];
    for (int i = 0; i < 4; i++) {
        a[2 * i] = __builtin_shufflevector(r[i], r[i + 4], 0, 8, 1, 9, 2, 10, 3, 11);
        a[2 * i + 1] = __builtin_shufflevector(r[i], r[i + 4], 4, 12, 5, 13, 6, 14, 7, 15);
    }
    for (int i = 0; i < 4; i++) {
        b[2 * i] = __builtin_shufflevector(a[i], a[i + 4], 0, 8, 1, 9, 2, 10, 3, 11);
        b[2 * i + 1] = __builtin_shufflevector(a[i], a[i + 4], 4, 12, 5, 13, 6, 14, 7, 15);
    }
    for (int i = 0; i < 4; i++) {
        r[2 * i] = __builtin_shufflevector(b[i], b[i + 4], 0, 8, 1, 9, 2, 10, 3, 11);
        r[2 * i + 1] = __builtin_shufflevector(b[i], b[i + 4], 4, 12, 5, 13, 6, 14, 7, 15);
    }
}

// x [rows][width] in full precision -> z on its side
static void enter(int width, int rows, const float *x, half *z) {
    int t = 0;
    for (; t + 8 <= rows; t += 8)
        for (int d = 0; d < width; d += 8) {
            h8 r[8];
            for (int i = 0; i < 8; i++) r[i] = __builtin_convertvector(*(const u8 *)(x + (size_t)(t + i) * width + d), h8);
            turn(r);
            for (int i = 0; i < 8; i++) *(h8 *)(z + (size_t)(d + i) * STRIDE + t) = r[i];
        }
    for (; t < rows; t++)
        for (int d = 0; d < width; d++) z[(size_t)d * STRIDE + t] = (half)x[(size_t)t * width + d];
}

// and back
static void leave(int width, int rows, const half *z, float *x) {
    int t = 0;
    for (; t + 8 <= rows; t += 8)
        for (int d = 0; d < width; d += 8) {
            h8 r[8];
            for (int i = 0; i < 8; i++) r[i] = *(const h8 *)(z + (size_t)(d + i) * STRIDE + t);
            turn(r);
            for (int i = 0; i < 8; i++) *(u8 *)(x + (size_t)(t + i) * width + d) = __builtin_convertvector(r[i], u8);
        }
    for (; t < rows; t++)
        for (int d = 0; d < width; d++) x[(size_t)t * width + d] = (float)z[(size_t)d * STRIDE + t];
}

// ---------------------------------------------------------------- weights
static const float *read_norm(Norm *n, int width, const float *x) {
    for (int i = 0; i < width; i++) n->w[i] = (half)x[i], n->b[i] = (half)x[width + i];
    return x + 2 * width;
}
// w [k][f of `all`], b [all]: the f columns from `from`, times `by`
static Product pack(const float *w, const float *b, int k, int whole, int from, int f, float by) {
    Product m = {room(2ul * (k + 1) * ((f + 63) / 64 * 64)), k, f};
    for (int i = 0; i <= k; i++)
        for (int j = 0; j < f; j++)
            m.w[(size_t)(j / 64 * 64) * (k + 1) + i * 64 + j % 64] = (half)(by * (i < k ? w[(size_t)i * whole + from + j] : b[from + j]));
    return m;
}

// x: for each layer ln1 (w, b), qkv (w [in][out], b), proj, ln2, ff1, ff2; then the norm after them
void *half_new(const float *x, int layers) {
    Half *h = malloc(sizeof *h);
    h->layers = layers;
    h->l = room(layers * sizeof(Layer));
    for (Layer *l = h->l; l < h->l + layers; l++) {
        x = read_norm(&l->ln1, D, x);
        const float *b = x + 3 * D * D;
        l->q = pack(x, b, D, 3 * D, 0, D, 0.17677669529663687f);                     // 1 / sqrt(32), the scores' scale
        l->k = pack(x, b, D, 3 * D, D, D, 1);
        l->v = pack(x, b, D, 3 * D, 2 * D, D, 1);
        x = b + 3 * D;
        l->proj = pack(x, x + D * D, D, D, 0, D, 1);
        x = read_norm(&l->ln2, D, x + D * D + D);
        l->ff1 = pack(x, x + D * WIDE, D, WIDE, 0, WIDE, 1);
        x += D * WIDE + WIDE;
        l->ff2 = pack(x, x + WIDE * D, WIDE, D, 0, D, 1);
        x += WIDE * D + D;
    }
    read_norm(&h->last, D, x);
    return h;
}

// x: the norm before it if there is one, ln, fc1, fc2, and the norm after it if there is one
void *half_mlp_new(const float *x, int d, int before, int after) {
    Mlp *m = room(sizeof *m);
    m->d = d, m->before = before, m->after = after;
    if (before) x = read_norm(&m->first, d, x);
    x = read_norm(&m->ln, d, x);
    m->fc1 = pack(x, x + d * 2 * d, d, 2 * d, 0, 2 * d, 1);
    x += d * 2 * d + 2 * d;
    m->fc2 = pack(x, x + 2 * d * d, 2 * d, d, 0, d, 1);
    if (after) read_norm(&m->out, d, x + 2 * d * d + d);
    return m;
}

void half_mlp_free(void *p) {
    Mlp *m = p;
    free(m->fc1.w);
    free(m->fc2.w);
    free(m);
}

void half_free(void *p) {
    Half *h = p;
    for (Layer *l = h->l; l < h->l + h->layers; l++) {
        Product *all[] = {&l->q, &l->k, &l->v, &l->proj, &l->ff1, &l->ff2};
        for (int i = 0; i < 6; i++) free(all[i]->w);
    }
    free(h->l);
    free(h);
}

// Working memory for half_layers and half_mlp: a thread's own.
typedef struct {
    half z[(D + 1) * STRIDE], a[(D + 1) * STRIDE], q[D * STRIDE], k[D * STRIDE], o[(D + 32) * STRIDE], h[(WIDE + 1) * STRIDE];
    half g[(2 * D + 1) * STRIDE], v[(SOME + 32) * 256], s[PLACES][TOK][32];
} Room;
static void ones(half *x, int row) {
    for (int t = 0; t < STRIDE; t++) x[(size_t)row * STRIDE + t] = 1;
}
void *half_room(void) {
    Room *r = room(sizeof *r);
    ones(r->a, D), ones(r->o, D), ones(r->h, WIDE);
    return r;
}
void half_room_free(void *r) { free(r); }

// z [n * TOK][D], through every layer and the norm after them, in place
void half_layers(const void *model, void *work, int n, float *z) {
    const Half *m = model;
    Room *r = work;
    for (int at = 0; at < n; at += PLACES, z += SOME * D) {
        int here = n - at < PLACES ? n - at : PLACES, rows = here * TOK, T = (rows + 31) / 32 * 32;
        enter(D, rows, z, r->z);
        SET();
        for (const Layer *l = m->l; l < m->l + m->layers; l++) {
            norm(&l->ln1, D, T, r->z, r->a);
            product(&l->q, T, r->a, r->q);
            product(&l->k, T, r->a, r->k);
            upright(&l->v, T, r->a, r->v);
            for (int i = 0; i < D; i += HD) attend(here, r->q + i * STRIDE, r->k + i * STRIDE, r->v + i, r->o + i * STRIDE, r->s);
            product(&l->proj, T, r->o, r->a);
            join(D, T, r->a, r->z);
            norm(&l->ln2, D, T, r->z, r->a);
            product(&l->ff1, T, r->a, r->h);
            gelu(WIDE, T, r->h);
            product(&l->ff2, T, r->h, r->a);
            join(D, T, r->a, r->z);
        }
        CLR();
        norm(&m->last, D, T, r->z, r->a);
        leave(D, rows, r->a, z);
    }
}

// x [rows][d] -> x + fc2(gelu(fc1(ln(x)))), with the norm before and after it, in place
void half_mlp(const void *model, void *work, int rows, float *x) {
    const Mlp *m = model;
    Room *r = work;
    int d = m->d;
    ones(r->a, d), ones(r->g, 2 * d);
    for (int at = 0; at < rows; at += SOME, x += SOME * d) {
        int here = rows - at < SOME ? rows - at : SOME, T = (here + 31) / 32 * 32;
        enter(d, here, x, r->z);
        SET();
        if (m->before) norm(&m->first, d, T, r->z, r->z);
        norm(&m->ln, d, T, r->z, r->a);
        product(&m->fc1, T, r->a, r->g);
        gelu(2 * d, T, r->g);
        product(&m->fc2, T, r->g, r->a);
        join(d, T, r->a, r->z);
        CLR();
        if (m->after) norm(&m->out, d, T, r->z, r->z);
        leave(d, here, r->z, x);
    }
}
