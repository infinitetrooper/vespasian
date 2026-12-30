"""The move chooser on the processor: FullNet's playing pass, written in Rust (chooser/), over the encoder's blocks.

    Chooser(model, half=False)          a copy of the model's weights as they are now (a FullNet, or its state_dict,
                                        which cannot say skip_empty: then every token is used); half: the
                                        transformer's layers and the wide feed-forwards in half precision, for an M1's matrix unit (chooser/src/half.c),
                                        whose answers are close and not the same (docs/chooser.md)
        .run(blocks, ns, threads=1)     -> (logits Float[B, N], value Float[B]): what model(batch, predict=False) gives for
                                        collate5 of those blocks, to the last few bits; N is ns' largest, rounded up to
                                        collate5's step. Python's lock is free while it works.

    Blocks(blocks, ns, half=False)      a batch of them that a FullNet on the processor plays with its own Chooser, made anew
                                        whenever a weight changed: model(Blocks(...), predict=False). The move chooser's
                                        options "rust" and "half" (selfplay/actor.py) ask this way, so whatever wraps the model still sees each pass.

Two threads may call one Chooser at once. New weights need a new Chooser. A block whose sizes, version, or schema are not the
encoder's raises ValueError; wire.check looks closer.
"""
from __future__ import annotations

import ctypes
from functools import lru_cache
from pathlib import Path

import numpy as np
import torch

from vespasian.model5 import inputs, net
from vespasian.model5.layout import N_LEGAL, OPT_MASK, ROW_BUCKETS
from vespasian.rsenc import wire

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "chooser/target/release/vespasian_chooser.so"
_HOT = ("mon", "move", "hmon", "act", "turn", "field", "hfield", "fact", "opt")
# the columns the Rust side reads by place
_PLACES = {"fact_cat": ("group", "attacker", "target", "move", "move_vec"), "move_cat": ("move", "move_vec"),
           "hist_act_cat": (None, None, None, "act_actor"),
           "sopt_cat": (None, "actor", "move", "move_vec", "target", None, "switch_in", "fact_link1", "fact_link2")}


@lru_cache(maxsize=1)
def library() -> ctypes.CDLL:
    from vespasian.rschooser.build import build_hash

    if not LIBRARY.exists():
        raise RuntimeError(f"{LIBRARY} does not exist: python -m vespasian.rschooser.build")
    lib = ctypes.CDLL(str(LIBRARY))
    if (ctypes.c_char * 64).in_dll(lib, "CHOOSER_BUILD_HASH").raw.decode() != build_hash():
        raise RuntimeError(f"{LIBRARY} was built from other sources: python -m vespasian.rschooser.build")
    P, S = ctypes.c_void_p, ctypes.c_size_t
    lib.chooser_new.restype, lib.chooser_new.argtypes = P, [P, S, P, S, P, ctypes.c_int32]
    lib.chooser_free.restype, lib.chooser_free.argtypes = None, [P]
    lib.chooser_run.restype, lib.chooser_run.argtypes = ctypes.c_int64, [P, P, P, S, S, S, P, P]
    return lib


def _names(tensor: str, spec, off: dict) -> list:
    c = net._cols(tensor)
    rows = [(c[col], off[vocab], net.GAIN_KEYS.index(gain)) for col, vocab, gain, _ in spec]
    return [len(rows), *(x for r in rows for x in r)]


@lru_cache(maxsize=None)
def _plan(layers: int, skip: bool) -> tuple:
    """(what the Rust side must know of the schema, as whole numbers; the numbers' scales, per input)"""
    for t, names in _PLACES.items():
        c = net._cols(t)
        if any(n is not None and c[n] != i for i, n in enumerate(names)):
            raise ValueError(f"{t}'s columns moved: chooser/src/model.rs reads them by place")
    off, n = {}, 0
    for v in net.NAME_VOCABS:
        off[v] = n
        n += net._dictionary().capacity(v)
    plan = [layers, n, net._desc_rows() + 1, net._schema()["vocabs"]["fact_group"].index("active"), off["moves"],
            net._dictionary().capacity("moves"), int(skip), net._cols("mon_cat")["state"],
            net._schema()["vocabs"]["state"].index("not_brought")]
    plan += _names("mon_cat", [s for s in net.MON_NAMES if s[3] is None], off)
    plan += _names("hist_mon_cat", [s for s in net.MON_NAMES if s[3] is not None], off)
    plan += _names("move_cat", net.MOVE_NAMES, off) + _names("hist_act_cat", net.ACT_NAMES, off)
    plan += [len(net.MON_DESC), *(x for c in net.MON_DESC for x in (net._cols("mon_cat")[c], 0, 0))]
    scales = []
    for key in _HOT:
        tensor, names, nums = inputs._HOT[key]
        scale = net._num_scale(nums)
        plan += [len(names), *(x for c in names for x in (net._cols(tensor)[c], net._vocab_size(tensor, c))), len(scale)]
        scales.append(scale)
    return np.array(plan, np.int32), torch.cat(scales)


def _mlp(p: str) -> list:
    return [f"{p}.{k}.{w}" for k in ("ln", "fc1", "fc2") for w in ("weight", "bias")]


def _order(layers: int) -> list:
    """The weights in the order Model::new reads them. Every one but the opponent-guess heads', which playing never asks."""
    wb = lambda *ps: [f"{p}.{w}" for p in ps for w in ("weight", "bias")]                              # noqa: E731
    w = lambda *ps: [f"{p}.weight" for p in ps]                                                       # noqa: E731
    out = [*wb("desc_squeeze"), "names.weight", "gain", "mon_desc", *w("move_desc"), *wb("mon_small.lin", "mv_small.lin", "mv_ln"), *_mlp("mv_mlp"),
           *wb("mv_out_ln", "mv_pool", "hmon_num.lin", "mon_ln", "act_small.lin", "turn_small.lin"),
           *w("act_to_mon", "act_to_field"), *wb("field_small.lin"), *w("hfield_num.lin"), *wb("field_ln", "fact_small.lin"),
           *w("fact_move", "fact_desc", "fact_att", "fact_tgt"), *wb("fact_ln"), *_mlp("fact_mlp"), *wb("ftok_lin"),
           "ftok_type", "ftok_count", *wb("ftok_ln")]
    for i in range(layers):
        out += wb(*(f"blocks.{i}.{k}" for k in ("ln1", "qkv", "proj", "ln2", "ff1", "ff2")))
    return (out + wb("norm", "ctx_proj") + ["policy.move_gain", "policy.ctx", *wb("policy.small.lin")]
            + w(*(f"policy.{k}" for k in ("desc", "actor", "target", "switch", "props", "fact"))) + wb("policy.in_ln")
            + _mlp("policy.mlp") + wb("policy.out_ln", "policy.score") + w("policy.u", "policy.v") + ["preview_head.ctx"]
            + _mlp("preview_head.mlp") + wb(*(f"preview_head.{k}" for k in ("out_ln", "lead", "back")))
            + w("preview_head.u", "preview_head.v") + wb("value_head.0", "value_head.2"))


def _width(ns) -> int:
    step = ROW_BUCKETS["legal"]
    return max(-(-max(ns, default=1) // step), 1) * step


class Chooser:
    def __init__(self, model, half: bool = False):
        state = model if isinstance(model, dict) else model.state_dict()
        layers = 1 + max(int(k.split(".")[1]) for k in state if k.startswith("blocks."))
        order = _order(layers)
        left = {k for k in state if not k.startswith(("pred_turn.", "pred_preview."))} ^ set(order)
        if left:
            raise ValueError(f"chooser/src/model.rs does not know this model: {sorted(left)[:5]}")
        if state["gain"].shape != (15, 224):
            raise ValueError(f"the chooser is written for a width of 224, not {state['gain'].shape[1]}")
        plan, scales = _plan(layers, bool(getattr(model, "skip_empty", False)))
        x = torch.cat([t.detach().reshape(-1).to("cpu", torch.float32) for t in
                       (scales, torch.from_numpy(np.array(net._desc_table())), *(state[k] for k in order))]).numpy()
        p = wire._plan()
        head = wire._HEAD.pack(wire.MAGIC, wire.WIRE_VERSION, p["schema_version"], p["schema_id"], *[0] * 7, bytes(12), 0)[:16]
        self._lib, self._at = library(), None
        self._at = self._lib.chooser_new(x.ctypes.data, x.size, plan.ctypes.data, plan.size, head, int(half))
        if not self._at:
            raise ValueError("the chooser refused the weights")

    def __del__(self):
        if getattr(self, "_at", None):
            self._lib.chooser_free(self._at)
            self._at = None

    def run(self, blocks, ns, threads: int = 1) -> tuple:
        B, N = len(blocks), _width(ns)
        views = [np.frombuffer(b, np.uint8) for b in blocks]
        at = np.array([v.ctypes.data for v in views], np.uintp)
        size = np.array([v.size for v in views], np.uintp)
        logits, value = np.empty((B, N), np.float32), np.empty(B, np.float32)
        bad = self._lib.chooser_run(self._at, at.ctypes.data, size.ctypes.data, B, N, threads, logits.ctypes.data, value.ctypes.data)
        if bad:
            raise ValueError(f"block {bad - 1} is not one the encoder writes" if bad > 0 else "the chooser failed")
        return torch.from_numpy(logits), torch.from_numpy(value)


class Blocks(dict):
    def __init__(self, blocks, ns, half: bool = False):
        self.blocks, self.ns, self.half = blocks, ns, half
        n = torch.tensor(ns, dtype=torch.long)
        super().__init__({N_LEGAL: n, OPT_MASK: torch.arange(_width(ns))[None, :] < n[:, None]})

    def play(self, model) -> tuple:
        """(logits, value) of FullNet `model` for these blocks."""
        weights = tuple(model.state_dict(keep_vars=True).values())
        # (torch counts every write into a tensor but one through .data, as net.KEEP_TABLES says)
        try:
            key = (self.half, *((id(t), t._version) for t in weights))
        except RuntimeError:                                  # a weight made in inference mode has no version counter
            return Chooser(model, self.half).run(self.blocks, self.ns)
        kept = model.__dict__.get(net.KEPT_CHOOSER)
        if kept is None or kept[0] != key:
            kept = model.__dict__[net.KEPT_CHOOSER] = (key, weights, Chooser(model, self.half))
        return kept[2].run(self.blocks, self.ns)
