"""Every Phase 5 pass mark lives in vespasian/verify/thresholds5.py and equals the plan's (docs/implementation-plan.md,
Phase 5), the frozen values (vespasian/config.py), or a reading logged in docs/decisions.md ("Phase 5 (built ahead,
alongside Phase 3's formal run)"). Written before the code.

A change to a pass mark must fail this test: thresholds are never loosened (standing rule [A1]).
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

PLAN = {
    # ---- added checks --------------------------------------------------------------------------------
    "5.0a": {"format_id": "gen9championsvgc2026regmd", "showdown_commit": "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7",
             "workers": 8, "transport": "tcp-loopback", "operating_point": "full-load", "ppo_passes": 2,
             "caching": "off"},
    "5.0b": {"max_overlap": 0},
    "5.0c": {"progress_every_s": 60, "max_gap_s": 300, "long_run_s": 300, "health_skip_s": 1800},
    # ---- 5.1 model as specified ------------------------------------------------------------------------
    "5.1a": {"min_params": 4_500_000, "max_params": 5_500_000},
    "5.1b": {"outputs": ("policy", "value", "opponent_prediction"), "value_min": 0.0, "value_max": 1.0},
    "5.1c": {"mon_tokens": 12, "field_tokens": 1, "min_fact_tokens": 1, "max_fact_tokens": 8},
    "5.1d": {"pair_tolerance": 1e-5, "preview_options": 90, "preview_tokens": 6},
    "5.1e": {"desc_dim": 1024},
    "5.1f": {"illegal_probability": 0.0, "sum_tolerance": 1e-6},
    "5.1g": {"positions": 1000, "tolerance": 1e-4},
    "5.1h": {"finite": True},
    "5.1i": {"decisions": 20_000, "match_fraction": 1.0},
    # ---- 5.2 batched inference --------------------------------------------------------------------------
    "5.2a": {"positions": 1000, "batch": 512, "tolerance_fp32": 1e-4, "tolerance_half": 1e-2},
    "5.2b": {"requests": 1_000_000, "max_wrong": 0, "max_crosswired": 0, "max_duplicated": 0, "max_lost": 0},
    # ---- 5.3 end-to-end speed: judged from the soak's hour 2 (user decision 2026-12-21, "judge 5.3 from the soak") --
    "5.3a": {"duration_s": 1800, "min_decisions_per_s": 214.0,      # user decision 2026-12-21 (was 0.70 x E0 = 456.12)
             "source": "soak-hour-2"},
    "5.3b": {"max_memory_gb": 12.0, "max_growth": 0.05, "growth_window_s": 1200, "source": "soak-hour-2"},
    "5.3c": {"workers": 8, "transport": "tcp-loopback", "operating_point": "full-load", "ppo_passes": 2},
    # ---- 5.4 closed sheets (Sonnet runs it) -------------------------------------------------------------
    "5.4": {"duration_s": 600, "rules": "closed", "finite": True, "same_shapes": True},
    # ---- 5.5-5.9 the learning proof in the real setup -----------------------------------------------------
    # attempts None: no cap on 5.5 (user decision 2026-12-22)
    "5.5a": {"games": 1000, "pairs": 500, "min_win_rate": 0.95, "yardstick": "random", "max_training_h": 12,
             "attempts": None},
    "5.5b": {"games": 1000, "pairs": 500, "min_win_rate": 0.65, "yardstick": "maxdamage-v1"},
    "5.5c": {"snapshot_share": 0.20, "tolerance": 0.02},
    "5.5d": {"information_only": True},
    "5.6": {"games": 1000, "min_win_rate": 0.55, "quarter": 0.25},
    "5.7a": {"positions": 20_000, "bins": 10, "max_gap": 0.08},
    "5.7b": {"max_nonfinite": 0},
    "5.7c": {"min_entropy_nats": 0.1},
    "5.7d": {"p1_share": 0.50, "tolerance": 0.04},
    "5.8a": {"decisions": 1000, "match_fraction": 1.0},
    "5.8b": {"information_only": True},
    "5.9a": {"pool_top": 25, "held_out": 3, "trained": 22, "max_appearances": 0},
    "5.9b": {"games": 1000, "information_only": True},
    # training_h 3 -> 1: user decision 2026-12-21 ("do all of these, 1 - 5"), cut 4; docs/decisions.md "Path to launch:
    # cuts to the formal schedule". The >= 70% vs random bar is unchanged.
    "5.10a": {"training_h": 1, "games": 1000, "pairs": 500, "min_win_rate": 0.70, "yardstick": "random",
              "attempts": 3},
    "5.10b": {"same_settings_passed_both": True},
    "5.11": {"window_s": 3600, "hours_per_gate": 2},
    # ---- 5.12 no look-ahead ---------------------------------------------------------------------------------
    "5.12a": {"decisions_per_kind": 1000, "kinds": ("evaluation", "frozen_opponent", "learner"),
              "passes_per_decision": 1},
    "5.12b": {"games": 200, "max_step_differences": 0},
    "5.12c": {"max_battle_copies": 0, "max_simulator_damage_calls": 0},
    "5.12d": {"max_search_hits": 0},
    # ---- added during the plan: the Rust-frame path and the learner speed-up ------------------------------
    "5.13": {"decisions": 20_000, "max_differences": 0, "min_pairs": 5_000},
    # 5.14 at full precision: user decision 2026-12-22 (docs/decisions.md "5.14 is judged on the CPU"): the Mac's GPU
    # does not repeat its numbers, so the fp32 proof runs on the CPU, full model, real positions, exactly equal, with the
    # reference against itself (also exactly equal) and a planted difference (must be caught) in the same check. It
    # replaces "GPU, 20 updates, <= 1e-4". 5.14 at half precision: the orchestrator's second decision of 2026-12-18:
    # fp16 autocast (float16) on the CPU, batch 1,024, 5 updates, exactly equal. GPU numbers are information only.
    "5.14": {"positions": 1000, "fp32_device": "cpu", "fp32_model": "full5", "fp32_batch": 1024, "fp32_updates": 10,
             "fp32_tolerance": 0.0, "fp32_control_tolerance": 0.0, "fp32_plant_caught": True, "half_device": "cpu",
             "half_model": "full5", "half_batch": 1024, "half_updates": 5, "half_tolerance": 0.0,
             "gpu": "information_only"},
    # ---- standing rules -------------------------------------------------------------------------------------
    "c9": {"max_mean_share": 0.5},
    "curves": {"information_only": True},
    "reg": {"fast_suite_target_s": 300},
    "exit": {"runs_dir_absent": True, "git_clean": True},
}


def test_thresholds_equal_the_plan():
    from vespasian.verify.thresholds5 import THRESHOLDS

    for cid, marks in PLAN.items():
        assert cid in THRESHOLDS, cid
        for k, v in marks.items():
            assert THRESHOLDS[cid][k] == v, (cid, k, THRESHOLDS[cid][k], v)


def test_every_mark_is_pinned():
    from vespasian.verify.thresholds5 import THRESHOLDS

    assert set(THRESHOLDS) == set(PLAN)
    for cid, marks in THRESHOLDS.items():
        assert set(marks) == set(PLAN[cid]), cid


def test_frozen_settings_come_from_config():
    from vespasian.config import FROZEN
    from vespasian.verify.thresholds5 import THRESHOLDS

    for k in ("format_id", "showdown_commit", "workers", "transport", "operating_point", "ppo_passes"):
        assert THRESHOLDS["5.0a"][k] == FROZEN[k], k
    assert THRESHOLDS["5.3a"]["min_decisions_per_s"] == 214.0      # measured sustained rate, user decision 2026-12-21
    assert THRESHOLDS["5.3c"]["workers"] == FROZEN["workers"]
    # 5.3a and 5.3b are read from the soak's hour 2, not a separate 30-minute run (user decision 2026-12-21)
    assert THRESHOLDS["5.3a"]["source"] == THRESHOLDS["5.3b"]["source"] == "soak-hour-2"


def test_check_ids_match_the_report():
    """The ids in docs/verification/phase-5.md's "Every check" table are exactly thresholds5's ids."""
    from vespasian.verify.thresholds5 import THRESHOLDS

    text = (ROOT / "docs" / "verification" / "phase-5.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    ids = re.findall(r"^\| (5\.\d+[a-z]?|c9|curves|reg|exit) \|", section, flags=re.M)
    assert ids, "the check table has rows"
    assert len(ids) == len(set(ids)), "no id twice"
    assert set(ids) == set(THRESHOLDS) == set(PLAN)


def test_the_plan_table_ids_are_already_complete():
    """Guard (passes before the code): the report's table names every id pinned here."""
    text = (ROOT / "docs" / "verification" / "phase-5.md").read_text()
    section = text.split("## Every check", 1)[1].split("\n## ", 1)[0]
    ids = re.findall(r"^\| (5\.\d+[a-z]?|c9|curves|reg|exit) \|", section, flags=re.M)
    assert ids == list(PLAN), (ids, list(PLAN))
