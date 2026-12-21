"""Every Phase 5 pass mark in one place, copied from docs/implementation-plan.md (Phase 5), the "Every check" table of
docs/verification/phase-5.md and the Phase 5 readings logged in docs/decisions.md ("Made during build", block
"Phase 5 (built ahead, alongside Phase 3's formal run)"). tests/phase5/test_thresholds5.py pins each value, so a change
to any of them fails the fast suite (standing rule: thresholds are frozen and never loosened [A1]).

Counts are formal counts (a check may run more, never fewer). Fractions are written as fractions (1.0 = 100%).
Frozen settings (format, Showdown commit, workers, transport, operating point, PPO passes, E0) are read from
vespasian.config.FROZEN, not restated.
"""
from __future__ import annotations

from types import MappingProxyType

from vespasian.config import FROZEN


def _ro(d: dict) -> MappingProxyType:
    return MappingProxyType(dict(d))


_E0 = FROZEN["e0"]

THRESHOLDS = MappingProxyType({
    # ---- added checks ------------------------------------------------------------------------------------
    # 5.0a frozen settings, asserted by every run (calculator caching off, so 3.18's audit is not needed)
    "5.0a": _ro({**{k: FROZEN[k] for k in ("format_id", "showdown_commit", "workers", "transport", "operating_point",
                                           "ppo_passes")}, "caching": "off"}),
    # 5.0b fresh seeds: none in Phase 5's or Phase 4's development register or among the fast tests' fixed seeds
    "5.0b": _ro({"max_overlap": 0}),
    # 5.0c progress lines every 60 s (no gap over 300 s) in runs over 300 s; Phase 2's health stop after 30 min
    "5.0c": _ro({"progress_every_s": 60, "max_gap_s": 300, "long_run_s": 300, "health_skip_s": 1800}),
    # ---- 5.1 model as specified [B6, A5, C5, C6, C8, C9] ----------------------------------------------------
    "5.1a": _ro({"min_params": 4_500_000, "max_params": 5_500_000}),
    "5.1b": _ro({"outputs": ("policy", "value", "opponent_prediction"), "value_min": 0.0, "value_max": 1.0}),
    "5.1c": _ro({"mon_tokens": 12, "field_tokens": 1, "min_fact_tokens": 1, "max_fact_tokens": 8}),
    "5.1d": _ro({"pair_tolerance": 1e-5, "preview_options": 90, "preview_tokens": 6}),
    "5.1e": _ro({"desc_dim": 1024}),
    "5.1f": _ro({"illegal_probability": 0.0, "sum_tolerance": 1e-6}),
    "5.1g": _ro({"positions": 1000, "tolerance": 1e-4}),
    "5.1h": _ro({"finite": True}),
    "5.1i": _ro({"decisions": 20_000, "match_fraction": 1.0}),
    # ---- 5.2 batched inference -------------------------------------------------------------------------------
    "5.2a": _ro({"positions": 1000, "batch": 512, "tolerance_fp32": 1e-4, "tolerance_half": 1e-2}),
    "5.2b": _ro({"requests": 1_000_000, "max_wrong": 0, "max_crosswired": 0, "max_duplicated": 0, "max_lost": 0}),
    # ---- 5.3 end-to-end speed (Sonnet runs it; quiet machine only) -------------------------------------------
    # user decision 2026-12-21: the measured sustained rate on this laptop (fixed shapes, fp32, hot, 30 min: 213.7;
    # 15 min: 218.4), replacing 0.70 x E0 = 456.12. docs/decisions.md "5.3a target lowered to the measured rate".
    # Judged from the soak's hour 2, not a separate 30-minute run (user decision 2026-12-21, "yes, judge 5.3 from the
    # soak and move 5.4"; docs/decisions.md "5.3 judged from the soak's hour 2"): the rate is hour 2's decisions per
    # second of training time (9.2's reading), duration_s its least training time; the marks are unchanged.
    "5.3a": _ro({"duration_s": 1800, "min_decisions_per_s": 214.0, "source": "soak-hour-2"}),
    "5.3b": _ro({"max_memory_gb": 12.0, "max_growth": 0.05, "growth_window_s": 1200, "source": "soak-hour-2"}),
    "5.3c": _ro({k: FROZEN[k] for k in ("workers", "transport", "operating_point", "ppo_passes")}),
    # ---- 5.4 closed sheets (Sonnet runs it) -------------------------------------------------------------------
    "5.4": _ro({"duration_s": 600, "rules": "closed", "finite": True, "same_shapes": True}),
    # ---- 5.5-5.9 the learning proof in the real setup [A6, A10, C5, C9] --------------------------------------
    # attempts None: no cap on 5.5's attempts (user decision 2026-12-22; phase5.MAX_ATTEMPTS_5_5)
    "5.5a": _ro({"games": 1000, "pairs": 500, "min_win_rate": 0.95, "yardstick": "random", "max_training_h": 12,
                 "attempts": None}),
    "5.5b": _ro({"games": 1000, "pairs": 500, "min_win_rate": 0.65, "yardstick": "maxdamage-v1"}),
    "5.5c": _ro({"snapshot_share": 0.20, "tolerance": 0.02}),
    "5.5d": _ro({"information_only": True}),
    "5.6": _ro({"games": 1000, "min_win_rate": 0.55, "quarter": 0.25}),
    "5.7a": _ro({"positions": 20_000, "bins": 10, "max_gap": 0.08}),
    "5.7b": _ro({"max_nonfinite": 0}),
    "5.7c": _ro({"min_entropy_nats": 0.1}),
    "5.7d": _ro({"p1_share": 0.50, "tolerance": 0.04}),
    "5.8a": _ro({"decisions": 1000, "match_fraction": 1.0}),
    "5.8b": _ro({"information_only": True}),
    "5.9a": _ro({"pool_top": 25, "held_out": 3, "trained": 22, "max_appearances": 0}),
    "5.9b": _ro({"games": 1000, "information_only": True}),
    # ---- 5.10 full-pool check [C19] and 5.11 K [C20, A8] ------------------------------------------------------
    # training_h 3 -> 1: user decision 2026-12-21 ("do all of these, 1 - 5"), cut 4; docs/decisions.md "Path to launch:
    # cuts to the formal schedule". The >= 70% vs random bar is unchanged; 5.11's K comes from that hour.
    "5.10a": _ro({"training_h": 1, "games": 1000, "pairs": 500, "min_win_rate": 0.70, "yardstick": "random",
                  "attempts": 3}),
    "5.10b": _ro({"same_settings_passed_both": True}),
    "5.11": _ro({"window_s": 3600, "hours_per_gate": 2}),
    # ---- 5.12 no look-ahead ------------------------------------------------------------------------------------
    "5.12a": _ro({"decisions_per_kind": 1000, "kinds": ("evaluation", "frozen_opponent", "learner"),
                  "passes_per_decision": 1}),
    "5.12b": _ro({"games": 200, "max_step_differences": 0}),
    "5.12c": _ro({"max_battle_copies": 0, "max_simulator_damage_calls": 0}),
    "5.12d": _ro({"max_search_hits": 0}),
    # ---- added during the plan: the Rust-frame path and the learner speed-up ---------------------------------
    "5.13": _ro({"decisions": 20_000, "max_differences": 0, "min_pairs": 5_000}),
    # 5.14 on the CPU, where numbers repeat, every statistic, weight and output exactly equal. Full precision (user
    # decision 2026-12-22, decisions.md "5.14 is judged on the CPU"; replaces "GPU, 20 updates, <= 1e-4"): the real
    # run's fp32 settings, full model, batch 1,024, 10 updates, with the reference against itself (exactly equal too)
    # and a planted difference that must be caught. Half precision (the orchestrator's second decision of 2026-12-18):
    # fp16 autocast (float16), full model, batch 1,024, 5 updates. GPU numbers are information only.
    "5.14": _ro({"positions": 1000, "fp32_device": "cpu", "fp32_model": "full5", "fp32_batch": 1024,
                 "fp32_updates": 10, "fp32_tolerance": 0.0, "fp32_control_tolerance": 0.0, "fp32_plant_caught": True,
                 "half_device": "cpu", "half_model": "full5", "half_batch": 1024, "half_updates": 5,
                 "half_tolerance": 0.0, "gpu": "information_only"}),
    # ---- standing rules ------------------------------------------------------------------------------------------
    "c9": _ro({"max_mean_share": 0.5}),
    "curves": _ro({"information_only": True}),
    "reg": _ro({"fast_suite_target_s": 300}),
    "exit": _ro({"runs_dir_absent": True, "git_clean": True}),
})

__all__ = ["THRESHOLDS"]
