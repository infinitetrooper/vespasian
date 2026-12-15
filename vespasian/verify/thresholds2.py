"""Every Phase 2 pass mark in one place, copied from docs/implementation-plan.md (Phase 2), the checks table
of docs/verification/phase-2.md and the Phase 2 readings logged in docs/decisions.md ("Made during build").
tests/phase2/test_thresholds.py pins each value, so a change to any of them fails the fast suite (standing
rule: thresholds are frozen and never loosened [A1]). Phase 1's marks stay in thresholds.py.

Counts are formal counts (a check may run more, never fewer). Fractions are written as fractions
(1.0 = 100%). Frozen settings (workers, transport, operating point, PPO passes, format, draw value) are read
from vespasian.config.FROZEN, not restated.
"""
from __future__ import annotations

from types import MappingProxyType

from vespasian.config import FROZEN


def _ro(d: dict) -> MappingProxyType:
    return MappingProxyType(dict(d))


THRESHOLDS = MappingProxyType({
    # ---- added checks ----------------------------------------------------------------------------------
    # 2.0a the 8 fixed teams (decisions.md "Phase 2 fixed teams")
    "2.0a": _ro({"teams": 8, "team_size": 6, "top_species": 20, "mega_holders_per_team": 1,
                 "validator_accepted": 8}),
    # 2.0b model size: about 1-2M parameters
    "2.0b": _ro({"min_params": 1_000_000, "max_params": 2_000_000}),
    # 2.0c frozen run settings [B5, B8, C15]
    "2.0c": _ro({"workers": FROZEN["workers"], "transport": FROZEN["transport"],
                 "operating_point": FROZEN["operating_point"], "ppo_passes": FROZEN["ppo_passes"],
                 "format_id": FROZEN["format_id"], "env_log_every_s": 60}),
    # 2.0d evaluation harness self-test [A7]
    "2.0d": _ro({"games_per_pair": 2, "pairings": 28, "pairing_spread_max": 1}),
    # 2.0e attempt menu and fixed training settings (decisions.md "Phase 2 attempt knobs") [A10]
    "2.0e": _ro({"menu": ("lr", "entropy_coef", "batch_size", "gae_lambda", "snapshot_share", "width"),
                 "lr": 3e-4, "entropy_coef": 0.01, "gae_lambda": 0.95, "snapshot_share": 0.20,
                 "batch_size": 8192, "snapshot_share_min": 0.0, "snapshot_share_max": 0.30,
                 "clip": 0.2, "policy_weight": 1.0, "value_weight": 1.0, "pred_weight": 0.1,
                 "minibatch": 512}),
    # 2.0f observation purity: 200 pairs differing only in hidden information give identical observations
    "2.0f": _ro({"pairs": 200, "identical_fraction": 1.0}),
    # ---- 2.1 the model can fit data -----------------------------------------------------------------------
    "2.1a": _ro({"examples": 512, "min_action_acc": 0.99, "max_steps": 5000}),
    "2.1b": _ro({"examples": 512, "max_value_mse": 0.01}),
    "2.1c": _ro({"examples": 512, "min_pred_acc": 0.99}),
    # ---- 2.2 PPO maths ---------------------------------------------------------------------------------
    "2.2a": _ro({"cases": 5, "tol": 1e-6, "discount": 1.0, "draw_value": FROZEN["draw_value"]}),  # [C2]
    "2.2b": _ro({"passes": FROZEN["ppo_passes"]}),  # [B5]
    "2.2c": _ro({"positions": 1000, "illegal_prob": 0.0, "sum_tol": 1e-6}),
    "2.2d": _ro({"positions": 1000, "tol": 1e-6}),
    "2.2e": _ro({"positions": 1000, "tol": 1e-5}),  # [C6]
    "2.2f": _ro({"games": 1000}),  # report-only list sizes
    "2.2g": _ro({"min_ratio": 0.95, "budget_updates": 300, "decisions_per_update": 1536,
                 "eval_episodes": 2000}),  # toy game
    # ---- 2.3 diagnostic against the random bot --------------------------------------------------------
    "2.3a": _ro({"minutes": 60, "min_rate": 0.80, "eval_games": 400, "eval_every_min": 10}),
    "2.3b": _ro({"weights_discarded": True}),
    # ---- 2.4 self-play learns [A6] ----------------------------------------------------------------------
    "2.4a": _ro({"max_training_hours": 8, "final_games": 1000, "min_vs_random": 0.90,
                 "min_vs_maxdamage": 0.55}),
    "2.4b": _ro({"eval_every_min": 30, "eval_games": 400, "early_end_in_a_row": 2, "confirm_games": 1000}),
    "2.4c": _ro({"games": 1000}),  # top-choice rate, information only
    # ---- 2.5-2.7 ----------------------------------------------------------------------------------------
    "2.5": _ro({"games": 1000, "min_rate": 0.55, "at_fraction": 0.25}),
    "2.6": _ro({"min_positions": 20_000, "bins": 10, "max_gap": 0.08}),
    "2.7a": _ro({"nonfinite": 0}),
    "2.7b": _ro({"min_entropy_nats": 0.1}),
    "2.7c": _ro({"center": 0.50, "tolerance": 0.04}),
    # ---- 2.8 trimmed sampling [C4] ----------------------------------------------------------------------
    "2.8a": _ro({"distributions": 20, "trim_ratio": 0.05, "sum_tol": 1e-6}),
    "2.8b": _ro({"distributions": 20, "draws": 10_000, "p_min": 0.01}),
    "2.8c": _ro({"learner_training_mode": "train", "evaluation_mode": "trimmed"}),
    # ---- 2.9 opponent prediction [C9] --------------------------------------------------------------------
    "2.9a": _ro({"decisions": 1000, "match_fraction": 1.0}),
    "2.9b": _ro({"positions": 1000, "identical_fraction": 1.0}),
    "2.9c": _ro({"logged_every_evaluation": True}),
    "2.9d": _ro({"every_updates": 100}),
    "2.9e": _ro({"unchanged": True}),
    "c9": _ro({"trigger_share": 0.5}),  # stop-and-ask trigger after a failed attempt
    "curves": _ro({"table_in_report": True}),
    # ---- standing rules ----------------------------------------------------------------------------------
    "reg": _ro({"fast_suite_target_s": 300}),
    "exit": _ro({"runs_dir_absent": True, "git_clean": True}),
})
