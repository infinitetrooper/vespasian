//! No standard move is only half in the engine. The generated data marks
//! what it can't describe (`MoveData::unmodelled`); such a move needs code,
//! and [`IN_CODE`] names the moves that have it. A move Showdown adds or
//! changes into one that needs code fails here until it is written, tested,
//! and listed.

use pikapro::Format;
use pikapro_data::gen9::moves;
use pikapro_data::{MoveCategory, MoveData, MoveId, MoveTarget, SelfSwitch};

/// Moves whose Showdown callbacks (`MoveData::unmodelled`) pikapro
/// implements in code, so they are complete despite not being data-only.
/// Grouped by topic, each group with a comment.
const IN_CODE: &[MoveId] = &[
    // Protection (protect.rs).
    moves::PROTECT,
    // Damage variants (effects.rs).
    moves::SEISMIC_TOSS,
    moves::NIGHT_SHADE,
    moves::SUPER_FANG,
    moves::RUINATION,
    moves::FINAL_GAMBIT,
    moves::SHEER_COLD,
    moves::SURGING_STRIKES,
    moves::POPULATION_BOMB,
    moves::TRIPLE_AXEL,
    moves::TRIPLE_KICK,
    moves::WATER_SHURIKEN,
    // Status (status.rs).
    moves::THUNDER_WAVE,
    // Volatiles (volatiles.rs).
    moves::FIRST_IMPRESSION,
    moves::FAKE_OUT,
    moves::TAUNT,
    moves::ENCORE,
    moves::DISABLE,
    // Field (field.rs).
    moves::ELECTRIC_TERRAIN,
    moves::GRASSY_TERRAIN,
    moves::MISTY_TERRAIN,
    moves::PSYCHIC_TERRAIN,
    moves::TRICK_ROOM,
    moves::TAILWIND,
    moves::REFLECT,
    moves::LIGHT_SCREEN,
    moves::AURORA_VEIL,
    // Switching and protection (switching.rs, protect.rs).
    moves::DETECT,
    moves::SPIKY_SHIELD,
    moves::KINGS_SHIELD,
    moves::SILK_TRAP,
    moves::OBSTRUCT,
    moves::BANEFUL_BUNKER,
    moves::BURNING_BULWARK,
    moves::FEINT,
    moves::HYPERSPACE_HOLE,
    moves::ROAR,
    moves::WHIRLWIND,
    moves::TELEPORT,
    moves::PARTING_SHOT,
    // Damage formula.
    moves::ACROBATICS,
    moves::ASSURANCE,
    moves::AVALANCHE,
    moves::BEAT_UP,
    moves::CRUSH_GRIP,
    moves::DRAGON_ENERGY,
    moves::ECHOED_VOICE,
    moves::ELECTRO_BALL,
    moves::ERUPTION,
    moves::WATER_SPOUT,
    moves::FLAIL,
    moves::REVERSAL,
    moves::FURY_CUTTER,
    moves::GRASS_KNOT,
    moves::LOW_KICK,
    moves::HEAT_CRASH,
    moves::HEAVY_SLAM,
    moves::GYRO_BALL,
    moves::HARD_PRESS,
    moves::HEX,
    moves::INFERNAL_PARADE,
    moves::LAST_RESPECTS,
    moves::PAYBACK,
    moves::POWER_TRIP,
    moves::STORED_POWER,
    moves::RAGE_FIST,
    moves::RISING_VOLTAGE,
    moves::STOMPING_TANTRUM,
    moves::TEMPER_FLARE,
    moves::BARB_BARRAGE,
    moves::BRINE,
    moves::COLLISION_COURSE,
    moves::ELECTRO_DRIFT,
    moves::FACADE,
    moves::FICKLE_BEAM,
    moves::FUSION_BOLT,
    moves::FUSION_FLARE,
    moves::GRAV_APPLE,
    moves::LASH_OUT,
    moves::MISTY_EXPLOSION,
    moves::PSYBLADE,
    moves::RETALIATE,
    moves::VENOSHOCK,
    moves::EXPANDING_FORCE,
    moves::AURA_WHEEL,
    moves::IVY_CUDGEL,
    moves::JUDGMENT,
    moves::REVELATION_DANCE,
    moves::TERA_BLAST,
    moves::TERA_STARSTORM,
    moves::TERRAIN_PULSE,
    moves::WEATHER_BALL,
    moves::BLIZZARD,
    moves::HURRICANE,
    moves::THUNDER,
    moves::BLEAKWIND_STORM,
    moves::SANDSEAR_STORM,
    moves::WILDBOLT_STORM,
    moves::GROWTH,
    moves::PRESENT,
    moves::PHOTON_GEYSER,
    moves::SHELL_SIDE_ARM,
    moves::BODY_PRESS,
    moves::FOUL_PLAY,
    moves::PSYSHOCK,
    moves::PSYSTRIKE,
    moves::SECRET_SWORD,
    moves::DARKEST_LARIAT,
    moves::SACRED_SWORD,
    moves::MOONGEIST_BEAM,
    moves::SUNSTEEL_STRIKE,
    moves::FLOWER_TRICK,
    moves::FROST_BREATH,
    moves::WICKED_BLOW,
    moves::STORM_THROW,
    moves::FLYING_PRESS,
    moves::FREEZE_DRY,
    moves::GRASSY_GLIDE,
    moves::ENDEAVOR,
    moves::FALSE_SWIPE,
    // `Unobtainable` in Gen 9, so only Metronome calls it (False Swipe's
    // `onDamage`).
    moves::HOLD_BACK,
    moves::HIGH_JUMP_KICK,
    moves::AXE_KICK,
    moves::SUPERCELL_SLAM,
    moves::STEEL_BEAM,
    moves::CHLOROBLAST,
    moves::STRUGGLE,
    moves::DREAM_EATER,
    moves::CLANGING_SCALES,
    moves::SCALE_SHOT,
    moves::FELL_STINGER,
    moves::ORDER_UP,
    moves::DIAMOND_STORM,
    moves::HYPERSPACE_FURY,
    // Meloetta's forme change.
    moves::RELIC_SONG,
    // The last three: Double Shock and Burn Up leave their user typeless
    // (`Type::Unknown`, `manipulation::self_on_hit`).
    moves::DOUBLE_SHOCK,
    moves::BURN_UP,
    // Multi-turn moves.
    moves::FLY,
    moves::DIG,
    moves::DIVE,
    moves::BOUNCE,
    moves::PHANTOM_FORCE,
    moves::SHADOW_FORCE,
    moves::SKY_ATTACK,
    moves::SOLAR_BEAM,
    moves::SOLAR_BLADE,
    moves::METEOR_BEAM,
    moves::ELECTRO_SHOT,
    moves::FREEZE_SHOCK,
    moves::ICE_BURN,
    moves::OUTRAGE,
    moves::PETAL_DANCE,
    moves::THRASH,
    moves::RAGING_FURY,
    moves::UPROAR,
    moves::ROLLOUT,
    moves::FOCUS_PUNCH,
    moves::BEAK_BLAST,
    moves::FUTURE_SIGHT,
    moves::DOOM_DESIRE,
    moves::COUNTER,
    moves::MIRROR_COAT,
    moves::METAL_BURST,
    moves::COMEUPPANCE,
    moves::CHILLY_RECEPTION,
    // Substitute, trapping, residual volatiles: conditions.rs.
    moves::SUBSTITUTE,
    moves::SHED_TAIL,
    moves::BIND,
    moves::FIRE_SPIN,
    moves::INFESTATION,
    moves::MAGMA_STORM,
    moves::SAND_TOMB,
    moves::SNAP_TRAP,
    moves::THUNDER_CAGE,
    moves::WHIRLPOOL,
    moves::WRAP,
    moves::BLOCK,
    moves::MEAN_LOOK,
    moves::SPIRIT_SHACKLE,
    moves::JAW_LOCK,
    moves::NO_RETREAT,
    moves::FAIRY_LOCK,
    moves::LEECH_SEED,
    moves::YAWN,
    moves::CURSE,
    moves::PERISH_SONG,
    moves::DESTINY_BOND,
    moves::ATTRACT,
    moves::TORMENT,
    moves::SALT_CURE,
    moves::SYRUP_BOMB,
    moves::THROAT_CHOP,
    moves::PSYCHIC_NOISE,
    moves::IMPRISON,
    moves::GLAIVE_RUSH,
    moves::ENDURE,
    moves::SMACK_DOWN,
    moves::MAGNET_RISE,
    // Champions Reg M-C: Octolock's volatile (conditions.rs).
    moves::OCTOLOCK,
    // Hazards, side, field and slot conditions.
    // Hazards (hazards.rs).
    moves::STEALTH_ROCK,
    moves::SPIKES,
    moves::TOXIC_SPIKES,
    moves::STICKY_WEB,
    moves::RAPID_SPIN,
    moves::MORTAL_SPIN,
    moves::DEFOG,
    moves::TIDY_UP,
    moves::CEASELESS_EDGE,
    moves::STONE_AXE,
    // Field and side conditions (field.rs).
    moves::COURT_CHANGE,
    moves::ICE_SPINNER,
    moves::STEEL_ROLLER,
    moves::SAFEGUARD,
    moves::MIST,
    moves::GRAVITY,
    moves::MAGIC_ROOM,
    moves::WONDER_ROOM,
    moves::HAZE,
    moves::WIDE_GUARD,
    moves::QUICK_GUARD,
    moves::MAGNETIC_FLUX,
    moves::HAPPY_HOUR,
    moves::BRICK_BREAK,
    moves::PSYCHIC_FANGS,
    moves::RAGING_BULL,
    // Slot conditions (slots.rs).
    moves::WISH,
    moves::HEALING_WISH,
    moves::LUNAR_DANCE,
    moves::REVIVAL_BLESSING,
    // Pledges (pledges.rs).
    moves::FIRE_PLEDGE,
    moves::GRASS_PLEDGE,
    moves::WATER_PLEDGE,
    // Stat, HP and type manipulation: manipulation.rs.
    moves::ACUPRESSURE,
    moves::BELLY_DRUM,
    moves::CLANGOROUS_SOUL,
    moves::FILLET_AWAY,
    moves::TAKE_HEART,
    moves::PAIN_SPLIT,
    moves::PSYCH_UP,
    moves::PSYCHO_SHIFT,
    moves::HEART_SWAP,
    moves::GUARD_SPLIT,
    moves::GUARD_SWAP,
    moves::POWER_SPLIT,
    moves::POWER_SWAP,
    moves::SPEED_SWAP,
    moves::TOPSY_TURVY,
    moves::REST,
    moves::HEAL_BELL,
    moves::HEAL_PULSE,
    moves::FLORAL_HEALING,
    moves::JUNGLE_HEALING,
    moves::LUNAR_BLESSING,
    moves::MOONLIGHT,
    moves::MORNING_SUN,
    moves::SYNTHESIS,
    moves::SHORE_UP,
    moves::STRENGTH_SAP,
    moves::SOAK,
    moves::MAGIC_POWDER,
    moves::CONVERSION,
    moves::CONVERSION_2,
    moves::REFLECT_TYPE,
    moves::FORESTS_CURSE,
    moves::TRICK_OR_TREAT,
    moves::MEMENTO,
    moves::SPLASH,
    moves::CELEBRATE,
    moves::DARK_VOID,
    moves::AQUA_RING,
    moves::INGRAIN,
    moves::CHARGE,
    moves::FOCUS_ENERGY,
    moves::DRAGON_CHEER,
    moves::ROOST,
    moves::TAR_SHOT,
    moves::MINIMIZE,
    moves::DEFENSE_CURL,
    moves::STOCKPILE,
    moves::SPIT_UP,
    moves::SWALLOW,
    moves::POWER_TRICK,
    moves::POWER_SHIFT,
    moves::ELECTRIFY,
    moves::LOCK_ON,
    moves::CLEAR_SMOG,
    moves::SCALD,
    moves::HYDRO_STEAM,
    moves::MATCHA_GOTCHA,
    moves::SCORCHING_SANDS,
    moves::STEAM_ERUPTION,
    moves::SPARKLING_ARIA,
    moves::ALLURING_VOICE,
    moves::BURNING_JEALOUSY,
    moves::DIRE_CLAW,
    moves::EERIE_SPELL,
    moves::TRI_ATTACK,
    // Action order, targeting, move calling: order.rs.
    moves::AFTER_YOU,
    moves::QUASH,
    moves::INSTRUCT,
    moves::ROUND,
    moves::ALLY_SWITCH,
    moves::HELPING_HAND,
    moves::FOLLOW_ME,
    moves::RAGE_POWDER,
    moves::DRAGON_DARTS,
    moves::SNIPE_SHOT,
    moves::SUCKER_PUNCH,
    moves::THUNDERCLAP,
    moves::UPPER_HAND,
    moves::LAST_RESORT,
    moves::COPYCAT,
    moves::SLEEP_TALK,
    moves::SNORE,
    moves::BATON_PASS,
    moves::POLLEN_PUFF,
    moves::TRANSFORM,
    moves::SKETCH,
    moves::MIMIC,
    moves::SPITE,
    // Metronome calls any move of its list (581 in Gen 9: every standard
    // or `Unobtainable` move with the `metronome` flag, all implemented).
    moves::METRONOME,
    // Item moves: itemmoves.rs.
    moves::KNOCK_OFF,
    moves::THIEF,
    moves::COVET,
    moves::TRICK,
    moves::SWITCHEROO,
    moves::RECYCLE,
    moves::BUG_BITE,
    moves::PLUCK,
    moves::INCINERATE,
    moves::FLING,
    moves::BELCH,
    moves::STUFF_CHEEKS,
    moves::POLTERGEIST,
    moves::CORROSIVE_GAS,
    moves::SKILL_SWAP,
    moves::ROLE_PLAY,
    moves::ENTRAINMENT,
    moves::SIMPLE_BEAM,
    moves::WORRY_SEED,
    moves::GASTRO_ACID,
    moves::DOODLE,
    moves::TEATIME,
];

/// Whether the engine implements everything `m`'s data asks for. Each rule
/// names the module that implements it; loosen a rule together with the
/// mechanic.
fn data_supported(m: &MoveData) -> bool {
    let effect = match m.category {
        // Primary stat changes (boosts.rs): Swords Dance, Growl, ...
        // Healing on the user or its side (effects.rs): Recover, Life Dew.
        // Primary status (status.rs): Will-O-Wisp, Toxic, Hypnosis, ...
        // Primary confusion (volatiles.rs): Confuse Ray, Supersonic, ...
        // Weather (field.rs): Sunny Day, Rain Dance, ...
        MoveCategory::Status => {
            m.boosts.is_some()
                || m.status.is_some()
                || m.volatile_status == Some("confusion")
                || m.weather.is_some()
                // Champions' Milk Drink heals itself or an
                // adjacent ally (`adjacentAllyOrSelf`, targeting.rs).
                || (m.heal.is_some()
                    && matches!(m.target, MoveTarget::User | MoveTarget::Allies | MoveTarget::AdjacentAllyOrSelf))
        }
        // Damage, including OHKO moves (effects.rs).
        _ => m.base_power > 0 || m.ohko,
    };
    let target = matches!(
        m.target,
        MoveTarget::Normal
            | MoveTarget::AdjacentFoe
            | MoveTarget::Any
            | MoveTarget::AllAdjacent
            | MoveTarget::AllAdjacentFoes
            | MoveTarget::RandomNormal
            | MoveTarget::User
            | MoveTarget::Allies
            | MoveTarget::All
            // Ally-only moves (Aromatic Mist, Coaching).
            | MoveTarget::AdjacentAlly
            // Milk Drink in Champions.
            | MoveTarget::AdjacentAllyOrSelf
    );
    m.is_data_only()
        && effect
        && target
        // Secondaries (secondaries.rs): stat changes, status, flinch and
        // confusion.
        && m.secondaries.iter().all(|s| matches!(s.volatile_status, None | Some("flinch" | "confusion")))
        // Volatiles (volatiles.rs): confusion on status moves only, and the
        // recharge turn of Hyper Beam and the like.
        && (m.volatile_status.is_none() || (m.category == MoveCategory::Status && m.volatile_status == Some("confusion")))
        && (m.self_volatile.is_none() || m.self_volatile == Some("mustrecharge"))
        // Switching (switching.rs): U-turn and the like, and dragging out
        // on a hit (Dragon Tail); Baton Pass and Shed Tail copy volatiles,
        // and Roar and Whirlwind come through `IN_CODE`.
        && matches!(m.self_switch, None | Some(SelfSwitch::Switch))
        && (!m.force_switch || m.category != MoveCategory::Status)
        // Side, slot and pseudo-weather conditions and terrains come
        // through `IN_CODE`.
        && m.side_condition.is_none()
        && m.slot_condition.is_none()
        && m.terrain.is_none()
        && m.pseudo_weather.is_none()
}

#[test]
fn every_standard_move_is_complete() {
    for format in [Format::gen9_doubles(), Format::champions_vgc()] {
        let missing: Vec<&str> = (0..format.dex.moves.len() as u16)
            .map(MoveId)
            .map(|id| (id, format.dex.move_(id)))
            .filter(|(id, m)| m.nonstandard.is_none() && !IN_CODE.contains(id) && !data_supported(m))
            .map(|(_, m)| m.name)
            .collect();
        assert!(missing.is_empty(), "{}: no code for {missing:?}", format.id);
    }
}
