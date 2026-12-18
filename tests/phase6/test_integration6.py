"""Integration step 1 (Phase 5 merged into Phase 6): the league's stand-ins are swapped for the real parts.
Written before the code (docs/verification/phase-6.md, "Integration with Phase 5").

    model_api        backed by Phase 5's FullNet (vespasian/model5/net.py): KIND "full5"; standard_config() is the model's
                     DEFAULT_ARCH (about 5M parameters [B6]); tiny_config() the smallest shape the model allows (width 32
                     = one attention head, 1 layer; fast tests and development runs); golden_config() the same without
                     the opponent-prediction head (it never plays [C9]), the golden fixture's model;
                     fixed_positions(n, seed) -> Batch5 of n real Phase 4 positions (Rust wire blocks of sampled games,
                     every one with more than one legal option), the same for the same seed in every process;
                     schema_stamp()["schema_version"] names Phase 4's schema (version, schema sha256, wire version);
                     play_encoder() is Phase 5's Frames5 and bridge_options() runs the workers' Rust encoder with facts.
    play.play_games  counts forward passes with 5.12's counter (vespasian.model5.onepass.PassCounter, one_pass_report);
                     the league's own ForwardCounter stays as a cross-check; forced decisions never reach the model.
    guard            6.12 also runs in Phase 5's real PPO trainer (FastPPOTrainer): trainer_trials(...)
    trainer5         Trainer5: loop.py's Trainer protocol on Phase 5's real self-play (Frames5 actor, pack5 ring records,
                     the learner in its own process with FastPPOTrainer); its tests are in test_trainer5.py.
    standin.py       removed (its tests now run against Trainer5).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import torch

ROOT = Path(__file__).resolve().parents[2]
SEED_INTEGRATION = 61201


def test_the_model_behind_the_league_is_phase5s_full_model():
    from vespasian.league import model_api
    from vespasian.model5.net import DEFAULT_ARCH, PARAM_RANGE, FullNet, arch_param_count

    assert model_api.KIND == "full5" and model_api.KIND != "thin-standin"
    std = model_api.standard_config()
    assert std == {"kind": "full5", "width": DEFAULT_ARCH["width"], "layers": DEFAULT_ARCH["layers"]}
    n = arch_param_count({"width": std["width"], "layers": std["layers"]})
    assert PARAM_RANGE[0] <= n <= PARAM_RANGE[1]
    tiny = model_api.build(model_api.tiny_config(), seed=3)
    assert isinstance(tiny, FullNet) and tiny.has_pred
    assert model_api.config_of(tiny) == model_api.tiny_config()
    gold = model_api.build(model_api.golden_config(), seed=3)
    assert isinstance(gold, FullNet) and not gold.has_pred
    assert not any("pred" in k for k in gold.state_dict())
    # the same seed gives the same weights, and the global random state is left as it was
    state = torch.random.get_rng_state()
    a = model_api.build(model_api.tiny_config(), seed=3)
    assert torch.equal(torch.random.get_rng_state(), state)
    assert model_api.weights_sha256(a) == model_api.weights_sha256(tiny)
    with pytest.raises(ValueError):
        model_api.build({"kind": "thin-standin", "width": 32, "layers": 1, "rank": 16}, seed=1)


def test_schema_stamp_names_phase4s_schema():
    from vespasian.encoder import schema
    from vespasian.league import model_api
    from vespasian.rsenc import wire

    s = model_api.schema_stamp()
    exp = wire.expected()
    assert s["schema_version"] == (f"phase4-schema{schema.SCHEMA_VERSION}:{exp['schema_sha256'][:12]}:"
                                   f"wire{exp['wire_version']}")
    assert len(s["dictionary_sha256"]) == 64 and len(s["description_sha256"]) == 64


def test_fixed_positions_are_real_phase4_positions():
    from vespasian.league import model_api
    from vespasian.model5.batch import Batch5

    p = model_api.fixed_positions(10, SEED_INTEGRATION)
    q = model_api.fixed_positions(10, SEED_INTEGRATION)
    r = model_api.fixed_positions(10, SEED_INTEGRATION + 1)
    assert isinstance(p, Batch5) and len(p) == 10
    assert bool((p["n"] > 1).all())
    assert set(p) == set(q) and all(torch.equal(p[k], q[k]) for k in p)
    assert any(not torch.equal(p[k], r[k]) for k in p if p[k].shape == r[k].shape) or \
        any(p[k].shape != r[k].shape for k in p)
    m = model_api.build(model_api.tiny_config(), seed=4)
    with torch.no_grad():
        logits, value = model_api.forward(m, p)
    n = p["n"]
    assert logits.shape[0] == 10 and value.shape == (10,)
    for i in range(10):
        assert bool(torch.isfinite(logits[i, : int(n[i])]).all())
        assert bool(torch.isinf(logits[i, int(n[i]):]).all())
    assert bool(((value >= 0) & (value <= 1)).all())


def test_golden_fixture_is_phase5s_model():
    from vespasian.league import golden, model_api, versions
    from vespasian.verify.thresholds6 import THRESHOLDS as T

    meta = versions.read_meta(golden.GOLDEN)
    assert meta["model_config"] == model_api.golden_config()
    assert golden.GOLDEN.stat().st_size < T["6.4"]["golden_max_bytes"]
    exp = torch.load(golden.OUTPUTS, map_location="cpu", weights_only=True)
    assert exp["kind"] == model_api.KIND


def test_league_games_are_counted_by_5_12s_counter():
    """One team-swapped pair, tiny full model against the random bot on the engine (Rust frames, one game in flight):
    every decision with more than one option comes from exactly one forward pass, by 5.12's counter and by the
    league's own; the action is one that pass can give in trimmed sampling."""
    from vespasian.league import model_api, play

    m = model_api.build(model_api.tiny_config(), seed=9)
    sched = [{"kind": "gate", "index": 0, "pair": 0, "half": h, "team_seed": {"A": ta, "B": tb},
              "seat_of": {"A": "p1", "B": "p2"}, "battle_seed": bs}
             for h, (ta, tb, bs) in enumerate(((2 ** 31 + 11, 2 ** 31 + 12, 2 ** 31 + 13),
                                                (2 ** 31 + 12, 2 ** 31 + 11, 2 ** 31 + 14)))]
    r = play.play_games(m, "random", sched, sampling_a="trimmed", max_in_flight=1, record=True)
    assert r["counter_kind"] == "5.12"
    rep = r["onepass"]
    assert rep["passed"] is True and rep["multi_option"] == r["decisions"] > 0
    assert rep["max_passes"] == rep["min_passes"] == 1 and rep["unkeyed_rows"] == 0
    assert rep["single_with_pass"] == 0 and rep["unplayed_passes"] == 0
    assert r["counter"]["share"] == 1.0 and r["one_pass_share"] == 1.0
    assert all(g["teams_ok"] is True for g in r["games"])
    json.dumps(r)


def test_nan_guard_in_phase5s_ppo_trainer():
    """6.12 in the real trainer: a NaN injected into one update of FastPPOTrainer (in the loss, and in one gradient),
    5 trials each: the update is skipped, every weight and the optimiser state are back exactly as before it (the last
    good state), and the next update trains; nothing non-finite is left."""
    from vespasian.league import guard

    r = guard.trainer_trials(SEED_INTEGRATION, trials=5)
    for where in ("loss", "gradient"):
        assert r[where]["ok"] == 5, r
        assert r[where]["skipped"] == 5 and r[where]["restored_exactly"] == 5 and r[where]["continued"] == 5
    assert r["trainer"] == "FastPPOTrainer" and r["model"] == "full5"


def test_no_stand_in_is_left():
    from vespasian.verify import phase6

    assert not (ROOT / "vespasian" / "league" / "standin.py").exists()
    assert all("stand-in" not in v for v in phase6.INTEGRATION.values())
    src = (ROOT / "vespasian" / "verify" / "phase6.py").read_text()
    assert "StandinTrainer" not in src and "Trainer5" in src


def test_k_record_path_reaches_phase5s_record(monkeypatch):
    from vespasian.selfplay import kfix
    from vespasian.verify import phase5, phase6

    monkeypatch.delenv(phase6.K_RECORD_ENV, raising=False)
    assert phase6.k_record_path() == Path(kfix.K_PATH) == Path(phase5.K_RECORD)
