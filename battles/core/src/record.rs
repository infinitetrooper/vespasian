//! What the learner is given of a finished game: one record for each side that learns, with every decision's block as the model saw
//! it, the numbers of its answer, and the opponent's options of the same round for the opponent guess. The same content as
//! vespasian/model5/pack.py's records (made there from a trajectory by opp.py, ppo.gae and pack5), laid out flat;
//! `pack.read_flat` reads it.
//!
//!   0  'VTR1'   4  u32 steps   8  a `Head` for each step, then for each step its block and, with a label, the opponent's part:
//!      its slot options' categories (u16, 9 a row; Pokémon named by the learner's places, fact links 0), their numbers (f32), and
//!      its options (u16, 2 a row, 4 at team preview)
//! Little-endian throughout.

use vespasian_encoder::layout::{self as L, Dt};
use vespasian_encoder::wire::{tensor_order, HEADER_LEN};

pub const MAGIC: &[u8; 4] = b"VTR1";
/// Bytes of a step's head: block length, choices, choice, label (-1 for none), the opponent's choices, its rows of slot a and slot b
/// (u8 each), whether it was at team preview (u8), a zero, then log chance, win chance, advantage, return, entropy (f32).
pub const HEAD_LEN: usize = 44;
const SOPT_WIDTH: usize = 9;
const TOKEN_COLUMNS: [usize; 3] = [L::col(L::SOPT_CAT, "actor"), L::col(L::SOPT_CAT, "target"), L::col(L::SOPT_CAT, "switch_in")];
const FACT_COLUMNS: [usize; 2] = [L::col(L::SOPT_CAT, "fact_link1"), L::col(L::SOPT_CAT, "fact_link2")];

/// The model's numbers for its answer: the log chance of the choice, the win chance, the policy's entropy. Not finite when the choice
/// was drawn without the model; its game is then not learned from.
#[derive(Clone, Copy, Debug)]
pub struct Numbers {
    pub logp: f64,
    pub value: f64,
    pub entropy: f64,
}

impl Numbers {
    pub fn finite(&self) -> bool {
        self.logp.is_finite() && self.value.is_finite() && self.entropy.is_finite()
    }
}

/// A decision of a game that is learned from.
#[derive(Clone, Debug)]
pub struct Kept {
    pub side: usize,
    pub round: u32,
    pub n: u32,
    pub places: Vec<String>,
    pub block: Vec<u8>,
    pub numbers: Option<Numbers>,
}

/// One choice that counted: the decision (its place in the game's `Kept`s) and the answer.
#[derive(Clone, Copy, Debug)]
pub struct Played {
    pub kept: usize,
    pub choice: usize,
}

/// A block's row counts, and where its options are.
struct Parts<'a> {
    slots: [usize; 2],
    preview: bool,
    cats: &'a [u8],
    nums: &'a [u8],
    options: &'a [u8],
}

fn parts(block: &[u8]) -> Option<Parts<'_>> {
    let two = |i: usize| block.get(i..i + 2).map(|b| usize::from(u16::from_le_bytes([b[0], b[1]])));
    let (slots, preview) = ([usize::from(*block.get(17)?), usize::from(*block.get(18)?)], usize::from(*block.get(19)?));
    let (facts, joint) = (two(20)?, two(22)?);
    let mut at = HEADER_LEN;
    let (mut cats, mut nums, mut options): (&[u8], &[u8], &[u8]) = (&[], &[], &[]);
    for t in tensor_order() {
        let row: usize = if t.name.starts_with("sopt_") { t.shape[2] } else { t.shape[1..].iter().product() };
        let rows = match t.name {
            "fact_cat" | "fact_num" => facts,
            "joint" => joint,
            "preview_opt" => preview,
            "sopt_cat" | "sopt_num" => slots[0] + slots[1],
            _ => t.shape[0],
        };
        let end = at + rows * row * if t.dt == Dt::I64 { 2 } else { 4 };
        let part = block.get(at..end)?;
        match t.name {
            "sopt_cat" => cats = part,
            "sopt_num" => nums = part,
            "joint" if preview == 0 => options = part,
            "preview_opt" if preview > 0 => options = part,
            _ => {}
        }
        at = end;
    }
    (at == block.len() && (preview == 0 || joint == 0)).then_some(Parts { slots, preview: preview > 0, cats, nums, options })
}

/// For each place of the opponent's (0 none, then 1 to 12), the learner's place of the same Pokémon.
fn places(theirs: &[String], mine: &[String]) -> [Option<u16>; L::N_TOKENS + 1] {
    let mut out = [None; L::N_TOKENS + 1];
    out[0] = Some(0);
    for (o, place) in out[1..].iter_mut().zip(theirs) {
        let Some((side, key)) = place.split_once(':') else { continue };
        let other = if side == "own" { "opp" } else { "own" };
        *o = mine.iter().position(|m| m.split_once(':') == Some((other, key))).map(|j| j as u16 + 1);
    }
    out
}

/// The opponent's part of a step, or why it can't be said in the learner's places.
fn opponent(op: &Kept, me: &Kept, out: &mut Vec<u8>) -> Result<([usize; 2], bool), String> {
    let p = parts(&op.block).ok_or("a block that can't be taken apart")?;
    let width = if p.preview { 4 } else { 2 };
    if p.options.len() != op.n as usize * width * 2 {
        return Err(format!("a decision with {} choices and {} bytes of options", op.n, p.options.len()));
    }
    let lut = places(&op.places, &me.places);
    let moved = |v: &[u8]| -> Result<[u8; 2], String> {
        let v = usize::from(u16::from_le_bytes([v[0], v[1]]));
        lut.get(v).copied().flatten().map(u16::to_le_bytes)
            .ok_or_else(|| format!("the opponent's place {v} ({:?}) is none of the learner's: {:?}", op.places.get(v.wrapping_sub(1)), me.places))
    };
    let from = out.len();
    out.extend_from_slice(p.cats);
    for row in out[from..].chunks_exact_mut(2 * SOPT_WIDTH) {
        for c in TOKEN_COLUMNS {
            let new = moved(&row[2 * c..2 * c + 2])?;
            row[2 * c..2 * c + 2].copy_from_slice(&new);
        }
        for c in FACT_COLUMNS {
            row[2 * c..2 * c + 2].fill(0);
        }
    }
    out.extend_from_slice(p.nums);
    if p.preview {
        for v in p.options.chunks_exact(2) {
            out.extend_from_slice(&moved(v)?);
        }
    } else {
        out.extend_from_slice(p.options);
    }
    Ok((p.slots, p.preview))
}

/// Advantages with smoothing `lam` and discount 1, and returns: vespasian/train/ppo.py's gae, operation for operation.
fn gae(values: &[f64], reward: f64, lam: f64) -> Vec<(f64, f64)> {
    let (mut next_value, mut next) = (reward, 0.0);
    let mut out: Vec<(f64, f64)> = values.iter().rev().map(|v| {
        next = (next_value - v) + lam * next;
        next_value = *v;
        (next, next + v)
    }).collect();
    out.reverse();
    out
}

/// Appends the record of `side`, whose game ended with `reward` (1, 0.5 or 0, or its win estimate when the game was ended as decided), and says how many steps it has; nothing for none.
/// `played`: every choice of the game that counted, in order. `lams`: the smoothing of the advantages, and of the returns.
pub fn write(kept: &[Kept], played: &[Played], side: usize, reward: f64, lams: [f64; 2], out: &mut Vec<u8>) -> Result<usize, String> {
    let mine: Vec<&Played> = played.iter().filter(|p| kept[p.kept].side == side).collect();
    if mine.is_empty() {
        return Ok(0);
    }
    let numbers = mine.iter().map(|p| kept[p.kept].numbers.ok_or("a choice without its numbers")).collect::<Result<Vec<_>, _>>()?;
    let values: Vec<f64> = numbers.iter().map(|x| x.value).collect();
    let targets = gae(&values, reward, lams[0]).into_iter().zip(gae(&values, reward, lams[1])).map(|((advantage, _), (_, back))| (advantage, back));
    out.extend_from_slice(MAGIC);
    out.extend_from_slice(&(mine.len() as u32).to_le_bytes());
    let heads = out.len();
    out.resize(heads + HEAD_LEN * mine.len(), 0);
    for (i, ((p, x), (advantage, back))) in mine.iter().zip(&numbers).zip(targets).enumerate() {
        let me = &kept[p.kept];
        out.extend_from_slice(&me.block);
        let foe = played.iter().find(|o| kept[o.kept].side != side && kept[o.kept].round == me.round);
        let (label, n, slots, preview) = match foe {
            Some(o) => {
                let (slots, preview) = opponent(&kept[o.kept], me, out)?;
                (o.choice as i32, kept[o.kept].n, slots, preview)
            }
            None => (-1, 0, [0, 0], false),
        };
        let mut head = Vec::with_capacity(HEAD_LEN);
        for v in [me.block.len() as u32, me.n, p.choice as u32, label as u32, n] {
            head.extend_from_slice(&v.to_le_bytes());
        }
        head.extend_from_slice(&[slots[0] as u8, slots[1] as u8, preview.into(), 0]);
        for v in [x.logp, x.value, advantage, back, x.entropy] {
            head.extend_from_slice(&(v as f32).to_le_bytes());
        }
        out[heads + i * HEAD_LEN..heads + (i + 1) * HEAD_LEN].copy_from_slice(&head);
    }
    Ok(mine.len())
}
