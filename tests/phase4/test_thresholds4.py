"""Every Phase 4 pass mark lives in vespasian/verify/thresholds4.py and equals the plan's
(docs/implementation-plan.md, Phase 4), the frozen values (vespasian/config.py), or a reading logged in
docs/decisions.md ("Phase 4 (built alongside Phase 3's formal run)"). Written before the code.

A change to a pass mark must fail this test: thresholds are never loosened (standing rule [A1]).
test_every_mark_is_pinned fails if a check or a mark is added to or removed from thresholds4.py without being
pinned here too. test_check_ids_match_the_report ties the ids to docs/verification/phase-4.md's check table.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# 4.8's field groups (the plan's list), 4.25's topics, 4.13's reveal kinds
C48_GROUPS = ("hp", "status", "boosts", "item", "ability", "moves", "mega_state", "mega_available",
              "active_bench_fainted", "brought_seen", "weather", "terrain", "trick_room", "tailwind", "screens",
              "turn", "facts")
C425_TOPICS = ("weather_turns_left", "terrain_turns_left", "trick_room_turns_left", "tailwind_turns_left",
               "screen_turns_left", "protect_streak", "first_turn", "last_move", "locks_and_timers",
               "last2_actions", "last2_targets", "last2_first", "last2_damage")
C413_KINDS = ("move_used", "item_activates", "item_consumed", "ability_triggers", "nothing_early")

PLAN = {
    # ---- added checks --------------------------------------------------------------------------------
    "4.0a": {"format_id": "gen9championsvgc2026regmd", "showdown_commit": "54ec6f0868122a11932f820f89494ad6acb0f733",
             "workers": 8, "transport": "tcp-loopback", "operating_point": "full-load", "f": 800},
    "4.0b": {"max_overlap": 0},
    "4.0c": {"progress_every_s": 60, "max_gap_s": 300, "long_run_s": 300},
    # ---- team generator --------------------------------------------------------------------------------
    "4.1a": {"teams": 100_000, "valid_fraction": 1.0},
    "4.1b": {"fixture_accepted": True, "same_format_id": True},
    "4.2": {"teams": 100_000, "max_outside_pool": 0},
    "4.3a": {"teams": 100_000, "max_outside_pool": 0},
    "4.3b": {"listed_fraction": 1.0},
    "4.3c": {"valid_fraction": 1.0},
    "4.3d": {"random_share": 0.70, "archetype_share": 0.30, "tolerance": 0.01},
    "4.3e": {"teams_in_file": 100, "exact_fraction": 1.0},
    "4.3f": {"min_ratio": 0.5, "max_ratio": 2.0},
    "4.3g": {"unmodified_teams": 10_000, "obey_fraction": 1.0, "max_holders": 1},
    "4.3h": {"max_unreachable": 0},
    "4.4a": {"share": 0.10, "tolerance": 0.01, "parts": ("random", "archetype")},
    "4.4b": {"points": 66, "max_per_stat": 32, "shape_fraction": 1.0},
    "4.5": {"teams": 100_000, "min_distinct_fraction": 0.99},
    "4.6": {"seeds": 1_000, "min_same": 1_000},
    "4.17": {"teams": 100, "min_valid": 100, "max_outside_pool": 0},
    "4.18": {"covered_fraction": 1.0, "max_not_computed_share": 0.01},
    "4.19": {"teams": 10_000, "max_outside_list": 0, "min_archetype_teams": 10},
    "4.20": {"min_games": 2_000, "never_ruled_out_fraction": 1.0},
    # ---- dictionary and descriptions -------------------------------------------------------------------
    "4.21": {"max_missing": 0, "min_spare_fraction": 0.20},
    "4.22": {"equal_fraction": 1.0},
    "4.23a": {"model": "qwen3-embedding:8b", "model_id": "64b933495768"},
    "4.23b": {"dim": 1024, "max_nonfinite": 0, "max_all_zero": 0},
    "4.23c": {"anchor": "choiceband", "closer": "choicespecs", "farther": "leftovers"},
    "4.23d": {"identical_loads": 2},
    "4.23e": {"max_ollama_calls": 0},
    "4.24a": {"games": 10_000, "share": 0.25, "tolerance": 0.01},
    "4.24b": {"masked_fraction": 1.0, "hidden_id": 2},
    "4.24c": {"max_evaluation_hidden": 0},
    # ---- encoder -----------------------------------------------------------------------------------------
    "4.7a": {"max_undeclared": 0},
    "4.7b": {"decisions": 100_000, "shape_sets": 1},
    "4.8": {"min_positions": 50, "match_fraction": 1.0, "groups": C48_GROUPS},
    "4.9": {"games": 2_000, "max_nonfinite": 0, "max_out_of_range": 0, "max_unknown_ids": 0},
    "4.10": {"positions": 1_000, "identical_fraction": 1.0},
    "4.11a": {"max_unmarked": 0},
    "4.11b": {"max_spread_fields": 0},
    "4.12": {"decisions": 100_000, "known_fraction": 1.0, "rules": "open"},
    "4.13": {"min_scenarios": 15, "match_fraction": 1.0, "kinds": C413_KINDS},
    "4.14a": {"decisions": 2_000, "unknown_fraction": 1.0},
    "4.14b": {"pairs": 500, "identical_fraction": 1.0},
    "4.14c": {"equal_shape_fraction": 1.0},
    "4.15a": {"pairs": 500, "min_preview": 100, "min_turn1": 100, "min_after_turn5": 100, "identical_fraction": 1.0,
              "modes": ("open", "closed")},
    "4.15b": {"pairs": 500, "only_observed_fraction": 1.0},
    "4.16": {"min_decisions_per_s": 800, "duration_s": 600, "last_window_s": 300, "start_thermal": "nominal",
             "workers": 8, "caching": "off"},
    "4.25a": {"min_positions": 30, "match_fraction": 1.0, "topics": C425_TOPICS},
    "4.25b": {"pairs": 200, "identical_fraction": 1.0},
    "4.26a": {"games": 10_000, "team_orders": 720, "move_orders": 24},
    "4.26b": {"max_position_fields": 0},
    "4.27": {"teams": 100_000, "rare_below": 1 / 10_000},
    # ---- the Rust encoder (added during the build; decisions.md "Phase 4 check 4.28") ------------------------
    "4.28a": {"decisions": 100_000, "max_differing_positions": 0, "max_differing_bytes": 0,
              "max_refusal_mismatches": 0, "rules": ("open", "closed"), "min_per_rules": 40_000,
              "min_hidden": 15_000, "min_preview": 1_000, "min_reshuffled": 5_000},
    "4.28b": {"min_value_positions": 50, "min_revealed_positions": 15, "min_history_positions": 30,
              "identical_fraction": 1.0, "match_fraction": 1.0},
    "4.28c": {"identical_fraction": 1.0, "schema_mismatch_refused": True},
    "4.28d": {"decisions": 20_000, "max_differing_positions": 0, "max_differing_bytes": 0,
              "max_header_mismatches": 0, "max_refusal_mismatches": 0, "rules": ("open", "closed"),
              "min_per_rules": 8_000, "min_evaluation": 3_000, "min_hidden": 2_000, "min_preview": 200,
              "min_preview_shuffled_fraction": 0.9},
    # ---- standing rules ----------------------------------------------------------------------------------
    "reg": {"fast_suite_target_s": 300},
    "exit": {"runs_dir_absent": True, "git_clean": True},
}


def test_thresholds_equal_the_plan():
    from vespasian.verify.thresholds4 import THRESHOLDS

    for cid, marks in PLAN.items():
        assert cid in THRESHOLDS, cid
        for k, v in marks.items():
            assert THRESHOLDS[cid][k] == v, (cid, k, THRESHOLDS[cid][k], v)


def test_every_mark_is_pinned():
    from vespasian.verify.thresholds4 import THRESHOLDS

    assert set(THRESHOLDS) == set(PLAN)
    for cid, marks in THRESHOLDS.items():
        assert set(marks) == set(PLAN[cid]), cid


def test_frozen_settings_come_from_config():
    from vespasian.config import FROZEN
    from vespasian.verify.thresholds4 import THRESHOLDS

    for k in ("format_id", "showdown_commit", "workers", "transport", "operating_point", "f"):
        assert THRESHOLDS["4.0a"][k] == FROZEN[k], k
    assert THRESHOLDS["4.16"]["min_decisions_per_s"] == FROZEN["f"] == 800
    assert THRESHOLDS["4.16"]["workers"] == FROZEN["workers"]


def test_check_ids_match_the_report():
    """The ids in docs/verification/phase-4.md's "Every check" table are exactly thresholds4's ids."""
    from vespasian.verify.thresholds4 import THRESHOLDS

    text = (ROOT / "docs" / "verification" / "phase-4.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    ids = re.findall(r"^\| (4\.\d+[a-z]?|reg|exit) \|", section, flags=re.M)
    assert ids, "the check table has rows"
    assert len(ids) == len(set(ids)), "no id twice"
    assert set(ids) == set(THRESHOLDS) == set(PLAN)
