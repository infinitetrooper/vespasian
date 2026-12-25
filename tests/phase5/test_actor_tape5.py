"""The move chooser's faster paths (vespasian/selfplay/actor.py; vespasian/model5/net.py KEEP_TABLES; vespasian/model5/
frames.py FROM_BLOCKS and FAST_END, more in test_chooser_blocks5.py) change no answer
and no recorded byte: real self-play against a past version is recorded once per seed and replayed the old way (every
switch off) and the new way.
"""
from __future__ import annotations

import numpy as np
import pytest
import torch

from tests.phase5 import tape5

SEEDS = (51601, 51602)
OLD = {"keep_tables": False, "inference": False, "vector": False, "from_blocks": False, "fast_end": False}


@pytest.fixture(scope="module", params=SEEDS)
def tape(request):
    return tape5.record(request.param)


@pytest.fixture(scope="module")
def old(tape):
    return tape5.replay(tape, **OLD)


def same(new, old):
    assert new.answers == old.answers
    assert [r[:6] for r in new.records] == [r[:6] for r in old.records]     # action, log-prob, value: every bit
    ent = [np.array([r[6] for r in x.records], np.float32) for x in (new, old)]
    assert (ent[0] == ent[1]).all()                                          # as the ring holds it
    assert new.ring == old.ring
    assert torch.equal(new.actor.gen.get_state(), old.actor.gen.get_state())
    assert new.actor.rng.getstate() == old.actor.rng.getstate()
    assert all(new.actor.c[k] == old.actor.c[k] for k in ("decisions", "forward_passes", "games_ended"))


def test_the_tape_holds_what_the_tests_need(old):
    c = old.program.c
    assert len(old.records) == len(old.answers) > 100 and len(old.ring) == c["trajectories"] >= 5
    assert old.actor.sampling["learner_train"] == {"train"} and old.actor.sampling["snapshot"] == {"trimmed"}
    assert not c["tainted"] and old.actor.c["rows_nonfinite"] == old.actor.c["encode_errors"] == 0


@pytest.mark.parametrize("on", list(OLD))
def test_each_switch_alone_changes_nothing(tape, old, on):
    same(tape5.replay(tape, **dict(OLD, **{on: True})), old)


def test_the_defaults_change_nothing(tape, old):
    same(tape5.replay(tape), old)


def test_models_can_train_after_acting_in_inference_mode(tape):
    """Nothing the actor made in inference mode is left in a model: it trains afterwards."""
    r = tape5.replay(tape)
    m = r.actor.models["learner"]
    msgs = next(e[1] for e in tape.events if e[0] == "decide")
    batch = r.actor.enc.collate([r.actor.enc.position(x) for x in msgs])
    m(batch, predict=False).value.sum().backward()                            # eval mode with gradients
    m.train()
    m(batch, predict=False).value.sum().backward()
    torch.optim.SGD(m.parameters(), lr=0.1).step()
    assert not any(p.is_inference() for p in m.parameters())


def test_a_bad_row_is_answered_at_random_the_same_way(tape):
    """2.7a: a row whose scores or win chance are not finite gets a uniform answer from the fallback generator, its game
    is not trained on, and the good rows of the same batch are read as ever. (Without the tape's game ends: their traces hold the answers of good rows.)"""
    open_games = tape5.Tape(tape.seed, [e for e in tape.events if e[0] != "end"])

    def broken(**switches):
        with pytest.MonkeyPatch.context() as mp:
            real = tape5.models

            def models(seed):
                ms = real(seed)
                for k, col in ((tape5.PAST, "logits"), ("learner", "value")):
                    def forward(b, predict=False, f=ms[k].forward, col=col):
                        o = f(b, predict=predict)
                        x = getattr(o, col).clone()
                        if x.shape[0] % 3 == 2:
                            x[0] = float("nan")
                        return o._replace(**{col: x})
                    ms[k].forward = forward
                return ms

            mp.setattr(tape5, "models", models)
            return tape5.replay(open_games, **switches)

    a, b = broken(**OLD), broken()
    assert a.actor.c["rows_nonfinite"] == b.actor.c["rows_nonfinite"] > 0
    assert {g: G.tainted for g, G in a.actor.games.items()} == {g: G.tainted for g, G in b.actor.games.items()}
    same(b, a)
