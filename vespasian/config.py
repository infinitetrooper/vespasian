"""Frozen settings: the values fixed when Phase 0 finished. They are settings, not tunables.

Sources: docs/phase-0-decision-report.md ("Numbers frozen for later phases") and docs/decisions.md
(rows 0.12, 0.13, B5 applied, C2, C15). engine/src/config.js states the same format id, Showdown commit
and turn cap; a test checks the two files agree.

    FROZEN               every frozen setting and its value
    OPERATING_POINT      how the B8 operating point is run (8 workers, default priority, no core pinning)
    run_config(**kw)     FROZEN merged with run-only keys. A frozen key given any other value, or an
                         unknown key, raises FrozenSettingError (a ValueError). Giving a frozen key its
                         own value is allowed (so a run can state the settings it relies on).
    same_rules(commit)   whether a file made on that Showdown commit is good here: its Reg M-D has the pinned one's digest
                         (data/showdown-rules.json, written by engine/tools/showdown_rules.js). The pin itself always is.
"""
from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from types import MappingProxyType

FROZEN = MappingProxyType({
    "format_id": "gen9championsvgc2026regmd",              # [B1, C15] Reg M-D rules, Bo1
    "showdown_commit": "54ec6f0868122a11932f820f89494ad6acb0f733",  # [A4]
    "s0": 5828,            # sustained raw simulator decisions/s (0.6, minutes 26-30, full load)
    "e0": 651.6,           # sustained combined-load decisions/s (0.10 / 0.13, user decision)
    "l0": 651.9,           # learner's use of new decisions/s, 2 PPO passes
    "f": 800,              # speed floor for checks 3.7 and 4.16 [C18; user decision 2026-12-16: 800, measured cool]
    "workers": 8,          # [B5] simulator workers
    "transport": "tcp-loopback",  # [B5]
    "operating_point": "full-load",  # [B8] all 8 cores
    "ppo_passes": 2,       # [B5]
    "turn_cap": 150,       # [C2]
    "draw_value": 0.5,     # [C2]
})

# How the "full-load" operating point is run (decisions.md row 0.12): all 8 cores, 8 simulator workers
# launched at default priority, no core pinning. Nothing changes priority or affinity, but for
# training's game workers on macOS (row "[B8 amended]" of 2026-12-27; league/trainer5.py, worker_prefix).
OPERATING_POINT = MappingProxyType({
    "name": "full-load",
    "cores": "all 8 (4 performance + 4 efficiency)",
    "workers": 8,
    "priority": "default",
    "pinning": "none",
})

# Keys a run may set (they are not frozen settings).
RUN_KEYS = frozenset({
    "seed", "games", "pairs", "decisions", "points", "duration_s", "out_dir",
    "round_trips", "trials", "warmup_s", "sample_every_s",
})


@cache
def _rules() -> dict:
    return json.loads((Path(__file__).resolve().parents[1] / "data" / "showdown-rules.json").read_text())


def same_rules(commit) -> bool:
    pin = FROZEN["showdown_commit"]
    return commit == pin or (isinstance(commit, str) and commit in _rules() and _rules()[commit] == _rules().get(pin))


class FrozenSettingError(ValueError):
    """A run asked for a frozen setting other than its frozen value, or for an unknown setting."""


def _same(a, b) -> bool:
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    try:
        return type(a) is type(b) and a == b or (
            isinstance(a, (int, float)) and isinstance(b, (int, float)) and a == b)
    except Exception:  # pragma: no cover - exotic types
        return False


def run_config(**kw) -> dict:
    cfg = dict(FROZEN)
    for k, v in kw.items():
        if k in FROZEN:
            if not _same(v, FROZEN[k]):
                raise FrozenSettingError(
                    f"{k} is a frozen setting ({FROZEN[k]!r}, fixed when Phase 0 finished); got {v!r}")
        elif k not in RUN_KEYS:
            raise FrozenSettingError(f"unknown setting {k!r} (frozen: {sorted(FROZEN)}; run: {sorted(RUN_KEYS)})")
        cfg[k] = v
    return cfg
