"""Every Phase 3 pass mark lives in vespasian/verify/thresholds3.py and equals the plan's
(docs/implementation-plan.md, Phase 3), the frozen Phase 0 values, or the reading logged in docs/decisions.md
("Phase 3 ..."). Written before the code.

A change to a pass mark must fail this test: thresholds are never loosened (standing rule [A1]).
test_every_mark_is_pinned fails if a check or a mark is added to or removed from thresholds3.py without being
pinned here too. test_check_ids_match_the_report ties the ids to docs/verification/phase-3.md's check table.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

C31_CATEGORIES = ("damage_items", "damage_abilities", "weather", "terrain", "screens", "spread_reduction",
                  "critical_hits", "stab", "burn", "boosts", "ally_support", "multi_hit", "fixed_damage",
                  "stat_dependent", "type_immunities")
C34_NAMED = ("tailwind", "trick_room", "paralysis", "speed_items", "weather_speed_abilities", "priority_moves",
             "mega_speed")
C311_TOPICS = ("tailwind", "trick_room", "paralysis", "speed_items", "speed_abilities", "stat_changes", "priority",
               "speed_ties", "move_order_effects", "damage_rolls", "critical_hits", "spread_reduction", "screens",
               "weather", "terrain", "damage_items_abilities", "multi_hit")
C39_GROUPS = ("bench", "their_nonactive", "own_mega", "their_mega", "preview")
FORBIDDEN_RUST = ("rustup", "brew install rust", "brew upgrade rust", "brew uninstall rust", "brew reinstall rust",
                  "brew remove rust", "rust-toolchain")

PLAN = {
    # ---- added checks --------------------------------------------------------------------------------
    "3.0a": {"format_id": "gen9championsvgc2026regmd", "showdown_commit": "54ec6f0868122a11932f820f89494ad6acb0f733",
             "workers": 8, "transport": "tcp-loopback", "operating_point": "full-load", "f": 800},
    "3.0b": {"max_overlap": 0},
    "3.0c": {"progress_every_s": 60, "max_gap_s": 300, "long_run_s": 300},
    "3.0d": {"max_other_path": 0},
    "3.0e": {"forbidden_modules": ("engine/src/reference/", "@smogon/calc", "sim/battle-actions")},
    # ---- 3.1 scenario suite and coverage -------------------------------------------------------------
    "3.1a": {"min_scenarios": 150, "exact_fraction": 1.0, "values": 16, "crit_values": 16,
             "categories": C31_CATEGORIES},
    "3.1b": {"coverage_fraction": 1.0},
    "3.1c": {"confirmed_fraction": 1.0},
    "3.1d": {"equal_fraction": 1.0},
    # ---- 3.2 real games, exact ------------------------------------------------------------------------
    "3.2a": {"min_attacks": 20_000, "exact_fraction": 1.0, "max_mismatches": 0, "sources": ("random", "maxdamage")},
    "3.2b": {"among_fraction": 1.0},
    "3.2c": {"exact_fraction": 1.0},
    "3.2d": {"pool_entries": 100, "min_as_attacker": 1, "min_as_target": 1},
    # ---- 3.3 guaranteed ranges ------------------------------------------------------------------------
    "3.3": {"min_samples": 20_000, "contains_fraction": 1.0},
    # ---- 3.4 speed and order --------------------------------------------------------------------------
    "3.4a": {"min_turns": 20_000, "equal_fraction": 1.0},
    "3.4b": {"order_fraction": 1.0},
    "3.4c": {"min_situations": 1_000_000, "max_mismatches": 0},
    "3.4d": {"named": C34_NAMED, "fraction": 1.0},
    # ---- 3.5 type matchups and KO flags ---------------------------------------------------------------
    "3.5a": {"fraction": 1.0},
    "3.5b": {"fraction": 1.0},
    "3.5c": {"exhaustive": True, "max_mismatches": 0},
    "3.5d": {"fraction": 1.0},
    "3.5e": {"fraction": 1.0},
    # ---- 3.6 purity -----------------------------------------------------------------------------------
    "3.6a": {"min_checks": 10_000, "identical_fraction": 1.0},
    "3.6b": {"games": 500, "identical_fraction": 1.0},
    "3.6c": {"games": 500, "max_battle_copies": 0, "max_damage_calls": 0},
    # ---- 3.7 speed floor [C18] ------------------------------------------------------------------------
    "3.7": {"min_decisions_per_s": 800, "minutes": 10, "last_window_minutes": 5, "workers": 8, "caching": False},
    # ---- 3.8 the bot (after the formal pass) ----------------------------------------------------------
    "3.8": {"decisions": 5000, "match_fraction": 1.0, "max_smogon_calls": 0, "version": "v1"},
    # ---- 3.9 fact groups ------------------------------------------------------------------------------
    "3.9a": {"min_positions": 40, "fraction": 1.0},
    "3.9b": {"min_per_group": 5000, "fraction": 1.0, "groups": C39_GROUPS},
    # ---- 3.10 probabilities [C11] ---------------------------------------------------------------------
    "3.10a": {"max_buckets": 20, "min_buckets": 10, "weight_tol": 1e-6, "rows": 151},
    "3.10b": {"min_pairs": 20_000, "tol": 1e-6},
    # ---- 3.11 narrowing (frozen) ----------------------------------------------------------------------
    "3.11a": {"min_games": 5000, "never_ruled_out_fraction": 1.0},
    "3.11b": {"unusual_share": 0.10, "contains_fraction": 1.0},
    "3.11c": {"reset_fraction": 1.0},
    "3.11d": {"min_named": 30, "topics": C311_TOPICS},
    "3.11e": {"pairs": 200, "identical_fraction": 1.0},
    "3.11f": {"unchanged_fraction": 1.0},
    "3.11g": {"info_only": True},
    # ---- 3.12 'not computed' [C12] --------------------------------------------------------------------
    "3.12a": {"fraction": 1.0},
    "3.12b": {"fraction": 1.0},
    "3.12c": {"fraction": 1.0},
    "3.12d": {"max_share": 0.01},
    # ---- 3.13 harness self-test -----------------------------------------------------------------------
    "3.13a": {"must_fail": True},
    "3.13b": {"min_plants": 20, "caught_fraction": 1.0},
    "3.13c": {"min_checks": 10_000, "identical_fraction": 1.0, "max_other_random": 0},
    "3.13d": {"values_per_side": 32},
    # ---- 3.14 random differential testing -------------------------------------------------------------
    # 2,000,000 (was 5,000,000): user decision 2026-12-16, decisions.md row "Phase 3 clean formal run: 2,000,000
    # differential situations"; every other count is unchanged
    "3.14a": {"min_situations": 2_000_000, "max_mismatches": 0},
    "3.14b": {"min_per_handler": 2000},
    "3.14c": {"min_share_three_plus": 0.30},
    "3.14d": {"min_situations_all_guesses": 500_000, "guesses_min": 10, "guesses_max": 20},
    "3.14e": {"min_per_value": 1000},
    # ---- 3.15 state reader ----------------------------------------------------------------------------
    "3.15a": {"min_points": 100_000, "fraction": 1.0},
    "3.15b": {"fraction": 1.0},
    "3.15c": {"max_missing": 0},
    "3.15d": {"pairs": 200, "identical_fraction": 1.0},
    # ---- 3.16 probabilities and narrowing exact -------------------------------------------------------
    "3.16a": {"min_pairs": 20_000, "min_generated": 200_000, "fraction": 1.0},
    "3.16b": {"tol": 1e-6, "fraction": 1.0},
    "3.16c": {"min_games": 5000, "fraction": 1.0},
    # ---- 3.17 binding ---------------------------------------------------------------------------------
    "3.17a": {"games": 1000, "max_extra_processes": 0, "max_state_messages": 0},
    "3.17b": {"fraction": 1.0},
    "3.17c": {"decisions": 100_000, "runs": 3, "workers": 8},
    "3.17d": {"must_stop": True},
    "3.17e": {"binding": "napi-rs"},
    # ---- 3.18 caching (only if 3.7 misses F uncached) -------------------------------------------------
    "3.18": {"min_decisions": 2_000_000, "identical_fraction": 1.0, "audit_every": 1000, "planted": 20, "caught": 20},
    # ---- 3.19 manifest --------------------------------------------------------------------------------
    "3.19a": {"must_refuse": True},
    "3.19b": {"must_refuse": True},
    "3.19c": {"must_refuse": True},
    "3.19d": {"max_missing": 0},
    # ---- 3.20 Rust hygiene ----------------------------------------------------------------------------
    "3.20a": {"command": "cargo build --release --locked"},
    "3.20b": {"forbidden": FORBIDDEN_RUST},
    "3.20c": {"home_cargo_unchanged": True},
    "3.20d": {"rustc_version": "rustc 1.100.1 (20ddd0171 2026-11-25) (Homebrew)",
              "cargo_version": "cargo 1.100.1 (3acc79c0c 2026-11-05) (Homebrew)"},
    # ---- 3.21 one verified build ----------------------------------------------------------------------
    "3.21": {"all_equal": True},
    # ---- standing rules -------------------------------------------------------------------------------
    "reg": {"fast_suite_target_s": 300},
    "exit": {"runs_dir_absent": True, "git_clean": True},
}


def test_thresholds_equal_the_plan():
    from vespasian.verify.thresholds3 import THRESHOLDS

    for cid, marks in PLAN.items():
        assert cid in THRESHOLDS, cid
        for k, v in marks.items():
            assert THRESHOLDS[cid][k] == v, (cid, k, THRESHOLDS[cid][k], v)


def test_every_mark_is_pinned():
    from vespasian.verify.thresholds3 import THRESHOLDS

    assert set(THRESHOLDS) == set(PLAN)
    for cid, marks in THRESHOLDS.items():
        assert set(marks) == set(PLAN[cid]), cid


def test_frozen_settings_come_from_config():
    from vespasian.config import FROZEN
    from vespasian.verify.thresholds3 import THRESHOLDS

    for k in ("format_id", "showdown_commit", "workers", "transport", "operating_point", "f"):
        assert THRESHOLDS["3.0a"][k] == FROZEN[k], k
    assert THRESHOLDS["3.7"]["min_decisions_per_s"] == FROZEN["f"] == 800
    assert THRESHOLDS["3.7"]["workers"] == FROZEN["workers"]


def test_check_ids_match_the_report():
    """The ids in docs/verification/phase-3.md's "Every check" table are exactly thresholds3's ids."""
    from vespasian.verify.thresholds3 import THRESHOLDS

    text = (ROOT / "docs" / "verification" / "phase-3.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    ids = re.findall(r"^\| (3\.\d+[a-z]?|reg|exit) \|", section, flags=re.M)
    assert ids, "the check table has rows"
    assert len(ids) == len(set(ids)), "no id twice"
    assert set(ids) == set(THRESHOLDS) == set(PLAN)
