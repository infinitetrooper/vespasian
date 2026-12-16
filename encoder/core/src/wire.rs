//! The compact wire block one decision's arrays travel in (layout: docs/verification/phase-4.md, "Rust encoder",
//! "Wire format"; read by vespasian/rsenc/wire.py). Little-endian throughout.
//!   0  'V4EN'          4  u16 wire version   6  u16 schema version   8  8 bytes: schema.json's sha256, first 8
//!   16 u8 flags (bit 0: names hidden)   17 u8 rows of slot a's options   18 u8 rows of slot b's   19 u8 preview rows
//!   20 u16 fact rows   22 u16 joint rows   24 u16 facts left out (Illusion)   26 12 x u8 moves per token
//!   38 u16 zero        40 the tensors in sorted-name order, masks left out (they follow from the counts):
//!      categorical columns as u16, numbers as f32, padded tensors only their used rows

use crate::enc::Pos;
use crate::layout::{self as L, Dt};
use crate::tables::Tables;
use crate::SCHEMA_VERSION;

pub const MAGIC: &[u8; 4] = b"V4EN";
pub const WIRE_VERSION: u16 = 1;
pub const HEADER_LEN: usize = 40;

/// Rows of a padded tensor that are sent: None = the whole tensor; Some(n) = the first n rows (sopt_*: per slot).
fn used_rows(name: &str, p: &Pos) -> Option<usize> {
    match name {
        "fact_cat" | "fact_num" => Some(p.n_facts),
        "joint" => Some(p.n_joint),
        "preview_opt" => Some(p.n_preview),
        _ => None,
    }
}

fn put_cat(out: &mut Vec<u8>, xs: &[i64]) -> Result<(), String> {
    for &v in xs {
        if !(0..65_536).contains(&v) {
            return Err(format!("a categorical value {} does not fit the wire block's u16", v));
        }
        out.extend_from_slice(&(v as u16).to_le_bytes());
    }
    Ok(())
}

fn put_num(out: &mut Vec<u8>, xs: &[f32]) {
    for &v in xs {
        out.extend_from_slice(&v.to_le_bytes());
    }
}

/// The tensors the block carries, in sorted-name order (masks left out).
pub fn tensor_order() -> Vec<&'static L::Tensor> {
    let mut ts: Vec<&L::Tensor> = L::TENSORS.iter().filter(|t| t.dt != Dt::Bool).collect();
    ts.sort_by(|a, b| a.name.cmp(b.name));
    ts
}

pub fn write(t: &Tables, p: &Pos) -> Result<Vec<u8>, String> {
    let mut out = Vec::with_capacity(16_384);
    out.extend_from_slice(MAGIC);
    out.extend_from_slice(&WIRE_VERSION.to_le_bytes());
    out.extend_from_slice(&(SCHEMA_VERSION as u16).to_le_bytes());
    out.extend_from_slice(&t.schema_id);
    out.push(p.hidden as u8);
    out.push(p.n_sopt[0] as u8);
    out.push(p.n_sopt[1] as u8);
    out.push(p.n_preview as u8);
    out.extend_from_slice(&(p.n_facts as u16).to_le_bytes());
    out.extend_from_slice(&(p.n_joint as u16).to_le_bytes());
    out.extend_from_slice(&(p.dropped_illusion.min(65_535) as u16).to_le_bytes());
    out.extend_from_slice(&p.moves_per_token);
    out.extend_from_slice(&0u16.to_le_bytes());
    debug_assert_eq!(out.len(), HEADER_LEN);
    for ts in tensor_order() {
        let width: usize = ts.shape[1..].iter().product::<usize>().max(1);
        let row = if ts.shape.len() == 1 { 1 } else { width };
        match (ts.name, ts.dt) {
            ("sopt_cat", _) | ("sopt_num", _) => {
                let w = ts.shape[2];
                for slot in 0..2 {
                    let a = slot * L::N_SOPT * w;
                    let b = a + p.n_sopt[slot] * w;
                    if ts.dt == Dt::I64 {
                        put_cat(&mut out, &p.cat(ts.name)[a..b])?;
                    } else {
                        put_num(&mut out, &p.num(ts.name)[a..b]);
                    }
                }
            }
            (name, Dt::I64) => {
                let a = p.cat(name);
                let n = used_rows(name, p).map_or(a.len(), |r| r * row);
                put_cat(&mut out, &a[..n])?;
            }
            (name, _) => {
                let a = p.num(name);
                let n = used_rows(name, p).map_or(a.len(), |r| r * row);
                put_num(&mut out, &a[..n]);
            }
        }
    }
    Ok(out)
}
