//! The arithmetic: matrix products (Apple's matrix unit through Accelerate; plain loops elsewhere, for tests), layer norm, GELU,
//! softmax. Everything is fp32 and row-major.

/// a * b + c, in one instruction where the processor has it.
#[inline(always)]
fn fma(a: f32, b: f32, c: f32) -> f32 {
    if cfg!(target_arch = "aarch64") { a.mul_add(b, c) } else { a * b + c }
}

#[cfg(target_os = "macos")]
#[link(name = "Accelerate", kind = "framework")]
extern "C" {
    #[allow(clippy::too_many_arguments)]
    fn cblas_sgemm(order: i32, ta: i32, tb: i32, m: i32, n: i32, k: i32, alpha: f32, a: *const f32, lda: i32, b: *const f32,
                   ldb: i32, beta: f32, c: *mut f32, ldc: i32);
}

/// c[m, n] = a[m, k] @ b[k, n], on top of what c holds when `add`
pub fn gemm(m: usize, k: usize, n: usize, a: &[f32], b: &[f32], c: &mut [f32], add: bool) {
    assert!(a.len() >= m * k && b.len() >= k * n && c.len() >= m * n);
    if m == 0 {
        return;
    }
    #[cfg(target_os = "macos")]
    // SAFETY: the three lengths are checked above, and cblas_sgemm touches no more than m x k, k x n and m x n numbers.
    unsafe {
        cblas_sgemm(101, 111, 111, m as i32, n as i32, k as i32, 1.0, a.as_ptr(), k as i32, b.as_ptr(), n as i32, add as i32 as f32,
                    c.as_mut_ptr(), n as i32);
    }
    #[cfg(not(target_os = "macos"))]
    for (ra, rc) in a.chunks_exact(k).zip(c.chunks_exact_mut(n)).take(m) {
        if !add {
            rc.fill(0.0);
        }
        for (&x, rb) in ra.iter().zip(b.chunks_exact(n)) {
            if x != 0.0 {
                add_scaled(rc, rb, x);
            }
        }
    }
}

/// y += x
#[inline]
pub fn add(y: &mut [f32], x: &[f32]) {
    for (y, x) in y.iter_mut().zip(x) {
        *y += x;
    }
}

/// y += all the rows, 32 numbers at a time: y goes through memory once
#[inline]
pub fn add_all(y: &mut [f32], rows: &[&[f32]]) {
    assert!(y.len() % 32 == 0 && rows.iter().all(|r| r.len() == y.len()));
    for (i, y) in y.chunks_exact_mut(32).enumerate() {
        let mut s: [f32; 32] = (&*y).try_into().unwrap();
        for r in rows {
            // SAFETY: every row is as long as y.
            let r = unsafe { r.get_unchecked(i * 32..i * 32 + 32) };
            for j in 0..32 {
                s[j] += r[j];
            }
        }
        y.copy_from_slice(&s);
    }
}

/// y += x * s
#[inline]
pub fn add_scaled(y: &mut [f32], x: &[f32], s: f32) {
    for (y, x) in y.iter_mut().zip(x) {
        *y = fma(*x, s, *y);
    }
}

/// y += x * g, number by number
#[inline]
pub fn add_product(y: &mut [f32], x: &[f32], g: &[f32]) {
    for ((y, x), g) in y.iter_mut().zip(x).zip(g) {
        *y = fma(*x, *g, *y);
    }
}

#[inline]
pub fn dot(x: &[f32], y: &[f32]) -> f32 {
    x.iter().zip(y).map(|(a, b)| a * b).sum()
}

const LANES: usize = 32;

#[inline(always)]
fn sum(acc: &[f32; LANES]) -> f32 {
    let mut four = [0f32; 4];
    for a in acc.chunks_exact(4) {
        add(&mut four, a);
    }
    (four[0] + four[1]) + (four[2] + four[3])
}

/// (mean, 1 / sqrt(variance + 1e-5)) of a row whose i-th number is at(i)
#[inline(always)]
fn stats(d: usize, at: impl Fn(usize) -> f32) -> (f32, f32) {
    assert!(d % LANES == 0);
    let (mut one, mut two) = ([0f32; LANES], [0f32; LANES]);
    for i in 0..d / LANES {
        for j in 0..LANES {
            let x = at(i * LANES + j);
            one[j] += x;
            two[j] = fma(x, x, two[j]);
        }
    }
    let mean = sum(&one) / d as f32;
    (mean, 1.0 / (sum(&two) / d as f32 - mean * mean + 1e-5).sqrt())
}

/// torch's LayerNorm (eps 1e-5) of every row of x[.., w.len()] + shift into y
pub fn layer_norm(x: &[f32], shift: &[f32], y: &mut [f32], w: &[f32], b: &[f32]) {
    let d = w.len();
    let (shift, b) = (&shift[..d], &b[..d]);
    for (x, y) in x.chunks_exact(d).zip(y.chunks_exact_mut(d)) {
        let (mean, s) = stats(d, |i| x[i] + shift[i]);
        for i in 0..d {
            y[i] = fma((x[i] + shift[i] - mean) * s, w[i], b[i]);
        }
    }
}

pub fn layer_norm_in_place(x: &mut [f32], w: &[f32], b: &[f32]) {
    let d = w.len();
    for x in x.chunks_exact_mut(d) {
        let (mean, s) = stats(d, |i| x[i]);
        for ((x, w), b) in x.iter_mut().zip(w).zip(b) {
            *x = fma((*x - mean) * s, *w, *b);
        }
    }
}

/// x * Phi(x), torch's exact GELU. erf by Abramowitz and Stegun 7.1.28 (error at most 3e-7).
#[inline(always)]
fn gelu1(x: f32) -> f32 {
    let z = x.abs() * std::f32::consts::FRAC_1_SQRT_2;
    let p = fma(fma(fma(fma(fma(fma(0.000_043_063_8, z, 0.000_276_567_2), z, 0.000_152_014_3), z, 0.009_270_527_2), z,
                        0.042_282_012_3), z, 0.070_523_078_4), z, 1.0);
    let p2 = p * p;
    let p4 = p2 * p2;
    let p8 = p4 * p4;
    let tail = 0.5 * x.abs() / (p8 * p8);        // |x| * (1 - Phi(|x|))
    x.max(0.0) - tail
}

/// gelu(x + b), row by row
pub fn gelu(x: &mut [f32], b: &[f32]) {
    for x in x.chunks_exact_mut(b.len()) {
        for (x, b) in x.iter_mut().zip(b) {
            *x = gelu1(*x + b);
        }
    }
}

/// exp(x) for x <= 0 (0 below -87)
#[inline(always)]
fn exp1(x: f32) -> f32 {
    let x = x.max(-87.0);
    let k = fma(x, std::f32::consts::LOG2_E, 12_582_912.0);         // 1.5 * 2^23: the rounded power sits in the low bits
    let n = k - 12_582_912.0;
    let r = fma(n, -1.428_606_8e-6, fma(n, -0.693_145_75, x));
    let p = fma(fma(fma(fma(fma(1.388_889e-3, r, 8.333_333e-3), r, 4.166_666_6e-2), r, 0.166_666_67), r, 0.5), r, 1.0);
    let p = fma(p, r, 1.0);
    f32::from_bits((p.to_bits() as i32).wrapping_add((k.to_bits() as i32) << 23) as u32)
}

/// softmax(x * scale), in place
#[inline]
pub fn softmax<const N: usize>(x: &mut [f32; N], scale: f32) {
    let mut top = [f32::NEG_INFINITY; 4];
    for x in x.chunks(4) {
        for (t, x) in top.iter_mut().zip(x) {
            *t = if *x > *t { *x } else { *t };
        }
    }
    let top = top.iter().fold(f32::NEG_INFINITY, |a, b| if *b > a { *b } else { a });
    let mut all = [0f32; 4];
    for x in x.chunks_mut(4) {
        for (x, all) in x.iter_mut().zip(&mut all) {
            *x = exp1((*x - top) * scale);
            *all += *x;
        }
    }
    let s = 1.0 / ((all[0] + all[1]) + (all[2] + all[3]));
    for x in x.iter_mut() {
        *x *= s;
    }
}

/// 30 * tanh(x / 30), net.soft_cap
#[inline]
pub fn soft_cap(x: f32) -> f32 {
    30.0 * (x / 30.0).tanh()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn gelu_and_exp_are_close() {
        for i in -8000..8000i32 {
            let x = i as f32 / 1000.0;
            // Phi by its own series and continued fraction would be another program: the reference is torch, in the Python tests
            assert!((gelu1(x) - x.max(0.0)).abs() < 0.171);
            let y = -(i.abs() as f32) / 100.0;
            assert!((exp1(y) as f64 - (y as f64).exp()).abs() <= 3e-7 * (y as f64).exp().max(1e-30), "{y}");
        }
    }
}
