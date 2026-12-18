"""Ring records for Rust-frame trajectories (the third piece of the Rust-frame path; decisions.md row "Phase 4 Rust
encoder: what is left to Phase 5"). Written before the code.

Contract (vespasian/model5/pack.py):
    pack5(blocks, ns, opp, action, logp, value, adv, ret, opp_label, entropy) -> bytes
        One trajectory. blocks: each step's wire block exactly as the worker sent it (bytes; the learner decodes it
        with the same vespasian.rsenc.wire.decode the actor used, so it trains on the very arrays the model acted on);
        ns: the legal counts; opp: per step the opponent arrays (vespasian.model5.opp.opp_arrays, unpadded) or None
        (no label); the rest one number per step. Refuses (PackError) mismatched lengths, a label with no opponent
        arrays, a label outside 0 .. o_n - 1, or an action outside 0 .. n - 1.
    unpack5(payload) -> [(arrays, opp, action, logp, value, adv, ret, opp_label, entropy), ...]
        arrays = wire.decode(block) with .n; opp = the dict (or vespasian.model5.opp.no_label() when None was
        packed); numbers as packed (float32 precision). Refuses (PackError) a record of another layout.RING_VERSION.
    bytes_per_decision(payload, steps) -> float      for the run's ring sizing (reported, information only)
    The payload is pickle protocol 5 of a tuple whose first item is a head dict {"version": RING_VERSION, "steps": m}.
"""
from __future__ import annotations

import pickle

import numpy as np
import pytest


def _traj(rows, arrays, k=12):
    from vespasian.model5.opp import opp_arrays, token_keys

    pick = [(r, a) for r, a in zip(rows, arrays) if r["n"] > 1][:k]
    blocks = [r["block"] for r, _ in pick]
    ns = [r["n"] for r, _ in pick]
    opp, labels = [], []
    for i, (r, a) in enumerate(pick):
        if i % 3 == 2:
            opp.append(None)
            labels.append(-1)
            continue
        tk = token_keys(r["obs4"])
        flip = [("opp:" + x[4:] if x.startswith("own:") else "own:" + x[4:]) if x else "" for x in tk[6:] + tk[:6]]
        opp.append(opp_arrays(a, tk, flip, r["n"]))
        labels.append(i % r["n"])
    m = len(pick)
    nums = dict(action=[i % n for i, n in enumerate(ns)], logp=[-0.5 - i / 10 for i in range(m)],
                value=[0.5] * m, adv=[0.1 * i for i in range(m)], ret=[1.0] * m, opp_label=labels,
                entropy=[0.7] * m)
    return blocks, ns, opp, nums


def test_round_trip_is_exact(real_rows, real_arrays):
    from vespasian.model5.pack import pack5, unpack5
    from vespasian.rsenc import wire

    blocks, ns, opp, nums = _traj(real_rows, real_arrays)
    out = unpack5(pack5(blocks, ns, opp, **nums))
    assert len(out) == len(blocks)
    for i, (arr, o, action, logp, value, adv, ret, lab, ent) in enumerate(out):
        want = wire.decode(blocks[i])
        assert arr.n == ns[i] and set(arr) == set(want)
        for k in want:
            assert arr[k].dtype == want[k].dtype and np.array_equal(arr[k], want[k]), k
        if opp[i] is None:
            assert int(o["o_n"]) == 0 and lab == -1
        else:
            for k, v in opp[i].items():
                assert np.array_equal(np.asarray(o[k]), np.asarray(v)), k
            assert lab == nums["opp_label"][i]
        assert action == nums["action"][i]
        assert np.float32(logp) == np.float32(nums["logp"][i]) and np.float32(adv) == np.float32(nums["adv"][i])


def test_bad_records_are_refused(real_rows, real_arrays):
    from vespasian.model5.pack import PackError, pack5, unpack5

    blocks, ns, opp, nums = _traj(real_rows, real_arrays, k=6)
    bad = dict(nums, opp_label=[5000] + nums["opp_label"][1:])
    with pytest.raises(PackError):
        pack5(blocks, ns, opp, **bad)
    bad = dict(nums, opp_label=[0 if o is None else lab for o, lab in zip(opp, nums["opp_label"])])
    with pytest.raises(PackError):
        pack5(blocks, ns, opp, **bad)
    with pytest.raises(PackError):
        pack5(blocks, ns, opp, **dict(nums, action=[ns[0]] + nums["action"][1:]))
    with pytest.raises(PackError):
        pack5(blocks[:-1], ns, opp, **nums)
    payload = pack5(blocks, ns, opp, **nums)
    head, *rest = pickle.loads(payload)
    with pytest.raises(PackError):
        unpack5(pickle.dumps((dict(head, version=head["version"] + 1), *rest)))


def test_records_stay_small(real_rows, real_arrays):
    """The ring holds about 2.5 batches; a record should cost about what a wire block costs, not the padded arrays."""
    from vespasian.model5.pack import bytes_per_decision, pack5

    blocks, ns, opp, nums = _traj(real_rows, real_arrays)
    payload = pack5(blocks, ns, opp, **nums)
    per = bytes_per_decision(payload, len(blocks))
    assert per < 2 * max(len(b) for b in blocks) + 8192, per
