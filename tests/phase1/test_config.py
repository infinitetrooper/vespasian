"""Frozen settings (Phase 0 values are fixed settings, not tunables) and checks 1.1c / 1.7c configuration.

Contract (vespasian/config.py):
    FROZEN: mapping of every frozen setting to its value.
    run_config(**kw) -> dict: FROZEN merged with run-only keys (seed, games, pairs, decisions, points,
        duration_s, out_dir). Any frozen key given a different value, or any unknown key, raises
        FrozenSettingError (a ValueError). Giving a frozen key its own value is allowed.
"""
from __future__ import annotations

import pytest

EXPECTED = {
    "format_id": "gen9championsvgc2026regmd",
    "showdown_commit": "24c80eefdadc02bbcac1d3a3e69c9f89dad244f7",
    "s0": 5828,
    "e0": 651.6,
    "l0": 651.9,
    "f": 978,
    "workers": 8,
    "transport": "tcp-loopback",
    "operating_point": "full-load",
    "ppo_passes": 2,
    "turn_cap": 150,
    "draw_value": 0.5,
}


def test_frozen_values_equal_phase0():
    from vespasian.config import FROZEN

    for k, v in EXPECTED.items():
        assert FROZEN[k] == v, k


@pytest.mark.parametrize(
    "key,bad",
    [
        ("format_id", "gen9championsvgc2026regmc"),
        ("format_id", "gen9championsvgc2026regmdbo3"),
        ("workers", 7),
        ("workers", 4),
        ("transport", "unix-socket"),
        ("operating_point", "half-load"),
        ("ppo_passes", 3),
        ("s0", 6000),
        ("turn_cap", 200),
        ("draw_value", 0.0),
    ],
)
def test_run_config_rejects_other_frozen_values(key, bad):
    from vespasian.config import FrozenSettingError, run_config

    with pytest.raises(FrozenSettingError):
        run_config(**{key: bad})
    assert issubclass(FrozenSettingError, ValueError)


def test_run_config_rejects_unknown_keys():
    from vespasian.config import FrozenSettingError, run_config

    with pytest.raises(FrozenSettingError):
        run_config(discount=0.99)


def test_run_config_accepts_own_values_and_run_keys():
    from vespasian.config import FROZEN, run_config

    cfg = run_config(workers=8, format_id="gen9championsvgc2026regmd", seed=12, games=100)
    assert cfg["seed"] == 12 and cfg["games"] == 100
    for k, v in FROZEN.items():
        assert cfg[k] == v


def test_node_and_python_agree_on_engine_constants(root):
    """engine/src/config.js and vespasian/config.py state the same format, commit and turn cap."""
    import json
    import subprocess

    from vespasian.config import FROZEN

    out = subprocess.run(
        ["node", "-e", "const c=require('./engine/src/config');"
         "console.log(JSON.stringify({f:c.FORMAT_ID,c:c.SHOWDOWN_COMMIT,t:c.TURN_CAP}))"],
        cwd=root, capture_output=True, text=True, check=True,
    )
    js = json.loads(out.stdout)
    assert js == {"f": FROZEN["format_id"], "c": FROZEN["showdown_commit"], "t": FROZEN["turn_cap"]}
