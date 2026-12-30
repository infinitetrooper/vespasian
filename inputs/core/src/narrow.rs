//! What one player has worked out of the opponent's hidden spreads: per sheet entry, the buckets of its row that are left
//! (engine/src/calc/narrow.js; the calculator does the trying, calc/core/src/hidden.rs). A bucket goes when no member of it
//! could have given what was seen. When none would be left, all of them are back.

use crate::ids::{Dex, Sym};
use serde::Deserialize;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use vespasian_calc::{battle, facts, hidden, input::Input, Request};

/// Which row of the bucket table a species has.
pub struct Rows {
    by_species: HashMap<Sym, String>,
}

impl Rows {
    /// Loads the bucket table into the calculator, with its facts of the dictionary.
    pub fn load(json: &str, dex: &Dex) -> Result<Rows, String> {
        #[derive(Deserialize)]
        struct Table {
            stats_table_sha256: String,
            pool: Vec<String>,
            megas: BTreeMap<String, String>,
        }
        let t: Table = serde_json::from_str(json).map_err(|e| format!("bucket table: {e}"))?;
        hidden::load_table(json)?;
        let table = hidden::table()?;
        let mut names: Vec<String> = table.rows.keys().cloned().collect();
        names.sort();
        let (mut offsets, mut weights) = (vec![0], Vec::new());
        for n in &names {
            weights.extend(table.rows[n].iter().map(|b| b.weight));
            offsets.push(weights.len() as u32);
        }
        let data = include_str!("../../data/facts.json");
        facts::load_data(&data.replacen("\"key\":\"", &format!("\"key\":\"{}:", t.stats_table_sha256), 1), &names, &offsets, &weights)?;

        let id = |name: &str| dex.find(&name.to_ascii_lowercase().replace(|c: char| !c.is_ascii_alphanumeric(), ""));
        let pool: HashMap<Sym, &String> = t.pool.iter().filter_map(|n| Some((id(n)?, n))).collect();
        let megas: HashMap<Sym, &String> = t.megas.iter().filter_map(|(m, n)| Some((id(m)?, n))).collect();
        let row = |s: Sym| {
            let sp = dex.species(s)?;
            if let Some(name) = megas.get(&sp.id) {
                return t.pool.contains(name).then_some(*name);
            }
            // a form without a row has its base form's, when their types and stats are the same
            let base = dex.species(sp.base)?;
            pool.get(&sp.id).or_else(|| pool.get(&sp.base).filter(|_| base.types == sp.types && base.stats == sp.stats)).copied()
        };
        Ok(Rows { by_species: (0..dex.len()).map(|i| Sym(i as u32)).filter_map(|s| Some((s, row(s)?.clone()))).collect() })
    }

    /// None: no usage statistics for that Pokémon.
    pub fn of(&self, species: Sym) -> Option<&String> {
        self.by_species.get(&species)
    }
}

struct Entry {
    row: String,
    left: Vec<usize>,
}

#[derive(Default)]
pub struct Narrowing {
    /// by sheet entry; None: no usage statistics for that Pokémon
    entries: Vec<Option<Entry>>,
}

fn all(row: &str) -> Result<Vec<usize>, String> {
    let table = hidden::table()?;
    let buckets = table.rows.get(row).ok_or_else(|| format!("no bucket row {row}"))?;
    Ok((0..buckets.len()).collect())
}

fn entry(rows: &Rows, species: Sym) -> Result<Option<Entry>, String> {
    rows.of(species).map(|r| Ok(Entry { row: r.clone(), left: all(r)? })).transpose()
}

impl Narrowing {
    /// The opponent's sheet, by species: the entries not known yet start with every bucket of their row.
    pub fn begin(&mut self, rows: &Rows, sheet: impl Iterator<Item = Sym>) -> Result<(), String> {
        for species in sheet.skip(self.entries.len()) {
            self.entries.push(entry(rows, species)?);
        }
        Ok(())
    }

    pub fn known(&self, k: usize) -> bool {
        matches!(self.entries.get(k), Some(Some(_)))
    }

    /// Per entry its row, and the buckets left of it.
    pub fn rows(&self) -> Vec<Option<String>> {
        self.entries.iter().map(|e| e.as_ref().map(|e| e.row.clone())).collect()
    }

    pub fn left(&self) -> Vec<Option<Vec<usize>>> {
        self.entries.iter().map(|e| e.as_ref().map(|e| e.left.clone())).collect()
    }

    /// What was worked out of entry `k` no longer holds (a belief it rested on has changed, or its species was shown).
    pub fn reset(&mut self, k: usize, rows: &Rows, species: Sym) -> Result<(), String> {
        if let Some(e) = self.entries.get_mut(k) {
            *e = entry(rows, species)?;
        }
        Ok(())
    }

    fn keep(&mut self, k: usize, kept: &[bool]) -> Result<(), String> {
        let Some(Some(e)) = self.entries.get_mut(k) else { return Ok(()) };
        let mut kept = kept.iter();
        e.left.retain(|_| *kept.next().unwrap_or(&true));
        let table = hidden::table()?;
        if !e.left.iter().any(|&b| table.rows[&e.row][b].weight > 0.0) {
            e.left = all(&e.row)?;
        }
        Ok(())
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
