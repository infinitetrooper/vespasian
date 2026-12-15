"""Added (U6): the actor -> learner ring and its record format.

vespasian/selfplay/ring.py: records come out whole and in order, across the wrap-around of the data area;
backlog() counts decisions written and not yet taken; a record that can't fit now is refused (or waited for)
and one that can never fit raises. vespasian/selfplay/learner.py: pack_samples / unpack_samples give back
exactly the encoded positions and numbers that went in.
"""
from __future__ import annotations

import multiprocessing as mp

import numpy as np
import pytest


def test_ring_order_wraparound_and_backlog():
    from vespasian.selfplay.ring import Ring, RingError

    ring = Ring.create(4096, mp.get_context("spawn"))
    try:
        rng = np.random.default_rng(0)
        sent, got = [], []
        for i in range(300):
            payload = rng.integers(0, 256, int(rng.integers(1, 700)), dtype=np.uint8).tobytes()
            while not ring.put(payload, i % 7 + 1):
                for p, n in ring.get(1):
                    got.append((p, n))
            sent.append((payload, i % 7 + 1))
            assert ring.backlog() == sum(n for _, n in sent) - sum(n for _, n in got)
        while ring.backlog():
            got.extend(ring.get(10_000))
        assert got == sent
        st = ring.stats()
        assert st["records_written"] == st["records_read"] == 300 and st["backlog"] == 0
        # get takes whole records until at least min_decisions
        for n in (3, 4, 5):
            assert ring.put(b"x" * 10, n)
        taken = ring.get(5)
        assert [n for _, n in taken] == [3, 4] and ring.backlog() == 5
        with pytest.raises(RingError):
            ring.put(b"y" * 5000, 1)
    finally:
        ring.close()
        ring.unlink()


def test_pack_unpack_round_trip():
    from vespasian.model.encoder import Position
    from vespasian.selfplay.learner import pack_samples, unpack_samples

    rng = np.random.default_rng(1)

    def pos(preview):
        N, S, P = 5, 3, 4
        return Position(
            tok_cat=rng.integers(0, 2000, (13, 10)), tok_num=rng.random((13, 32), dtype=np.float32),
            mv_cat=rng.integers(0, 1000, (12, 4, 4)), mv_num=rng.random((12, 4, 8), dtype=np.float32),
            mv_mask=rng.random((12, 4)) > 0.3, preview=preview,
            sopt=rng.integers(-1, 12, (2, S, 6)), opt_ix=rng.integers(0, S, (N, 2)), pv=rng.integers(0, 6, (N, 4)),
            osopt=rng.integers(-1, 12, (2, S, 6)), oopt_ix=rng.integers(0, S, (P, 2)),
            opv=rng.integers(6, 12, (P, 4)))

    ps = [pos(False), pos(True)]
    payload = pack_samples(ps, [1, 2], [-0.5, -1.25], [0.25, 0.75], [0.1, -0.2], [0.35, 0.55], [3, -1], [2.0, 1.5])
    back = unpack_samples(payload)
    assert len(back) == 2
    for p, b in zip(ps, back):
        q = b[0]
        assert q.preview == p.preview
        for name in ("tok_cat", "tok_num", "mv_cat", "mv_num", "mv_mask", "sopt", "opt_ix", "pv", "osopt",
                     "oopt_ix", "opv"):
            a, c = getattr(p, name), getattr(q, name)
            assert np.array_equal(a, c), name
            if a.dtype.kind == "i":
                assert c.dtype == np.int64, name
    assert [b[1] for b in back] == [1, 2] and [b[6] for b in back] == [3, -1]
    assert back[0][2] == pytest.approx(-0.5) and back[1][4] == pytest.approx(-0.2)
