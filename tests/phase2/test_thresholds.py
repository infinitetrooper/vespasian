"""Every Phase 2 pass mark lives in vespasian/verify/thresholds2.py and equals the plan's
(docs/implementation-plan.md, Phase 2) or the reading logged in docs/decisions.md ("Phase 2 ...").

A change to a pass mark must fail this test: thresholds are never loosened (standing rule [A1]).
test_every_mark_is_pinned fails if a check or a mark is added to or removed from thresholds2.py without
being pinned here too. Phase 1's marks stay in thresholds.py, pinned by tests/phase1/test_thresholds.py.
"""
from __future__ import annotations

PLAN = {
    # added checks
    "2.0a": {"teams": 8, "team_size": 6, "top_species": 20, "mega_holders_per_team": 1, "validator_accepted": 8},
    "2.0b": {"min_params": 1_000_000, "max_params": 2_000_000},
    "2.0c": {"workers": 8, "transport": "tcp-loopback", "operating_point": "full-load", "ppo_passes": 2,
             "format_id": "gen9championsvgc2026regmd", "env_log_every_s": 60},
    "2.0d": {"games_per_pair": 2, "pairings": 28, "pairing_spread_max": 1},
    "2.0e": {"menu": ("lr", "entropy_coef", "batch_size", "gae_lambda", "snapshot_share", "width"),
             "lr": 3e-4, "entropy_coef": 0.01, "gae_lambda": 0.95, "snapshot_share": 0.20,
             "batch_size": 8192, "snapshot_share_min": 0.0, "snapshot_share_max": 0.30,
             "clip": 0.2, "policy_weight": 1.0, "value_weight": 1.0, "pred_weight": 0.1, "minibatch": 512},
    "2.0f": {"pairs": 200, "identical_fraction": 1.0},
    # 2.1 the model can fit data
    "2.1a": {"examples": 512, "min_action_acc": 0.99, "max_steps": 5000},
    "2.1b": {"examples": 512, "max_value_mse": 0.01},
    "2.1c": {"examples": 512, "min_pred_acc": 0.99},
    # 2.2 PPO maths
    "2.2a": {"cases": 5, "tol": 1e-6, "discount": 1.0, "draw_value": 0.5},
    "2.2b": {"passes": 2},
    "2.2c": {"positions": 1000, "illegal_prob": 0.0, "sum_tol": 1e-6},
    "2.2d": {"positions": 1000, "tol": 1e-6},
    "2.2e": {"positions": 1000, "tol": 1e-5},
    "2.2f": {"games": 1000},
    "2.2g": {"min_ratio": 0.95, "budget_updates": 300, "decisions_per_update": 1536, "eval_episodes": 2000},
    # 2.3 diagnostic against the random bot
    "2.3a": {"minutes": 60, "min_rate": 0.80, "eval_games": 400, "eval_every_min": 10},
    "2.3b": {"weights_discarded": True},
    # 2.4 self-play learns [A6]
    "2.4a": {"max_training_hours": 8, "final_games": 1000, "min_vs_random": 0.90, "min_vs_maxdamage": 0.55},
    "2.4b": {"eval_every_min": 30, "eval_games": 400, "early_end_in_a_row": 2, "confirm_games": 1000},
    "2.4c": {"games": 1000},
    # 2.5-2.7
    "2.5": {"games": 1000, "min_rate": 0.55, "at_fraction": 0.25},
    "2.6": {"min_positions": 20_000, "bins": 10, "max_gap": 0.08},
    "2.7a": {"nonfinite": 0},
    "2.7b": {"min_entropy_nats": 0.1},
    "2.7c": {"center": 0.50, "tolerance": 0.04},
    # 2.8 trimmed sampling [C4]
    "2.8a": {"distributions": 20, "trim_ratio": 0.05, "sum_tol": 1e-6},
    "2.8b": {"distributions": 20, "draws": 10_000, "p_min": 0.01},
    "2.8c": {"learner_training_mode": "train", "evaluation_mode": "trimmed"},
    # 2.9 opponent prediction [C9]
    "2.9a": {"decisions": 1000, "match_fraction": 1.0},
    "2.9b": {"positions": 1000, "identical_fraction": 1.0},
    "2.9c": {"logged_every_evaluation": True},
    "2.9d": {"every_updates": 100},
    "2.9e": {"unchanged": True},
    "c9": {"trigger_share": 0.5},
    "curves": {"table_in_report": True},
    # standing rules
    "reg": {"fast_suite_target_s": 300},
    "exit": {"runs_dir_absent": True, "git_clean": True},
}


def test_thresholds_equal_the_plan():
    from vespasian.verify.thresholds2 import THRESHOLDS

    for cid, marks in PLAN.items():
        assert cid in THRESHOLDS, cid
        for k, v in marks.items():
            assert THRESHOLDS[cid][k] == v, (cid, k, THRESHOLDS[cid][k], v)


def test_every_mark_is_pinned():
    from vespasian.verify.thresholds2 import THRESHOLDS

    assert set(THRESHOLDS) == set(PLAN)
    for cid, marks in THRESHOLDS.items():
        assert set(marks) == set(PLAN[cid]), cid


def test_frozen_settings_come_from_config():
    from vespasian.config import FROZEN
    from vespasian.verify.thresholds2 import THRESHOLDS

    t = THRESHOLDS["2.0c"]
    for k in ("workers", "transport", "operating_point", "ppo_passes", "format_id"):
        assert t[k] == FROZEN[k], k
    assert THRESHOLDS["2.2b"]["passes"] == FROZEN["ppo_passes"] == 2
    assert THRESHOLDS["2.2a"]["draw_value"] == FROZEN["draw_value"]


def test_marks_used_by_the_code_are_the_pinned_ones():
    from vespasian.model import sampling
    from vespasian.train import ppo
    from vespasian.verify.thresholds2 import THRESHOLDS

    assert sampling.TRIM_RATIO == THRESHOLDS["2.8a"]["trim_ratio"]
    assert ppo.PPO_PASSES == THRESHOLDS["2.2b"]["passes"]
    assert ppo.CLIP == THRESHOLDS["2.0e"]["clip"]
    assert ppo.PRED_WEIGHT == THRESHOLDS["2.0e"]["pred_weight"]
    assert ppo.POLICY_WEIGHT == THRESHOLDS["2.0e"]["policy_weight"]
    assert ppo.VALUE_WEIGHT == THRESHOLDS["2.0e"]["value_weight"]
    assert ppo.MINIBATCH == THRESHOLDS["2.0e"]["minibatch"]
