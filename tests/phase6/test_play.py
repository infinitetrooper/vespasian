"""Checks 6.1 and 6.6 (their one-forward-pass part) and the games behind 6.3, 6.6, 6.8 and 6.13: playing scheduled
games with league models on the real engine. Written before the code (vespasian/league/play.py).

Interface:
    play.ForwardCounter()            the league's own one-forward-pass ledger (it stood in for 5.12's
                                     counter until the integration step; since then a second ledger beside 5.12's)
        .forward(keys)               one model forward pass computed one row for each decision key (g, round, side)
        .asked(key, n_options)       the engine asked for this decision (only decisions with more than one option)
        .played(key, row_of_pass)    the action played for `key` came from that pass's row
        .summary() -> {"decisions", "one_pass", "share", "extra_passes": [...], "no_pass": [...]}
    play.teams_for_seeds(seeds, pool=None) -> {seed: packed team}   the team generator's team for each team seed
                                     (teamFromSeed in engine/src/teamgen), the same team on every call
    play.play_games(a, b, schedule, *, sampling_a="trimmed", sampling_b="trimmed", max_in_flight=1, pool=None)
        a: a model; b: a model or "random" | "maxdamage". Plays every game of `schedule` (league/schedule.py) through
        the bridge in match mode (frozen settings: 8 workers, TCP loopback), at most max_in_flight games at once.
        -> {"scores": [A's score per game, in schedule order], "games": [{"battle_seed", "team_seed", "seat_of",
            "reason", "result", "turns"}], "decisions", "one_pass_share", "counter": summary, "seconds"}
    play.play_one_game(version_path, opponent="random", seed=..) -> {"finished", "reason", "decisions",
        "one_pass_share", ...}   (the golden fixture's game, tests/phase6/test_versions.py)
"""
from __future__ import annotations

import random

import pytest


def _sched(pairs: int, seed: int) -> list:
    """A schedule in league/schedule.py's format, built here so this part's tests don't need Part A's module."""
    rng = random.Random(seed)
    out = []
    for k in range(pairs):
        x, y = (2 ** 31 + rng.getrandbits(31) for _ in range(2))
        seat = {"A": "p1", "B": "p2"} if k % 2 == 0 else {"A": "p2", "B": "p1"}
        for half, (ta, tb) in enumerate(((x, y), (y, x))):
            out.append({"kind": "yardstick", "index": 0, "pair": k, "half": half, "team_seed": {"A": ta, "B": tb},
                        "seat_of": dict(seat), "battle_seed": 2 ** 31 + rng.getrandbits(31)})
    return out


def test_counter_one_pass_per_decision():
    from vespasian.league.play import ForwardCounter

    c = ForwardCounter()
    keys = [("g1", 1, "p1"), ("g2", 1, "p2"), ("g1", 2, "p1")]
    for k in keys:
        c.asked(k, 3)
    c.forward(keys[:2])
    c.forward(keys[2:])
    for k in keys:
        c.played(k, k)
    s = c.summary()
    assert s["decisions"] == 3 and s["one_pass"] == 3 and s["share"] == 1.0
    assert s["extra_passes"] == [] and s["no_pass"] == []


def test_counter_catches_a_second_pass_and_a_missing_pass():
    from vespasian.league.play import ForwardCounter

    c = ForwardCounter()
    a, b, d = ("g1", 1, "p1"), ("g1", 2, "p1"), ("g1", 3, "p1")
    for k in (a, b, d):
        c.asked(k, 2)
    c.forward([a, b])
    c.forward([a])                       # a look-ahead style second pass for a
    c.played(a, a)
    c.played(b, b)
    c.played(d, None)                    # d answered without a pass
    s = c.summary()
    assert s["share"] == pytest.approx(1 / 3)
    assert s["extra_passes"] == [a] and s["no_pass"] == [d]


def test_counter_refuses_forced_decisions():
    from vespasian.league.play import ForwardCounter

    c = ForwardCounter()
    with pytest.raises(ValueError):
        c.asked(("g", 1, "p1"), 1)       # a decision with one legal option never reaches the model


def test_teams_for_seeds_are_the_generators_and_repeatable():
    from vespasian.league import play

    seeds = [2 ** 31 + 5, 2 ** 31 + 77]
    a = play.teams_for_seeds(seeds)
    b = play.teams_for_seeds(list(reversed(seeds)))
    assert a == b and set(a) == set(seeds)
    assert all(isinstance(t, str) and t.count("]") >= 5 for t in a.values())


def test_scheduled_games_on_the_engine_follow_the_schedule_with_one_pass_each():
    """Two team-swapped pairs, the tiny Phase 5 model against the random bot, one game in flight."""
    from vespasian.league import model_api, play

    m = model_api.build(model_api.tiny_config(), seed=9)
    sched = _sched(2, 60402)
    r = play.play_games(m, "random", sched, sampling_a="trimmed", max_in_flight=1)
    assert len(r["scores"]) == 4 and all(s in (0, 0.5, 1) for s in r["scores"])
    for g, s in zip(r["games"], sched):
        assert g["battle_seed"] == s["battle_seed"] and g["team_seed"] == s["team_seed"]
        assert g["seat_of"] == s["seat_of"] and g["reason"] in ("win", "tie", "turncap")
    assert r["decisions"] > 0 and r["one_pass_share"] == 1.0


def test_play_refuses_full_sampling_outside_training():
    from vespasian.league import model_api, play

    m = model_api.build(model_api.tiny_config(), seed=9)
    with pytest.raises(ValueError):
        play.play_games(m, "random", _sched(1, 60403), sampling_a="train")


def test_canonical_team_undoes_the_shuffle_only():
    """The worker shuffles team order and move order; canonical_team undoes exactly that and nothing else."""
    from vespasian.league import play

    a = "Mon1|SPA|item1|abil|m1,m2,m3,m4|Adamant|4,,,,,|||||]Mon2|SPB|item2|abil|n1,n2|Bold|,,,,,|||||"
    b = "Mon2|SPB|item2|abil|n2,n1|Bold|,,,,,|||||]Mon1|SPA|item1|abil|m3,m1,m4,m2|Adamant|4,,,,,|||||"
    c = "Mon2|SPB|item9|abil|n2,n1|Bold|,,,,,|||||]Mon1|SPA|item1|abil|m3,m1,m4,m2|Adamant|4,,,,,|||||"
    named = "Mon2|SPB|item2|abil|N 2,n1|Bold|,,,,,|||||]Mon1|SPA|Item1|abil|M3,m1,m-4,m2|Adamant|4,,,,,|||||"
    assert play.canonical_team(a) == play.canonical_team(b) == play.canonical_team(named)   # IDs vs names
    assert play.canonical_team(a) != play.canonical_team(c)
    assert play.canonical_team(a) != play.canonical_team(a.replace("4,,,,,", "8,,,,,"))   # spreads compared as-is
    assert play.seed_string(0xAB43EC10) == "sodium,000000000000000000000000ab43ec10"


def test_recorded_games_carry_the_engines_seed_and_teams():
    """record=True (what the league loop asks): every game reports the seed string the engine built the battle from
    and whether the two teams it played (shuffle undone) are the scheduled ones (6.15e)."""
    from vespasian.league import model_api, play

    m = model_api.build(model_api.tiny_config(), seed=9)
    sched = _sched(1, 60404)
    r = play.play_games(m, "random", sched, sampling_a="trimmed", max_in_flight=1, record=True)
    for g, s in zip(r["games"], sched):
        assert g["logged_seed"] == play.seed_string(s["battle_seed"])
        assert g["teams_ok"] is True
