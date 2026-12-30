//! What the model's rows say of a name: its numbers in the dictionary, and a move's own columns. Every value is asked of the
//! encoder (encoder/core) itself, once, when the process starts: positions made for the purpose name each entry of the
//! dictionary, and its columns are read off the arrays. Tables::load there checks the files.

use crate::ids::{Dex, Ids, Sym};
use std::path::Path;
use std::sync::Arc;
use vespasian_encoder::enc::{encode_pos, Pos};
use vespasian_encoder::layout::{self as L, col};
use vespasian_encoder::py;
use vespasian_encoder::pyjson::{self, Value};
use vespasian_encoder::tables;

pub const MON_CAT: usize = L::MON_CAT.len();
pub const MON_NUM: usize = L::MON_NUM.len();
pub const MOVE_CAT: usize = L::MOVE_CAT.len();
pub const MOVE_NUM: usize = L::MOVE_NUM.len();
pub const FIELD_CAT: usize = L::FIELD_CAT.len();

/// The number of a name the player does not know, and of one there is none of.
pub const UNKNOWN: u16 = 1;

const STATS: [&str; 6] = ["hp", "atk", "def", "spa", "spd", "spe"];

#[derive(Clone, Copy)]
pub struct MoveRow {
    pub cat: [u16; MOVE_CAT],
    pub num: [f32; MOVE_NUM],
}

/// What a Mega Stone makes of one species: the columns from mega_species and from mega_base_hp on.
#[derive(Clone, Copy)]
pub struct MegaRow {
    species: u16,
    pub cat: [u16; 5],
    pub base: [f32; 6],
}

/// By Sym; 0: the dictionary does not have it.
type Column<T> = Vec<T>;

pub struct Rows {
    pub schema_id: [u8; 8],
    species: Column<u16>,
    /// its number and its description's
    items: Column<[u16; 2]>,
    abilities: Column<[u16; 2]>,
    types: Column<u16>,
    move_at: Column<u16>,
    moves: Vec<MoveRow>,
    stones: Column<Option<Vec<MegaRow>>>,
    /// the field's columns that never change (regulation, mechanic)
    pub field: [u16; FIELD_CAT],
}

fn text(v: &Value) -> Result<&str, String> {
    match v {
        Value::Str(s) => Ok(s),
        other => Err(format!("dictionary.json: {other:?} is not a text")),
    }
}

/// The entries of a category: their keys, and themselves.
fn entries<'a>(dict: &'a Value, category: &str) -> Result<Vec<(&'a str, &'a Value)>, String> {
    let c = py::idx(py::idx(dict, "categories")?, category)?;
    let Value::List(list) = py::idx(c, "entries")? else { return Err(format!("dictionary.json: {category}")) };
    list.iter().map(|e| Ok((text(py::idx(e, "key")?)?, e))).collect()
}

/// A Pokémon of a made-up position.
fn mon(key: usize, species: &str, item: &str, ability: &str, types: &[&str], moves: &[&str], more: &str) -> String {
    let list = |xs: Vec<String>| format!("[{}]", xs.join(","));
    let types = list(types.iter().map(|t| format!("{t:?}")).collect());
    let moves = list(moves.iter().map(|m| format!("{{\"id\":{m:?}}}")).collect());
    let base = STATS.map(|s| format!("\"{s}\":1")).join(",");
    format!("{{\"key\":\"k{key}\",\"name\":\"n{key}\",\"species\":{species:?},\"item\":{item},\"ability\":{ability:?},\"types\":{types},\"moves\":{moves},\
        \"baseStats\":{{{base}}},\"seen\":\"field\"{more}}}")
}

fn ask(t: &tables::Tables, own: &[String], opp: &[String]) -> Result<Pos, String> {
    let revealed = vec!["{\"item\":false}"; opp.len()].join(",");
    let obs = format!("{{\"v\":1,\"side\":\"p1\",\"rules\":\"closed\",\"own\":[{}],\"opp\":[{}],\"revealed\":[{revealed}]}}", own.join(","), opp.join(","));
    encode_pos(t, &obs, "[]", None, false)
}

fn small(v: i64) -> u16 {
    v as u16 // (Tables::load checks that every number fits)
}

impl Rows {
    pub fn load(root: &Path, dex: &Arc<Dex>) -> Result<Rows, String> {
        let t = tables::Tables::load(root)?;
        let body = std::fs::read_to_string(root.join("data/dictionary.json")).map_err(|e| format!("data/dictionary.json: {e}"))?;
        let dict = pyjson::parse(&body)?;
        let n = dex.len();
        let at = |id: &str| dex.find(id).map(|s| s.0 as usize).ok_or_else(|| format!("dex.json has no {id}: run node engine/tools/inputs_gen.js"));

        let species = entries(&dict, "species")?;
        let mut names: Vec<&str> = species.iter().map(|e| e.0).collect();
        if let Some(Value::Object(aliases)) = py::get(py::idx(py::idx(&dict, "categories")?, "species")?, "aliases")? {
            names.extend(aliases.iter().map(|(alias, _)| alias.as_ref() as &str));
        }
        let keys = |category: &str| -> Result<Vec<&str>, String> { Ok(entries(&dict, category)?.into_iter().map(|e| e.0).collect()) };
        let (items, abilities, types, moves) = (keys("items")?, keys("abilities")?, keys("types")?, keys("moves")?);
        let mut out = Rows { schema_id: t.schema_id, species: vec![0; n], items: vec![[0; 2]; n], abilities: vec![[0; 2]; n], types: vec![0; n],
            move_at: vec![0; n], moves: Vec::with_capacity(moves.len()), stones: vec![None; n], field: [0; FIELD_CAT] };

        let get = |list: &[&'_ str], i: usize| -> String { list.get(i).map_or(String::new(), |s| s.to_string()) };
        let count = names.len().max(items.len()).max(abilities.len()).max(types.len()).max(moves.len().div_ceil(L::N_MOVES));
        for from in (0..count).step_by(6) {
            let mons: Vec<String> = (from..count.min(from + 6)).map(|i| {
                let four: Vec<&str> = moves.iter().skip(i * L::N_MOVES).take(L::N_MOVES).copied().collect();
                mon(i, &get(&names, i), &format!("{:?}", get(&items, i)), &get(&abilities, i), &[&get(&types, i)], &four, "")
            }).collect();
            let p = ask(&t, &mons, &[])?;
            for (k, i) in (from..count.min(from + 6)).enumerate() {
                let c = |name: &str| small(p.mon_cat[k * MON_CAT + col(L::MON_CAT, name)]);
                if let Some(x) = names.get(i) {
                    out.species[at(x)?] = c("species");
                }
                if let Some(x) = items.get(i) {
                    out.items[at(x)?] = [c("item"), c("item_vec")];
                }
                if let Some(x) = abilities.get(i) {
                    out.abilities[at(x)?] = [c("ability"), c("ability_vec")];
                }
                if let Some(x) = types.get(i) {
                    out.types[at(x)?] = c("type1");
                }
                for (j, x) in moves.iter().skip(i * L::N_MOVES).take(L::N_MOVES).enumerate() {
                    let row = k * L::N_MOVES + j;
                    let mut m = MoveRow { cat: std::array::from_fn(|q| small(p.move_cat[row * MOVE_CAT + q])),
                        num: std::array::from_fn(|q| p.move_num[row * MOVE_NUM + q]) };
                    for own in ["pp_frac", "disabled", "revealed", "move_known"] {
                        m.num[col(L::MOVE_NUM, own)] = 0.0; // of the Pokémon that has the move, not the move's
                    }
                    out.moves.push(m);
                    out.move_at[at(x)?] = out.moves.len() as u16;
                }
            }
            out.field = std::array::from_fn(|q| small(p.field_cat[q]));
        }

        // what each Mega Stone, when it is only a guess, makes of the species it can be on
        for (stone, e) in entries(&dict, "items")? {
            if !py::opt_truthy(py::get(e, "megaStone")?) {
                continue;
            }
            let mut from = Vec::new();
            if let Value::List(forms) = py::or_list(py::get(e, "mega_forms")?) {
                for f in forms {
                    from.push(text(py::idx(f, "from")?)?);
                }
            }
            let mut on = Vec::new();
            for (key, s) in &species {
                if from.contains(&text(py::idx(s, "name")?)?) || from.contains(&text(py::idx(s, "baseSpecies")?)?) {
                    on.push(*key);
                }
            }
            let mut list = Vec::with_capacity(on.len());
            for some in on.chunks(6) {
                let guess = format!(",\"belief\":{{\"item\":{stone:?},\"itemP\":1}}");
                let mons: Vec<String> = some.iter().enumerate().map(|(i, s)| mon(i, s, "null", "", &[], &[], &guess)).collect();
                let p = ask(&t, &[], &mons)?;
                for k in 6..6 + some.len() {
                    let c = |q: usize| small(p.mon_cat[k * MON_CAT + q]);
                    let num = |q: usize| p.mon_num[k * MON_NUM + q];
                    list.push(MegaRow { species: c(col(L::MON_CAT, "species")), cat: std::array::from_fn(|q| c(col(L::MON_CAT, "mega_species") + q)),
                        base: std::array::from_fn(|q| num(col(L::MON_NUM, "mega_base_hp") + q)) });
                }
            }
            out.stones[at(stone)?] = Some(list);
        }
        Ok(out)
    }

    fn known<T: Copy>(list: &[T], s: Sym, none: T, missing: impl Fn(&T) -> bool, what: &str, ids: &Ids) -> Result<T, String> {
        if !s.some() {
            return Ok(none);
        }
        list.get(s.0 as usize).copied().filter(|x| !missing(x)).ok_or_else(|| format!("{what} {} is not in the dictionary", ids.text(s)))
    }

    pub fn species(&self, s: Sym, ids: &Ids) -> Result<u16, String> {
        Self::known(&self.species, s, 0, |x| *x == 0, "species", ids)
    }
    pub fn type_of(&self, s: Sym, ids: &Ids) -> Result<u16, String> {
        Self::known(&self.types, s, 0, |x| *x == 0, "type", ids)
    }
    /// (its number, its description's); None: not known to the player.
    pub fn item(&self, s: Option<Sym>, ids: &Ids) -> Result<[u16; 2], String> {
        s.map_or(Ok([UNKNOWN, 0]), |s| Self::known(&self.items, s, [0; 2], |x| x[0] == 0, "item", ids))
    }
    pub fn ability(&self, s: Option<Sym>, ids: &Ids) -> Result<[u16; 2], String> {
        s.map_or(Ok([UNKNOWN, 0]), |s| Self::known(&self.abilities, s, [0; 2], |x| x[0] == 0, "ability", ids))
    }
    pub fn mov(&self, s: Sym, ids: &Ids) -> Result<&MoveRow, String> {
        let i = Self::known(&self.move_at, s, 0, |x| *x == 0, "move", ids)?;
        self.moves.get((i as usize).wrapping_sub(1)).ok_or_else(|| "a move without a name".into())
    }
    /// The number the history gives a move: unknown for one the dictionary lacks.
    pub fn past_move(&self, s: Sym) -> u16 {
        if !s.some() {
            return 0;
        }
        match self.move_at.get(s.0 as usize) {
            Some(i) if *i > 0 => self.moves[*i as usize - 1].cat[0],
            _ => UNKNOWN,
        }
    }
    /// What an item makes of species number `species`: None when it is no Mega Stone.
    pub fn stone(&self, item: Sym, species: u16) -> Option<Option<&MegaRow>> {
        Some(self.stones.get(item.0 as usize)?.as_ref()?.iter().find(|m| m.species == species))
    }
}
