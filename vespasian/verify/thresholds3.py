"""Every Phase 3 pass mark in one place, copied from docs/implementation-plan.md (Phase 3), the "Every check"
table of docs/verification/phase-3.md and the Phase 3 readings logged in docs/decisions.md ("Made during
build", rows "Phase 3 ..."). tests/phase3/test_thresholds.py pins each value, so a change to any of them fails
the fast suite (standing rule: thresholds are frozen and never loosened [A1]). Phase 1's and Phase 2's marks
stay in thresholds.py and thresholds2.py.

Counts are formal counts (a check may run more, never fewer). Fractions are written as fractions
(1.0 = 100%). Frozen settings (format, Showdown commit, workers, transport, operating point, F) are read from
vespasian.config.FROZEN, not restated. Every exact check is 100% / 0 mismatches on computed facts; the only
relief is the 'not computed' marker [C12], bounded at 1% (3.12d).
"""
from __future__ import annotations

from types import MappingProxyType

from vespasian.config import FROZEN


def _ro(d: dict) -> MappingProxyType:
    return MappingProxyType(dict(d))


# The plan's 3.1 scenario categories, 3.4 named speed scenarios, 3.11 narrowing topics and 3.9 what-if groups.
C31_CATEGORIES = ("damage_items", "damage_abilities", "weather", "terrain", "screens", "spread_reduction",
                  "critical_hits", "stab", "burn", "boosts", "ally_support", "multi_hit", "fixed_damage",
                  "stat_dependent", "type_immunities")
C34_NAMED = ("tailwind", "trick_room", "paralysis", "speed_items", "weather_speed_abilities", "priority_moves",
             "mega_speed")
C311_TOPICS = ("tailwind", "trick_room", "paralysis", "speed_items", "speed_abilities", "stat_changes", "priority",
               "speed_ties", "move_order_effects", "damage_rolls", "critical_hits", "spread_reduction", "screens",
               "weather", "terrain", "damage_items_abilities", "multi_hit")
C39_GROUPS = ("bench", "their_nonactive", "own_mega", "their_mega", "preview")
# 3.20b: commands and files that would install, upgrade, remove or replace Rust (none may appear)
FORBIDDEN_RUST = ("rustup", "brew install rust", "brew upgrade rust", "brew uninstall rust", "brew reinstall rust",
                  "brew remove rust", "rust-toolchain")

THRESHOLDS = MappingProxyType({
    # ---- added checks ----------------------------------------------------------------------------------
    # 3.0a frozen settings: every engine and timing run asserts them (a run asking for anything else is refused)
    "3.0a": _ro({"format_id": FROZEN["format_id"], "showdown_commit": FROZEN["showdown_commit"],
                 "workers": FROZEN["workers"], "transport": FROZEN["transport"],
                 "operating_point": FROZEN["operating_point"], "f": FROZEN["f"]}),
    # 3.0b fresh seeds: no formal seed in the development register or among the fast tests' fixed seeds
    "3.0b": _ro({"max_overlap": 0}),
    # 3.0c long runs are watched: a progress line every 60 s, no gap over 300 s, for runs longer than 300 s
    "3.0c": _ro({"progress_every_s": 60, "max_gap_s": 300, "long_run_s": 300}),
    # 3.0d production path: no formal comparison made any other way
    "3.0d": _ro({"max_other_path": 0}),
    # 3.0e reference and Smogon kept out of the fact path
    "3.0e": _ro({"forbidden_modules": ("engine/src/reference/", "@smogon/calc", "sim/battle-actions")}),
    # ---- 3.1 scenario suite and coverage -----------------------------------------------------------------
    "3.1a": _ro({"min_scenarios": 150, "exact_fraction": 1.0, "values": 16, "crit_values": 16,
                 "categories": C31_CATEGORIES}),
    "3.1b": _ro({"coverage_fraction": 1.0}),
    "3.1c": _ro({"confirmed_fraction": 1.0}),
    "3.1d": _ro({"equal_fraction": 1.0}),
    # ---- 3.2 real games, exact [B7 amended] --------------------------------------------------------------
    "3.2a": _ro({"min_attacks": 20_000, "exact_fraction": 1.0, "max_mismatches": 0,
                 "sources": ("random", "maxdamage")}),
    "3.2b": _ro({"among_fraction": 1.0}),
    "3.2c": _ro({"exact_fraction": 1.0}),
    "3.2d": _ro({"pool_entries": 100, "min_as_attacker": 1, "min_as_target": 1}),
    # ---- 3.3 guaranteed ranges for the hidden spread -----------------------------------------------------
    "3.3": _ro({"min_samples": 20_000, "contains_fraction": 1.0}),
    # ---- 3.4 speed and move order --------------------------------------------------------------------------
    "3.4a": _ro({"min_turns": 20_000, "equal_fraction": 1.0}),
    "3.4b": _ro({"order_fraction": 1.0}),
    "3.4c": _ro({"min_situations": 1_000_000, "max_mismatches": 0}),
    "3.4d": _ro({"named": C34_NAMED, "fraction": 1.0}),
    # ---- 3.5 type matchups and KO flags --------------------------------------------------------------------
    "3.5a": _ro({"fraction": 1.0}),
    "3.5b": _ro({"fraction": 1.0}),
    "3.5c": _ro({"exhaustive": True, "max_mismatches": 0}),
    "3.5d": _ro({"fraction": 1.0}),
    "3.5e": _ro({"fraction": 1.0}),
    # ---- 3.6 computing facts never disturbs the game -------------------------------------------------------
    "3.6a": _ro({"min_checks": 10_000, "identical_fraction": 1.0}),
    "3.6b": _ro({"games": 500, "identical_fraction": 1.0}),
    "3.6c": _ro({"games": 500, "max_battle_copies": 0, "max_damage_calls": 0}),
    # ---- 3.7 speed floor F [C18], uncached first ------------------------------------------------------------
    "3.7": _ro({"min_decisions_per_s": FROZEN["f"], "minutes": 10, "last_window_minutes": 5,
                "workers": FROZEN["workers"], "caching": False}),
    # ---- 3.8 the bot, after the formal pass ----------------------------------------------------------------
    "3.8": _ro({"decisions": 5000, "match_fraction": 1.0, "max_smogon_calls": 0, "version": "v1"}),
    # ---- 3.9 fact groups [C10] -----------------------------------------------------------------------------
    "3.9a": _ro({"min_positions": 40, "fraction": 1.0}),
    "3.9b": _ro({"min_per_group": 5000, "fraction": 1.0, "groups": C39_GROUPS}),
    # ---- 3.10 usage-weighted probabilities [C11] -----------------------------------------------------------
    "3.10a": _ro({"max_buckets": 20, "min_buckets": 10, "weight_tol": 1e-6, "rows": 151}),
    "3.10b": _ro({"min_pairs": 20_000, "tol": 1e-6}),
    # ---- 3.11 in-game narrowing never rules out the truth [C11] (frozen) ------------------------------------
    "3.11a": _ro({"min_games": 5000, "never_ruled_out_fraction": 1.0}),
    "3.11b": _ro({"unusual_share": 0.10, "contains_fraction": 1.0}),
    "3.11c": _ro({"reset_fraction": 1.0}),
    "3.11d": _ro({"min_named": 30, "topics": C311_TOPICS}),
    "3.11e": _ro({"pairs": 200, "identical_fraction": 1.0}),
    "3.11f": _ro({"unchanged_fraction": 1.0}),
    "3.11g": _ro({"info_only": True}),
    # ---- 3.12 'not computed' [C12] -------------------------------------------------------------------------
    "3.12a": _ro({"fraction": 1.0}),
    "3.12b": _ro({"fraction": 1.0}),
    "3.12c": _ro({"fraction": 1.0}),
    "3.12d": _ro({"max_share": 0.01}),
    # ---- 3.13 the exact-comparison harness can be trusted ---------------------------------------------------
    "3.13a": _ro({"must_fail": True}),
    "3.13b": _ro({"min_plants": 20, "caught_fraction": 1.0}),
    "3.13c": _ro({"min_checks": 10_000, "identical_fraction": 1.0, "max_other_random": 0}),
    "3.13d": _ro({"values_per_side": 32}),
    # ---- 3.14 random differential testing [B7 amended] -----------------------------------------------------
    # the clean formal run's count: 2,000,000 (the plan's 5,000,000 before the user's decision of 2026-12-16,
    # decisions.md row "Phase 3 clean formal run: 2,000,000 differential situations"); every other count unchanged
    "3.14a": _ro({"min_situations": 2_000_000, "max_mismatches": 0}),
    "3.14b": _ro({"min_per_handler": 2000}),
    "3.14c": _ro({"min_share_three_plus": 0.30}),
    "3.14d": _ro({"min_situations_all_guesses": 500_000, "guesses_min": 10, "guesses_max": 20}),
    "3.14e": _ro({"min_per_value": 1000}),
    # ---- 3.15 reading battle state into the calculator -----------------------------------------------------
    "3.15a": _ro({"min_points": 100_000, "fraction": 1.0}),
    "3.15b": _ro({"fraction": 1.0}),
    "3.15c": _ro({"max_missing": 0}),
    "3.15d": _ro({"pairs": 200, "identical_fraction": 1.0}),
    # ---- 3.16 probabilities and narrowing exact against Showdown [C11, B7 amended] -------------------------
    "3.16a": _ro({"min_pairs": 20_000, "min_generated": 200_000, "fraction": 1.0}),
    "3.16b": _ro({"tol": 1e-6, "fraction": 1.0}),
    "3.16c": _ro({"min_games": 5000, "fraction": 1.0}),
    # ---- 3.17 called inside the simulator workers ----------------------------------------------------------
    "3.17a": _ro({"games": 1000, "max_extra_processes": 0, "max_state_messages": 0}),
    "3.17b": _ro({"fraction": 1.0}),
    "3.17c": _ro({"decisions": 100_000, "runs": 3, "workers": FROZEN["workers"]}),
    "3.17d": _ro({"must_stop": True}),
    "3.17e": _ro({"binding": "napi-rs"}),
    # ---- 3.18 caching, only if 3.7 misses F uncached, and only if identical ---------------------------------
    "3.18": _ro({"min_decisions": 2_000_000, "identical_fraction": 1.0, "audit_every": 1000, "planted": 20,
                 "caught": 20}),
    # ---- 3.19 tied to the pinned Showdown ------------------------------------------------------------------
    "3.19a": _ro({"must_refuse": True}),
    "3.19b": _ro({"must_refuse": True}),
    "3.19c": _ro({"must_refuse": True}),
    "3.19d": _ro({"max_missing": 0}),
    # ---- 3.20 Rust is used as agreed -----------------------------------------------------------------------
    "3.20a": _ro({"command": "cargo build --release --locked"}),
    "3.20b": _ro({"forbidden": FORBIDDEN_RUST}),
    "3.20c": _ro({"home_cargo_unchanged": True}),
    "3.20d": _ro({"rustc_version": "rustc 1.100.1 (20ddd0171 2026-11-25) (Homebrew)",
                  "cargo_version": "cargo 1.100.1 (3acc79c0c 2026-11-05) (Homebrew)"}),
    # ---- 3.21 one verified build ---------------------------------------------------------------------------
    "3.21": _ro({"all_equal": True}),
    # ---- standing rules ------------------------------------------------------------------------------------
    "reg": _ro({"fast_suite_target_s": 300}),
    "exit": _ro({"runs_dir_absent": True, "git_clean": True}),
})
