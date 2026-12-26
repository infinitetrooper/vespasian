//! The layout this crate writes: every tensor, its shape and dtype, and every column with its kind, vocabulary and
//! name-ID flag, written out from vespasian/encoder/schema.py and schema_history.py. tables.rs checks
//! vespasian/encoder/schema.json against it at load and refuses any difference, so a schema change cannot reach a
//! worker until this crate changes with it. Columns are named at compile time through `col(...)`.

pub const N_TOKENS: usize = 12;
pub const N_MOVES: usize = 4;
pub const N_FACTS: usize = 288;
pub const N_SOPT: usize = 26;
pub const N_JOINT: usize = N_SOPT * N_SOPT;
pub const N_PREVIEW: usize = 90;
pub const SAT: f64 = 4.0;

/// One column: name, kind ("cat" | "num" | "flag"), vocabulary ("" for numbers; "@slot", "@kind", "@token" for the
/// history's inline vocabularies), name-ID flag, and for history numbers the declared range and unknown value.
#[derive(Clone, Copy)]
pub struct Col {
    pub name: &'static str,
    pub kind: &'static str,
    pub vocab: &'static str,
    pub name_id: bool,
    pub range: Option<(f64, f64)>,
    pub unknown: Option<i64>,
}

const fn cat(name: &'static str, vocab: &'static str) -> Col {
    Col { name, kind: "cat", vocab, name_id: false, range: None, unknown: None }
}
const fn nid(name: &'static str, vocab: &'static str) -> Col {
    Col { name, kind: "cat", vocab, name_id: true, range: None, unknown: None }
}
const fn num(name: &'static str) -> Col {
    Col { name, kind: "num", vocab: "", name_id: false, range: None, unknown: None }
}
const fn flag(name: &'static str) -> Col {
    Col { name, kind: "flag", vocab: "", name_id: false, range: None, unknown: None }
}
/// A marker that holds a guess's confidence (schema version 2; schema.py _conf).
const fn conf(name: &'static str) -> Col {
    num(name)
}
// history columns carry their range and unknown value (vespasian/encoder/schema_history.py)
const fn hnum(name: &'static str, hi: f64) -> Col {
    Col { name, kind: "num", vocab: "", name_id: false, range: Some((0.0, hi)), unknown: None }
}
const fn hnum_u(name: &'static str, hi: f64) -> Col {
    Col { name, kind: "num", vocab: "", name_id: false, range: Some((0.0, hi)), unknown: Some(0) }
}
const fn hflag(name: &'static str) -> Col {
    Col { name, kind: "flag", vocab: "", name_id: false, range: Some((0.0, 1.0)), unknown: None }
}
const fn hcat(name: &'static str, vocab: &'static str) -> Col {
    Col { name, kind: "cat", vocab, name_id: false, range: None, unknown: None }
}
const fn hnid(name: &'static str, unknown: Option<i64>) -> Col {
    Col { name, kind: "cat", vocab: "moves", name_id: true, range: None, unknown }
}

pub const MON_CAT: &[Col] = &[
    nid("species", "species"), nid("item", "items"), cat("item_vec", "desc_vectors"), nid("ability", "abilities"),
    cat("ability_vec", "desc_vectors"), cat("type1", "types"), cat("type2", "types"), cat("status", "status"),
    cat("state", "state"), cat("seen", "seen"), cat("active_pos", "active_pos"), cat("side", "side"),
    nid("mega_species", "species"), cat("mega_type1", "types"), cat("mega_type2", "types"),
    nid("mega_ability", "abilities"), cat("mega_ability_vec", "desc_vectors"),
];

pub const MON_NUM: &[Col] = &[
    num("hp_frac"),
    num("boost_atk"), num("boost_def"), num("boost_spa"), num("boost_spd"), num("boost_spe"), num("boost_accuracy"),
    num("boost_evasion"),
    num("base_hp"), num("base_atk"), num("base_def"), num("base_spa"), num("base_spd"), num("base_spe"),
    num("range_lo_hp"), num("range_lo_atk"), num("range_lo_def"), num("range_lo_spa"), num("range_lo_spd"),
    num("range_lo_spe"),
    num("range_hi_hp"), num("range_hi_atk"), num("range_hi_def"), num("range_hi_spa"), num("range_hi_spd"),
    num("range_hi_spe"),
    num("own_stat_hp"), num("own_stat_atk"), num("own_stat_def"), num("own_stat_spa"), num("own_stat_spd"),
    num("own_stat_spe"),
    flag("species_known"), conf("item_known"), conf("ability_known"), flag("item_revealed"), flag("ability_revealed"),
    flag("is_mega"), flag("mega_stone"), flag("can_mega"),
    num("mega_base_hp"), num("mega_base_atk"), num("mega_base_def"), num("mega_base_spa"), num("mega_base_spd"),
    num("mega_base_spe"),
    num("vol_substitute"), num("vol_confusion"), num("vol_taunt"), num("vol_encore"), num("vol_leechseed"),
    num("vol_yawn"), num("vol_disable"), num("vol_healblock"), num("vol_torment"), num("vol_focusenergy"),
    num("vol_saltcure"), num("vol_perish"),
];

pub const MOVE_CAT: &[Col] = &[
    nid("move", "moves"), cat("move_vec", "desc_vectors"), cat("type", "types"), cat("category", "category"),
    cat("target", "move_target"),
];

pub const MOVE_NUM: &[Col] = &[
    num("power"), num("accuracy"), flag("always_hits"), num("priority"), num("crit_ratio"), num("multihit_min"),
    num("multihit_max"), num("drain"), num("recoil"), num("heal"), num("secondary_chance"), flag("self_switch"),
    flag("breaks_protect"), flag("ignore_ability"),
    flag("flag_contact"), flag("flag_sound"), flag("flag_punch"), flag("flag_bite"), flag("flag_slicing"),
    flag("flag_bullet"), flag("flag_pulse"), flag("flag_wind"), flag("flag_protect"), flag("flag_powder"),
    num("pp_frac"), flag("disabled"), flag("revealed"), conf("move_known"),
];

pub const FIELD_CAT: &[Col] = &[
    cat("weather", "weather"), cat("terrain", "terrain"), cat("rules", "rules"), cat("regulation", "regulation"),
    cat("mechanic", "mechanic"),
];

pub const FIELD_NUM: &[Col] = &[
    num("turn"), flag("preview"), flag("trick_room"), flag("gravity"), flag("magicroom"), flag("wonderroom"),
    num("tailwind_own"), num("tailwind_opp"), num("reflect_own"), num("reflect_opp"), num("lightscreen_own"),
    num("lightscreen_opp"), num("auroraveil_own"), num("auroraveil_opp"), num("safeguard_own"), num("safeguard_opp"),
    num("mist_own"), num("mist_opp"), num("stealthrock_own"), num("stealthrock_opp"), num("spikes_own"),
    num("spikes_opp"), num("toxicspikes_own"), num("toxicspikes_opp"), num("stickyweb_own"), num("stickyweb_opp"),
    flag("mega_used_own"), flag("mega_used_opp"), flag("mega_available_own"), flag("mega_available_opp"),
    flag("mega_available_opp_known"),
];

pub const FACT_CAT: &[Col] = &[
    cat("group", "fact_group"), cat("attacker", "token"), cat("target", "token"), nid("move", "moves"),
    cat("move_vec", "desc_vectors"), cat("target_status", "target_status"), cat("whatif", "whatif"),
    cat("whatif_pos", "active_pos"), cat("kind", "fact_kind"),
];

pub const FACT_NUM: &[Col] = &[
    conf("move_known"), conf("known"), flag("not_computed"), num("dmg_lo"), num("dmg_hi"), num("crit_lo"),
    num("crit_hi"), flag("dealt_known"), num("dealt_lo"), num("dealt_hi"), flag("certain_ko"), flag("possible_ko"),
    flag("prob_known"), num("p_certain_ko"), num("p_possible_ko"), num("accuracy"), flag("always_hits"),
    num("type_mod"), flag("faster_known"), num("p_faster"), num("p_slower"), flag("multi_hit"),
];

pub const SOPT_CAT: &[Col] = &[
    cat("kind", "opt_kind"), cat("actor", "token"), nid("move", "moves"), cat("move_vec", "desc_vectors"),
    cat("target", "token"), cat("target_code", "target_code"), cat("switch_in", "token"),
    cat("fact_link1", "fact_row"), cat("fact_link2", "fact_row"),
];
pub const SOPT_NUM: &[Col] = &[flag("mega")];
pub const JOINT: &[Col] = &[cat("a", "sopt_index"), cat("b", "sopt_index")];
pub const PREVIEW: &[Col] = &[cat("lead1", "token"), cat("lead2", "token"), cat("back1", "token"), cat("back2", "token")];

pub const HIST_TURN_CAT: &[Col] = &[hcat("hist_first", "@slot")];
pub const HIST_TURN_NUM: &[Col] = &[hflag("hist_present")];
pub const HIST_ACT_CAT: &[Col] = &[hcat("act_kind", "@kind"), hnid("act_move", None), hcat("act_target", "@slot"),
    hcat("act_actor", "@token")];
pub const HIST_ACT_NUM: &[Col] = &[hflag("act_mega"), hnum("act_dmg_own_a", 1.0), hnum("act_dmg_own_b", 1.0),
    hnum("act_dmg_opp_a", 1.0), hnum("act_dmg_opp_b", 1.0)];
pub const HIST_MON_CAT: &[Col] = &[hnid("last_move", None), hnid("lock_choice_move", Some(1)),
    hnid("lock_encore_move", None), hnid("lock_disable_move", None), hnid("lock_rampage_move", None)];
pub const HIST_MON_NUM: &[Col] = &[hnum("protect_streak", 10.0), hflag("first_turn"), hflag("lock_choice_known"),
    hnum("lock_encore_turns_left", 4.0), hnum("lock_disable_turns_left", 5.0), hnum("lock_taunt_turns_left", 4.0),
    hnum("lock_rampage_turns_left", 2.0), hflag("lock_rampage_turns_shown")];
pub const HIST_FIELD_NUM: &[Col] = &[
    hnum_u("weather_turns_left", 8.0), hflag("weather_turns_known"), hnum_u("terrain_turns_left", 8.0),
    hflag("terrain_turns_known"), hnum("trick_room_turns_left", 7.0), hnum("own_tailwind_turns_left", 6.0),
    hnum("opp_tailwind_turns_left", 6.0), hnum("own_reflect_turns_left", 8.0), hnum("own_lightscreen_turns_left", 8.0),
    hnum("own_auroraveil_turns_left", 8.0), hnum_u("opp_reflect_turns_left", 8.0), hflag("opp_reflect_turns_known"),
    hnum_u("opp_lightscreen_turns_left", 8.0), hflag("opp_lightscreen_turns_known"),
    hnum_u("opp_auroraveil_turns_left", 8.0), hflag("opp_auroraveil_turns_known"),
];

/// History inline vocabularies (schema_history.py SLOT_VOCAB, KIND_VOCAB, TOKEN_VOCAB).
pub const SLOT_VOCAB: &[&str] = &["", "own:a", "own:b", "opp:a", "opp:b"];
pub const SLOT_ORDER: &[&str] = &["own:a", "own:b", "opp:a", "opp:b"];
pub const KIND_VOCAB: &[&str] = &["none", "move", "switch", "cant"];
pub const TOKEN_VOCAB: &[&str] = &["", "token0", "token1", "token2", "token3", "token4", "token5", "token6", "token7",
    "token8", "token9", "token10", "token11"];

/// Local vocabularies (schema.py VOCABS), index 0 always "".
pub const VOCABS: &[(&str, &[&str])] = &[
    ("status", &["", "brn", "par", "slp", "frz", "psn", "tox"]),
    ("state", &["", "preview", "active", "bench", "fainted", "not_brought", "off_field"]),
    ("seen", &["", "field", "brought", "unseen"]),
    ("active_pos", &["", "a", "b"]),
    ("side", &["", "own", "opp"]),
    ("weather", &["", "sunnyday", "raindance", "sandstorm", "snowscape", "desolateland", "primordialsea", "deltastream"]),
    ("terrain", &["", "electricterrain", "grassyterrain", "mistyterrain", "psychicterrain"]),
    ("rules", &["", "open", "closed"]),
    ("category", &["", "Physical", "Special", "Status"]),
    ("move_target", &["", "normal", "any", "self", "allAdjacentFoes", "allAdjacent", "adjacentAlly",
        "adjacentAllyOrSelf", "adjacentFoe", "all", "allySide", "foeSide", "allies", "allyTeam", "randomNormal",
        "scripted"]),
    ("fact_group", &["", "active", "theirToMyBench", "myToTheirNonActive", "preview", "ownMega", "theirMega"]),
    ("target_status", &["", "seen", "brought", "unseen"]),
    ("whatif", &["", "place", "mega"]),
    ("fact_kind", &["", "damage", "immune", "nodamage", "cannot", "mixed"]),
    ("opt_kind", &["", "move", "switch", "pass"]),
    ("target_code", &["", "auto", "foe", "ally", "self", "foe_empty", "ally_empty"]),
];
pub const DICT_VOCABS: &[&str] = &["species", "moves", "items", "abilities", "types", "regulation", "mechanic"];
/// Index vocabularies and their sizes (desc_vectors: the description table's rows + 1).
pub const INDEX_VOCABS: &[(&str, usize)] = &[("token", N_TOKENS + 1), ("fact_row", N_FACTS + 1), ("sopt_index", N_SOPT)];

pub const fn vocab(name: &str) -> &'static [&'static str] {
    let mut i = 0;
    while i < VOCABS.len() {
        if str_eq(VOCABS[i].0, name) {
            return VOCABS[i].1;
        }
        i += 1;
    }
    panic!("no such vocabulary")
}

pub const fn str_eq(a: &str, b: &str) -> bool {
    let (a, b) = (a.as_bytes(), b.as_bytes());
    if a.len() != b.len() {
        return false;
    }
    let mut i = 0;
    while i < a.len() {
        if a[i] != b[i] {
            return false;
        }
        i += 1;
    }
    true
}

/// The column of `name` in a tensor's columns (evaluated at compile time where used in a const).
pub const fn col(cols: &[Col], name: &str) -> usize {
    let mut i = 0;
    while i < cols.len() {
        if str_eq(cols[i].name, name) {
            return i;
        }
        i += 1;
    }
    panic!("no such column")
}

/// The dtype of a tensor.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Dt {
    I64,
    F32,
    Bool,
}

/// Every tensor: name, shape, dtype, columns (empty for masks), group, rows_mask.
pub struct Tensor {
    pub name: &'static str,
    pub shape: &'static [usize],
    pub dt: Dt,
    pub cols: &'static [Col],
    pub group: &'static str,
    pub rows_mask: Option<&'static str>,
}

const fn t(name: &'static str, shape: &'static [usize], dt: Dt, cols: &'static [Col], group: &'static str,
           rows_mask: Option<&'static str>) -> Tensor {
    Tensor { name, shape, dt, cols, group, rows_mask }
}

pub const TENSORS: &[Tensor] = &[
    t("mon_cat", &[N_TOKENS, 17], Dt::I64, MON_CAT, "mon", None),
    t("mon_num", &[N_TOKENS, 58], Dt::F32, MON_NUM, "mon", None),
    t("move_cat", &[N_TOKENS, N_MOVES, 5], Dt::I64, MOVE_CAT, "move", Some("move_mask")),
    t("move_num", &[N_TOKENS, N_MOVES, 28], Dt::F32, MOVE_NUM, "move", Some("move_mask")),
    t("field_cat", &[1, 5], Dt::I64, FIELD_CAT, "field", None),
    t("field_num", &[1, 31], Dt::F32, FIELD_NUM, "field", None),
    t("fact_cat", &[N_FACTS, 9], Dt::I64, FACT_CAT, "fact", Some("fact_mask")),
    t("fact_num", &[N_FACTS, 22], Dt::F32, FACT_NUM, "fact", Some("fact_mask")),
    t("sopt_cat", &[2, N_SOPT, 9], Dt::I64, SOPT_CAT, "option", Some("sopt_mask")),
    t("sopt_num", &[2, N_SOPT, 1], Dt::F32, SOPT_NUM, "option", Some("sopt_mask")),
    t("joint", &[N_JOINT, 2], Dt::I64, JOINT, "option", Some("joint_mask")),
    t("preview_opt", &[N_PREVIEW, 4], Dt::I64, PREVIEW, "preview", Some("preview_mask")),
    t("move_mask", &[N_TOKENS, N_MOVES], Dt::Bool, &[], "", None),
    t("fact_mask", &[N_FACTS], Dt::Bool, &[], "", None),
    t("sopt_mask", &[2, N_SOPT], Dt::Bool, &[], "", None),
    t("joint_mask", &[N_JOINT], Dt::Bool, &[], "", None),
    t("preview_mask", &[N_PREVIEW], Dt::Bool, &[], "", None),
    t("hist_turn_cat", &[2, 1], Dt::I64, HIST_TURN_CAT, "history", None),
    t("hist_turn_num", &[2, 1], Dt::F32, HIST_TURN_NUM, "history", None),
    t("hist_act_cat", &[2, 4, 4], Dt::I64, HIST_ACT_CAT, "history", None),
    t("hist_act_num", &[2, 4, 5], Dt::F32, HIST_ACT_NUM, "history", None),
    t("hist_mon_cat", &[N_TOKENS, 5], Dt::I64, HIST_MON_CAT, "history", None),
    t("hist_mon_num", &[N_TOKENS, 8], Dt::F32, HIST_MON_NUM, "history", None),
    t("hist_field_num", &[16], Dt::F32, HIST_FIELD_NUM, "history", None),
];

pub fn tensor(name: &str) -> &'static Tensor {
    TENSORS.iter().find(|t| t.name == name).expect("a layout tensor")
}

pub const fn size(shape: &[usize]) -> usize {
    let mut n = 1;
    let mut i = 0;
    while i < shape.len() {
        n *= shape[i];
        i += 1;
    }
    n
}
