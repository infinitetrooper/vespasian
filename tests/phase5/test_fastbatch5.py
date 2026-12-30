"""The learner's batch made from the wire blocks in one pass (vespasian/model5/fastbatch.py, learner.FAST_COLLATE) is the
batch wire.decode and collate5 make, tensor for tensor; and whatever is wrong with a block, a count or an opponent entry is
refused with the same error, the same message and for the same position as before.
"""
from __future__ import annotations

import random
import struct

import numpy as np
import pytest
import torch

from tests.phase5.test_pack5 import _traj
from vespasian.model5 import fastbatch, pack
from vespasian.model5.pack import pack5
from vespasian.rsenc import wire
from vespasian.selfplay import learner

SEED = 51901


@pytest.fixture(scope="module")
def raw(real_rows, real_arrays, real_closed_rows):
    """Ring samples of real positions: open and closed sheets, previews and turns, with and without labels."""
    from tests.phase5.conftest import decoded

    out = []
    for rows, arrays in ((real_rows, real_arrays), (real_closed_rows, decoded(real_closed_rows))):
        blocks, ns, opp, nums = _traj(rows, arrays, k=10 ** 6)
        out += learner.raw_samples5(pack5(blocks, ns, opp, **nums))
    return out


def both(raw, monkeypatch):
    """(old way, new way), each a (Rollout, entropy) or the error; the new way's must have been the one-pass one when it
    gave a batch."""
    got = []
    for fast in (False, True):
        monkeypatch.setattr(learner, "FAST_COLLATE", fast)
        try:
            got.append(learner.rollout5_from_raw(raw))
        except Exception as e:                                       # noqa: BLE001 - compared below
            got.append(e)
    return got


def same(a, b):
    (ra, ea), (rb, eb) = a, b
    assert list(ra.batch) == list(rb.batch) and len(ra) == len(rb) and ea == eb
    for k, v in ra.batch.items():
        w = rb.batch[k]
        assert v.dtype == w.dtype and v.shape == w.shape, k
        # (as bytes: a NaN or a -0.0 is compared too)
        assert v.numpy().tobytes() == w.numpy().tobytes(), k
    for k in ("actions", "old_logp", "old_value", "advantages", "returns", "opp_label"):
        x, y = getattr(ra, k), getattr(rb, k)
        assert x.dtype == y.dtype and torch.equal(x, y), k


@pytest.fixture
def one_pass(monkeypatch):
    """Counts the batches made in one pass."""
    made = []
    real = fastbatch.batch_from_blocks

    def spy(*a):
        b = real(*a)
        made.append(b is not None)
        return b

    monkeypatch.setattr(fastbatch, "batch_from_blocks", spy)
    return made


def test_real_blocks_give_the_same_batch(raw, monkeypatch, one_pass):
    preview = [s for s in raw if wire.decode(s[0])["preview_mask"].any()]
    turn = [s for s in raw if not wire.decode(s[0])["preview_mask"].any()]
    assert preview and turn
    rng = random.Random(SEED)
    cases = [raw, preview, turn, raw[:1], preview[:1], [turn[0]] * 3, rng.sample(raw, 17), rng.choices(raw, k=300),
             [(*s[:2], None, *s[3:8], -1, s[9]) for s in raw]]                      # (the last: no label anywhere)
    for c in cases:
        same(*both(c, monkeypatch))
    assert one_pass == [True] * len(cases)


def craft(na=1, nb=0, npv=0, nf=0, nj=1, moves=(1,) * 12, seed=0, hidden=0, dropped=0):
    """A block with these counts and random numbers in every used place (floats of any bits: NaN and -0.0 too)."""
    p = wire._plan()
    rng = np.random.default_rng(seed)
    body = b""
    for name, dtype, shape in p["order"]:
        rows = {"facts": nf, "joint": nj, "preview": npv}.get(wire.PADDED.get(name))
        n = (na + nb) * shape[2] if name in wire.SLOT_PADDED else \
            int(np.prod(shape)) if rows is None else rows * int(np.prod(shape[1:]))
        a = rng.integers(0, 65536, n, dtype=np.uint16) if dtype == "int64" else rng.integers(0, 2 ** 32, n, dtype=np.uint32)
        body += a.tobytes()
    head = wire._HEAD.pack(wire.MAGIC, wire.WIRE_VERSION, p["schema_version"], p["schema_id"], hidden, na, nb, npv, nf, nj,
                           dropped, bytes(moves), 0)
    return head + body


def sample(block, n, opp=None, label=-1):
    return (block, n, opp, 0, -0.5, 0.5, 0.1, 1.0, label, 0.7)


def test_crafted_blocks_at_every_limit(monkeypatch, one_pass):
    lim = wire._plan()["limits"]
    S, J, P, F, M = lim["slot"], lim["joint"], lim["preview"], lim["facts"], lim["moves"]
    blocks = {
        "all at their most": [(dict(na=S, nb=S, nf=F, nj=J, moves=(M,) * 12), J), (dict(na=0, npv=P, nj=0), P)],
        "nothing used": [(dict(na=0, nj=0, moves=(0,) * 12), 0)],
        "one row": [(dict(), 1)], "one preview row": [(dict(na=0, nj=0, npv=1), 1)],
        "each slot alone": [(dict(na=S, nb=0), 1), (dict(na=0, nb=S), 1)],
        "around the rounding": [(dict(nf=k, nj=max(k, 1)), max(k, 1)) for k in (0, 31, 32, 33, 63, 64, 65)],
        "hidden and dropped": [(dict(hidden=1, dropped=300, moves=tuple(i % (M + 1) for i in range(12))), 1)]}
    for i, (name, bs) in enumerate(blocks.items()):
        old, new = both([sample(craft(seed=100 * i + k, **kw), n) for k, (kw, n) in enumerate(bs)], monkeypatch)
        assert not isinstance(old, Exception), (name, old)
        same(old, new)
    rng = random.Random(SEED + 1)
    for k in range(12):
        bs = []
        for i in range(rng.randrange(1, 9)):
            pv = rng.random() < 0.3
            nj, npv = (0, rng.randrange(1, P + 1)) if pv else (rng.randrange(1, J + 1), 0)
            kw = dict(na=rng.randrange(S + 1), nb=rng.randrange(S + 1), nf=rng.randrange(F + 1), nj=nj, npv=npv,
                      moves=[rng.randrange(M + 1) for _ in range(12)])
            bs.append(sample(craft(seed=k * 50 + i, **kw), nj + npv))
        same(*both(bs, monkeypatch))
    assert one_pass == [True] * (len(blocks) + 12)


def _put(block, at, fmt, *v):
    b = bytearray(block)
    struct.pack_into(fmt, b, at, *v)
    return bytes(b)


def _bad_blocks():
    """name -> (sample, a part of the message)"""
    lim = wire._plan()["limits"]
    ok = craft(na=2, nb=3, nf=4, nj=5)
    out = {"empty": (b"", "shorter than the header"), "39 bytes": (ok[:39], "shorter than the header"),
           "header only": (ok[:40], "shorter than its counts"), "a byte short": (ok[:-1], "shorter than its counts"),
           "a byte long": (ok + b"\0", "its counts give"), "a row long": (ok + bytes(64), "its counts give"),
           "magic": (b"X" + ok[1:], "magic"), "wire version": (_put(ok, 4, "<H", 9), "wire version 9"),
           "schema version": (_put(ok, 6, "<H", 999), "schema version 999"), "schema id": (_put(ok, 8, "B", ok[8] ^ 1), "another schema"),
           "flags": (_put(ok, 16, "B", 2), "counts out of range"), "last field": (_put(ok, 38, "<H", 1), "counts out of range"),
           "moves": (_put(ok, 26 + 7, "B", lim["moves"] + 1), "counts out of range"),
           "more facts than sent": (_put(ok, 20, "<H", 9), "shorter than its counts"),
           "fewer joint rows than sent": (_put(ok, 22, "<H", 1), "its counts give")}
    for k, (kw, name) in enumerate((({"na": lim["slot"] + 1}, "slot a"), ({"nb": lim["slot"] + 1}, "slot b"),
                                    ({"npv": lim["preview"] + 1, "nj": 0}, "preview"), ({"nf": lim["facts"] + 1}, "facts"),
                                    ({"nj": lim["joint"] + 1}, "joint"))):
        out[f"over the limit: {name}"] = (craft(seed=k, **kw), "counts out of range")
    return {k: (sample(b, 5), m) for k, (b, m) in out.items()}


def _bad_counts():
    good = craft(nj=5)
    return {"n too small": (sample(good, 4), "legal count 4 but 5 joint rows"), "n too large": (sample(good, 6), "legal count 6"),
            "negative n": (sample(craft(nj=0), -1), "legal count -1"), "n for no rows": (sample(craft(nj=0), 2), "legal count 2"),
            "both kinds of rows": (sample(craft(nj=2, npv=3), 5), "2 joint rows and 3 preview rows")}


def refused_alike(raw, monkeypatch, message):
    old, new = both(raw, monkeypatch)
    assert isinstance(old, Exception) and type(new) is type(old) and str(new) == str(old), (old, new)
    assert message in str(old), old
    return old


@pytest.mark.parametrize("name", [*_bad_blocks(), *_bad_counts()])
def test_what_is_wrong_is_refused_with_the_same_words(name, monkeypatch, raw):
    bad, message = {**_bad_blocks(), **_bad_counts()}[name]
    refused_alike([bad], monkeypatch, message)
    e = refused_alike([*raw[:5], bad, *raw[5:9]], monkeypatch, message)
    if name in _bad_counts():
        assert str(e).startswith("position 5:")


def test_of_two_errors_the_first_is_told(monkeypatch, raw):
    """A block's error comes before any count's, an earlier position's before a later one's, both before an opponent
    entry's."""
    count, magic = _bad_counts()["n too small"][0], _bad_blocks()["magic"][0]
    refused_alike([count, *raw[:3], magic], monkeypatch, "magic")
    refused_alike([raw[0], count, _bad_counts()["negative n"][0]], monkeypatch, "position 1:")
    opp = dict(pack._expand(next(s[2] for s in raw if s[8] >= 0)), o_n=np.array(10 ** 4))
    monkeypatch.setattr(pack, "_expand", lambda o: o)
    wrong = sample(raw[0][0], raw[0][1], opp, 0)
    refused_alike([wrong], monkeypatch, "opponent entry 0: o_n 10000")
    refused_alike([wrong, count], monkeypatch, "position 1:")
    old, new = both([], monkeypatch)
    assert str(old) == str(new) == "no samples" and type(old) is type(new) is ValueError


def test_every_single_header_byte(monkeypatch):
    """Each header byte set to each of a few values: accepted by both with the same batch, or refused by both alike."""
    ok = craft(na=2, nb=3, nf=4, nj=5)
    outcomes = set()
    for at in range(wire.HEADER_LEN):
        for v in (0, 1, 2, 3, 27, 255, ok[at] ^ 1):
            old, new = both([sample(_put(ok, at, "B", v), 5)], monkeypatch)
            if isinstance(old, Exception):
                assert type(new) is type(old) and str(new) == str(old), (at, v, old, new)
            else:
                same(old, new)
            outcomes.add(isinstance(old, Exception))
    assert outcomes == {True, False}


def test_the_batch_is_the_callers_own(raw, monkeypatch):
    """Writable, not a window on the blocks: training may index and move it as before."""
    monkeypatch.setattr(learner, "FAST_COLLATE", True)
    ro, _ = learner.rollout5_from_raw(raw[:20])
    for v in ro.batch.values():
        v[:1] = v[-1:]
    again, _ = learner.rollout5_from_raw(raw[:20])
    monkeypatch.setattr(learner, "FAST_COLLATE", False)
    same(learner.rollout5_from_raw(raw[:20]), (again, _))


def test_it_is_on():
    assert learner.FAST_COLLATE is True
