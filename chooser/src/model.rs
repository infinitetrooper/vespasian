//! FullNet's playing pass (vespasian/model5/net.py: _trunk_in, OptionScorer.forward_in, PreviewScorer.parts, the value head),
//! written out for one processor core. **A change to the model goes into both.** What differs from the torch code is only where
//! work is saved: one-hot products are read as table rows, a row that several options share is projected once, and what depends
//! on the weights alone is worked out when they are loaded.

use std::collections::HashMap;
use std::ffi::c_void;

use crate::math::*;
use crate::wire::*;

pub const D: usize = 224;
const DF: usize = 64; // fact rows' width
const SQ: usize = 64; // squeezed description vectors
const DESC: usize = 1024;
const K: usize = 7; // fact tokens
const TOK: usize = T + 1 + K;
const HEADS: usize = 7;
const HD: usize = 32;
const RANK: usize = 16;
const BLOCK_ROWS: usize = 640; // token rows that go through a feed-forward at a time

/// The weights as Python hands them over: one run of numbers, read in order (vespasian/rschooser/chooser.py writes it).
struct Reader<'a> {
    x: &'a [f32],
    plan: &'a [i32],
}

impl Reader<'_> {
    fn take(&mut self, n: usize) -> Vec<f32> {
        let (a, b) = self.x.split_at(n);
        self.x = b;
        a.to_vec()
    }
    fn int(&mut self) -> usize {
        let v = self.plan[0];
        self.plan = &self.plan[1..];
        v as usize
    }
    fn norm(&mut self, d: usize) -> Norm {
        Norm { w: self.take(d), b: self.take(d) }
    }
    fn linear(&mut self, k: usize, n: usize, bias: bool) -> Linear {
        let w = self.take(n * k); // torch: [out, in]
        let mut t = vec![0.0; n * k];
        for (o, row) in w.chunks_exact(k).enumerate() {
            for (i, x) in row.iter().enumerate() {
                t[i * n + o] = *x;
            }
        }
        Linear { k, n, w: t, b: if bias { self.take(n) } else { vec![] } }
    }
    fn hot(&mut self) -> Hot {
        let cols: Vec<_> = (0..self.int()).map(|_| (self.int(), self.int())).collect();
        let nums = self.int();
        Hot { ones: cols.iter().map(|c| c.1).sum(), cols, scale: self.take(nums) }
    }
    fn names(&mut self) -> Vec<(usize, usize, usize)> {
        (0..self.int()).map(|_| (self.int(), self.int(), self.int() * D)).collect()
    }
    fn mlp(&mut self, d: usize) -> Mlp {
        Mlp { ln: self.norm(d), fc1: self.linear(d, 2 * d, true), fc2: self.linear(2 * d, d, true) }
    }
}

struct Norm {
    w: Vec<f32>,
    b: Vec<f32>,
}

/// x @ w + b with w [in, out]
struct Linear {
    k: usize,
    n: usize,
    w: Vec<f32>,
    b: Vec<f32>,
}

impl Linear {
    /// y += x @ w, without the bias
    fn add_to(&self, rows: usize, x: &[f32], y: &mut [f32]) {
        gemm(rows, self.k, self.n, x, &self.w, y, true);
    }
    /// y = x @ w, without the bias; y only grows
    fn product(&self, rows: usize, x: &[f32], y: &mut Vec<f32>) {
        grow(y, rows * self.n);
        gemm(rows, self.k, self.n, x, &self.w, y, false);
    }
    fn apply(&self, rows: usize, x: &[f32], y: &mut Vec<f32>) {
        y.clear();
        if self.b.is_empty() {
            y.resize(rows * self.n, 0.0);
        } else {
            y.reserve(rows * self.n);
            for _ in 0..rows {
                y.extend_from_slice(&self.b);
            }
        }
        self.add_to(rows, x, y);
    }
}

/// net.MLP: x + fc2(gelu(fc1(ln(x))))
struct Mlp {
    ln: Norm,
    fc1: Linear,
    fc2: Linear,
}

impl Mlp {
    fn add_to(&self, rows: usize, x: &mut [f32], a: &mut Vec<f32>, b: &mut Vec<f32>) {
        let d = self.fc1.k;
        layer_norm(&x[..rows * d], &NONE, grow(a, rows * d), &self.ln.w, &self.ln.b);
        self.fc1.product(rows, a, b);
        gelu(&mut b[..rows * self.fc1.n], &self.fc1.b);
        for r in x[..rows * d].chunks_exact_mut(d) {
            add(r, &self.fc2.b);
        }
        self.fc2.add_to(rows, b, x);
    }
}

/// net.MultiHot's input row: one-hot columns, then scaled numbers
struct Hot {
    cols: Vec<(usize, usize)>,
    ones: usize,
    scale: Vec<f32>,
}

impl Hot {
    fn width(&self) -> usize {
        self.ones + self.scale.len()
    }
    /// out: zeros
    #[inline]
    fn write(&self, cat: Option<(&Cat, usize)>, num: &Num, num_at: usize, out: &mut [f32]) {
        if let Some((cat, row)) = cat {
            let mut o = 0;
            for (c, n) in &self.cols {
                let v = cat.at(row + c);
                if v < *n {
                    out[o + v] = 1.0;
                }
                o += n;
            }
        }
        num.scaled(num_at, &self.scale, &mut out[self.ones..]);
    }
}

struct Layer {
    ln1: Norm,
    qkv: Linear,
    proj: Linear,
    ln2: Norm,
    ff1: Linear,
    ff2: Linear,
}

struct Scorer {
    move_gain: Vec<f32>,
    ctx: Vec<f32>,
    small: Linear,
    desc: Vec<f32>, // [description rows, D]: the squeezed table, projected
    token: [Linear; 3], // actor, target, switch-in
    props: Linear,
    fact: Linear,
    feed: Feed,
    score: Linear,
    u: Linear,
    v: Linear,
}

struct Preview {
    ctx: Vec<f32>,
    feed: Feed,
    lead: Linear,
    back: Linear,
    u: Linear,
    v: Linear,
}

pub struct Model {
    head: [u8; 16],
    active: usize,
    names: Vec<f32>,
    moves_at: usize, // where the moves' names start
    gain: Vec<f32>,
    mon_names: Vec<(usize, usize, usize)>, // (column, first name row, gain row's start)
    hist_names: Vec<(usize, usize, usize)>,
    move_names: Vec<(usize, usize, usize)>,
    act_name: (usize, usize, usize),
    mon_desc_cols: Vec<(usize, usize, usize)>,
    mon_desc: [Vec<f32>; 3],
    move_desc: Vec<f32>,
    hot: [Hot; 9], // mon, move, hmon, act, turn, field, hfield, fact, opt
    mon_small: Linear,
    mv_small: Linear,
    mv_feed: Feed,
    mv_pool: Linear,
    hmon: Linear,
    mon_ln: Norm,
    act_small: Linear,
    turn_small: Linear,
    act_to_mon: Linear,
    act_to_field: Linear,
    field_small: Linear,
    hfield: Linear,
    field_ln: Norm,
    fact_small: Linear,
    fact_move: Vec<f32>, // [moves, DF]
    fact_desc: Vec<f32>, // [description rows, DF]
    fact_att: Linear,
    fact_tgt: Linear,
    fact_feed: Feed,
    ftok_lin: Linear,
    ftok_type: Vec<f32>,
    ftok_count: Vec<f32>,
    ftok_ln: Norm,
    layers: Vec<Layer>,
    half: Option<Half>, // when half precision is asked for
    norm: Norm,
    ctx_proj: Linear,
    policy: Scorer,
    preview: Preview,
    value0: Linear,
    value2: Linear,
}

/// Working memory a thread keeps between chunks.
#[derive(Default)]
pub struct Scratch {
    half: Option<Room>,
    b: [Vec<f32>; 14],
}

extern "C" {
    fn half_new(x: *const f32, layers: i32) -> *mut c_void;
    fn half_free(h: *mut c_void);
    fn half_room() -> *mut c_void;
    fn half_room_free(r: *mut c_void);
    fn half_mlp_new(x: *const f32, d: i32, before: i32, after: i32) -> *mut c_void;
    fn half_mlp_free(m: *mut c_void);
    fn half_mlp(m: *const c_void, room: *mut c_void, rows: i32, x: *mut f32);
    fn half_layers(h: *const c_void, room: *mut c_void, n: i32, z: *mut f32);
}

/// half.c's copy of the transformer: its layers and the norm after them. Only read once made, so threads share it.
struct Half(*mut c_void);
/// Its copy of a feed-forward.
struct HalfMlp(*mut c_void);
unsafe impl Send for Half {}
unsafe impl Sync for Half {}
unsafe impl Send for HalfMlp {}
unsafe impl Sync for HalfMlp {}
struct Room(*mut c_void);

impl Room {
    fn of(room: &mut Option<Room>) -> *mut c_void {
        // SAFETY: it only allocates.
        room.get_or_insert_with(|| Room(unsafe { half_room() })).0
    }
}

fn put(x: &mut Vec<f32>, norm: &Norm, products: &[&Linear]) {
    x.extend([&norm.w[..], &norm.b[..]].concat());
    products.iter().for_each(|p| x.extend([&p.w[..], &p.b[..]].concat()));
}

impl Half {
    fn new(layers: &[Layer], norm: &Norm) -> Half {
        let mut x = vec![];
        for l in layers {
            put(&mut x, &l.ln1, &[&l.qkv, &l.proj]);
            put(&mut x, &l.ln2, &[&l.ff1, &l.ff2]);
        }
        put(&mut x, norm, &[]);
        // SAFETY: x holds what half_new reads, in its order.
        Half(unsafe { half_new(x.as_ptr(), layers.len() as i32) })
    }
}
impl Drop for Half {
    fn drop(&mut self) {
        // SAFETY: made by half_new, freed once.
        unsafe { half_free(self.0) }
    }
}
impl Drop for HalfMlp {
    fn drop(&mut self) {
        // SAFETY: made by half_mlp_new, freed once.
        unsafe { half_mlp_free(self.0) }
    }
}
impl Drop for Room {
    fn drop(&mut self) {
        // SAFETY: made by half_room, freed once.
        unsafe { half_room_free(self.0) }
    }
}

/// A feed-forward with the norms next to it.
struct Feed {
    before: Option<Norm>,
    mlp: Mlp,
    after: Option<Norm>,
    half: Option<HalfMlp>, // when half precision is asked for
}

impl Feed {
    fn new(before: Option<Norm>, mlp: Mlp, after: Option<Norm>, half: bool) -> Feed {
        let half = half.then(|| {
            let mut x = vec![];
            before.iter().for_each(|n| put(&mut x, n, &[]));
            put(&mut x, &mlp.ln, &[&mlp.fc1, &mlp.fc2]);
            after.iter().for_each(|n| put(&mut x, n, &[]));
            assert!(mlp.fc1.k <= D && mlp.fc1.k % 32 == 0);
            // SAFETY: x holds what half_mlp_new reads, in its order.
            HalfMlp(unsafe { half_mlp_new(x.as_ptr(), mlp.fc1.k as i32, before.is_some() as i32, after.is_some() as i32) })
        });
        Feed { before, mlp, after, half }
    }
    /// `rows` rows of x, in place
    fn run(&self, room: &mut Option<Room>, rows: usize, x: &mut [f32], a: &mut Vec<f32>, b: &mut Vec<f32>) {
        let x = &mut x[..rows * self.mlp.fc1.k];
        if let Some(half) = &self.half {
            // SAFETY: x holds the rows, and the room is this thread's own.
            return unsafe { half_mlp(half.0, Room::of(room), rows as i32, x.as_mut_ptr()) };
        }
        self.before.iter().for_each(|n| layer_norm_in_place(x, &n.w, &n.b));
        self.mlp.add_to(rows, x, a, b);
        self.after.iter().for_each(|n| layer_norm_in_place(x, &n.w, &n.b));
    }
}

/// Added to nothing.
static NONE: [f32; D] = [0.0; D];

/// The first n numbers of v, whatever they are.
fn grow(v: &mut Vec<f32>, n: usize) -> &mut [f32] {
    if v.len() < n {
        v.resize(n, 0.0);
    }
    &mut v[..n]
}

fn zeros(v: &mut Vec<f32>, n: usize) -> &mut [f32] {
    v.clear();
    v.resize(n, 0.0);
    v
}

fn row(x: &[f32], i: usize, d: usize) -> &[f32] {
    &x[i * d..(i + 1) * d]
}
fn row_mut(x: &mut [f32], i: usize, d: usize) -> &mut [f32] {
    &mut x[i * d..(i + 1) * d]
}

/// What many places of a batch share, worked out once.
pub struct Shared {
    moves: Vec<f32>,               // the distinct moves, embedded: [U, D]
    move_of: Vec<[u32; 4 * T]>,    // every position's 48 moves' rows (0: none, else 1 + row)
    mons: Once,                    // what a Pokémon's names and descriptions add to its token, and the token's biases
    mon_of: Vec<[u32; T]>,
    past: Once,                    // what its last and locked moves' names add
    past_of: Vec<[u32; T]>,
    acts: Once,                    // what an action's move name adds
    act_of: Vec<[u32; 8]>,
    picks: Once,                   // what an option's move name and description add
    pick_of: Vec<[u32; 52]>,
}

/// Rows of D numbers, each made the first time its key is asked for.
#[derive(Default)]
struct Once {
    seen: HashMap<[u16; 16], u32, std::hash::BuildHasherDefault<Mix>>,
    rows: Vec<f32>,
}
impl Once {
    fn at(&mut self, key: [u16; 16], make: impl FnOnce(&mut [f32])) -> u32 {
        let next = self.seen.len();
        let i = *self.seen.entry(key).or_insert(next as u32);
        if i as usize == next {
            self.rows.resize((next + 1) * D, 0.0);
            make(&mut self.rows[next * D..]);
        }
        i
    }
    fn row(&self, i: u32) -> &[f32] {
        row(&self.rows, i as usize, D)
    }
}

const MOVE_KEY: usize = 2 * MOVE_C + 4 * MOVE_N;

#[derive(Default)]
struct Mix(u64);
impl std::hash::Hasher for Mix {
    fn finish(&self) -> u64 {
        self.0
    }
    fn write(&mut self, b: &[u8]) {
        // (two halves at once, 32 bytes a step: each step folds a 128-bit product)
        let word = |c: &[u8]| {
            let mut w = [0; 8];
            w[..c.len()].copy_from_slice(c);
            u64::from_le_bytes(w)
        };
        let fold = |a: u64, b: u64| {
            let p = a as u128 * b as u128;
            p as u64 ^ (p >> 64) as u64
        };
        let (mut x, mut y) = (self.0 ^ 0x9E37_79B9_7F4A_7C15, self.0 ^ 0xD6E8_FEB8_6659_FD93);
        let mut steps = b.chunks_exact(32);
        for c in &mut steps {
            x = fold(x ^ word(&c[..8]), 0xA076_1D64_78BD_642F ^ word(&c[8..16]));
            y = fold(y ^ word(&c[16..24]), 0xE703_7ED1_A0B4_28DB ^ word(&c[24..]));
        }
        for c in steps.remainder().chunks(8) {
            x = fold(x ^ word(c), 0xA076_1D64_78BD_642F);
        }
        self.0 = fold(x ^ y.rotate_left(32), 0x8EBC_6AF0_9C88_C6E3);
    }
}

/// Which rows a head needs projected: marks a place once, and says which projected row it became.
struct Needed {
    at: Vec<u32>,
    rows: Vec<u32>,
}
impl Needed {
    fn new(n: usize) -> Needed {
        Needed { at: vec![0; n], rows: vec![] }
    }
    fn place(&mut self, i: usize) -> u32 {
        if self.at[i] == 0 {
            self.rows.push(i as u32);
            self.at[i] = self.rows.len() as u32;
        }
        self.at[i]
    }
    /// `rows` of x, projected
    fn project(&self, x: &[f32], l: &Linear, a: &mut Vec<f32>, out: &mut Vec<f32>) {
        a.clear();
        for i in &self.rows {
            a.extend_from_slice(row(x, *i as usize, l.k));
        }
        l.apply(self.rows.len(), a, out);
    }
}

impl Model {
    pub fn new(x: &[f32], plan: &[i32], head: [u8; 16], half: bool) -> Model {
        let mut r = Reader { x, plan };
        let (layers, name_rows, desc_rows, active, moves_at, moves) = (r.int(), r.int(), r.int(), r.int(), r.int(), r.int());
        let mon_names = r.names();
        let hist_names = r.names();
        let move_names = r.names();
        let act_name = r.names()[0];
        let mon_desc_cols = r.names();
        let hot = std::array::from_fn(|_| r.hot());
        let table = r.take(desc_rows * DESC);
        let squeeze = r.linear(DESC, SQ, true);
        let mut desc = vec![];
        squeeze.apply(desc_rows, &table, &mut desc);
        let of_desc = |l: &Linear| {
            let mut out = vec![];
            l.apply(desc_rows, &desc, &mut out);
            out
        };
        let names = r.take(name_rows * D);
        let gain = r.take(15 * D);
        let mon_desc = std::array::from_fn(|_| {
            let l = Linear { k: SQ, n: D, w: r.take(SQ * D), b: vec![] };
            of_desc(&l)
        });
        let move_desc = of_desc(&r.linear(SQ, D, false));
        let w = |h: &[Hot; 9], i: usize| h[i].width();
        let mon_small = r.linear(w(&hot, 0), D, true);
        let mv_small = r.linear(w(&hot, 1), D, true);
        let mv_feed = Feed::new(Some(r.norm(D)), r.mlp(D), Some(r.norm(D)), half);
        let mv_pool = r.linear(D, D, true);
        let (hmon, mon_ln) = (r.linear(w(&hot, 2), D, true), r.norm(D));
        let act_small = r.linear(w(&hot, 3) + 6, D, true);
        let turn_small = r.linear(w(&hot, 4), D, true);
        let (act_to_mon, act_to_field) = (r.linear(D, D, false), r.linear(D, D, false));
        let field_small = r.linear(w(&hot, 5), D, true);
        let (hfield, field_ln) = (r.linear(w(&hot, 6), D, false), r.norm(D));
        let fact_small = r.linear(w(&hot, 7), DF, true);
        let mut fact_move = vec![];
        r.linear(D, DF, false).apply(moves, &names[moves_at * D..], &mut fact_move);
        let fact_desc = of_desc(&r.linear(SQ, DF, false));
        let (fact_att, fact_tgt) = (r.linear(D, DF, false), r.linear(D, DF, false));
        let fact_feed = Feed::new(Some(r.norm(DF)), r.mlp(DF), None, half);
        let ftok_lin = r.linear(DF, D, true);
        let (ftok_type, ftok_count, ftok_ln) = (r.take(K * D), r.take(D), r.norm(D));
        let layers: Vec<Layer> = (0..layers)
            .map(|_| Layer {
                ln1: r.norm(D),
                qkv: r.linear(D, 3 * D, true),
                proj: r.linear(D, D, true),
                ln2: r.norm(D),
                ff1: r.linear(D, 4 * D, true),
                ff2: r.linear(4 * D, D, true),
            })
            .collect();
        let (norm, ctx_proj) = (r.norm(D), r.linear(4 * D, D, true));
        let policy = Scorer {
            move_gain: r.take(D),
            ctx: r.take(D),
            small: r.linear(w(&hot, 8) + 2, D, true),
            desc: of_desc(&r.linear(SQ, D, false)),
            token: std::array::from_fn(|_| r.linear(D, D, false)),
            props: r.linear(D, D, false),
            fact: r.linear(DF, D, false),
            feed: Feed::new(Some(r.norm(D)), r.mlp(D), Some(r.norm(D)), half),
            score: r.linear(D, 1, true),
            u: r.linear(D, RANK, false),
            v: r.linear(D, RANK, false),
        };
        let preview = Preview {
            ctx: r.take(D),
            feed: Feed::new(None, r.mlp(D), Some(r.norm(D)), half),
            lead: r.linear(D, 1, true),
            back: r.linear(D, 1, true),
            u: r.linear(D, RANK, false),
            v: r.linear(D, RANK, false),
        };
        let (value0, value2) = (r.linear(D, D, true), r.linear(D, 1, true));
        let half = half.then(|| Half::new(&layers, &norm));
        assert!(r.x.is_empty() && r.plan.is_empty(), "weights left over");
        Model {
            head, active, names, moves_at, gain, mon_names, hist_names, move_names, act_name, mon_desc_cols, mon_desc, move_desc,
            hot, mon_small, mv_small, mv_feed, mv_pool, hmon, mon_ln, act_small, turn_small, act_to_mon,
            act_to_field, field_small, hfield, field_ln, fact_small, fact_move, fact_desc, fact_att, fact_tgt, fact_feed,
            ftok_lin, ftok_type, ftok_count, ftok_ln, layers, half, norm, ctx_proj, policy, preview, value0, value2,
        }
    }

    pub fn read<'a>(&self, b: &'a [u8]) -> Option<Block<'a>> {
        Block::read(b, &self.head)
    }

    /// y += the name rows a token's columns name, each times its column's gain
    #[inline]
    fn add_names(&self, spec: &[(usize, usize, usize)], cat: &Cat, at: usize, y: &mut [f32]) {
        for (c, first, g) in spec {
            add_product(y, row(&self.names, first + cat.at(at + c), D), &self.gain[*g..g + D]);
        }
    }

    pub fn shared(&self, blocks: &[Block], s: &mut Scratch) -> Shared {
        let n = blocks.len();
        let (mut mons, mut past, mut acts, mut picks) = (Once::default(), Once::default(), Once::default(), Once::default());
        let (mut mon_of, mut past_of, mut act_of, mut pick_of) = (vec![[0; T]; n], vec![[0; T]; n], vec![[0; 8]; n], vec![[0; 52]; n]);
        for (i, b) in blocks.iter().enumerate() {
            for t in 0..T {
                let mut key = [0; 16];
                for (k, (c, ..)) in key.iter_mut().zip(self.mon_names.iter().chain(&self.mon_desc_cols)) {
                    *k = b.mon_cat.at(t * MON_C + c) as u16;
                }
                mon_of[i][t] = mons.at(key, |y| {
                    self.add_names(&self.mon_names, &b.mon_cat, t * MON_C, y);
                    for ((col, _, _), table) in self.mon_desc_cols.iter().zip(&self.mon_desc) {
                        add(y, row(table, b.mon_cat.at(t * MON_C + col), D));
                    }
                    add(y, &self.hmon.b);
                    add(y, &self.mv_pool.b);
                });
                let mut key = [0; 16];
                for (k, (c, ..)) in key.iter_mut().zip(&self.hist_names) {
                    *k = b.hmon_cat.at(t * HMON_C + c) as u16;
                }
                past_of[i][t] = past.at(key, |y| self.add_names(&self.hist_names, &b.hmon_cat, t * HMON_C, y));
            }
            for (j, of) in act_of[i].iter_mut().enumerate() {
                let mut key = [0; 16];
                key[0] = b.act_cat.at(j * ACT_C + self.act_name.0) as u16;
                *of = acts.at(key, |y| self.add_names(std::slice::from_ref(&self.act_name), &b.act_cat, j * ACT_C, y));
            }
            for (o, of) in pick_of[i].iter_mut().enumerate().take(b.slot[0] + b.slot[1]) {
                let (id, vec) = (b.sopt_cat.at(o * OPT_C + 2), b.sopt_cat.at(o * OPT_C + 3));
                let mut key = [0; 16];
                (key[0], key[1]) = (id as u16, vec as u16);
                *of = picks.at(key, |y| {
                    add_product(y, row(&self.names, self.moves_at + id, D), &self.policy.move_gain);
                    add(y, row(&self.policy.desc, vec, D));
                });
            }
        }
        assert!(self.mon_names.len() + self.mon_desc_cols.len() <= 16);
        let (moves, move_of) = self.moves(blocks, s);
        Shared { moves, move_of, mons, mon_of, past, past_of, acts, act_of, picks, pick_of }
    }

    fn moves(&self, blocks: &[Block], s: &mut Scratch) -> (Vec<f32>, Vec<[u32; 4 * T]>) {
        let mut seen: HashMap<[u8; MOVE_KEY], u32, std::hash::BuildHasherDefault<Mix>> = HashMap::default();
        let mut first: Vec<(usize, usize)> = vec![];
        let mut of = vec![[0u32; 4 * T]; blocks.len()];
        for (i, b) in blocks.iter().enumerate() {
            for t in 0..T {
                for m in t * 4..t * 4 + b.moves[t] {
                    let mut key = [0; MOVE_KEY];
                    key[..2 * MOVE_C].copy_from_slice(b.move_cat.bytes(m * MOVE_C, MOVE_C));
                    key[2 * MOVE_C..].copy_from_slice(b.move_num.bytes(m * MOVE_N, MOVE_N));
                    of[i][m] = *seen.entry(key).or_insert_with(|| {
                        first.push((i, m));
                        first.len() as u32
                    });
                }
            }
        }
        let [a, b, input, ..] = &mut s.b;
        let (h, n) = (&self.hot[1], first.len());
        let w = h.width();
        let input = zeros(input, n * w);
        for ((i, m), x) in first.iter().zip(input.chunks_exact_mut(w)) {
            h.write(Some((&blocks[*i].move_cat, m * MOVE_C)), &blocks[*i].move_num, m * MOVE_N, x);
        }
        let mut rows = vec![];
        self.mv_small.apply(n, input, &mut rows);
        for ((i, m), x) in first.iter().zip(rows.chunks_exact_mut(D)) {
            let c = &blocks[*i].move_cat;
            self.add_names(&self.move_names, c, m * MOVE_C, x);
            add(x, row(&self.move_desc, c.at(m * MOVE_C + 1), D));
        }
        self.mv_feed.run(&mut s.half, n, &mut rows, a, b);
        (rows, of)
    }

    /// The scores (width numbers a position, -inf past its options) and win chances of blocks[from..from + value.len()].
    pub fn choose(&self, blocks: &[Block], from: usize, sh: &Shared, width: usize, logits: &mut [f32], value: &mut [f32],
                  s: &mut Scratch) {
        let n = value.len();
        let (bl, mo) = (&blocks[from..from + n], &sh.move_of[from..from + n]);
        let [a, b, c, z, h, ctx, facts, toks, e, pt0, pt1, pt2, pprops, x] = &mut s.b;

        // ---- the Pokémon tokens ----
        let (hm, hh) = (&self.hot[0], &self.hot[2]);
        let input = zeros(a, n * T * hm.width());
        for (i, k) in bl.iter().enumerate() {
            for t in 0..T {
                hm.write(Some((&k.mon_cat, t * MON_C)), &k.mon_num, t * MON_N, row_mut(input, i * T + t, hm.width()));
            }
        }
        self.mon_small.apply(n * T, input, x);
        let input = zeros(a, n * T * hh.width());
        for (i, k) in bl.iter().enumerate() {
            for t in 0..T {
                hh.write(None, &k.hmon_num, t * HMON_N, row_mut(input, i * T + t, hh.width()));
            }
        }
        self.hmon.add_to(n * T, input, x);
        let mean = zeros(a, n * T * D);
        for (i, k) in bl.iter().enumerate() {
            for t in 0..T {
                add_all(row_mut(x, i * T + t, D), &[sh.mons.row(sh.mon_of[from + i][t]), sh.past.row(sh.past_of[from + i][t])]);
                let m = row_mut(mean, i * T + t, D);
                let rows: [&[f32]; 4] = std::array::from_fn(|j| if j < k.moves[t] { row(&sh.moves, mo[i][t * 4 + j] as usize - 1, D) } else { &NONE });
                add_all(m, &rows[..k.moves[t]]);
                let s = 1.0 / k.moves[t].max(1) as f32;
                m.iter_mut().for_each(|x| *x *= s);
            }
        }
        self.mv_pool.add_to(n * T, mean, x);

        // ---- the last two turns' actions, and the field token ----
        let (ha, ht) = (&self.hot[3], &self.hot[4]);
        let (wa, wt) = (ha.width() + 6, ht.width());
        let input = zeros(a, n * 2 * wt);
        for (i, k) in bl.iter().enumerate() {
            for t in 0..2 {
                ht.write(Some((&k.turn_cat, t)), &k.turn_num, t, row_mut(input, i * 2 + t, wt));
            }
        }
        self.turn_small.apply(n * 2, input, b);
        let input = zeros(a, n * 8 * wa);
        for (i, k) in bl.iter().enumerate() {
            for j in 0..8 {
                let r = row_mut(input, i * 8 + j, wa);
                ha.write(Some((&k.act_cat, j * ACT_C)), &k.act_num, j * ACT_N, &mut r[..wa - 6]);
                r[wa - 6 + j / 4] = 1.0;
                r[wa - 4 + j % 4] = 1.0;
            }
        }
        self.act_small.apply(n * 8, input, c);
        let sum = zeros(e, n * D);
        for i in 0..n {
            for j in 0..8 {
                add_all(row_mut(c, i * 8 + j, D), &[sh.acts.row(sh.act_of[from + i][j]), row(b, i * 2 + j / 4, D)]);
            }
            add_all(row_mut(sum, i, D), &std::array::from_fn::<_, 8, _>(|j| row(c, i * 8 + j, D)));
        }
        zeros(b, n * 8 * D);
        self.act_to_mon.add_to(n * 8, c, b);
        for (i, k) in bl.iter().enumerate() {
            for j in 0..8 {
                let t = k.act_cat.at(j * ACT_C + 3);
                if (1..=T).contains(&t) {
                    add(row_mut(x, i * T + t - 1, D), row(b, i * 8 + j, D));
                }
            }
        }
        layer_norm_in_place(x, &self.mon_ln.w, &self.mon_ln.b);
        let (hf, hh) = (&self.hot[5], &self.hot[6]);
        let field = zeros(z, n * TOK * D);
        let input = zeros(a, n * hf.width());
        for (i, k) in bl.iter().enumerate() {
            hf.write(Some((&k.field_cat, 0)), &k.field_num, 0, row_mut(input, i, hf.width()));
        }
        self.field_small.apply(n, input, c);
        let input = zeros(a, n * hh.width());
        for (i, k) in bl.iter().enumerate() {
            hh.write(None, &k.hfield_num, 0, row_mut(input, i, hh.width()));
        }
        self.hfield.add_to(n, input, c);
        self.act_to_field.add_to(n, e, c);
        for i in 0..n {
            field[i * TOK * D..(i * TOK + T) * D].copy_from_slice(&x[i * T * D..(i + 1) * T * D]);
            field[(i * TOK + T) * D..(i * TOK + T + 1) * D].copy_from_slice(row(c, i, D));
            layer_norm_in_place(&mut field[(i * TOK + T) * D..(i * TOK + T + 1) * D], &self.field_ln.w, &self.field_ln.b);
        }

        // ---- the facts: only the rows something reads ----
        self.fact_att.apply(n * T, x, b);
        self.fact_tgt.apply(n * T, x, c);
        let hf = &self.hot[7];
        let mut read: Vec<(u32, u16, u8)> = vec![]; // (position, fact row, fact token; K: only an option's link reads it)
        let mut place = vec![0u32; n * 289]; // fact row + 1 of a position -> 1 + its place in `read`
        for (i, k) in bl.iter().enumerate() {
            let mut linked = [false; 289];
            for o in 0..k.slot[0] + k.slot[1] {
                linked[k.sopt_cat.at(o * OPT_C + 7).min(288)] = true;
                linked[k.sopt_cat.at(o * OPT_C + 8).min(288)] = true;
            }
            for f in 0..k.n_facts {
                let g = k.fact_cat.at(f * FACT_C);
                let slot = if g == self.active && k.fact_cat.at(f * FACT_C + 1) > 6 { K } else { g };
                let pooled = (1..=K).contains(&slot);
                if pooled || linked[f + 1] {
                    read.push((i as u32, f as u16, if pooled { slot as u8 - 1 } else { K as u8 }));
                    place[i * 289 + f + 1] = read.len() as u32;
                }
            }
        }
        let input = zeros(a, read.len() * hf.width());
        for ((i, f, _), r) in read.iter().zip(input.chunks_exact_mut(hf.width())) {
            let (k, f) = (&bl[*i as usize], *f as usize);
            hf.write(Some((&k.fact_cat, f * FACT_C)), &k.fact_num, f * FACT_N, r);
        }
        self.fact_small.apply(read.len(), input, facts);
        for ((i, f, _), y) in read.iter().zip(facts.chunks_exact_mut(DF)) {
            let (i, at) = (*i as usize, *f as usize * FACT_C);
            let cat = &bl[i].fact_cat;
            let who = |col: usize, who| match cat.at(at + col) {
                t @ 1..=T => row(who, i * T + t - 1, DF),
                _ => &NONE[..DF],
            };
            add_all(y, &[row(&self.fact_move, cat.at(at + 3), DF), row(&self.fact_desc, cat.at(at + 4), DF), who(1, b), who(2, c)]);
        }
        self.fact_feed.run(&mut s.half, read.len(), facts, a, b);
        let pooled = zeros(a, n * K * DF);
        let mut count = vec![0f32; n * K];
        for ((i, _, t), y) in read.iter().zip(facts.chunks_exact(DF)) {
            if (*t as usize) < K {
                let at = *i as usize * K + *t as usize;
                count[at] += 1.0;
                add(row_mut(pooled, at, DF), y);
            }
        }
        for (r, c) in pooled.chunks_exact_mut(DF).zip(&count) {
            let s = 1.0 / c.max(1.0);
            r.iter_mut().for_each(|x| *x *= s);
        }
        self.ftok_lin.apply(n * K, pooled, b);
        for (i, y) in b.chunks_exact_mut(D).enumerate() {
            add(y, row(&self.ftok_type, i % K, D));
            add_scaled(y, &self.ftok_count, count[i].ln_1p());
        }
        layer_norm_in_place(b, &self.ftok_ln.w, &self.ftok_ln.b);
        for i in 0..n {
            z[(i * TOK + T + 1) * D..(i + 1) * TOK * D].copy_from_slice(&b[i * K * D..(i + 1) * K * D]);
        }

        // ---- the transformer ----
        if let Some(half) = &self.half {
            // SAFETY: z holds n positions, and the room is this thread's own.
            unsafe { half_layers(half.0, Room::of(&mut s.half), n as i32, z.as_mut_ptr()) }
            std::mem::swap(h, z);
        } else {
            let mut shift = [0f32; D]; // what every token row still lacks: the biases the layers would add to each
            for l in &self.layers {
                l.run(n, z, &mut shift, a, b, c);
            }
            layer_norm(z, &shift, grow(h, n * TOK * D), &self.norm.w, &self.norm.b);
        }
        let four = zeros(a, n * 4 * D);
        for (h, y) in h[..n * TOK * D].chunks_exact(TOK * D).zip(four.chunks_exact_mut(4 * D)) {
            for t in 0..TOK {
                let (part, s) = if t < 6 { (0, 6.0) } else if t < T { (1, 6.0) } else if t == T { (2, 1.0) } else { (3, K as f32) };
                add_scaled(row_mut(y, part, D), row(h, t, D), 1.0 / s);
            }
        }
        self.ctx_proj.apply(n, four, ctx);

        // ---- the win chance ----
        self.value0.product(n, ctx, a);
        gelu(&mut a[..n * D], &self.value0.b);
        self.value2.apply(n, a, b);
        for (v, x) in value.iter_mut().zip(b.iter()) {
            *v = 1.0 / (1.0 + (-x).exp());
        }

        // ---- the scores of a turn's options ----
        logits.fill(f32::NEG_INFINITY);
        let p = &self.policy;
        let mut opts: Vec<(u32, u8, bool)> = vec![]; // (position, option in the block, slot b): those some joint row names
        let mut at = vec![[u32::MAX; 52]; n];
        for (i, k) in bl.iter().enumerate() {
            for j in 0..2 * k.n_joint {
                let (o, sb) = (k.joint.at(j), j % 2);
                if o < 26 && at[i][sb * 26 + o] == u32::MAX {
                    at[i][sb * 26 + o] = opts.len() as u32;
                    // (an option past the slot's rows would be a row of zeros in the torch batch; the encoder writes none)
                    assert!(o < k.slot[sb], "a joint option names slot option {o}, the slot has {}", k.slot[sb]);
                    opts.push((i as u32, (sb * k.slot[0] + o) as u8, sb == 1));
                }
            }
        }
        if bl.iter().any(|k| k.n_joint > 0) {
            let ho = &self.hot[8];
            let wo = ho.width() + 2;
            let mut needs = [Needed::new(n * TOK), Needed::new(n * TOK), Needed::new(n * TOK)];
            let mut need_mv = Needed::new(sh.moves.len() / D);
            let mut from_tok: Vec<[u32; 3]> = Vec::with_capacity(opts.len());
            let mut from_mv: Vec<[u32; 4]> = Vec::with_capacity(opts.len());
            let input = zeros(a, opts.len() * wo);
            let fact = zeros(c, opts.len() * DF);
            for (q, (i, o, sb)) in opts.iter().enumerate() {
                let (i, o) = (*i as usize, *o as usize);
                let k = &bl[i];
                let r = row_mut(input, q, wo);
                let col = |c: usize| k.sopt_cat.at(o * OPT_C + c);
                ho.write(Some((&k.sopt_cat, o * OPT_C)), &k.sopt_num, o, &mut r[..wo - 2]);
                r[wo - 2 + *sb as usize] = 1.0;
                let (actor, mid, vec) = (col(1), col(2), col(3));
                from_tok.push(std::array::from_fn(|j| {
                    let t = [actor, col(4), col(6)][j];
                    if (1..=T).contains(&t) { needs[j].place(i * TOK + t - 1) } else { 0 }
                }));
                let mut m4 = [0; 4];
                if (1..=T).contains(&actor) && mid > 0 {
                    for j in 0..k.moves[actor - 1] {
                        let m = (actor - 1) * 4 + j;
                        if k.move_cat.at(m * MOVE_C) == mid && k.move_cat.at(m * MOVE_C + 1) == vec {
                            m4[j] = need_mv.place(mo[i][m] as usize - 1);
                        }
                    }
                }
                from_mv.push(m4);
                let (l1, l2) = (col(7), col(8));
                for l in [l1, if l2 == l1 { 0 } else { l2 }] {
                    if l <= 288 && place[i * 289 + l] > 0 {
                        add(row_mut(fact, q, DF), row(facts, place[i * 289 + l] as usize - 1, DF));
                    }
                }
            }
            p.small.apply(opts.len(), input, e);
            p.fact.add_to(opts.len(), fact, e);
            for ((need, l), out) in needs.iter().zip(&p.token).zip([&mut *pt0, &mut *pt1, &mut *pt2]) {
                need.project(h, l, toks, out);
            }
            need_mv.project(&sh.moves, &p.props, toks, pprops);
            for (y, x) in zeros(a, n * D).chunks_exact_mut(D).zip(ctx.chunks_exact(D)) {
                add_product(y, x, &p.ctx);
            }
            for (q, ((i, o, _), y)) in opts.iter().zip(e.chunks_exact_mut(D)).enumerate() {
                let (i, o) = (*i as usize, *o as usize);
                let mut rows: [&[f32]; 9] = [&NONE; 9];
                (rows[0], rows[1]) = (sh.picks.row(sh.pick_of[from + i][o]), row(a, i, D));
                let mut k = 2;
                let tokens = from_tok[q].iter().zip([&*pt0, &*pt1, &*pt2]);
                for (at, of) in tokens.chain(from_mv[q].iter().map(|m| (m, &*pprops))).filter(|x| *x.0 > 0) {
                    rows[k] = row(of, *at as usize - 1, D);
                    k += 1;
                }
                add_all(y, &rows[..k]);
            }
            p.feed.run(&mut s.half, opts.len(), e, a, b);
            p.score.apply(opts.len(), e, a);
            a.iter_mut().for_each(|x| *x = soft_cap(*x));
            p.u.apply(opts.len(), e, b);
            p.v.apply(opts.len(), e, c);
            for (i, k) in bl.iter().enumerate() {
                let out = row_mut(logits, i, width);
                for j in 0..k.n_joint {
                    let (oa, ob) = (k.joint.at(2 * j), k.joint.at(2 * j + 1));
                    let qa = if oa < 26 { Some(at[i][oa] as usize) } else { None };
                    let qb = if ob < 26 { Some(at[i][26 + ob] as usize) } else { None };
                    let inter = match (qa, qb) {
                        (Some(x), Some(y)) => soft_cap(dot(row(b, x, RANK), row(c, y, RANK)) / 4.0),
                        _ => 0.0,
                    };
                    out[j] = qa.map_or(0.0, |x| a[x]) + qb.map_or(0.0, |x| a[x]) + inter;
                }
            }
        }

        // ---- team preview ----
        let p = &self.preview;
        let pre: Vec<usize> = (0..n).filter(|i| bl[*i].n_preview > 0).collect();
        if pre.is_empty() {
            return;
        }
        let y = zeros(e, pre.len() * T * D);
        for (y, i) in y.chunks_exact_mut(T * D).zip(&pre) {
            y.copy_from_slice(&h[i * TOK * D..(i * TOK + T) * D]);
            for y in y.chunks_exact_mut(D) {
                add_product(y, row(ctx, *i, D), &p.ctx);
            }
        }
        let rows = pre.len() * T;
        p.feed.run(&mut s.half, rows, e, a, b);
        let (lead, back, u, v) = (&mut *a, &mut *b, &mut *c, &mut *toks);
        p.lead.apply(rows, e, lead);
        p.back.apply(rows, e, back);
        p.u.apply(rows, e, u);
        p.v.apply(rows, e, v);
        for (q, i) in pre.iter().enumerate() {
            let k = &bl[*i];
            let out = row_mut(logits, *i, width);
            for (j, out) in out[..k.n_preview].iter_mut().enumerate() {
                let t: [Option<usize>; 4] = std::array::from_fn(|c| {
                    let t = k.preview.at(j * 4 + c);
                    (1..=T).contains(&t).then(|| q * T + t - 1)
                });
                let one = |x: &[f32], a: Option<usize>, b: Option<usize>| a.map_or(0.0, |i| x[i]) + b.map_or(0.0, |i| x[i]);
                let inter = match (t[0], t[1]) {
                    (Some(x), Some(y)) => (dot(row(u, x, RANK), row(v, y, RANK)) + dot(row(u, y, RANK), row(v, x, RANK))) / 8.0,
                    _ => 0.0,
                };
                *out = soft_cap(one(lead, t[0], t[1])) + soft_cap(one(back, t[2], t[3])) + soft_cap(inter);
            }
        }
    }
}

impl Layer {
    /// One transformer block over z [n * TOK, D] + shift.
    fn run(&self, n: usize, z: &mut [f32], shift: &mut [f32; D], a: &mut Vec<f32>, b: &mut Vec<f32>, c: &mut Vec<f32>) {
        let rows = n * TOK;
        let out = grow(a, rows * D);
        layer_norm(z, shift, out, &self.ln1.w, &self.ln1.b);
        self.qkv.product(rows, out, b);
        for (qkv, out) in b[..rows * 3 * D].chunks_exact(TOK * 3 * D).zip(out.chunks_exact_mut(TOK * D)) {
            for hd in 0..HEADS {
                attend(qkv, &self.qkv.b, out, hd * HD);
            }
        }
        self.proj.add_to(rows, a, z);
        add(shift, &self.proj.b);
        for z in z.chunks_mut(BLOCK_ROWS * D) {
            let rows = z.len() / D;
            layer_norm(z, shift, &mut a[..rows * D], &self.ln2.w, &self.ln2.b);
            self.ff1.product(rows, a, c);
            gelu(&mut c[..rows * 4 * D], &self.ff1.b);
            self.ff2.add_to(rows, c, z);
        }
        add(shift, &self.ff2.b);
    }
}

/// One head's attention of one position: softmax(q k^T / sqrt(32)) v, for the 32 columns that start at `at`, the bias still to
/// be added to q, k and v. Four queries at a time, then two: as many running sums as the processor has registers for.
fn attend(qkv: &[f32], bias: &[f32], out: &mut [f32], at: usize) {
    let part = |t: usize, which: usize| -> &[f32; HD] { qkv[t * 3 * D + which * D + at..][..HD].try_into().unwrap() };
    let bias = |which: usize| -> &[f32; HD] { bias[which * D + at..][..HD].try_into().unwrap() };
    // k turned on its side, so a query's scores are sums of rows. (k's bias adds the same to all of a query's scores: softmax
    // does not see it)
    let mut k = [[0f32; TOK]; HD];
    for t in 0..TOK {
        for (k, x) in k.iter_mut().zip(part(t, 1)) {
            k[t] = *x;
        }
    }
    let mut s = [[0f32; TOK]; TOK];
    for (g, s) in s.chunks_exact_mut(4).enumerate() {
        let q: [[f32; HD]; 4] = std::array::from_fn(|j| {
            let mut q = *part(g * 4 + j, 0);
            add(&mut q, bias(0));
            q
        });
        let mut sum = [[0f32; TOK]; 4];
        for (j, k) in k.iter().enumerate() {
            for (sum, q) in sum.iter_mut().zip(&q) {
                add_scaled(sum, k, q[j]);
            }
        }
        s.copy_from_slice(&sum);
    }
    let scale = 1.0 / (HD as f32).sqrt();
    s.iter_mut().for_each(|s| softmax(s, scale));
    // (a query's shares add up to 1, so v's bias goes in once)
    for (g, s) in s.chunks_exact(2).enumerate() {
        let mut sum = [*bias(2); 2];
        for t in 0..TOK {
            let v = part(t, 2);
            for (sum, s) in sum.iter_mut().zip(s) {
                add_scaled(sum, v, s[t]);
            }
        }
        for (j, sum) in sum.iter().enumerate() {
            out[(g * 2 + j) * D + at..][..HD].copy_from_slice(sum);
        }
    }
}
