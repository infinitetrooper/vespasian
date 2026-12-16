"""Every Phase 4 pass mark in one place, copied from docs/implementation-plan.md (Phase 4), the "Every check" table of
docs/verification/phase-4.md and the Phase 4 readings logged in docs/decisions.md ("Made during build", block
"Phase 4 (built alongside Phase 3's formal run)"). tests/phase4/test_thresholds4.py pins each value, so a change to
any of them fails the fast suite (standing rule: thresholds are frozen and never loosened [A1]).

Counts are formal counts (a check may run more, never fewer). Fractions are written as fractions (1.0 = 100%).
Frozen settings (format, Showdown commit, workers, transport, operating point, F) are read from
vespasian.config.FROZEN, not restated: F = 800 (the user's decision of 2026-12-16, "Speed floor F lowered to 800,
measured cool").
"""
from __future__ import annotations

from types import MappingProxyType

from vespasian.config import FROZEN


def _ro(d: dict) -> MappingProxyType:
    return MappingProxyType(dict(d))


# 4.8's field groups (the plan's list), 4.25's topics, 4.13's reveal kinds
C48_GROUPS = ("hp", "status", "boosts", "item", "ability", "moves", "mega_state", "mega_available",
              "active_bench_fainted", "brought_seen", "weather", "terrain", "trick_room", "tailwind", "screens",
              "turn", "facts")
C425_TOPICS = ("weather_turns_left", "terrain_turns_left", "trick_room_turns_left", "tailwind_turns_left",
               "screen_turns_left", "protect_streak", "first_turn", "last_move", "locks_and_timers",
               "last2_actions", "last2_targets", "last2_first", "last2_damage")
C413_KINDS = ("move_used", "item_activates", "item_consumed", "ability_triggers", "nothing_early")

THRESHOLDS = MappingProxyType({
    # ---- added checks ------------------------------------------------------------------------------------
    # 4.0a frozen settings: every engine and timing run asserts them (a run asking for anything else is refused)
    "4.0a": _ro({k: FROZEN[k] for k in ("format_id", "showdown_commit", "workers", "transport", "operating_point", "f")}),
    # 4.0b fresh seeds: no formal seed in a development register or among the fast tests' fixed seeds
    "4.0b": _ro({"max_overlap": 0}),
    # 4.0c long runs watched: a progress line every 60 s, no gap over 300 s, for every run longer than 300 s
    "4.0c": _ro({"progress_every_s": 60, "max_gap_s": 300, "long_run_s": 300}),
    # ---- team generator [C15, C17] -------------------------------------------------------------------------
    "4.1a": _ro({"teams": 100_000, "valid_fraction": 1.0}),
    "4.1b": _ro({"fixture_accepted": True, "same_format_id": True}),
    "4.2": _ro({"teams": 100_000, "max_outside_pool": 0}),
    "4.3a": _ro({"teams": 100_000, "max_outside_pool": 0}),
    "4.3b": _ro({"listed_fraction": 1.0}),
    "4.3c": _ro({"valid_fraction": 1.0}),
    "4.3d": _ro({"random_share": 0.70, "archetype_share": 0.30, "tolerance": 0.01}),
    "4.3e": _ro({"teams_in_file": 100, "exact_fraction": 1.0}),
    "4.3f": _ro({"min_ratio": 0.5, "max_ratio": 2.0}),
    "4.3g": _ro({"unmodified_teams": 10_000, "obey_fraction": 1.0, "max_holders": 1}),
    "4.3h": _ro({"max_unreachable": 0}),
    "4.4a": _ro({"share": 0.10, "tolerance": 0.01, "parts": ("random", "archetype")}),
    "4.4b": _ro({"points": 66, "max_per_stat": 32, "shape_fraction": 1.0}),
    "4.5": _ro({"teams": 100_000, "min_distinct_fraction": 0.99}),
    "4.6": _ro({"seeds": 1_000, "min_same": 1_000}),
    "4.17": _ro({"teams": 100, "min_valid": 100, "max_outside_pool": 0}),
    "4.18": _ro({"covered_fraction": 1.0, "max_not_computed_share": 0.01}),
    "4.19": _ro({"teams": 10_000, "max_outside_list": 0, "min_archetype_teams": 10}),
    "4.20": _ro({"min_games": 2_000, "never_ruled_out_fraction": 1.0}),
    # ---- dictionary and descriptions [C5, C14] -------------------------------------------------------------
    "4.21": _ro({"max_missing": 0, "min_spare_fraction": 0.20}),
    "4.22": _ro({"equal_fraction": 1.0}),
    "4.23a": _ro({"model": "qwen3-embedding:8b", "model_id": "64b933495768"}),
    "4.23b": _ro({"dim": 1024, "max_nonfinite": 0, "max_all_zero": 0}),
    "4.23c": _ro({"anchor": "choiceband", "closer": "choicespecs", "farther": "leftovers"}),
    "4.23d": _ro({"identical_loads": 2}),
    "4.23e": _ro({"max_ollama_calls": 0}),
    "4.24a": _ro({"games": 10_000, "share": 0.25, "tolerance": 0.01}),
    "4.24b": _ro({"masked_fraction": 1.0, "hidden_id": 2}),
    "4.24c": _ro({"max_evaluation_hidden": 0}),
    # ---- encoder -------------------------------------------------------------------------------------------
    "4.7a": _ro({"max_undeclared": 0}),
    "4.7b": _ro({"decisions": 100_000, "shape_sets": 1}),
    "4.8": _ro({"min_positions": 50, "match_fraction": 1.0, "groups": C48_GROUPS}),
    "4.9": _ro({"games": 2_000, "max_nonfinite": 0, "max_out_of_range": 0, "max_unknown_ids": 0}),
    "4.10": _ro({"positions": 1_000, "identical_fraction": 1.0}),
    "4.11a": _ro({"max_unmarked": 0}),
    "4.11b": _ro({"max_spread_fields": 0}),
    "4.12": _ro({"decisions": 100_000, "known_fraction": 1.0, "rules": "open"}),
    "4.13": _ro({"min_scenarios": 15, "match_fraction": 1.0, "kinds": C413_KINDS}),
    "4.14a": _ro({"decisions": 2_000, "unknown_fraction": 1.0}),
    "4.14b": _ro({"pairs": 500, "identical_fraction": 1.0}),
    "4.14c": _ro({"equal_shape_fraction": 1.0}),
    "4.15a": _ro({"pairs": 500, "min_preview": 100, "min_turn1": 100, "min_after_turn5": 100,
                  "identical_fraction": 1.0, "modes": ("open", "closed")}),
    "4.15b": _ro({"pairs": 500, "only_observed_fraction": 1.0}),
    # 4.16 [C18]: the same floor as 3.7, F from the frozen settings; 10 minutes sustained, started cool
    "4.16": _ro({"min_decisions_per_s": FROZEN["f"], "duration_s": 600, "last_window_s": 300,
                 "start_thermal": "nominal", "workers": FROZEN["workers"], "caching": "off"}),
    "4.25a": _ro({"min_positions": 30, "match_fraction": 1.0, "topics": C425_TOPICS}),
    "4.25b": _ro({"pairs": 200, "identical_fraction": 1.0}),
    "4.26a": _ro({"games": 10_000, "team_orders": 720, "move_orders": 24}),
    "4.26b": _ro({"max_position_fields": 0}),
    "4.27": _ro({"teams": 100_000, "rare_below": 1 / 10_000}),
    # ---- the Rust encoder (added during the build: decisions.md, "Phase 4 encoder in Rust, inside the game workers",
    # a user decision; "Phase 4 check 4.28: the Rust encoder equals the Python encoder", made during build) -------
    # 4.28a identity on real games from fresh seeds: every tensor and mask byte-identical, open and closed sheets, names
    # hidden as drawn, the worker's per-game shuffle and 4.26b's reordering included; a refusal on one side only counts
    "4.28a": _ro({"decisions": 100_000, "max_differing_positions": 0, "max_differing_bytes": 0,
                  "max_refusal_mismatches": 0, "rules": ("open", "closed"), "min_per_rules": 40_000,
                  "min_hidden": 15_000, "min_preview": 1_000, "min_reshuffled": 5_000}),
    # 4.28b every scripted position (4.8, 4.13, 4.25a) and the leak and mask tests through the Rust path
    "4.28b": _ro({"min_value_positions": 50, "min_revealed_positions": 15, "min_history_positions": 30,
                  "identical_fraction": 1.0, "match_fraction": 1.0}),
    # 4.28c the arrays Python receives over the bridge equal Encoder4's; another schema is refused
    "4.28c": _ro({"identical_fraction": 1.0, "schema_mismatch_refused": True}),
    # 4.28d the arrays Python receives from real match-mode workers (self-play, training and evaluation games) with the
    # per-game shuffle on equal Encoder4's, header included; the shuffle ran before encoding (every team-preview
    # observation in gameShuffle's order, nearly all different from the unshuffled order); no refusal, no crash
    "4.28d": _ro({"decisions": 20_000, "max_differing_positions": 0, "max_differing_bytes": 0,
                  "max_header_mismatches": 0, "max_refusal_mismatches": 0, "rules": ("open", "closed"),
                  "min_per_rules": 8_000, "min_evaluation": 3_000, "min_hidden": 2_000, "min_preview": 200,
                  "min_preview_shuffled_fraction": 0.9}),
    # ---- standing rules ------------------------------------------------------------------------------------
    "reg": _ro({"fast_suite_target_s": 300}),
    "exit": _ro({"runs_dir_absent": True, "git_clean": True}),
})
