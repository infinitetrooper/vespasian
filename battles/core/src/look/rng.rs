//! engine/src/rng.js, draw for draw: sfc32, seeded through splitmix32.

#[derive(Clone, Debug)]
pub struct Rng {
    a: u32,
    b: u32,
    c: u32,
    d: u32,
}

impl Rng {
    pub fn new(seed: u32) -> Rng {
        let mut x = seed;
        let mut mix = || {
            x = x.wrapping_add(0x9e37_79b9);
            let mut t = x ^ (x >> 16);
            t = t.wrapping_mul(0x21f0_aaad);
            t ^= t >> 15;
            t = t.wrapping_mul(0x735a_2d97);
            t ^ (t >> 15)
        };
        let mut rng = Rng { a: mix(), b: mix(), c: mix(), d: mix() };
        for _ in 0..12 {
            rng.next();
        }
        rng
    }

    fn next(&mut self) -> u32 {
        let t = self.a.wrapping_add(self.b).wrapping_add(self.d);
        self.d = self.d.wrapping_add(1);
        self.a = self.b ^ (self.b >> 9);
        self.b = self.c.wrapping_add(self.c << 3);
        self.c = self.c.rotate_left(21).wrapping_add(t);
        t
    }

    /// From 0 to below 1.
    pub fn float(&mut self) -> f64 {
        f64::from(self.next()) / 4_294_967_296.0
    }

    /// A whole number below `n` (at least 1), each as likely.
    pub fn below(&mut self, n: usize) -> usize {
        let n = n as u64;
        let limit = (1 << 32) - (1 << 32) % n;
        loop {
            let x = u64::from(self.next());
            if x < limit {
                return (x % n) as usize;
            }
        }
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn as_in_javascript() {
        let mut rng = super::Rng::new(7);
        let got: Vec<usize> = [10, 3, 1000, 1, 90].map(|n| rng.below(n)).into();
        assert_eq!(got, EXPECTED);
    }
    /// node -e "const {Rng} = require('./engine/src/rng'); const r = new Rng(7); console.log([10, 3, 1000, 1, 90].map(n => r.int(n)))"
    const EXPECTED: [usize; 5] = [9, 1, 75, 0, 4];
}
