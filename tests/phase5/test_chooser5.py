"""The move chooser in Rust (chooser/, vespasian/rschooser/) gives what FullNet gives for the same blocks: open and closed
sheets, turns and team previews, any batch size, any number of threads.

Marks, written before the first run: scores within 3e-4 (they reach 90), win chances within 1e-5, the same options left out, the
two ways' chances of each move within a KL of 1e-7.
"""
from __future__ import annotations

import subprocess

import pytest
import torch

from tests.phase5.test_fastbatch5 import raw  # noqa: F401 - a fixture
from vespasian.model5 import net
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
