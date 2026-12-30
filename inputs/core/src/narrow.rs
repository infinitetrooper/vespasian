//! What one player has worked out of the opponent's hidden spreads: per sheet entry, the buckets of its row that are left
//! (engine/src/calc/narrow.js; the calculator does the trying, calc/core/src/hidden.rs). A bucket goes when no member of it
//! could have given what was seen. When none would be left, all of them are back.

use std::collections::BTreeSet;
use vespasian_calc::{battle, hidden, input::Input, Request};

struct Entry {
    row: String,
    left: Vec<usize>,
}

#[derive(Default)]
pub struct Narrowing {
    /// None: no usage statistics for that Pokémon
    entries: Vec<Option<Entry>>,
}

fn all(row: &str) -> Result<Vec<usize>, String> {
    let table = hidden::table()?;
    let buckets = table.rows.get(row).ok_or_else(|| format!("no bucket row {row}"))?;
    Ok((0..buckets.len()).collect())
}

impl Narrowing {
    /// The opponent's rows of the bucket table, by sheet entry. The first ones given stay for the game.
    pub(crate) fn begin(&mut self, rows: &[Option<String>]) -> Result<(), String> {
        for row in rows.iter().skip(self.entries.len()) {
            self.entries.push(row.as_ref().map(|r| Ok::<_, String>(Entry { row: r.clone(), left: all(r)? })).transpose()?);
        }
        Ok(())
    }

    pub(crate) fn left(&self) -> Vec<Option<Vec<usize>>> {
        self.entries.iter().map(|e| e.as_ref().map(|e| e.left.clone())).collect()
    }

    /// What was worked out of entry `k` no longer holds (a belief it rested on has changed).
    pub fn reset(&mut self, k: usize) -> Result<(), String> {
        if let Some(Some(e)) = self.entries.get_mut(k) {
            e.left = all(&e.row)?;
        }
        Ok(())
    }

    fn keep(&mut self, k: usize, kept: &[bool]) -> Result<(), String> {
        let Some(Some(e)) = self.entries.get_mut(k) else { return Ok(()) };
        let mut kept = kept.iter();
        e.left.retain(|_| *kept.next().unwrap_or(&true));
        let table = hidden::table()?;
        if e.left.iter().any(|&b| table.rows[&e.row][b].weight > 0.0) {
            return Ok(());
        }
        self.reset(k)
    }

    /// One hit seen between one of the player's Pokémon and one of the opponent's. `input`: the player's view when the move
    /// began. A hit the calculator can't work out rules nothing out.
    pub fn hit(&mut self, input: &Input, extra: &[String], hit: &Request, seen: hidden::Observation) -> Result<(), String> {
        let Ok(Some(h)) = hidden::find_hidden(input, hit) else { return Ok(()) };
        let Some(Some(e)) = self.entries.get(h.index) else { return Ok(()) };
        match hidden::narrow_hit(input, extra, hit, h, &e.row, &e.left, seen) {
            Ok(out) => self.keep(h.index, &out.kept),
            Err(_) => Ok(()),
        }
    }

    /// Two moves of equal priority seen one after the other, one of each player.
    pub fn order(&mut self, input: &Input, extra: &[String], seen: &hidden::SeenOrder) -> Result<(), String> {
        let k = seen.hidden_index;
        let Some(Some(e)) = self.entries.get(k) else { return Ok(()) };
        let mon = battle::side(input, seen.hidden_slot.0).mons.get(k).ok_or_else(|| format!("no Pokémon {k}"))?;
        let species = hidden::stats_species(mon);
        let table = hidden::table()?;
        let (mut lens, mut flat) = (Vec::new(), Vec::new());
        for b in &table.rows[&e.row] {
            let members: BTreeSet<[i32; 6]> = b.members.iter().map(|m| hidden::spread_stats(species, m.nature, &m.sp)
                .ok_or(hidden::CAUSE_NO_SPECIES)).collect::<Result<_, _>>()?;
            lens.push(members.len() as u32);
            flat.extend(members.into_iter().flatten());
        }
        let left: Vec<u32> = e.left.iter().map(|&b| b as u32).collect();
        let (_, kept) = hidden::narrow_order(input.clone(), extra, seen, &lens, &flat, &left).map_err(|e| e.to_string())?;
        self.keep(k, &kept)
    }
}
