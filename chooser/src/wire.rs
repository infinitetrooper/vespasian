//! One position's block as the encoder writes it (vespasian/rsenc/wire.py says how), read in place.

pub const T: usize = 12; // Pokémon tokens
const HEADER: usize = 40;

#[derive(Clone, Copy)]
pub struct Cat<'a>(&'a [u8]);
#[derive(Clone, Copy)]
pub struct Num<'a>(&'a [u8]);

impl Cat<'_> {
    #[inline(always)]
    pub fn at(&self, i: usize) -> usize {
        u16::from_le_bytes([self.0[2 * i], self.0[2 * i + 1]]) as usize
    }
}
impl<'a> Num<'a> {
    /// numbers i .. i + n, each times its scale
    #[inline(always)]
    pub fn scaled(&self, i: usize, scale: &[f32], out: &mut [f32]) {
        let n = scale.len();
        for ((o, s), b) in out[..n].iter_mut().zip(scale).zip(self.0[4 * i..4 * (i + n)].chunks_exact(4)) {
            *o = f32::from_le_bytes([b[0], b[1], b[2], b[3]]) * s;
        }
    }
    pub fn bytes(&self, i: usize, n: usize) -> &'a [u8] {
        &self.0[4 * i..4 * (i + n)]
    }
}
impl<'a> Cat<'a> {
    pub fn bytes(&self, i: usize, n: usize) -> &'a [u8] {
        &self.0[2 * i..2 * (i + n)]
    }
}

pub struct Block<'a> {
    pub slot: [usize; 2],
    pub n_preview: usize,
    pub n_facts: usize,
    pub n_joint: usize,
    pub moves: [usize; T],
    pub fact_cat: Cat<'a>,
    pub fact_num: Num<'a>,
    pub field_cat: Cat<'a>,
    pub field_num: Num<'a>,
    pub act_cat: Cat<'a>,
    pub act_num: Num<'a>,
    pub hfield_num: Num<'a>,
    pub hmon_cat: Cat<'a>,
    pub hmon_num: Num<'a>,
    pub turn_cat: Cat<'a>,
    pub turn_num: Num<'a>,
    pub joint: Cat<'a>,
    pub mon_cat: Cat<'a>,
    pub mon_num: Num<'a>,
    pub move_cat: Cat<'a>,
    pub move_num: Num<'a>,
    pub preview: Cat<'a>,
    pub sopt_cat: Cat<'a>,
    pub sopt_num: Num<'a>,
}

// columns per row
pub const FACT_C: usize = 9;
pub const FACT_N: usize = 22;
pub const FIELD_C: usize = 5;
pub const FIELD_N: usize = 31;
pub const ACT_C: usize = 4;
pub const ACT_N: usize = 5;
pub const HFIELD_N: usize = 16;
pub const HMON_C: usize = 5;
pub const HMON_N: usize = 8;
pub const MON_C: usize = 17;
pub const MON_N: usize = 58;
pub const MOVE_C: usize = 5;
pub const MOVE_N: usize = 28;
pub const OPT_C: usize = 9;

impl<'a> Block<'a> {
    /// None unless the block starts with `head` (magic, versions, schema id: 16 bytes) and is as long as its counts say.
    pub fn read(b: &'a [u8], head: &[u8; 16]) -> Option<Block<'a>> {
        if b.len() < HEADER || &b[..16] != head {
            return None;
        }
        let u = |i: usize| u16::from_le_bytes([b[i], b[i + 1]]) as usize;
        let (na, nb, np) = (b[17] as usize, b[18] as usize, b[19] as usize);
        let (nf, nj) = (u(20), u(22));
        let mut moves = [0; T];
        for (m, x) in moves.iter_mut().zip(&b[26..38]) {
            *m = *x as usize;
        }
        if na > 26 || nb > 26 || np > 90 || nf > 288 || nj > 676 || moves.iter().any(|m| *m > 4) || (nj > 0 && np > 0) {
            return None;
        }
        let mut at = HEADER;
        let mut take = |bytes: usize| {
            let s = b.get(at..at + bytes);
            at += bytes;
            s
        };
        let r = Block {
            slot: [na, nb],
            n_preview: np,
            n_facts: nf,
            n_joint: nj,
            moves,
            fact_cat: Cat(take(2 * nf * FACT_C)?),
            fact_num: Num(take(4 * nf * FACT_N)?),
            field_cat: Cat(take(2 * FIELD_C)?),
            field_num: Num(take(4 * FIELD_N)?),
            act_cat: Cat(take(2 * 8 * ACT_C)?),
            act_num: Num(take(4 * 8 * ACT_N)?),
            hfield_num: Num(take(4 * HFIELD_N)?),
            hmon_cat: Cat(take(2 * T * HMON_C)?),
            hmon_num: Num(take(4 * T * HMON_N)?),
            turn_cat: Cat(take(2 * 2)?),
            turn_num: Num(take(4 * 2)?),
            joint: Cat(take(2 * nj * 2)?),
            mon_cat: Cat(take(2 * T * MON_C)?),
            mon_num: Num(take(4 * T * MON_N)?),
            move_cat: Cat(take(2 * T * 4 * MOVE_C)?),
            move_num: Num(take(4 * T * 4 * MOVE_N)?),
            preview: Cat(take(2 * np * 4)?),
            sopt_cat: Cat(take(2 * (na + nb) * OPT_C)?),
            sopt_num: Num(take(4 * (na + nb))?),
        };
        (at == b.len()).then_some(r)
    }
}
