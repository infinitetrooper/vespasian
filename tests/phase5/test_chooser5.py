"""The move chooser in Rust (chooser/, vespasian/rschooser/) gives what FullNet gives for the same blocks: open and closed
sheets, turns and team previews, any batch size, any number of threads.

Marks, written before the first run: scores within 3e-4 (they reach 90), win chances within 1e-5, the same options left out, the
two ways' chances of each move within a KL of 1e-7.
"""
from __future__ import annotations

import subprocess

import numpy as np
import pytest
import torch

from tests.phase5 import tape5
from tests.phase5.test_fastbatch5 import raw  # noqa: F401 - a fixture
from vespasian.model5 import inputs, net
from vespasian.model5.fastbatch import batch_from_blocks

chooser = pytest.importorskip("vespasian.rschooser.chooser")
SEED = 52301


@pytest.fixture(scope="module", autouse=True)
def built():
    subprocess.run(["python", "-m", "vespasian.rschooser.build"], check=True, capture_output=True, cwd=chooser.ROOT)


@pytest.fixture(scope="module")
def model():
    m = net.make_model5(SEED).eval()
    with torch.no_grad():                       # (fresh weights hardly tell options apart: make every part count)
        g = torch.Generator().manual_seed(SEED)
        for p in m.parameters():
            p.mul_(1.3).add_(torch.randn(p.shape, generator=g) * 0.02)
    return m


@pytest.fixture(scope="module")
def blocks(raw):  # noqa: F811
    return [s[0] for s in raw], [int(s[1]) for s in raw]


def both(model, blocks, ns, threads=1):
    with torch.inference_mode():
        want = model(batch_from_blocks(blocks, ns, None), predict=False)
    logits, value = chooser.Chooser(model).run(blocks, ns, threads)
    return want, logits, value


def agree(want, logits, value):
    assert logits.shape == want.logits.shape
    there = torch.isfinite(want.logits)
    assert torch.equal(there, torch.isfinite(logits))
    assert (logits - want.logits)[there].abs().max() < 3e-4
    assert (value - want.value).abs().max() < 1e-5
    a, b = want.logits.double().log_softmax(-1), logits.double().log_softmax(-1)
    assert torch.where(there, a.exp() * (a - b), 0).sum(-1).max() < 1e-7


def test_the_same_answers(model, blocks):
    b, n = blocks
    kinds = {bool(x[19]) for x in b}
    assert kinds == {True, False} and len(b) > 64        # previews and turns, more than one chunk
    agree(*both(model, b, n))


@pytest.mark.parametrize("size", [1, 2, 63, 64, 65])
def test_any_batch_size(model, blocks, size):
    agree(*both(model, blocks[0][-size:], blocks[1][-size:]))


def test_threads_change_nothing(model, blocks):
    c = chooser.Chooser(model)
    one, two = c.run(*blocks, 1), c.run(*blocks, 3)
    assert all(torch.equal(x, y) for x, y in zip(one, two))


def test_new_weights_are_a_new_chooser(model, blocks):
    old = chooser.Chooser(model)
    before = old.run(*blocks)
    other = net.make_model5(SEED + 1).eval()
    agree(*both(other, *blocks))
    assert all(torch.equal(x, y) for x, y in zip(before, old.run(*blocks)))


def asked(model, blocks, ns):
    with torch.inference_mode():
        return model(chooser.Blocks(blocks, ns), predict=False)


def test_a_model_plays_blocks_with_its_newest_weights(blocks):
    """Every way the trainer changes the move chooser's weights is noticed; unchanged weights keep the copy; none is saved."""
    m = net.make_model5(SEED + 2).eval()
    b, n = blocks[0][:32], blocks[1][:32]

    def right():
        out = asked(m, b, n)
        with torch.inference_mode():
            agree(m(batch_from_blocks(b, n, None), predict=False), out.logits, out.value)
        assert out.pred_logits is None
        return out.logits

    first = right()
    kept = m.__dict__[net.KEPT_CHOOSER]
    assert torch.equal(right(), first) and m.__dict__[net.KEPT_CHOOSER] is kept
    m.load_state_dict(net.make_model5(SEED + 3).state_dict())
    second = right()
    assert not torch.equal(second, first)
    with torch.no_grad():
        for p in m.parameters():
            p.mul_(1.1)
    assert not torch.equal(right(), second)
    assert net.KEPT_CHOOSER not in m.__getstate__()
    with torch.inference_mode():                            # asked for the other precision, it is another copy
        assert not torch.equal(m(chooser.Blocks(b, n, half=True), predict=False).logits, right())
    m.train()
    m.clear_tables()
    assert net.KEPT_CHOOSER not in m.__dict__


def test_a_whole_run_of_self_play(monkeypatch):
    """The move chooser's option "rust": every move, draw and game as without it, and log-probs and win chances to rounding."""
    monkeypatch.setattr(tape5, "models", lambda seed: {"learner": net.make_model5(seed), tape5.PAST: net.make_model5(seed + 1)})
    tape = tape5.record(SEED, games=2)
    old, new = tape5.replay(tape), tape5.replay(tape, rust=True)
    assert all(net.KEPT_CHOOSER in m.__dict__ for k, m in new.actor.models.items() if k in new.actor.passes)
    assert [r[:4] for r in new.records] == [r[:4] for r in old.records] and len(old.records) > 40
    assert torch.equal(new.actor.gen.get_state(), old.actor.gen.get_state())
    for col, mark in ((4, 1e-4), (5, 1e-5), (6, 1e-4)):
        assert max(abs(x[col] - y[col]) for x, y in zip(new.records, old.records)) < mark
    assert new.actor.c["forward_passes"] == old.actor.c["forward_passes"] and len(new.ring) == len(old.ring)


def test_a_whole_run_of_self_play_in_half_precision(monkeypatch):
    """A game of its own, not a replay: now and then half precision draws another move than the taped one."""
    monkeypatch.setattr(tape5, "models", lambda seed: {"learner": net.make_model5(seed), tape5.PAST: net.make_model5(seed + 1)})
    actor, program, _ = tape5.self_play(SEED, 1, lambda prog: tape5.new_actor(SEED, prog, rust=True, half=True))
    assert all(net.KEPT_CHOOSER in m.__dict__ for k, m in actor.models.items() if k in actor.passes)
    assert program.c["games"] >= 1 and actor.c["decisions"] > 20 and actor.c["rows_nonfinite"] == 0 and not program.c["tainted"]


def test_the_option_works_on_the_processor_only():
    from vespasian.league import model_api
    from vespasian.selfplay.actor import Actor

    with pytest.raises(ValueError, match="rust"):
        Actor(model_api.play_encoder(), "mps", 1, options={"rust": True})
    with pytest.raises(ValueError, match="half needs rust"):
        Actor(model_api.play_encoder(), "cpu", 1, options={"half": True})


def test_a_row_that_plays_nothing_scores_zero(model, blocks):
    """Joint rows of two "none" options (26), with no other position in the batch that names one."""
    from vespasian.rsenc import wire

    b, n = next((b, n) for b, n in zip(*blocks) if not b[19])
    a = wire.decode(b)
    rows = a["joint"][a["joint_mask"].astype(bool)].astype("<u2")
    at = b.index(rows.tobytes())
    rows[:] = 26
    none = b[:at] + rows.tobytes() + b[at + rows.nbytes:]
    want, logits, value = both(model, [none], [n])
    agree(want, logits, value)
    assert (logits[0, :n] == 0).all()


def test_weights_made_in_inference_mode(blocks):
    with torch.inference_mode():
        m = net.make_model5(SEED + 4).eval()
    b, n = blocks[0][:3], blocks[1][:3]
    assert torch.equal(asked(m, b, n).logits, chooser.Chooser(m).run(b, n)[0])


@pytest.mark.parametrize("size", [None, 1, 15, 17])
def test_half_precision_hardly_moves_the_choices(model, blocks, size):
    """Marks, written before the first Mac run: the chances of the moves within a KL of 1e-4 on average and 0.01 at most, win
    chances within 0.01. (torch's own half precision sums in full precision inside a product: about 2e-6.)"""
    b, n = blocks[0][:size], blocks[1][:size]
    with torch.inference_mode():
        want = model(batch_from_blocks(b, n, None), predict=False)
    close(want, *chooser.Chooser(model, half=True).run(b, n))


def close(want, logits, value):
    there = torch.isfinite(want.logits)
    assert torch.equal(there, torch.isfinite(logits)) and torch.isfinite(value).all()
    x, y = want.logits.double().log_softmax(-1), logits.double().log_softmax(-1)
    kl = torch.where(there, x.exp() * (x - y), 0).sum(-1)
    assert kl.mean() < 1e-4 and kl.max() < 0.01 and (value - want.value).abs().max() < 0.01


def _edited(block, out: int, facts: bool) -> bytes:
    """The block with `out` of the player's own Pokémon not brought, and a fact in every group or in none."""
    from vespasian.rsenc import wire

    b = bytearray(block)
    rows = (b[17], b[18], b[19], *np.frombuffer(block, "<u2", 2, 20).tolist())
    state, vocab = net._cols("mon_cat")["state"], net._schema()["vocabs"]
    mon = np.frombuffer(b, "<u2", 12 * 17, wire.offset("mon_cat", rows)).reshape(12, 17)
    mon[:6, state] = vocab["state"].index("bench")
    mon[6 - out:6, state] = vocab["state"].index("not_brought")
    fact, c = np.frombuffer(b, "<u2", rows[3] * 9, wire.offset("fact_cat", rows)).reshape(-1, 9), net._cols("fact_cat")
    fact[:, c["group"]] = 0
    if facts:
        fact[:7, c["group"]] = [*range(1, 7), vocab["fact_group"].index("active")]
        fact[6, c["attacker"]] = 7                          # (an opponent's attack: the last token)
    return bytes(b)


@pytest.mark.parametrize("half", [False, True])
def test_a_model_that_leaves_the_empty_tokens_out(model, blocks, half):
    """skip_empty (net.live_tokens): from 12 to 20 tokens a position, mixed in one batch, against PyTorch's own way."""
    m = net.make_model5(SEED, {"skip_empty": True}).eval()
    m.load_state_dict(model.state_dict())
    turns = [(b, n) for b, n in zip(*blocks) if np.frombuffer(b, "<u2", 1, 20)[0] >= 7]
    b, ns = list(blocks[0]), list(blocks[1])
    for i, (x, n) in enumerate(turns[:40]):
        b.insert(3 * i, _edited(x, i % 7, i % 3 > 0))
        ns.insert(3 * i, n)
    batch = batch_from_blocks(b, ns, None)
    live = (inputs.make_inputs(batch, skip_empty=True)["tok_back"].view(len(b), -1) > 0).sum(1)
    assert int(live.min()) <= 8 and int(live.max()) == 20
    for size in (len(b), 1, 2, 17):
        with torch.inference_mode():
            want = m(batch_from_blocks(b[:size], ns[:size], None), predict=False)
        logits, value = chooser.Chooser(m, half).run(b[:size], ns[:size], 2)
        if half:
            close(want, logits, value)
        else:
            agree(want, logits, value)
    assert not torch.allclose(chooser.Chooser(model).run(b, ns)[1], chooser.Chooser(m).run(b, ns)[1], atol=1e-3)


def test_a_bad_block_is_refused(model, blocks):
    c, (b, n) = chooser.Chooser(model), blocks
    for bad in (b[1][:-1], b[1] + b"\0", b"X" + b[1][1:], b[1][:39], b""):
        with pytest.raises(ValueError, match="block 1 "):
            c.run([b[0], bad, b[2]], n[:3])


def test_a_model_it_does_not_know_is_refused(model):
    with pytest.raises(ValueError, match="does not know"):
        chooser.Chooser({**model.state_dict(), "blocks.0.new.weight": torch.zeros(1)})
    with pytest.raises(ValueError, match="width"):
        chooser.Chooser(net.make_model5(1, {"width": 64, "layers": 1}, any_size=True))
