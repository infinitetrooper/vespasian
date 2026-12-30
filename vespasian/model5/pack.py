"""Ring records for Rust-frame trajectories (decisions.md "Phase 5 ring records for Rust frames").

A record is one trajectory of the learner's decisions in one game. It keeps each step's wire block exactly as the
worker sent it (the learner decodes it with the same vespasian.rsenc.wire.decode the actor used, so it trains on the
very arrays the model acted on), the opponent-prediction arrays [C9] with only their used rows, and the numbers.

    pack5(blocks, ns, opp, action, logp, value, adv, ret, opp_label, entropy, la=None) -> bytes
        blocks: bytes per step; ns: legal counts; opp: per step vespasian.model5.opp.opp_arrays (unpadded) or None
        (no label); the rest one number per step. Refuses (PackError) mismatched lengths, an action outside
        0 .. n - 1, a label without opponent arrays, opponent arrays without a label, a label outside 0 .. o_n - 1,
        and opponent arrays whose shapes are not opp_arrays'. la: look-ahead targets, per step None or (option indices,
        probabilities); also refused: an index outside 0 .. n - 1 or named twice, probabilities that are not ones.
    unpack5(payload) -> [(arrays, opp, action, logp, value, adv, ret, opp_label, entropy), ...]
        arrays = wire.decode(block) with .n and .kind ("preview" | "turn"); opp = the dict as packed (or
        vespasian.model5.opp.no_label() where None was packed); numbers at float32 precision. Refuses (PackError) a
        record of another layout.RING_VERSION or a malformed one. A record with targets gives a tenth item, the step's
        target or None.
    unpack5_raw(payload) -> (blocks, ns, opp, nums)   the same without decoding (for a batch decoder); expand=False: opp as packed too
    read_flat(payload) -> [(block, n, opp, action, logp, value, adv, ret, opp_label, entropy, None), ...]
        a record of battles/core/src/record.rs, which says how it is laid out: what learner.raw_samples5 gives for the pack5 record
        of the same game. FLAT is what such a record starts with. The blocks are views of the payload.
    bytes_per_decision(payload, steps) -> float

Payload: pickle protocol 5 of (head, steps, nums) with head {"version": RING_VERSION, "steps": m}; steps[i] =
(block, n, opp_rows or None) where opp_rows = (o_n, kind, na, nb, sopt_cat u16 [na + nb, 9], sopt_num f32
[na + nb, 1], rows u16 [o_n, 2 | 4]); nums = {name: numpy array}, and with at least one target "la": {step: (int16[K],
f32[K])}.
"""
from __future__ import annotations

import pickle

import numpy as np

from vespasian.model5.layout import LA_WIDTH, OPP_TENSORS, RING_VERSION

_NUMS = (("action", np.int64), ("logp", np.float32), ("value", np.float32), ("adv", np.float32),
         ("ret", np.float32), ("opp_label", np.int64), ("entropy", np.float32))


FLAT = b"VTR1"
_STEP = np.dtype([("size", "<u4"), ("n", "<u4"), ("action", "<u4"), ("label", "<i4"), ("on", "<u4"), ("na", "u1"), ("nb", "u1"),
                  ("preview", "u1"), ("zero", "u1"), ("logp", "<f4"), ("value", "<f4"), ("adv", "<f4"), ("ret", "<f4"), ("entropy", "<f4")])


class PackError(ValueError):
    """A trajectory that cannot be written as a ring record, or a record this reader must not read."""


def _compact(o: dict, label: int, i: int):
    from vespasian.model5.opp import _shapes

    sh = _shapes()
    if set(o) != set(OPP_TENSORS):
        raise PackError(f"step {i}: opponent arrays with keys {sorted(o)}, not {sorted(OPP_TENSORS)}")
    on = int(o["o_n"])
    if not 0 <= label < on:
        raise PackError(f"step {i}: label {label} outside the opponent's {on} options")
    cat, num, mask = np.asarray(o["o_sopt_cat"]), np.asarray(o["o_sopt_num"]), np.asarray(o["o_sopt_mask"], bool)
    if cat.shape != sh["sopt_cat"] or num.shape != sh["sopt_num"] or mask.shape != sh["sopt_mask"]:
        raise PackError(f"step {i}: opponent slot options of shapes {cat.shape}, {num.shape}, {mask.shape}")
    na, nb = int(mask[0].sum()), int(mask[1].sum())
    if not (mask[0, :na].all() and mask[1, :nb].all()):
        raise PackError(f"step {i}: an opponent slot-option mask that is not a prefix")
    # rows past the mask are zero in opp_arrays (decoded blocks are zero-filled); a non-zero one would be lost
    if cat[0, na:].any() or cat[1, nb:].any() or num[0, na:].any() or num[1, nb:].any():
        raise PackError(f"step {i}: opponent slot options with data past their mask")
    joint, prev, om = np.asarray(o["o_joint"]), np.asarray(o["o_preview_opt"]), np.asarray(o["o_opt_mask"], bool)
    if joint.shape != (on, sh["joint_w"]) or prev.shape != (on, sh["preview_w"]) or om.shape != (on,) or not om.all():
        raise PackError(f"step {i}: opponent option rows of shapes {joint.shape}, {prev.shape}, {om.shape}")
    preview = bool(prev.any())
    if preview and joint.any():
        raise PackError(f"step {i}: opponent rows that are both joint and preview options")
    rows = prev if preview else joint
    if rows.size and (rows.min() < 0 or rows.max() > 65535):
        raise PackError(f"step {i}: opponent option rows out of range")
    c = np.concatenate([cat[0, :na], cat[1, :nb]])
    if c.size and (c.min() < 0 or c.max() > 65535):
        raise PackError(f"step {i}: opponent slot-option categories out of range")
    return (on, "preview" if preview else "turn", na, nb, c.astype("<u2"),
            np.concatenate([num[0, :na], num[1, :nb]]).astype("<f4"), rows.astype("<u2"))


def _expand(t) -> dict:
    from vespasian.model5.opp import _shapes, no_label

    if t is None:
        return no_label()
    sh = _shapes()
    on, kind, na, nb, c, num, rows = t
    cat = np.zeros(sh["sopt_cat"], dtype=np.int64)
    snum = np.zeros(sh["sopt_num"], dtype=np.float32)
    mask = np.zeros(sh["sopt_mask"], dtype=bool)
    cat[0, :na], cat[1, :nb] = c[:na], c[na:na + nb]
    snum[0, :na], snum[1, :nb] = num[:na], num[na:na + nb]
    mask[0, :na], mask[1, :nb] = True, True
    rows = rows.astype(np.int64)
    zj = np.zeros((on, sh["joint_w"]), dtype=np.int64)
    zp = np.zeros((on, sh["preview_w"]), dtype=np.int64)
    return {"o_sopt_cat": cat, "o_sopt_num": snum, "o_sopt_mask": mask,
            "o_joint": zj if kind == "preview" else rows, "o_preview_opt": rows if kind == "preview" else zp,
            "o_n": np.array(on, dtype=np.int64), "o_opt_mask": np.ones(on, dtype=bool)}


def numbers(cols: dict, m: int) -> dict:
    """A record's numbers, one array per name, checked."""
    nums = {}
    for name, dt in _NUMS:
        a = np.asarray(cols[name], dtype=dt)
        if a.shape != (m,):
            raise PackError(f"{name} must be one number per step")
        if dt is np.float32 and not np.isfinite(a).all():
            raise PackError(f"{name} holds a non-finite number")
        nums[name] = a
    return nums


def payload(steps: list, nums: dict) -> bytes:
    """The record's bytes; steps: (block, n, opponent rows or None) each, already checked."""
    return pickle.dumps(({"version": RING_VERSION, "steps": len(steps)}, steps, nums), protocol=5)


def _target(t, n: int, i: int):
    idx, p = np.asarray(t[0], np.int64), np.asarray(t[1], np.float32)
    if idx.ndim != 1 or idx.shape != p.shape or not 2 <= len(idx) <= LA_WIDTH:
        raise PackError(f"step {i}: a target of {idx.shape} options and {p.shape} probabilities")
    if idx.min() < 0 or idx.max() >= n or len(set(idx.tolist())) != len(idx):
        raise PackError(f"step {i}: a target for options {idx.tolist()} of {n}")
    if not (p >= 0).all() or not abs(float(p.sum()) - 1) < 1e-4:         # a NaN fails both
        raise PackError(f"step {i}: a target whose probabilities are {p.tolist()}")
    return idx.astype("<i2"), p.astype("<f4")


def pack5(blocks, ns, opp, action, logp, value, adv, ret, opp_label, entropy, la=None) -> bytes:
    cols = {"action": action, "logp": logp, "value": value, "adv": adv, "ret": ret, "opp_label": opp_label,
            "entropy": entropy}
    m = len(blocks)
    if m == 0:
        raise PackError("an empty trajectory")
    for name, v in (("ns", ns), ("opp", opp), *cols.items(), *(() if la is None else (("la", la),))):
        if len(v) != m:
            raise PackError(f"{name} has {len(v)} entries for {m} steps")
    nums = numbers(cols, m)
    steps = []
    for i in range(m):
        b = blocks[i]
        if not isinstance(b, (bytes, bytearray, memoryview)):
            raise PackError(f"step {i}: the wire block must be bytes, got {type(b).__name__}")
        n = int(ns[i])
        a = int(nums["action"][i])
        if n < 1 or not 0 <= a < n:
            raise PackError(f"step {i}: action {a} outside the {n} legal options")
        lab = int(nums["opp_label"][i])
        if opp[i] is None:
            if lab != -1:
                raise PackError(f"step {i}: label {lab} without the opponent's arrays")
            steps.append((bytes(b), n, None))
        else:
            steps.append((bytes(b), n, _compact(opp[i], lab, i)))
    targets = {i: _target(t, int(ns[i]), i) for i, t in enumerate(la or ()) if t is not None}
    if targets:
        nums["la"] = targets
    return payload(steps, nums)


def unpack5_raw(payload, expand: bool = True):
    try:
        head, steps, nums = pickle.loads(payload)
    except Exception as e:
        raise PackError(f"not a ring record: {e}") from None
    if not isinstance(head, dict) or head.get("version") != RING_VERSION:
        raise PackError(f"ring record of layout version {head.get('version') if isinstance(head, dict) else head!r}, "
                        f"this reader reads version {RING_VERSION}")
    m = int(head.get("steps", -1))
    if len(steps) != m or any(len(nums[k]) != m for k, _ in _NUMS):
        raise PackError(f"ring record says {m} steps and holds {len(steps)}")
    return ([s[0] for s in steps], [int(s[1]) for s in steps], [_expand(s[2]) if expand else s[2] for s in steps], nums)


def unpack5(payload) -> list:
    from vespasian.rsenc import wire

    blocks, ns, opp, nums = unpack5_raw(payload)
    out = []
    for i, (b, n, o) in enumerate(zip(blocks, ns, opp)):
        a = wire.decode(b)
        a.n = n
        a.kind = "preview" if a["preview_mask"].any() else "turn"
        out.append((a, o, int(nums["action"][i]), float(nums["logp"][i]), float(nums["value"][i]),
                    float(nums["adv"][i]), float(nums["ret"][i]), int(nums["opp_label"][i]),
                    float(nums["entropy"][i]), *((nums["la"].get(i),) if "la" in nums else ())))
    return out


def read_flat(payload) -> list:
    from vespasian.model5.opp import _shapes

    data, sh = memoryview(payload), _shapes()
    if len(data) < 8 or data[:4] != FLAT:
        raise PackError("not a flat record")
    m = int.from_bytes(data[4:8], "little")
    at = 8 + m * _STEP.itemsize
    if not m or at > len(data):
        raise PackError(f"a flat record of {len(data)} bytes that says {m} steps")
    heads = np.frombuffer(data[8:at], _STEP)
    if not all(np.isfinite(heads[k]).all() for k in ("logp", "value", "adv", "ret", "entropy")):
        raise PackError("a flat record with a non-finite number")
    w_cat, w_num = sh["sopt_cat"][2], sh["sopt_num"][2]

    def take(count: int, dtype: str):
        nonlocal at
        if at + count * int(dtype[-1]) > len(data):
            raise PackError(f"a flat record cut off at {len(data)} bytes")
        out = np.frombuffer(data, dtype, count, at)
        at += out.nbytes
        return out

    out = []
    for i, (size, n, action, label, on, na, nb, preview, _, *nums) in enumerate(heads.tolist()):
        block = data[at:at + size]
        at += size
        if action >= n or not -1 <= label < max(on, 1) or (label < 0) != (on == 0):
            raise PackError(f"step {i}: action {action} of {n}, label {label} of {on}")
        opp = None
        if on:
            rows, width = na + nb, sh["preview_w"] if preview else sh["joint_w"]
            opp = (on, "preview" if preview else "turn", na, nb, take(rows * w_cat, "<u2").reshape(rows, w_cat),
                   take(rows * w_num, "<f4").reshape(rows, w_num), take(on * width, "<u2").reshape(on, width))
        logp, value, adv, ret, entropy = nums
        out.append((block, n, opp, action, logp, value, adv, ret, label, entropy, None))
    if at != len(data):
        raise PackError(f"a flat record of {len(data)} bytes whose steps take {at}")
    return out


def bytes_per_decision(payload, steps: int) -> float:
    if steps < 1:
        raise ValueError("steps must be at least 1")
    return len(payload) / float(steps)


__all__ = ["PackError", "pack5", "unpack5", "unpack5_raw", "read_flat", "bytes_per_decision"]
