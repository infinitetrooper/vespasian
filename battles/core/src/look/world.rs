//! A battle that stands at a turn's choices, from the text engine/src/lookahead/translate.js makes of one of look-ahead's own
//! Showdown battles (build.js). What the text can hold is what build.js can build; anything else is an error with its name.

use pikapro::data::{Dex, Stat, Stats, Type, TypeSet};
use pikapro::state::{
    BattleState, DamagedBy, MoveResult, PokemonState, Position, PseudoWeather, SideCondition, SideId, Status, Terrain, Volatiles, Weather,
};
use pikapro::stats::calc_stat;
use pikapro::{Battle, BattleOptions, Format, Gimmick, Request, Setup};
use pikapro_protocol::{parse_seed, unpack_team, TeamSheet};
use serde::Deserialize;

/// A Pokémon: its side and its place on the sheet.
type Who = (u8, u8);

#[derive(Deserialize)]
pub struct Text {
    /// packed, in sheet order, natures and Stat Points included
    pub teams: [String; 2],
    turn: u16,
    last_move: Option<String>,
    sides: [Side; 2],
    weather: Option<(String, u8, Option<Who>)>,
    terrain: Option<(String, u8)>,
    /// Trick Room and the like in the order they started: id, turns left, who started it
    rooms: Vec<(String, u8, Option<Who>)>,
}

#[derive(Deserialize)]
struct Side {
    mons: Vec<Mon>,
    /// in the order they started: id, turns left or layers
    conditions: Vec<(String, u8)>,
    fainted: u8,
    fainted_last_turn: bool,
    mega_used: bool,
}

/// One Pokémon, by the names of Showdown's fields where they are the same.
#[derive(Deserialize)]
struct Mon {
    /// its place on the sheet
    k: u8,
    species: String,
    base_species: String,
    types: Vec<String>,
    added_type: String,
    hp: u16,
    maxhp: u16,
    /// Attack, Defense, Special Attack, Special Defense, Speed
    stats: [u16; 5],
    speed: i32,
    status: String,
    /// turns left asleep or frozen, or the stage of bad poison
    status_n: u8,
    status_by: Option<Who>,
    boosts: [i8; 7],
    item: String,
    last_item: String,
    ability: String,
    base_ability: String,
    /// by move slot: PP left, and whether it was used in this stay
    pp: Vec<(u8, bool)>,
    vols: Vec<Vol>,
    active_turns: u16,
    active_move_actions: u8,
    last_move: Option<(String, String)>,
    last_aim: i8,
    /// 0 none, 1 null, 2 false, 3 true
    last_turn: u8,
    times_attacked: u8,
    newly_switched: bool,
    raised: bool,
    lowered: bool,
    ate_berry: bool,
    known_type: bool,
    can_mega: Option<String>,
    hits: Vec<Hit>,
    ability_order: u16,
    item_order: u16,
    protean: bool,
    fallen: u8,
    counter: u8,
    berry_weaken: bool,
    unnerved: bool,
    seek: bool,
    gluttony: bool,
    syrup: bool,
    hero: bool,
    bond: bool,
}

#[derive(Deserialize)]
struct Hit {
    by: Who,
    /// 'p1a'
    slot: String,
    /// none: the entry has no number
    damage: Option<u16>,
}

/// A volatile, with the fields its rule in build.js gives it.
#[derive(Default, Deserialize)]
#[serde(default)]
struct Vol {
    id: String,
    /// turns left
    turns: u8,
    /// how many, how much, how long: the one number it has besides
    n: u32,
    m: String,
    by: Option<Who>,
    slot: String,
    aim: i8,
}

const PLAIN: [(&str, u128); 15] = [
    ("glaiverush", Volatiles::GLAIVE_RUSH),
    ("unburden", Volatiles::UNBURDEN),
    ("flashfire", Volatiles::FLASH_FIRE),
    ("focusenergy", Volatiles::FOCUS_ENERGY),
    ("aquaring", Volatiles::AQUA_RING),
    ("ingrain", Volatiles::INGRAIN),
    ("curse", Volatiles::CURSE),
    ("torment", Volatiles::TORMENT),
    ("smackdown", Volatiles::SMACK_DOWN),
    ("minimize", Volatiles::MINIMIZE),
    ("charge", Volatiles::CHARGE),
    ("saltcure", Volatiles::SALT_CURE),
    ("destinybond", Volatiles::DESTINY_BOND),
    ("gastroacid", Volatiles::GASTRO_ACID),
    ("commanding", Volatiles::COMMANDING),
];

fn side(i: u8) -> SideId {
    if i == 0 { SideId::P1 } else { SideId::P2 }
}

fn no(what: &str, name: &str) -> String {
    format!("{what}:{name}")
}

/// 'p1a'
fn slot(text: &str) -> Result<Position, String> {
    let s = match text.get(..2) {
        Some("p1") => SideId::P1,
        Some("p2") => SideId::P2,
        _ => return Err(no("slot", text)),
    };
    match text.get(2..) {
        Some("a") => Ok(Position::new(s, 0)),
        Some("b") => Ok(Position::new(s, 1)),
        _ => Err(no("slot", text)),
    }
}

fn type_of(name: &str) -> Result<Type, String> {
    Type::from_name(name).ok_or_else(|| no("type", name))
}

impl Mon {
    fn put(&self, me: u8, mon: &mut PokemonState, dex: &Dex) -> Result<(), String> {
        let species = |name: &str| dex.species_by_name(name).ok_or_else(|| no("species", name));
        let mv = |name: &str| dex.move_by_name(name).ok_or_else(|| no("move", name));
        let ability = |name: &str| dex.ability_by_name(name).ok_or_else(|| no("ability", name));
        let item = |name: &str| (!name.is_empty()).then(|| dex.item_by_name(name).ok_or_else(|| no("item", name))).transpose();

        // the form it has for good, and the one it stands in now (Aegislash's Blade Forme)
        mon.base_species = species(&self.base_species)?;
        mon.species = species(&self.species)?;
        let base = dex.species(mon.base_species);
        (mon.base_types, mon.species_types) = (base.types, base.types);
        for s in [Stat::Atk, Stat::Def, Stat::SpA, Stat::SpD, Stat::Spe] {
            mon.set_stats[s] = calc_stat(s, base.base_stats[s], mon.ivs[s], mon.evs[s], mon.level, mon.nature);
        }
        mon.set_stats[Stat::Hp] = self.maxhp;
        let [atk, def, spa, spd, spe] = self.stats;
        mon.stats = Stats::new(self.maxhp, atk, def, spa, spd, spe);
        mon.speed = self.speed;
        mon.hp = self.hp;
        mon.types = match &self.types[..] {
            [a] => TypeSet::mono(type_of(a)?),
            [a, b] => TypeSet::dual(type_of(a)?, type_of(b)?),
            _ => return Err(no("types", &self.types.join("/"))),
        };

        mon.status = match self.status.as_str() {
            "" | "fnt" => Status::None,
            "brn" => Status::Burn,
            "par" => Status::Paralysis,
            "psn" => Status::Poison,
            "tox" => Status::Toxic { counter: self.status_n },
            "slp" => Status::Sleep { turns: self.status_n },
            "frz" => Status::Freeze { turns: self.status_n },
            other => return Err(no("status", other)),
        };
        mon.sleep_source_ally = self.status == "slp" && self.status_by.is_some_and(|w| w.0 == me);
        let b = &mut mon.boosts;
        [b.atk, b.def, b.spa, b.spd, b.spe, b.accuracy, b.evasion] = self.boosts;
        (mon.item, mon.last_item, mon.ate_berry) = (item(&self.item)?, item(&self.last_item)?, self.ate_berry);
        (mon.ability, mon.base_ability) = (ability(&self.ability)?, ability(&self.base_ability)?);
        if self.pp.len() != mon.moves.len() {
            return Err("moves".into());
        }
        for (i, (slot, (pp, used))) in mon.moves.iter_mut().zip(&self.pp).enumerate() {
            slot.pp = *pp;
            mon.record.used_moves |= u8::from(*used) << i;
        }
        (mon.active_turns, mon.active_move_actions) = (self.active_turns, self.active_move_actions);
        mon.last_move_target_loc = self.last_aim;
        mon.can_mega_evo = self.can_mega.as_deref().map(species).transpose()?;
        (mon.syrup_triggered, mon.hero_message_displayed, mon.bond_triggered) = (self.syrup, self.hero, self.bond);
        mon.record.times_attacked = self.times_attacked;

        let c = &mut mon.volatile_counters;
        c.types = (mon.types != base.types).then_some(mon.types);
        c.added_type = (!self.added_type.is_empty()).then(|| type_of(&self.added_type)).transpose()?;
        c.apparent_types = None;
        c.type_unknown = !self.known_type;
        c.times_attacked = self.times_attacked;
        c.settled = !self.newly_switched;
        c.move_last_turn = [MoveResult::Undefined, MoveResult::Null, MoveResult::Failed, MoveResult::Succeeded][usize::from(self.last_turn)];
        (c.stats_raised_this_turn, c.stats_lowered_this_turn) = (self.raised, self.lowered);
        (c.ability_order, c.item_order) = (self.ability_order, if mon.item.is_some() { self.item_order } else { 0 });
        if let Some((id, ty)) = &self.last_move {
            let id = mv(id)?;
            mon.last_move = Some(id);
            mon.last_move_target = Some(dex.move_(id).target);
            c.last_move_used = Some((id, type_of(ty)?));
        }
        let a = &mut c.ability_state;
        (a.type_changed, a.fallen, a.slow_start, a.berry_weaken) = (self.protean, self.fallen, self.counter, self.berry_weaken);
        (a.unnerved, a.seek, a.gluttony) = (self.unnerved, self.seek, self.gluttony);

        for h in &self.hits {
            c.attacked_by |= 1 << (6 * h.by.0 + h.by.1);
            if let Some(damage) = h.damage.filter(|_| h.by.0 != me) {
                mon.record.damaged_by.retain(|d| (d.side, d.id) != (side(h.by.0), h.by.1)); // (each foe's latest hit, not all)
                mon.record.damaged_by.push(DamagedBy { side: side(h.by.0), id: h.by.1, slot: slot(&h.slot).ok(), damage, this_turn: false });
            }
        }

        for v in &self.vols {
            let c = &mut mon.volatile_counters;
            let by = || v.by.map(|w| (side(w.0), w.1)).ok_or_else(|| no("volatile", &v.id));
            let n = || u8::try_from(v.n).map_err(|_| no("volatile", &v.id));
            let flag = match v.id.as_str() {
                "encore" => {
                    (c.encore, c.encore_move) = (v.turns, mv(&v.m)?);
                    Volatiles::ENCORE
                }
                "disable" => {
                    (c.disable, c.disable_move) = (v.turns, mv(&v.m)?);
                    Volatiles::DISABLE
                }
                "taunt" => {
                    c.taunt = v.turns;
                    Volatiles::TAUNT
                }
                "throatchop" => {
                    c.throat_chop = v.turns;
                    Volatiles::THROAT_CHOP
                }
                "healblock" => {
                    c.heal_block = v.turns;
                    Volatiles::HEAL_BLOCK
                }
                "yawn" => {
                    (c.yawn, c.yawn_source) = (v.turns, slot(&v.slot)?);
                    Volatiles::YAWN
                }
                "perishsong" => {
                    c.perish_song = v.turns;
                    Volatiles::PERISH_SONG
                }
                "magnetrise" => {
                    c.magnet_rise = v.turns;
                    Volatiles::MAGNET_RISE
                }
                "mustrecharge" => {
                    c.must_recharge = v.turns;
                    Volatiles::MUST_RECHARGE
                }
                "uproar" => {
                    c.uproar = v.turns;
                    Volatiles::UPROAR
                }
                "stall" => {
                    // (Showdown keeps the chance's denominator, 3^n)
                    (mon.stall_turns, mon.protect_counter) = (v.turns, v.n.max(1).ilog(3) as u8);
                    Volatiles::STALL
                }
                "confusion" => {
                    c.confusion = n()?;
                    Volatiles::CONFUSION
                }
                "substitute" => {
                    c.substitute_hp_halves = u16::try_from(2 * v.n).map_err(|_| no("volatile", &v.id))?;
                    Volatiles::SUBSTITUTE
                }
                "lockedmove" => {
                    (c.locked_move, c.locked_true_duration, c.locked_move_id) = (v.turns, n()?, mv(&v.m)?);
                    Volatiles::LOCKED_MOVE
                }
                "partiallytrapped" => {
                    (c.partially_trapped, c.bound_divisor, c.partially_trapped_move, c.partially_trapped_by) = (v.turns, n()?, mv(&v.m)?, by()?);
                    Volatiles::PARTIALLY_TRAPPED
                }
                "leechseed" => {
                    c.leech_seed_slot = slot(&v.slot)?;
                    Volatiles::LEECH_SEED
                }
                "octolock" => {
                    c.octolock_by = by()?;
                    Volatiles::OCTOLOCK
                }
                "attract" => {
                    c.attract_by = by()?;
                    Volatiles::ATTRACT
                }
                "commanded" => {
                    c.commanded_by = Some(by()?.1);
                    Volatiles::COMMANDED
                }
                "choicelock" => {
                    c.choice_lock = mv(&v.m)?;
                    Volatiles::CHOICE_LOCK
                }
                "metronome" => {
                    (c.metronome_move, c.metronome_count) = ((!v.m.is_empty()).then(|| mv(&v.m)).transpose()?, n()?);
                    Volatiles::METRONOME
                }
                "twoturnmove" => {
                    (c.two_turn, c.charge_move) = (v.turns, mv(&v.m)?);
                    Volatiles::TWO_TURN_MOVE
                }
                // the charging move's own volatile, named after the move
                id if self.vols.iter().any(|x| x.id == "twoturnmove" && x.m == id) => {
                    (c.charging, c.charge_target_loc) = (v.turns, v.aim);
                    Volatiles::CHARGING
                }
                id => PLAIN.iter().find(|p| p.0 == id).map(|p| p.1).ok_or_else(|| no("volatile", id))?,
            };
            mon.volatiles.set(flag);
        }
        Ok(())
    }
}

/// The battle, and both sheets.
pub fn build(text: &Text, seed: &str, format: &Format) -> Result<(Battle, [TeamSheet; 2]), String> {
    let read = |i: usize| unpack_team(&text.teams[i], format).map_err(|e| format!("team:{e}"));
    let sheets = [read(0)?, read(1)?];
    let options = BattleOptions::new(parse_seed(seed).ok_or_else(|| no("seed", seed))?);
    let new = Battle::new(format.clone(), sheets.each_ref().map(|s| s.team.clone()), options).map_err(|e| format!("team:{e}"))?;
    let mut state: BattleState = *new.state();
    state.turn = text.turn;
    let dex = format.dex;
    for (i, from) in text.sides.iter().enumerate() {
        let s = &mut state.sides[i];
        let six = s.team;
        s.team.clear();
        for m in &from.mons {
            let mut mon = *six.get(usize::from(m.k)).ok_or("order")?;
            m.put(i as u8, &mut mon, dex)?;
            s.team.push(mon);
        }
        for at in 0..format.active_per_side() {
            s.active[at] = s.team.get(at).filter(|m| !m.is_fainted()).map(|_| at as u8);
        }
        for (id, n) in &from.conditions {
            let c = match id.as_str() {
                "tailwind" => SideCondition::Tailwind,
                "reflect" => SideCondition::Reflect,
                "lightscreen" => SideCondition::LightScreen,
                "auroraveil" => SideCondition::AuroraVeil,
                "safeguard" => SideCondition::Safeguard,
                "spikes" => SideCondition::Spikes,
                "toxicspikes" => SideCondition::ToxicSpikes,
                "stealthrock" => SideCondition::StealthRock,
                "stickyweb" => SideCondition::StickyWeb,
                other => return Err(no("side", other)),
            };
            *s.conditions.turns_mut(c) = *n;
            s.conditions.order.push(c);
        }
        (s.total_fainted, s.fainted_last_turn) = (from.fainted, from.fainted_last_turn);
        if from.mega_used {
            s.gimmicks_used.insert(Gimmick::MegaEvolve);
        }
    }
    let f = &mut state.field;
    if let Some((id, turns, by)) = &text.weather {
        f.weather = Some(match id.as_str() {
            "raindance" => Weather::Rain,
            "sunnyday" => Weather::Sun,
            "sandstorm" => Weather::Sand,
            "snowscape" => Weather::Snow,
            other => return Err(no("weather", other)),
        });
        (f.weather_turns, f.weather_source) = (*turns, by.map(|w| (side(w.0), w.1)));
    }
    if let Some((id, turns)) = &text.terrain {
        f.terrain = Some(match id.as_str() {
            "electricterrain" => Terrain::Electric,
            "grassyterrain" => Terrain::Grassy,
            "mistyterrain" => Terrain::Misty,
            "psychicterrain" => Terrain::Psychic,
            other => return Err(no("field", other)),
        });
        f.terrain_turns = *turns;
    }
    for (id, turns, by) in &text.rooms {
        let (kind, left) = match id.as_str() {
            "trickroom" => (PseudoWeather::TrickRoom, &mut f.trick_room_turns),
            "gravity" => (PseudoWeather::Gravity, &mut f.gravity_turns),
            "magicroom" => (PseudoWeather::MagicRoom, &mut f.magic_room_turns),
            "wonderroom" => (PseudoWeather::WonderRoom, &mut f.wonder_room_turns),
            "fairylock" => (PseudoWeather::FairyLock, &mut f.fairy_lock_turns),
            other => return Err(no("field", other)),
        };
        *left = *turns;
        f.pseudo_order.push(kind);
        f.pseudo_targeted |= 1 << kind as u8; // (Showdown's world gives it a target: engine/src/lookahead/build.js conditionState)
        if kind == PseudoWeather::MagicRoom {
            f.magic_room_source = by.map(|w| (side(w.0), w.1));
        }
    }
    let last_move = text.last_move.as_deref().map(|m| dex.move_by_name(m).ok_or_else(|| no("move", m))).transpose()?;
    let setup = Setup { state, requests: [Request::Move; 2], last_move };
    let battle = Battle::from_setup(format.clone(), &setup, options).map_err(|e| e.to_string())?;
    Ok((battle, sheets))
}
