//! What several test files need.
#![allow(dead_code)]

use pikapro::data::{AbilityId, ItemId, MoveId, Nature, Stats};
use pikapro::state::Volatiles;
use pikapro::util::StackVec;
use pikapro::{Battle, BattleRng, Format, Investment, PokemonState, SetGuess, StatSystem};
use pikapro_check::{Scenario, fixture, try_new_battle};

/// The recorded games, unpacked from `fixtures.tar.xz` once per test file.
pub fn unpacked() -> std::path::PathBuf {
    static DIR: std::sync::OnceLock<std::path::PathBuf> = std::sync::OnceLock::new();
    DIR.get_or_init(|| {
        let dir = std::path::Path::new(env!("CARGO_TARGET_TMPDIR")).join("fixtures");
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).expect("a directory for the fixtures");
        let archive = concat!(env!("CARGO_MANIFEST_DIR"), "/fixtures.tar.xz");
        let tar = std::process::Command::new("tar").args(["-xJf", archive, "-C"]).arg(&dir).status();
        assert!(tar.is_ok_and(|s| s.success()), "tar could not unpack {archive}");
        dir
    })
    .clone()
}

/// Runs `f` at every decision of every recorded game.
pub fn at_every_decision(f: impl Fn(&Scenario, &Battle, u64) -> Result<(), String> + Sync) {
    let paths = fixture::check_manifest(&unpacked(), "txt").unwrap_or_else(|e| panic!("{e}"));
    let threads = std::thread::available_parallelism().map_or(1, usize::from);
    let bad: Vec<String> = std::thread::scope(|scope| {
        let run = |t: usize| {
            let (paths, f) = (&paths, &f);
            scope.spawn(move || {
                let mut bad = Vec::new();
                for (g, path) in paths.iter().enumerate().filter(|(g, _)| g % threads == t) {
                    let text = std::fs::read_to_string(path).expect("readable fixture");
                    let (s, _) = fixture::parse(&text).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
                    let mut battle = try_new_battle(&s.format, &s.teams, s.seed).expect("valid teams");
                    battle.set_logging(false);
                    let names = s.name_table();
                    for (k, (side, text)) in s.choices.iter().enumerate() {
                        if let Err(e) = f(&s, &battle, (g as u64) << 20 | k as u64) {
                            bad.push(format!("{} turn {}: {e}\n", path.display(), battle.turn()));
                        }
                        let choice = pikapro_protocol::parse_choice_for(&battle, *side, text, &names[side.index()]);
                        battle.submit(*side, choice.expect("a choice")).expect("a legal choice");
                    }
                }
                bad
            })
        };
        let all: Vec<_> = (0..threads).map(run).collect();
        all.into_iter().flat_map(|t| t.join().expect("no panic")).collect()
    });
    assert!(bad.is_empty(), "{} differ:\n{}", bad.len(), bad[..bad.len().min(12)].concat());
}

/// A random set for `mon` that agrees with what it has shown.
pub fn any_guess(format: &Format, mon: &PokemonState, rng: &mut BattleRng) -> SetGuess {
    let dex = format.dex;
    let standard: Vec<MoveId> =
        (0..dex.moves.len() as u16).map(MoveId).filter(|&m| dex.move_(m).nonstandard.is_none()).collect();
    let items: Vec<ItemId> =
        (0..dex.items.len() as u16).map(ItemId).filter(|&i| dex.item(i).nonstandard.is_none()).collect();
    let abilities: Vec<AbilityId> =
        (1..dex.abilities.len() as u16).map(AbilityId).filter(|&a| dex.ability(a).nonstandard.is_none()).collect();
    let own = mon.volatile_counters.transform.map_or(mon.moves, |t| t.moves);
    let mimic = mon.volatiles.has(Volatiles::MIMIC).then_some(mon.volatile_counters.mimic_slot as usize);
    let mut moves = StackVec::new();
    for (i, slot) in own.iter().enumerate() {
        if mimic == Some(i) {
            moves.push(mon.volatile_counters.mimic_original.id);
        } else if slot.pp < slot.max_pp || mon.record.used_moves & 1 << i != 0 || mon.last_move == Some(slot.id) {
            moves.push(slot.id);
        }
    }
    while moves.len() < 4 {
        let m = *rng.sample(&standard);
        if !moves.contains(&m) {
            moves.push(m);
        }
    }
    rng.shuffle(&mut moves);
    let investment = match format.stat_system {
        StatSystem::StatPoints => Investment::StatPoints(Stats([0; 6].map(|_| rng.random(12) as u8))),
        StatSystem::EffortValues => {
            let evs = Stats([0; 6].map(|_| rng.random(86) as u8));
            Investment::Evs { evs, ivs: Stats([0; 6].map(|_| rng.random(32) as u8)) }
        }
    };
    let mega = mon.base_species != mon.set_species;
    SetGuess {
        ability: Some(*rng.sample(&abilities)),
        item: (!mega && mon.item.is_some()).then(|| Some(*rng.sample(&items))),
        moves: Some(moves),
        spread: Some((*rng.sample(&Nature::ALL), investment)),
    }
}
