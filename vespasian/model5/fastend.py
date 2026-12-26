"""A finished game's ring records straight from the kept wire blocks (frames.FAST_END).

    record_from_blocks(lite, steps, reward, lam, entropy, quiz=None) -> (labels, payload) or None
        One trajectory. lite: q -> selfplay.actor._Lite of the game's frames, their `slim` still the block (frames.
        BlockPosition); steps: the trajectory's steps; entropy: q -> entropy; quiz: the side quizzes' labels as
        pack5 takes them. The payload is what opp.opp_arrays per step,
        ppo.gae and pack.pack5 give together, byte for byte. None when anything is not as those three want it: the caller
        then goes their way, which refuses it with its own words.
    advantages(values, reward, lam) -> (advantages, returns) as lists, or None
        ppo.gae's numbers: the same float64 operations in the same order, on Python's floats instead of one-number tensors.

opp_arrays gives the opponent's options at their full size (from a decoded block), and pack5 takes the used rows out again.
On the wire they already are what a record holds: the used rows, u16 and f32. Only the token references (moved into the
learner's tokens) and the fact links (0) change, so a trajectory's rows are joined, changed in one go and cut up again.

A rule of opp_arrays, _compact or pack5 that is changed there is changed here too (tests/phase5/test_chooser_blocks5.py
compares the two ways).
"""
from __future__ import annotations

import numpy as np

from vespasian.model5 import opp as O
from vespasian.model5 import pack as P
from vespasian.model5.frames import BlockPosition
from vespasian.model5.layout import N_TOKENS
from vespasian.rsenc import wire

_RESULTS = (0.0, 0.5, 1.0)


def advantages(values, reward, lam: float):
    if not 0.0 <= lam <= 1.0 or reward not in _RESULTS:
        return None
    nxt_v, nxt_a = float(reward), 0.0
    adv = []
    for v in reversed(values):
        nxt_a = (nxt_v - v) + lam * nxt_a
        adv.append(nxt_a)
        nxt_v = v
    adv.reverse()
    return adv, [a + v for a, v in zip(adv, values)]


def _luts(foes, mine):
    """opp._lut per labelled step, [steps, 13]; or None when a step's keys are refused."""
    out, last = [], None
    for op, me in zip(foes, mine):
        # a player's keys seldom change between two rounds
        if last is None or op.tk != last[0] or me.tk != last[1]:
            try:
                last = (op.tk, me.tk, O._lut(op.tk, me.tk))
            except O.OppMapError:
                return None
        out.append(last[2])
    return np.array(out)


def _opponent_rows(foes, mine, labels):
    """pack._compact(opp.opp_arrays(...)) per labelled step, or None."""
    sh = O._shapes()
    luts = _luts(foes, mine)
    if luts is None:
        return None
    n_cat, w_joint, w_pre = sh["sopt_cat"][2], sh["joint_w"], sh["preview_w"]
    heads, cats, nums, joints, previews = [], [], [], [], []
    for op, label in zip(foes, labels):
        pos = op.slim
        if type(pos) is not BlockPosition:
            return None
        na, nb, npv, _nf, nj = pos.rows
        on = op.n
        if on < 1 or npv + nj != on or (npv and nj) or not 0 <= label < on:
            return None
        s, b = na + nb, pos.block
        # the block ends with the slot options: categories (u16), then numbers (f32); preview rows before them
        end_c = len(b) - 4 * s * sh["sopt_num"][2]
        end_p = end_c - 2 * s * n_cat
        cats.append(b[end_p:end_c])
        nums.append(b[end_c:])
        if npv:
            previews.append(b[end_p - 2 * npv * w_pre:end_p])
        else:
            at = wire.offset("joint", pos.rows)
            joints.append(b[at:at + 2 * nj * w_joint])
        heads.append((on, npv, na, nb))
    # (bytearrays: a record's arrays are writable, and pickle writes the two kinds differently)
    cat = np.frombuffer(bytearray().join(cats), "<u2").reshape(-1, n_cat)
    num = np.frombuffer(bytearray().join(nums), "<f4").reshape(-1, sh["sopt_num"][2])
    joint = np.frombuffer(bytearray().join(joints), "<u2").reshape(-1, w_joint)
    pre = np.frombuffer(bytearray().join(previews), "<u2").reshape(-1, w_pre)

    def moved(v, counts):
        """Token references of consecutive steps with these row counts in the learner's tokens, or None."""
        if v.size and int(v.max()) > N_TOKENS:
            return None
        got = luts[np.repeat(np.arange(len(luts)), counts)[:, None], v]
        return None if (got < 0).any() else got

    refs = moved(cat[:, sh["token_cols"]], [na + nb for _, _, na, nb in heads])
    pre_refs = moved(pre, [npv for _, npv, _, _ in heads])
    if refs is None or pre_refs is None:
        return None
    cat[:, sh["token_cols"]] = refs
    cat[:, sh["fact_cols"]] = 0
    pre[:] = pre_refs
    out, c, j, p = [], 0, 0, 0
    for on, npv, na, nb in heads:
        if npv:
            rows, p = pre[p:p + on], p + on
            if not rows.any():                      # (_compact would call it a turn)
                return None
        else:
            rows, j = joint[j:j + on], j + on
        out.append((on, "preview" if npv else "turn", na, nb, cat[c:c + na + nb], num[c:c + na + nb], rows))
        c += na + nb
    return out


def record_from_blocks(lite: dict, steps, reward, lam: float, entropy: dict, quiz=None):
    mine, foes, seers, labels = [], [], [], []
    for s in steps:
        me = lite.get(s.q)
        if me is None or s.q not in entropy or not 0 <= s.action < me.n:
            return None
        mine.append(me)
        if s.opp_q is None:
            labels.append(-1)
            continue
        op = lite.get(s.opp_q)
        if op is None or op.rq != s.rq or op.side == me.side:
            return None
        foes.append(op)
        seers.append(me)
        labels.append(int(s.opp_label))
    values = [s.value for s in steps]
    got = advantages(values, reward, lam)
    rows = _opponent_rows(foes, seers, [k for k, s in zip(labels, steps) if s.opp_q is not None]) if foes else []
    if got is None or rows is None:
        return None
    rows = iter(rows)
    try:
        nums = P.numbers({"action": [s.action for s in steps], "logp": [s.logp for s in steps], "value": values,
                          "adv": got[0], "ret": got[1], "opp_label": labels,
                          "entropy": [entropy[s.q] for s in steps]}, len(steps))
        if quiz is not None:
            nums["quiz"] = P.quiz_labels(quiz, len(steps))
    except P.PackError:
        return None
    return labels, P.payload([(me.block, me.n, None if s.opp_q is None else next(rows)) for me, s in zip(mine, steps)], nums)


__all__ = ["record_from_blocks", "advantages"]
