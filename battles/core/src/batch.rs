//! The learner's batch straight from the records of `record`: every tensor of vespasian/model5/fastbatch.py's batch, its opponent's part
//! and the steps' numbers, in one pass and outside Python, so nothing in Python waits while it is made. The same tensors as
//! `pack.read_flat` and `fastbatch.batch_from_blocks` give. A record they would refuse is an error here; the caller then goes their
//! way, which says what is wrong.

use crate::record::{HEAD_LEN, MAGIC};
use vespasian_encoder::layout::Dt;
use vespasian_encoder::wire::{tensor_order, HEADER_LEN};

/// Rows of each padded kind that the largest step has: choices, facts, the opponent's choices. The caller rounds them up.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
#[repr(C)]
pub struct Rows {
    pub legal: u32,
    pub facts: u32,
    pub foe: u32,
}

/// The tensors, in the order `vespasian/rsbattles/batch.py` lists them: the block's (`tensor_order`), then these.
#[derive(Clone, Copy)]
enum Extra {
    FactMask, JointMask, MoveMask, PreviewMask, SoptMask, N, OptMask, Preview,
    FoeCat, FoeNum, FoeSlotMask, FoeJoint, FoePreview, FoeN, FoeMask,
    Action, Logp, Value, Advantage, Return, Label, Entropy,
}
pub const EXTRAS: usize = Extra::Entropy as usize + 1;

const SLOT: usize = 26;
const LIMITS: [usize; 5] = [SLOT, SLOT, 90, 288, 676];             // slot a, slot b, team preview, facts, joint

/// The label of a step's head, -1 for none.
fn label(head: &[u8]) -> i32 {
    i32::from_le_bytes([head[12], head[13], head[14], head[15]])
}

struct Step<'a> {
    block: &'a [u8],
    head: &'a [u8],
    /// the opponent's categories, numbers, and options
    foe: (&'a [u8], &'a [u8], &'a [u8]),
}

fn u32_at(b: &[u8], i: usize) -> usize {
    u32::from_le_bytes([b[i], b[i + 1], b[i + 2], b[i + 3]]) as usize
}

fn u16_at(b: &[u8], i: usize) -> usize {
    usize::from(u16::from_le_bytes([b[i], b[i + 1]]))
}

/// A tensor of the block: the numbers in a row, its rows (0: the header counts them), and whether they are categories.
struct Plan {
    name: &'static str,
    row: usize,
    fixed: usize,
    category: bool,
}

fn plan() -> Vec<Plan> {
    tensor_order().iter().map(|t| {
        let slot = t.name.starts_with("sopt_");
        let row = if slot { t.shape[2] } else { t.shape[1..].iter().product::<usize>().max(1) };
        let fixed = match t.name {
            "fact_cat" | "fact_num" | "joint" | "preview_opt" | "sopt_cat" | "sopt_num" => 0,
            _ => t.shape[0],
        };
        Plan { name: t.name, row, fixed, category: t.dt == Dt::I64 }
    }).collect()
}

/// Slot a's rows, slot b's, team preview's, facts', and joint options'.
fn counts(block: &[u8]) -> [usize; 5] {
    [block[17].into(), block[18].into(), block[19].into(), u16_at(block, 20), u16_at(block, 22)]
}

fn rows_of(p: &Plan, c: &[usize; 5]) -> usize {
    match p.name {
        "sopt_cat" | "sopt_num" => c[0] + c[1],
        "preview_opt" => c[2],
        "fact_cat" | "fact_num" => c[3],
        "joint" => c[4],
        _ => p.fixed,
    }
}

/// The steps of all records, from the `first`-th of the first record on, `take` of them. `start`: what every block begins with.
fn steps<'a>(records: &[&'a [u8]], first: usize, take: usize, start: &[u8; 16], plan: &[Plan]) -> Option<Vec<Step<'a>>> {
    let mut out = Vec::new();
    for data in records {
        if data.len() < 8 || &data[..4] != MAGIC {
            return None;
        }
        let m = u32_at(data, 4);
        let mut at = 8 + m.checked_mul(HEAD_LEN)?;
        if m == 0 || at > data.len() {
            return None;
        }
        for head in data[8..at].chunks_exact(HEAD_LEN) {
            let (size, n, action, label, foe_n) = (u32_at(head, 0), u32_at(head, 4), u32_at(head, 8), label(head), u32_at(head, 16));
            let (slots, preview) = (usize::from(head[20]) + usize::from(head[21]), head[22] > 0);
            if head[24..].chunks_exact(4).any(|v| !f32::from_le_bytes([v[0], v[1], v[2], v[3]]).is_finite())
                || action >= n || label < -1 || i64::from(label) >= foe_n.max(1) as i64 || (label < 0) != (foe_n == 0)
                || usize::from(head[20]) > SLOT || usize::from(head[21]) > SLOT {
                return None;
            }
            let mut part = |len: usize| {
                let got = data.get(at..at.checked_add(len)?);
                at += len;
                got
            };
            let block = part(size)?;
            let foe = if foe_n == 0 { (&[][..], &[][..], &[][..]) } else {
                (part(slots * 18)?, part(slots * 4)?, part(foe_n * if preview { 8 } else { 4 })?)
            };
            if size < HEADER_LEN || &block[..16] != start || block[16] & !1 != 0 || block[38] != 0 || block[39] != 0 {
                return None;
            }
            let c = counts(block);
            if c.iter().zip(LIMITS).any(|(v, most)| *v > most) || block[26..38].iter().any(|v| *v > 4)
                || c[4] + c[2] != n || (c[4] > 0 && c[2] > 0)
                || HEADER_LEN + plan.iter().map(|p| rows_of(p, &c) * p.row * if p.category { 2 } else { 4 }).sum::<usize>() != size {
                return None;
            }
            out.push(Step { block, head, foe });
        }
        if at != data.len() {
            return None;
        }
    }
    (first + take <= out.len()).then(|| { out.truncate(first + take); out.split_off(first) })
}

/// How many rows a batch of these steps needs; None for a record that isn't as it should be.
pub fn rows(records: &[&[u8]], first: usize, take: usize, start: &[u8; 16]) -> Option<Rows> {
    let mut out = Rows::default();
    for s in steps(records, first, take, start, &plan())? {
        out.legal = out.legal.max(u32_at(s.head, 4) as u32);
        out.facts = out.facts.max(u16_at(s.block, 20) as u32);
        out.foe = out.foe.max(u32_at(s.head, 16) as u32);
    }
    Some(out)
}

/// One step's part of a tensor, written from its front; what is left at the end is zero.
struct Part<'a> {
    left: &'a mut [u8],
}

impl<'a> Part<'a> {
    /// The `i`-th step's `bytes` bytes.
    fn of(tensor: &'a mut [u8], i: usize, bytes: usize) -> Part<'a> {
        Part { left: &mut tensor[i * bytes..(i + 1) * bytes] }
    }

    fn next(&mut self, bytes: usize) -> &'a mut [u8] {
        let (a, b) = std::mem::take(&mut self.left).split_at_mut(bytes);
        self.left = b;
        a
    }

    /// Categories are u16 on the wire and i64 in the batch, numbers f32 in both.
    fn numbers(&mut self, from: &[u8], category: bool) {
        if !category {
            return self.bytes(from);
        }
        for (to, v) in self.next(4 * from.len()).chunks_exact_mut(8).zip(from.chunks_exact(2)) {
            to.copy_from_slice(&i64::from(u16::from_le_bytes([v[0], v[1]])).to_le_bytes());
        }
    }

    fn bytes(&mut self, from: &[u8]) {
        self.next(from.len()).copy_from_slice(from);
    }

    /// The options of two slots, `a` rows of the first, `row` numbers each: slot b's rows start after SLOT rows, not right after slot a's.
    fn slots(&mut self, from: &[u8], a: usize, row: usize, category: bool) {
        let (wire, width) = if category { (2, 8) } else { (4, 4) };
        let (first, second) = from.split_at(a * row * wire);
        self.numbers(first, category);
        self.zeros((SLOT - a) * row * width);
        self.numbers(second, category);
    }

    fn zeros(&mut self, bytes: usize) {
        self.next(bytes).fill(0);
    }

    /// `n` ones, then zeros up to `of`.
    fn ones(&mut self, n: usize, of: usize) {
        self.next(n).fill(1);
        self.zeros(of - n);
    }
}

impl Drop for Part<'_> {
    fn drop(&mut self) {
        self.left.fill(0);
    }
}

/// Fills the batch's tensors: `to` has one for each of `tensor_order()` and then `Extra`'s, categories as i64, numbers as f32, masks as
/// one byte, each of exactly `take` steps at these paddings. `pad`: the padded rows, at least `rows`'. False (and nothing useful written)
/// for a record that isn't as it should be.
pub fn fill(records: &[&[u8]], first: usize, take: usize, start: &[u8; 16], pad: Rows, to: &mut [&mut [u8]]) -> bool {
    let plan = plan();
    let Some(steps) = steps(records, first, take, start, &plan) else { return false };
    let (legal, facts, foe) = (pad.legal as usize, pad.facts as usize, pad.foe as usize);
    if to.len() != plan.len() + EXTRAS || steps.iter().any(|s| u32_at(s.head, 4) > legal || u16_at(s.block, 20) > facts || u32_at(s.head, 16) > foe) {
        return false;
    }
    let (tensors, extra) = to.split_at_mut(plan.len());
    for (i, s) in steps.iter().enumerate() {
        let c = counts(s.block);
        let mut at = HEADER_LEN;
        for (p, to) in plan.iter().zip(tensors.iter_mut()) {
            let (wire, width) = if p.category { (2, 8) } else { (4, 4) };
            let end = at + rows_of(p, &c) * p.row * wire;
            let got = &s.block[at..end];
            at = end;
            let rows = match p.name {
                "sopt_cat" | "sopt_num" => 2 * SLOT,
                "preview_opt" | "joint" => legal,
                "fact_cat" | "fact_num" => facts,
                _ => p.fixed,
            };
            let mut part = Part::of(to, i, rows * p.row * width);
            if p.name.starts_with("sopt_") {
                part.slots(got, c[0], p.row, p.category);
            } else {
                part.numbers(got, p.category);
            }
        }
        let mut one = |e: Extra, bytes: &[u8]| Part::of(extra[e as usize], i, bytes.len()).bytes(bytes);
        let (n, foe_n, preview) = (u32_at(s.head, 4), u32_at(s.head, 16), s.head[22] > 0);
        one(Extra::N, &(n as i64).to_le_bytes());
        one(Extra::Preview, &[u8::from(c[2] > 0)]);
        one(Extra::Action, &(u32_at(s.head, 8) as i64).to_le_bytes());
        one(Extra::Label, &i64::from(label(s.head)).to_le_bytes());
        one(Extra::FoeN, &(foe_n as i64).to_le_bytes());
        for (k, e) in [Extra::Logp, Extra::Value, Extra::Advantage, Extra::Return, Extra::Entropy].into_iter().enumerate() {
            one(e, &s.head[24 + 4 * k..28 + 4 * k]);
        }
        let slots = if foe_n > 0 { [usize::from(s.head[20]), usize::from(s.head[21])] } else { [0, 0] };
        let mut mask = |e: Extra, rows: &[usize], of: usize| {
            let mut part = Part::of(extra[e as usize], i, rows.len() * of);
            rows.iter().for_each(|n| part.ones(*n, of));
        };
        mask(Extra::FactMask, &c[3..4], facts);
        mask(Extra::JointMask, &c[4..], legal);
        mask(Extra::MoveMask, &std::array::from_fn::<usize, 12, _>(|k| s.block[26 + k].into()), 4);
        mask(Extra::PreviewMask, &c[2..3], legal);
        mask(Extra::SoptMask, &c[..2], SLOT);
        mask(Extra::OptMask, &[n], legal);
        mask(Extra::FoeSlotMask, &slots, SLOT);
        mask(Extra::FoeMask, &[foe_n], foe);
        Part::of(extra[Extra::FoeCat as usize], i, 2 * SLOT * 72).slots(s.foe.0, slots[0], 9, true);
        Part::of(extra[Extra::FoeNum as usize], i, 2 * SLOT * 4).slots(s.foe.1, slots[0], 1, false);
        Part::of(extra[Extra::FoeJoint as usize], i, foe * 16).numbers(if preview { &[] } else { s.foe.2 }, true);
        Part::of(extra[Extra::FoePreview as usize], i, foe * 32).numbers(if preview { s.foe.2 } else { &[] }, true);
    }
    true
}
