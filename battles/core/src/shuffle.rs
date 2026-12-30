//! The order a game's teams and their moves are in, drawn from the game's seed: engine/src/shuffle.js, draw for draw.

/// engine/src/rng.js: sfc32, seeded through splitmix32.
struct Rng([u32; 4]);

impl Rng {
    fn new(seed: u32) -> Rng {
        let mut a = seed;
        let mut next = || {
            a = a.wrapping_add(0x9e37_79b9);
            let t = (a ^ (a >> 16)).wrapping_mul(0x21f0_aaad);
            let t = (t ^ (t >> 15)).wrapping_mul(0x735a_2d97);
            t ^ (t >> 15)
        };
        let mut rng = Rng([next(), next(), next(), next()]);
        for _ in 0..12 {
            rng.u32();
        }
        rng
    }

    fn u32(&mut self) -> u32 {
        let [a, b, c, d] = self.0;
        let t = a.wrapping_add(b).wrapping_add(d);
        self.0 = [b ^ (b >> 9), c.wrapping_add(c << 3), c.rotate_left(21).wrapping_add(t), d.wrapping_add(1)];
        t
    }

    /// One of 0 to n - 1, each as likely.
    fn below(&mut self, n: usize) -> usize {
        let n = n as u64;
        let limit = (1 << 32) - (1 << 32) % n;
        loop {
            let x = u64::from(self.u32());
            if x < limit {
                return (x % n) as usize;
            }
        }
    }

    fn shuffle<T>(&mut self, list: &mut [T]) {
        for i in (1..list.len()).rev() {
            list.swap(i, self.below(i + 1));
        }
    }
}

/// The place of the moves in a packed set.
const MOVES: usize = 4;

fn team(packed: &str, rng: &mut Rng) -> String {
    let mut sets: Vec<String> = packed.split(']').map(|set| {
        let mut fields: Vec<String> = set.split('|').map(String::from).collect();
        if let Some(moves) = fields.get_mut(MOVES) {
            let mut list: Vec<&str> = moves.split(',').collect();
            rng.shuffle(&mut list);
            *moves = list.join(",");
        }
        fields.join("|")
    }).collect();
    rng.shuffle(&mut sets);
    sets.join("]")
}

/// Both packed teams, in the order game `seed` plays them.
pub fn teams([p1, p2]: &[String; 2], seed: u32) -> [String; 2] {
    let mut rng = Rng::new(seed ^ 0x2545_f491);
    [team(p1, &mut rng), team(p2, &mut rng)]
}
