//! The compact wire block one decision's arrays travel in (layout: docs/verification/phase-4.md, "Rust encoder",
//! "Wire format"; read by vespasian/rsenc/wire.py). Little-endian throughout.
//!   0  'V4EN'          4  u16 wire version   6  u16 schema version   8  8 bytes: schema.json's sha256, first 8
//!   16 u8 flags (bit 0: names hidden)   17 u8 rows of slot a's options   18 u8 rows of slot b's   19 u8 preview rows
//!   20 u16 fact rows   22 u16 joint rows   24 u16 facts left out (Illusion)   26 12 x u8 moves per token
//!   38 u16 zero        40 the tensors in sorted-name order, masks left out (they follow from the counts):
//!      categorical columns as u16, numbers as f32, padded tensors only their used rows

pub const MAGIC: &[u8; 4] = b"V4EN";
pub const WIRE_VERSION: u16 = 1;
pub const HEADER_LEN: usize = 40;
