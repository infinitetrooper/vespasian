"""The attempt configuration (check 2.0e): only the menu knobs may change between attempts.

Contract (vespasian/selfplay/attempt.py):
  MENU = ("lr", "entropy_coef", "batch_size", "gae_lambda", "snapshot_share", "width")
  AttemptConfig: frozen dataclass whose fields are exactly MENU; ATTEMPT_1 = the plan's starting values
      (lr 3e-4, entropy 0.01, batch 8,192, advantage smoothing 0.95, snapshot share 0.20, width from U2)
  load_attempt_config(path) -> AttemptConfig: a JSON object with any subset of MENU (missing knobs keep
      ATTEMPT_1's values); any other key, a snapshot share outside 0-0.30, lr <= 0, batch_size or width not a
      positive integer, or gae_lambda outside 0-1 raise AttemptConfigError (a ValueError) naming the problem.
  cfg.ppo_config() -> vespasian.train.ppo.PPOConfig with the four trainer knobs.
"""
from __future__ import annotations

import dataclasses
import json

import pytest


def test_menu_and_attempt_one():
    from vespasian.selfplay.attempt import ATTEMPT_1, MENU, AttemptConfig

    assert MENU == ("lr", "entropy_coef", "batch_size", "gae_lambda", "snapshot_share", "width")
    assert tuple(f.name for f in dataclasses.fields(AttemptConfig)) == MENU
    assert ATTEMPT_1.lr == 3e-4 and ATTEMPT_1.entropy_coef == 0.01 and ATTEMPT_1.batch_size == 8192
    assert ATTEMPT_1.gae_lambda == 0.95 and ATTEMPT_1.snapshot_share == 0.20
    assert isinstance(ATTEMPT_1.width, int) and ATTEMPT_1.width > 0
    p = ATTEMPT_1.ppo_config()
    assert (p.lr, p.entropy_coef, p.batch_size, p.gae_lambda) == (3e-4, 0.01, 8192, 0.95)


def test_partial_config_keeps_attempt_one_values(tmp_path):
    from vespasian.selfplay.attempt import ATTEMPT_1, load_attempt_config

    f = tmp_path / "a2.json"
    f.write_text(json.dumps({"lr": 1e-4, "snapshot_share": 0.30}))
    c = load_attempt_config(f)
    assert c.lr == 1e-4 and c.snapshot_share == 0.30
    assert c.batch_size == ATTEMPT_1.batch_size and c.width == ATTEMPT_1.width


@pytest.mark.parametrize("bad", [
    {"gamma": 0.99}, {"discount": 1.0}, {"ppo_passes": 3}, {"passes": 1}, {"pred_weight": 0.0},
    {"clip": 0.3}, {"workers": 4}, {"transport": "pipe"}, {"reward": "hp"}, {"side_tasks": ["hp"]},
    {"snapshot_share": 0.31}, {"snapshot_share": -0.01}, {"lr": 0}, {"batch_size": 0}, {"batch_size": 1.5},
    {"width": -8}, {"gae_lambda": 1.2},
])
def test_anything_off_the_menu_is_refused(tmp_path, bad):
    from vespasian.selfplay.attempt import AttemptConfigError, load_attempt_config

    f = tmp_path / "bad.json"
    f.write_text(json.dumps(bad))
    with pytest.raises(AttemptConfigError):
        load_attempt_config(f)
    assert issubclass(AttemptConfigError, ValueError)


def test_snapshot_share_bounds_are_inclusive(tmp_path):
    from vespasian.selfplay.attempt import load_attempt_config

    for v in (0.0, 0.30):
        f = tmp_path / f"s{v}.json"
        f.write_text(json.dumps({"snapshot_share": v}))
        assert load_attempt_config(f).snapshot_share == v
