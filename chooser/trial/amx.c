// Half-precision matrix products on the M1's matrix unit, tokens lying side by side: out[F][T] = sum_k W[k][F] * Z[k][T].
// cc -O3 -mcpu=apple-m1 amx.c -o amx && ./amx     (a few seconds; writes nothing)
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#define OP(op, gpr) __asm__ volatile(".word (0x201000 + (" #op " << 5) + 0%0 - ((0%0 >> 4) * 6))" : : "r"((uint64_t)(gpr)) : "memory")
#define LDX(x) OP(0, x)
#define LDY(x) OP(1, x)
#define STZ(x) OP(5, x)
#define FMA32(x) OP(12, x)
#define FMA16(x) OP(15, x)
#define SET() __asm__ volatile("nop\nnop\nnop\n.word (0x201000 + (17 << 5) + 0)" : : : "memory")
#define CLR() __asm__ volatile("nop\nnop\nnop\n.word (0x201000 + (17 << 5) + 1)" : : : "memory")
#define PAIR (1ull << 62)
#define FRESH (1ull << 27)
typedef __fp16 half;
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + 1e-9 * t.tv_nsec; }
static void *room(size_t n) { void *p; if (posix_memalign(&p, 16384, n)) abort(); return p; }

// w: panels of 64 features, each [K][64]
static void half_product(int K, int F, int T, const half *w, const half *z, half *out) {
    for (int f = 0; f < F; f += 64) {
        const half *wp = w + (size_t)f * K;
        int one = F - f < 64;                       // (224 = 3 x 64 + 32: the last panel's second half is not stored)
        for (int t = 0; t < T; t += 32) {
            for (int k = 0; k < K; k++) {
                uint64_t fresh = k ? 0 : FRESH;
                LDX((uint64_t)(z + (size_t)k * T + t));
                LDY((uint64_t)(wp + (size_t)k * 64) | PAIR);
                FMA16(fresh);
                if (!one) FMA16(fresh | (1ull << 20) | 64);
            }
            for (int j = 0; j < 32; j++) {
                STZ((uint64_t)(out + (size_t)(f + j) * T + t) | ((uint64_t)(2 * j) << 56));
                if (!one) STZ((uint64_t)(out + (size_t)(f + 32 + j) * T + t) | ((uint64_t)(2 * j + 1) << 56));
            }
        }
    }
}
int main(void) {
    int shape[4][2] = {{224, 672}, {224, 224}, {224, 896}, {896, 224}}, tokens[3] = {160, 320, 640};
    for (int s = 0; s < 4; s++) for (int i = 0; i < 3; i++) {
        int K = shape[s][0], F = shape[s][1], T = tokens[i], P = (F + 63) / 64 * 64;
        half *w = room(2ul * K * P), *z = room(2ul * K * T), *out = room(2ul * P * T);
        float *W = room(4ul * K * P);
        for (int k = 0; k < K; k++) for (int f = 0; f < P; f++) {
            W[k * P + f] = (half)((rand() % 2001 - 1000) / 5000.0f);
            w[(size_t)(f / 64 * 64) * K + k * 64 + f % 64] = W[k * P + f];
        }
        for (int j = 0; j < K * T; j++) z[j] = (rand() % 2001 - 1000) / 1000.0f;
        SET(); half_product(K, F, T, w, z, out); CLR();
        double worst = 0, big = 0;
        for (int f = 0; f < F; f += 7) for (int t = 0; t < T; t += 3) {
            double x = 0;
            for (int k = 0; k < K; k++) x += (double)W[k * P + f] * z[k * T + t];
            double d = x - out[f * T + t]; if (d < 0) d = -d; if (d > worst) worst = d; if (x > big) big = x;
        }
        double t0 = now(); int n = 0;
        while (now() - t0 < 0.3) { SET(); for (int r = 0; r < 5; r++) half_product(K, F, T, w, z, out); CLR(); n += 5; }
        printf("half precision %dx%d, %d tokens: %.0f GFLOPS, worst error %.4f of up to %.1f\n", K, F, T, 2e-9 * K * F * T * n / (now() - t0), worst, big);
        free(w); free(z); free(out); free(W);
    }
}
