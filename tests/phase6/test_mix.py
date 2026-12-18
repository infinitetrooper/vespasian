"""Check 6.5: the opponent mix is as configured [A10, C4]. Written before the code (vespasian/league/mix.py).

Interface:
    mix.OpponentMix(seed, weighting="struggle" | "uniform", past_share=0.20, max_loaded=4)
        .add_version(v)                 a promoted version joins the past opponents
        .record(v, learner_score)       a finished training game against v (1 / 0 / 0.5 from the learner's side)
        .win_rate(v) -> the learner's measured win rate against v: (score + 1) / (games + 2)
        .weights() -> {v: weight}       struggle: max((1 - win_rate)^2, FLOOR); uniform: 1 each
        .loaded -> sorted list          the past versions loaded now (at most 4)
        .next_game() -> {"game": i, "opponent": "self" | v}
            game i is a past-version game exactly when floor((i + 1) x 0.2) > floor(i x 0.2) and a version exists
            (the even spacing of Phase 2's reading); its opponent is drawn from the loaded set by weight
        .to_json() / OpponentMix.from_json(d)  (the opponent-choice statistics survive a restart, 7.2)
    mix.FLOOR = 0.05
    mix.training_sides(game) -> seats whose experience is trained on: both seats for "self", the learner's only for
        a past version; game = {"opponent", "learner_seat"}
    mix.sampling_mode(player, purpose) -> "train" only for the learner in a training game, else "trimmed" [C4]
    mix.assert_sampling(roles)          raises ValueError if a frozen opponent would sample "train" or the learner
        would sample anything but "train" in a training game; roles = {"learner": mode, "frozen": mode}
    mix.FrozenPool(max_loaded=4).load(key, path) -> a frozen model (no gradients, eval mode); .get(key); .drop(key)
"""
from __future__ import annotations

import pytest
import torch

from vespasian.verify.thresholds6 import THRESHOLDS as T

M = T["6.5"]


def _mix(weighting="struggle", n_versions=5, seed=3):
    from vespasian.league.mix import OpponentMix

    mx = OpponentMix(seed=seed, weighting=weighting)
    for v in range(n_versions):
        mx.add_version(v)
    return mx


def _set_rates(mx, rates):
    for v, r in rates.items():
        wins = round(r * 200)
        for i in range(200):
            mx.record(v, 1 if i < wins else 0)


def test_shares_over_10000_games_are_80_20():
    mx = _mix()
    games = [mx.next_game() for _ in range(M["games"])]
    past = sum(1 for g in games if g["opponent"] != "self")
    assert abs(past / M["games"] - M["past_share"]) <= M["tolerance"]
    assert abs((M["games"] - past) / M["games"] - M["self_share"]) <= M["tolerance"]
    assert [g["game"] for g in games] == list(range(M["games"]))


def test_no_past_games_before_the_first_version():
    from vespasian.league.mix import OpponentMix

    mx = OpponentMix(seed=1)
    assert all(mx.next_game()["opponent"] == "self" for _ in range(50))


def test_harder_opponents_are_drawn_more_often():
    mx = _mix()
    rates = {0: 0.95, 1: 0.70, 2: 0.50, 3: 0.30, 4: 0.10}
    _set_rates(mx, rates)
    counts = {v: 0 for v in rates}
    for _ in range(M["games"]):
        g = mx.next_game()
        if g["opponent"] != "self":
            assert g["opponent"] in mx.loaded
            counts[g["opponent"]] += 1
    by_rate = [counts[v] for v in sorted(rates, key=rates.get)]       # lowest learner win rate first
    assert by_rate == sorted(by_rate, reverse=True), counts            # monotone: harder drawn more often
    assert all(c > 0 for c in counts.values())                        # the floor: none is forgotten


def test_weights_follow_the_rule():
    from vespasian.league.mix import FLOOR

    mx = _mix(n_versions=3)
    _set_rates(mx, {0: 0.5, 1: 0.99, 2: 0.0})
    w = mx.weights()
    assert mx.win_rate(0) == pytest.approx(101 / 202)
    assert w[0] == pytest.approx((1 - 101 / 202) ** 2)
    assert w[1] == FLOOR
    assert w[2] == pytest.approx((1 - 1 / 202) ** 2)


def test_at_most_4_loaded_at_once():
    mx = _mix(n_versions=9)
    for _ in range(3000):
        mx.next_game()
        assert len(mx.loaded) <= M["max_loaded"]


def test_uniform_fallback_draws_evenly():
    mx = _mix(weighting="uniform")
    _set_rates(mx, {0: 0.95, 1: 0.70, 2: 0.50, 3: 0.30, 4: 0.10})
    counts = {}
    for _ in range(M["games"]):
        g = mx.next_game()
        if g["opponent"] != "self":
            counts[g["opponent"]] = counts.get(g["opponent"], 0) + 1
    assert set(counts) == set(range(5))
    assert max(counts.values()) < 1.5 * min(counts.values())


def test_mix_state_survives_a_restart():
    from vespasian.league.mix import OpponentMix

    mx = _mix()
    _set_rates(mx, {0: 0.9, 1: 0.2})
    for _ in range(123):
        mx.next_game()
    mx2 = OpponentMix.from_json(mx.to_json())
    assert [mx.next_game() for _ in range(200)] == [mx2.next_game() for _ in range(200)]


def test_only_the_learners_side_of_a_past_version_game_is_trained_on():
    from vespasian.league.mix import training_sides

    assert training_sides({"opponent": "self", "learner_seat": "p1"}) == ("p1", "p2")
    assert training_sides({"opponent": 3, "learner_seat": "p2"}) == ("p2",)
    assert training_sides({"opponent": 0, "learner_seat": "p1"}) == ("p1",)
    with pytest.raises(ValueError):
        training_sides({"opponent": 3, "learner_seat": "p3"})


def test_frozen_trimmed_learner_full():
    from vespasian.league.mix import assert_sampling, sampling_mode

    assert sampling_mode("learner", "train") == "train"
    assert sampling_mode("frozen", "train") == "trimmed"
    assert sampling_mode("learner", "eval") == "trimmed"
    assert sampling_mode("frozen", "eval") == "trimmed"
    assert_sampling({"learner": "train", "frozen": "trimmed"})
    with pytest.raises(ValueError):
        assert_sampling({"learner": "train", "frozen": "train"})
    with pytest.raises(ValueError):
        assert_sampling({"learner": "trimmed", "frozen": "trimmed"})


def test_frozen_weights_are_byte_identical_after_100_updates(tmp_path):
    from vespasian.league import model_api, versions
    from vespasian.league.mix import FrozenPool

    learner = model_api.build(model_api.tiny_config(), seed=2)
    versions.save_version(tmp_path / "V0.pt", learner, version=0, training_step=0)
    pool = FrozenPool()
    frozen = pool.load("V0", tmp_path / "V0.pt")
    before = model_api.weights_sha256(frozen)
    assert before == model_api.weights_sha256(learner)
    assert all(not p.requires_grad for p in frozen.parameters()) and not frozen.training
    opt = torch.optim.Adam(learner.parameters(), lr=1e-2)
    frozen_ids = {id(p) for p in frozen.parameters()}
    assert not any(id(p) in frozen_ids for g in opt.param_groups for p in g["params"])
    pos = model_api.fixed_positions(8, seed=4)
    for _ in range(M["frozen_updates"]):
        opt.zero_grad()
        logits, value = model_api.forward(learner, pos)
        with torch.no_grad():
            model_api.forward(frozen, pos)                 # the frozen model plays alongside
        loss = value.mean() + torch.where(torch.isfinite(logits), logits, torch.zeros_like(logits)).mean()
        loss.backward()
        opt.step()
    assert model_api.weights_sha256(learner) != before
    assert model_api.weights_sha256(frozen) == before
    assert pool.get("V0") is frozen
    assert len(pool.keys()) <= M["max_loaded"]


def test_verify_jobs_6_5_pass(tmp_path):
    """The verify entry point's jobs for 6.5a-e (mix.run_checks) pass at the plan's counts."""
    import json

    from vespasian.league import mix

    res = mix.run_checks(60405, tmp_path, dev=True)
    assert [r["id"] for r in res] == ["6.5a", "6.5b", "6.5c", "6.5d", "6.5e"]
    assert all(r["pass"] for r in res), res
    json.dumps(res)
