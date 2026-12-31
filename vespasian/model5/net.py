"""FullNet: the Phase 5 model (part A) [B6, A5, C5, C6, C7, C8, C9]. Reads a Batch5 (vespasian.model5.batch).

    make_model5(seed, arch=None, *, any_size=False) -> FullNet
        Fresh random weights from the seed, on the CPU, the same in every process (the global random state is left as
        it was). arch None = DEFAULT_ARCH. The attempt menu may change "width" and "layers" only (and "skip_empty": live_tokens), and the model must
        then have 4.5-5.5M parameters [B6] (check_arch; any_size=True skips the size check, for tools only).
    FullNet.forward(batch, predict=True) -> NetOut5(logits, value, pred_logits) with .policy = .logits
        logits      Float[B, N]   legal option i's score at index i (row i of joint / preview_opt), -inf where
                                  i >= n; fp32
        value       Float[B]      one win chance for the position in [0, 1] [C8]; reads the position only
        pred_logits Float[B, P]   the opponent-action prediction [C9] over the batch's o_* arrays, -inf where not an
                                  opponent option; None when predict=False, the batch has no opponent arrays (an
                                  acting batch) or the head was dropped. Nothing reads it, so it never picks a move.
    .pair_parts(batch) -> (s1, s2, inter)   each Float[B, N]; logits of legal options = s1 + s2 + inter
    .token_layout() -> {"mons": 12, "field": 1, "facts": 7}
    .clear_tables()     forgets the tables kept between forward passes (KEEP_TABLES); needed only after a write that
                        goes through a weight's .data in place
    .blocks, .desc_table (buffer), .desc_squeeze, .shared_parameters(), .drop_prediction_head(), .param_count()

The model, in plain words:

  Pokémon tokens (12). Each token adds up embeddings of what is shown about the Pokémon (species, item, ability,
    types, status, state, field position, side, the Mega form its stone gives), the description vectors of its item,
    ability and Mega ability (squeezed, below), its numbers (HP, boosts, stat ranges, markers, volatiles), its moves
    (each move: id, description vector, type, category, target and its numbers, through a small network, then
    averaged: an order-free pool, so move order means nothing) and its history (last move, locks, Protect streak,
    first turn, timers) [C7]; the last two turns' actions are added to the token of the Pokémon that acted (found
    by its token reference, so it survives any reordering).
  Field token (1). Weather, terrain, rules flag, regulation, mechanic, every field number, the field timers and a
    summary of the last two turns (who moved first, each field position's action, target and damage).
  Fact tokens (7). Every fact row is embedded (group, attacker and target Pokémon, move and its description vector,
    target status, what-if, kind and the numbers) and the rows are averaged by fact group into 7 tokens: active
    facts split by whose Pokémon attacks, then theirToMyBench, myToTheirNonActive, preview, ownMega, theirMega. The
    count of rows in each group goes in too. [C6: a few fact tokens, not one token per fact.]
  Trunk. A pre-norm transformer over the 20 tokens. No position embedding: team-slot order cannot matter (5.1g).
  Description vectors [C5]. data/desc-vectors.npy (1,024 numbers per row, row 0 added as "none") is a fixed buffer;
    a small learned layer (desc_squeeze, Linear(1024, 64)) squeezes the whole table once per forward pass and each
    use reads its rows from the squeezed table. Nothing is re-embedded.
  Policy [A5, C6]. Each distinct slot option (up to 26 per field slot) is scored from what it is: its actor's token,
    its move (id, description vector, and the move's properties matched from the actor's own move list by id and
    description row), its target's token and target code, the token switching in, its linked fact rows (fact_link1/2)
    and its Mega flag, plus the position summary. A joint option's score is s1 (its slot-a option's score) + s2
    (slot b's) + a small low-rank interaction of the two. Team preview scores the 90 options from the 6 own tokens:
    s1 = the two leads' scores, s2 = the two back Pokémon's, inter = a small lead-pair interaction.
  Value [C8]. One win chance from the position summary (mean own token, mean opponent token, field token, mean fact
    token), through a sigmoid in fp32.
  Prediction [C9]. The same two scorers with their own weights over the opponent's options (o_* arrays, already in
    the learner's tokens). Its parameters all have "pred" in their names and are not shared parameters.

Speed on the Mac's GPU (as Phase 2's ThinNet): token references and small embedding tables are read through one-hot
matrix products (exact copies, and a matmul backward instead of a slow scatter-add); each distinct slot option is
scored once and joint options pick their parts by index. Only the rows that matter are computed (packing); on a GPU
the packed index lists are padded to a few fixed sizes (FIXED_SHAPES; padding rows are never read, so the maths is
unchanged) and may be found ahead of time on the CPU (plan_rows; the batch keys ROW_KEYS). Bounded scores (Phase 2's fix): every scorer's output
step (LayerNorm, score and interaction projections, the pair selection, the interaction product) runs in fp32 under
fp16 autocast, and each part is soft-capped at 30. A model that only plays keeps the four tables it makes from its
weights alone between forward passes (KEEP_TABLES). What depends on the batch alone is worked out first, in few operations
(MERGE_INPUTS, vespasian/model5/inputs.py; the learner does it once per rollout): _trunk_in and the like then run, and trunk
and the scorers' forward are the reference they must equal.
"""
from __future__ import annotations

import copy
import math
from typing import NamedTuple, Optional

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

from vespasian.model5 import metal
from vespasian.model5.layout import N_TOKENS

# ---------------------------------------------------------------------------------------------------- settings
# DEFAULT_ARCH: width 224 (7 heads of 32) at 4 layers: 5,014,343 parameters (check 5.1a; decisions.md, Phase 5 block).
DEFAULT_ARCH = {"width": 224, "layers": 4}
ARCH_KEYS = frozenset({*DEFAULT_ARCH, "skip_empty"})     # the attempt menu may change these only
PARAM_RANGE = (4_500_000, 5_500_000)    # [B6] about 5M
HEAD_DIM = 32
RANK = 16                               # the interaction terms' rank
SQUEEZE = 64                            # description vectors are squeezed to this many numbers [C5]
FACT_WIDTH = 64                         # fact rows are embedded narrow (up to 288 per position), then pooled
N_FACT_TOKENS = 7
LOGIT_CAP = 30.0
DESC_DIM = 1024
NAME_VOCABS = ("species", "items", "abilities", "types", "moves")
# (column, vocabulary, gain, tensor if not the spec's own): the name columns each token type reads. type1 and type2
# share one gain (and the Mega form's two types another), so the order of a Pokémon's two types means nothing.
MON_NAMES = (("species", "species", "species", None), ("item", "items", "item", None),
             ("ability", "abilities", "ability", None), ("type1", "types", "types", None),
             ("type2", "types", "types", None), ("mega_species", "species", "mega_species", None),
             ("mega_type1", "types", "mega_types", None), ("mega_type2", "types", "mega_types", None),
             ("mega_ability", "abilities", "mega_ability", None),
             ("last_move", "moves", "last_move", "hist_mon_cat"),
             ("lock_choice_move", "moves", "lock_choice_move", "hist_mon_cat"),
             ("lock_encore_move", "moves", "lock_encore_move", "hist_mon_cat"),
             ("lock_disable_move", "moves", "lock_disable_move", "hist_mon_cat"),
             ("lock_rampage_move", "moves", "lock_rampage_move", "hist_mon_cat"))
MOVE_NAMES = (("move", "moves", "move", None), ("type", "types", "move_type", None))
ACT_NAMES = (("act_move", "moves", "act_move", None),)
GAIN_KEYS = ("species", "item", "ability", "types", "mega_species", "mega_types", "mega_ability", "last_move",
             "lock_choice_move", "lock_encore_move", "lock_disable_move", "lock_rampage_move", "move", "move_type",
             "act_move")
MON_DESC = ("item_vec", "ability_vec", "mega_ability_vec")


class ArchError(ValueError):
    pass


class NetOut5(NamedTuple):
    logits: torch.Tensor
    value: torch.Tensor
    pred_logits: Optional[torch.Tensor]

    @property
    def policy(self) -> torch.Tensor:
        """The decided output name for the policy scores [B6]: the same tensor as logits."""
        return self.logits


def soft_cap(x: torch.Tensor, cap: float = LOGIT_CAP) -> torch.Tensor:
    return cap * torch.tanh(x / cap)


# ---------------------------------------------------------------------------------------------- schema helpers
_SCHEMA = None


def _schema() -> dict:
    global _SCHEMA
    if _SCHEMA is None:
        from vespasian.encoder import schema as S

        _SCHEMA = S.load()
    return _SCHEMA


def _cols(tensor: str) -> dict:
    return {f["name"]: f["column"] for f in _schema()["fields"] if f["tensor"] == tensor}


def _vocab_size(tensor: str, name: str) -> int:

    s = _schema()
    f = next(f for f in s["fields"] if f["tensor"] == tensor and f["name"] == name)
    v = f["vocab"]
    if isinstance(v, list):
        return len(v)
    spec = s["vocabs"][v]
    if isinstance(spec, list):
        return len(spec)
    if "dictionary" in spec:
        return _dictionary().capacity(spec["dictionary"])
    if v == "desc_vectors":
        return _desc_rows() + 1
    if "size" in spec:
        return int(spec["size"])
    raise ValueError(f"no size for vocabulary {v!r}")  # pragma: no cover


_DICT = None


def _dictionary():
    global _DICT
    if _DICT is None:
        from vespasian import dictionary as dmod

        _DICT = dmod.load()
    return _DICT


def _num_scale(tensor: str) -> torch.Tensor:
    """1 / the largest |value| each numeric column may hold (from the schema's ranges), so every input is in [-1, 1]."""
    fs = sorted((f for f in _schema()["fields"] if f["tensor"] == tensor), key=lambda f: f["column"])
    out = []
    for f in fs:
        r = f.get("range")
        m = max(abs(float(r[0])), abs(float(r[1]))) if r else 1.0
        out.append(1.0 / m if m > 0 else 1.0)
    return torch.tensor(out, dtype=torch.float32)


_DESC = None


def _desc_table() -> np.ndarray:
    """data/desc-vectors.npy (checksums checked by vespasian.dictionary.vectors) with a zero row 0 ("none")."""
    global _DESC
    if _DESC is None:
        from vespasian.dictionary import vectors

        table, _ = vectors.load()
        _DESC = np.concatenate([np.zeros((1, table.shape[1]), np.float32), table], axis=0)
        _DESC.setflags(write=False)
    return _DESC


def _desc_rows() -> int:
    return _desc_table().shape[0] - 1


# ---------------------------------------------------------------------------------------------- small helpers
def _rows(x: torch.Tensor, idx: torch.Tensor, ok: torch.Tensor) -> torch.Tensor:
    """x [R, D], idx Long[...], ok Bool[...] -> [..., D]: row idx of x where ok, zeros elsewhere. A plain index read
    (index_select; its backward is an index_add over the rows read, fast enough on the Mac's GPU for these sizes)."""
    R, D = x.shape
    if R == 0:
        return x.new_zeros(*idx.shape, D)
    g = x.index_select(0, idx.clamp(0, R - 1).reshape(-1)).reshape(*idx.shape, D)
    return torch.where(ok.unsqueeze(-1), g, torch.zeros((), dtype=g.dtype, device=g.device))


_CONSTS: dict = {}


def _const(name, device: torch.device, make) -> torch.Tensor:
    """make(device), made once per device and kept (nothing writes into it): for the few small tensors that never change.
    Never for a size that depends on the batch: they are kept for good."""
    if torch.compiler.is_compiling():
        return make(device)
    key = name, str(device)
    if key not in _CONSTS:
        with torch.inference_mode(False):       # a plain tensor, also when a playing model asks first
            _CONSTS[key] = make(device)
    return _CONSTS[key]


def forget_consts(device) -> None:
    """Lets go of the kept tensors of one device: the GPU work that made one may have been dropped (gpufault.py)."""
    for key in [k for k in _CONSTS if torch.device(k[1]).type == torch.device(device).type]:
        del _CONSTS[key]


def _arange(n: int, device: torch.device) -> torch.Tensor:
    return _const(int(n), device, lambda d: torch.arange(int(n), device=d))


def _action_places(device: torch.device) -> torch.Tensor:
    """Bool[1, 2, 4, 6]: each history action's turn (2) and field position (4) as one-hot inputs."""
    turn = torch.eye(2, dtype=torch.bool, device=device).view(1, 2, 1, 2).expand(1, 2, 4, 2)
    return torch.cat([turn, torch.eye(4, dtype=torch.bool, device=device).view(1, 1, 4, 4).expand(1, 2, 4, 4)], dim=-1)


def _onehot(idx: torch.Tensor, n: int, dtype) -> torch.Tensor:
    """Long[...] -> [..., n]: one-hot rows (an all-zero row for an index outside 0..n-1)."""
    return (idx.unsqueeze(-1) == _arange(n, idx.device)).to(dtype)


def _side_by_side(places: torch.Tensor) -> torch.Tensor:
    """inputs' places of the options' tokens (each position: "none", then its 12 tokens by one projection after the other) -> their
    rows where each token's three projections lie side by side, behind one zero row for every "none"."""
    n = N_TOKENS
    at = places % (1 + 3 * n)
    token, which = (at - 1) % n, torch.div(at - 1, n, rounding_mode="floor")
    row = (torch.div(places, 1 + 3 * n, rounding_mode="floor") * n + token) * 3 + which + 1
    return torch.where(at > 0, row, 0)


def _ln(layer: nn.LayerNorm, x: torch.Tensor, narrow: bool = False) -> torch.Tensor:
    """layer(x). narrow: a matrix product reads it next, so under autocast the kernel may give fp16 at once."""
    if not FAST_GPU:
        return layer(x)
    return metal.norm(x, layer.weight, layer.bias, narrow and torch.is_autocast_enabled(x.device.type))


class MLP(nn.Module):
    """x + W2 gelu(W1 LN(x)) (a residual feed-forward step)."""

    def __init__(self, width: int, hidden: int):
        super().__init__()
        self.ln = nn.LayerNorm(width)
        self.fc1 = nn.Linear(width, hidden)
        self.fc2 = nn.Linear(hidden, width)

    def forward(self, x):
        if FAST_GPU:
            return x + metal.wide(self.fc2, F.gelu(metal.wide(self.fc1, _ln(self.ln, x, True))))
        return x + self.fc2(F.gelu(self.fc1(self.ln(x))))


def live_tokens(mon_cat: torch.Tensor, facts: torch.Tensor) -> torch.Tensor:
    """What a model with skip_empty shows its transformer, Bool[B, 20]: every token but the player's own Pokémon that were not
    brought, and the fact tokens without a fact (facts [B, 7] or [B, 7, 1]: how many each has). The first fact token stays when
    none has one, so that a position always has 12 to 20 tokens and their average exists. Fainted and all opposing Pokémon stay."""
    out = _schema()["vocabs"]["state"].index("not_brought")
    f = facts.reshape(facts.shape[0], N_FACT_TOKENS) > 0
    first = f[:, :1] | ~f.any(1, keepdim=True)
    side = mon_cat[:, :6, _cols("mon_cat")["state"]] != out
    return torch.cat([side, side.new_ones(side.shape[0], N_TOKENS - 6 + 1), first, f[:, 1:]], dim=1)


def _mean(x: torch.Tensor, live: Optional[torch.Tensor], first: int) -> torch.Tensor:
    """The average of tokens x [B, k, D] (the first-th on), over the live ones; the others are zeros."""
    if live is None:
        return x.mean(1)
    return x.sum(1) / live[:, first:first + x.shape[1]].sum(1, keepdim=True).clamp(min=1).to(x.dtype)


class Block(nn.Module):
    """Pre-norm transformer block: self-attention over the 20 tokens, then a 4x feed-forward."""

    def __init__(self, width: int, heads: int):
        super().__init__()
        self.heads = heads
        self.scale = (width // heads) ** -0.5
        self.ln1 = nn.LayerNorm(width)
        self.qkv = nn.Linear(width, 3 * width)
        self.proj = nn.Linear(width, width)
        self.ln2 = nn.LayerNorm(width)
        self.ff1 = nn.Linear(width, 4 * width)
        self.ff2 = nn.Linear(4 * width, width)

    def forward(self, x: torch.Tensor, live: Optional[torch.Tensor] = None) -> torch.Tensor:
        """live Bool[B, T]: the tokens the others look at (None: all)."""
        B, T, D = x.shape
        if FAST_GPU and live is None:
            x = x + self.proj(metal.attention(self.qkv(_ln(self.ln1, x, True)), self.heads))
            return x + self.ff2(F.gelu(self.ff1(_ln(self.ln2, x, True))))
        q, k, v = self.qkv(self.ln1(x)).view(B, T, 3, self.heads, D // self.heads).permute(2, 0, 3, 1, 4)
        # attention written out (softmax(q k^T / sqrt(d)) v, the same maths as F.scaled_dot_product_attention):
        # on the Mac's GPU its backward took 17 ms per layer at B = 512 against 25 ms for the fused call
        s = (q @ k.transpose(-1, -2)) * self.scale
        if live is not None:
            s = s.masked_fill(~live[:, None, None], float("-inf"))
        a = torch.softmax(s, dim=-1) @ v
        x = x + self.proj(a.transpose(1, 2).reshape(B, T, D))
        return x + self.ff2(F.gelu(self.ff1(self.ln2(x))))

    def some(self, x: torch.Tensor, seg: torch.Tensor) -> torch.Tensor:
        """The same for the live tokens alone, those of every position in one list: x [P, D], seg as metal.attention_some's."""
        y = metal.attention_some(metal.wide(self.qkv, _ln(self.ln1, x, True)), self.heads, seg, FAST_GPU)
        x = x + metal.wide(self.proj, y)
        return x + metal.wide(self.ff2, F.gelu(metal.wide(self.ff1, _ln(self.ln2, x, True))))


class MultiHot(nn.Module):
    """Sum of one embedding per small-vocabulary column plus a linear map of numeric columns, as ONE matrix product:
    [one-hot of column 1 | one-hot of column 2 | ... | numbers x scale] @ W (+ bias). The same numbers as separate
    tables added up (a one-hot row picks one table row exactly), in one kernel instead of one per column."""

    def __init__(self, tensor: Optional[str], names, width: int, num_tensor: Optional[str] = None,
                 extra: int = 0, bias: bool = True):
        super().__init__()
        cols = _cols(tensor) if tensor else {}
        self.cols = [cols[n] for n in names]
        self.sizes = [_vocab_size(tensor, n) for n in names]
        n_num = len(_cols(num_tensor)) if num_tensor else 0
        if num_tensor:
            self.register_buffer("scale", _num_scale(num_tensor), persistent=False)
        else:
            self.scale = None
        self.n_in = sum(self.sizes) + n_num + extra
        self.lin = nn.Linear(self.n_in, width, bias=bias)
        # each table row starts as N(0, 1) like nn.Embedding; the numbers' weights like nn.Linear
        with torch.no_grad():
            k = sum(self.sizes)
            if k:
                self.lin.weight[:, :k].normal_(0.0, 1.0)

    def forward(self, cat: Optional[torch.Tensor], num: Optional[torch.Tensor] = None,
                extra: Optional[list] = None) -> torch.Tensor:
        parts = []
        dt = self.lin.weight.dtype
        for c, n in zip(self.cols, self.sizes):
            parts.append(_onehot(cat[..., c], n, dt))
        if num is not None:
            parts.append(num.to(dt) * self.scale)
        if extra:
            parts.extend(e.to(dt) for e in extra)
        return self.lin(torch.cat(parts, dim=-1))


def match_moves(actor, move, mvec, mv_id, mv_vec, mv_mask) -> torch.Tensor:
    """Which of the actor's moves an option uses: Bool[B, M, 4] for options (actor, move, mvec: Long[B, M]; actor a
    token reference) against the move lists (mv_id, mv_vec, mv_mask: [B, 12, 4]). Matched by move id AND description
    row, so it holds when names are hidden (every id reads 2); none for a switch, a pass or an empty actor."""
    B, M = actor.shape
    a0 = (actor - 1).clamp(min=0).unsqueeze(-1).expand(B, M, mv_id.shape[-1])
    return (torch.gather(mv_mask, 1, a0) & (torch.gather(mv_id, 1, a0) == move.unsqueeze(-1))
            & (torch.gather(mv_vec, 1, a0) == mvec.unsqueeze(-1))
            & (actor > 0).unsqueeze(-1) & (move > 0).unsqueeze(-1))


def _row_keys(move_cat: torch.Tensor, move_num: torch.Tensor) -> list:
    """One bytes object per move row (flattened): equal exactly when every value of the two rows is bit-for-bit the same."""
    c = move_cat.detach().reshape(-1, move_cat.shape[-1]).cpu().numpy().astype(np.int64)
    n = np.ascontiguousarray(move_num.detach().reshape(-1, move_num.shape[-1]).cpu().numpy())
    key = np.ascontiguousarray(np.concatenate([c.view(np.uint8).reshape(len(c), -1),
                                               n.view(np.uint8).reshape(len(n), -1)], axis=1))
    return key.view(np.dtype((np.void, key.shape[1]))).ravel().tolist()


def unique_move_rows(move_cat: torch.Tensor, move_num: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """(first, inv) on the CPU for the move rows of a batch (move_cat [..., 5], move_num [..., K], flattened to R
    rows): first Long[U] = the index of each distinct row's first copy (in order of first appearance), inv Long[R] =
    which distinct row each row is. Rows are the same only when every value is bit-for-bit the same."""
    rows = _row_keys(move_cat, move_num)
    seen: dict = {}
    first: list = []
    inv = np.empty(len(rows), dtype=np.int64)
    for i, r in enumerate(rows):
        j = seen.get(r)
        if j is None:
            j = seen[r] = len(first)
            first.append(i)
        inv[i] = j
    return torch.tensor(first, dtype=torch.long), torch.from_numpy(inv)


def move_row_ids(move_cat: torch.Tensor, move_num: torch.Tensor) -> tuple[np.ndarray, int]:
    """(ids int64[B, rows per position], how many distinct ids) for a whole rollout's move rows: two rows have the same id
    exactly when unique_move_rows calls them the same. first_inv then finds any minibatch's distinct rows from its ids."""
    rows = _row_keys(move_cat, move_num)
    seen: dict = {}
    ids = np.fromiter((seen.setdefault(r, len(seen)) for r in rows), dtype=np.int64, count=len(rows))
    return ids.reshape(move_cat.shape[0], -1), len(seen)


def first_inv(ids: np.ndarray, count: int) -> tuple[torch.Tensor, torch.Tensor]:
    """unique_move_rows' (first, inv) for rows given by their ids (int64[R], each below count; move_row_ids)."""
    R = ids.shape[0]
    first_at = np.full(count, R, dtype=np.int64)
    first_at[ids[::-1]] = np.arange(R - 1, -1, -1)      # numpy keeps the last value written: each id's smallest index
    there = np.flatnonzero(first_at < R)
    there = there[np.argsort(first_at[there])]          # the distinct ids in order of first appearance
    rank = np.empty(count, dtype=np.int64)
    rank[there] = np.arange(there.shape[0])
    return torch.from_numpy(first_at[there]), torch.from_numpy(rank[ids])


MOVE_FIRST, MOVE_INV = "_move_first", "_move_inv"   # optional batch keys: unique_move_rows of the batch, precomputed


def move_rows(b, find: bool = True) -> Optional[tuple[torch.Tensor, torch.Tensor]]:
    """unique_move_rows for batch b on b's device: the precomputed MOVE_FIRST / MOVE_INV keys when the batch has them
    (the trainer computes them on the CPU ahead of time), else computed now (a copy to the CPU and back) when `find`,
    else None (every row is its own distinct row)."""
    dev = b["move_cat"].device
    if MOVE_FIRST in b:
        return b[MOVE_FIRST], b[MOVE_INV]
    if not find:
        return None
    first, inv = unique_move_rows(b["move_cat"], b["move_num"])
    return first.to(dev), inv.to(dev)


# Below this many positions on a GPU, the model computes every option, fact row and preview row and does not look
# for distinct move rows: finding the rows that matter costs a few host round trips, which small acting batches
# do not win back. Either way the outputs are the same (only which unused rows get computed differs).
PACK_MIN_ROWS = 128

# Fixed shapes (switch, default on; decisions.md "Training stability and precision (2026-12-21)"). A packed index
# list over a mask of n entries is padded to a size on a coarse grid (pad_size: a multiple of ceil(n / PAD_GRID)), so
# only a handful of distinct tensor shapes reach the GPU and its kernels are not rebuilt for every minibatch. The
# padding entries hold the index n: a dummy row past the real ones. Wherever a padded list reads rows it reads row
# n - 1 instead (a real row, so every value stays finite), and whatever it writes for a padding entry goes to an
# extra row n (or a discard bucket) that nothing reads: no output, loss or gradient changes (each padding row's
# gradient is exactly zero; only the order of float sums may differ). On the CPU nothing is padded (shapes cost
# nothing there; the padding rows would): PAD_ON_CPU is for tests
# and the learner's full-precision proof (tests/phase5/learner5.py).
FIXED_SHAPES = True
PAD_ON_CPU = False
PAD_GRID = 64


# Kept tables (switch, default on; decisions.md "Move chooser speed work"). Four tables of the trunk are made from the
# weights alone, whatever the position: the squeezed description table, the gain-scaled name table and the fact rows'
# two projected tables. A model that only plays (eval mode, gradients off, no autocast) makes them once and reads them
# until a weight they come from changes; training makes them on every pass, as before. They are no saved facts about
# positions: the same weights give the same tables, bit for bit. Every source tensor is compared at every pass (the
# object, its version counter, its storage's address, device and type; and torch's thread count, which may change a
# product's last bits), so a weight load, an optimiser step, a move or a new Parameter is seen. The one write torch
# does not count is an in-place write through .data: whoever does that calls clear_tables() (ppo5._restore does).
KEEP_TABLES = True
VERIFY_TABLES = False                                    # tests: make them again at every use and compare
TABLE_COUNTS = {"kept": 0, "made": 0, "not_kept": 0}     # forward passes that read them, made them to keep, made their own
_KEPT = "_kept_tables"
KEPT_CHOOSER = "_kept_chooser"                            # rschooser.chooser: the weights as the Rust chooser holds them


class KeptTablesError(RuntimeError):
    """VERIFY_TABLES: a kept table is not what the weights give."""


# The matched move row alone (switch, default on; decisions.md "Learner speed work"). An option's move is matched in its
# actor's list of four; the four rows used to be read, the unmatched ones set to zero, and summed. When every option matches
# at most one move, reading that one row is the same sum to the last bit, gradients too. Two moves can match (the same id and
# description row twice), so it is checked: on the CPU here; on a GPU, where checking would stop it, only a batch that says so
# (PROPS_ONE: the trainer checks the whole rollout on the CPU, props_one) takes the short way.
PROPS_SINGLE = True
PROPS_ONE = "_props_one"      # optional batch key (a plain True): props_one held for these rows

# Model inputs apart from the weights (switch, default on; decisions.md "Model inputs worked out once"). A pass on a plain batch
# first works out everything that depends on no weight (vespasian/model5/inputs.py: few operations instead of some 330), then
# runs _trunk_in and _parts_in below on it: the same reads, products and sums as trunk and the scorers' forward, with fewer
# operations around them. The same outputs and gradients, bit for bit on the CPU (tests/phase5/test_inputs5.py). Off, or
# under torch.compile: the old path, which stays the reference. **A change to the model goes into both.**
MERGE_INPUTS = True

# A pass without gradients leaves out what it would throw away (switch, default on; decisions.md "Fewer GPU waits and
# operations per chooser call"): the team-preview scorer when the CPU has seen that no position is a preview (its rows were
# computed and none was read), and the summing over the single name of a history action. Same outputs. Only on worked-out inputs.
LEAN_PLAY = True

# Our own GPU kernels (switch, default off; decisions.md "Our own GPU kernels for the learner"): layer norm, attention, summed row
# reads, and the option pairs by vespasian/model5/metal.py, and the moves are never copied out to every Pokémon that has them. The
# same outputs and gradients up to rounding (tests/phase5/test_metal5.py). Only on worked-out inputs.
FAST_GPU = False


def _sum0(x: torch.Tensor) -> torch.Tensor:
    """x[0] + x[1] (+ x[2]), added in that order, in x's own precision."""
    if x.dtype == torch.float32:
        return x.sum(0)
    a, b, *c = x.unbind(0)
    return a + b + c[0] if c else a + b


def props_one(b) -> bool:
    """Whether every slot option of the batch (both heads) matches at most one of its actor's moves (match_moves)."""
    c, v = _cols("sopt_cat"), _cols("move_cat")
    vc = b["move_cat"]
    for k in ("sopt_cat", "o_sopt_cat"):
        if k in b:
            cat = b[k].reshape(b[k].shape[0], -1, b[k].shape[-1])
            m = match_moves(cat[..., c["actor"]], cat[..., c["move"]], cat[..., c["move_vec"]], vc[..., v["move"]],
                            vc[..., v["move_vec"]], b["move_mask"])
            if bool((m.sum(-1) > 1).any()):
                return False
    return True


def _checks_itself(device: torch.device) -> bool:
    return device.type == "cpu" and not torch.compiler.is_compiling()


def _matched_row(mv: torch.Tensor, base: torch.Tensor, m_ok: torch.Tensor) -> torch.Tensor:
    """mv [R, D], base Long[P] (each option's first of four rows), m_ok Bool[P, 4] with at most one set -> [P, D]: that row,
    zeros where none is set."""
    return _rows(mv, base + m_ok.to(torch.int32).argmax(1), m_ok.any(1))


def packs(device: torch.device, rows: int) -> bool:
    """Whether a forward over `rows` positions on `device` computes only the rows that matter (see PACK_MIN_ROWS)."""
    return device.type == "cpu" or rows >= PACK_MIN_ROWS


def merges_moves(device: torch.device, rows: int) -> bool:
    """Whether a forward finds the distinct move rows itself when the batch does not carry them (MOVE_FIRST)."""
    return device.type == "cpu" or rows >= PACK_MIN_ROWS


def pad_size(count: int, n: int) -> int:
    """The padded length of a list of `count` indices into n rows: a multiple of ceil(n / PAD_GRID), at least one."""
    step = max(1, -(-int(n) // PAD_GRID))
    return max(step, -(-int(count) // step) * step)


def pads(device) -> bool:
    """Whether index lists for a forward pass on `device` are padded (FIXED_SHAPES; not on the CPU unless
    PAD_ON_CPU)."""
    return FIXED_SHAPES and (torch.device(device).type != "cpu" or PAD_ON_CPU)


def pad_index(idx: torch.Tensor, n: int, pad: bool = True) -> torch.Tensor:
    """idx Long[P] (indices < n) padded to pad_size(P, n) with the dummy index n when `pad` (callers pass
    pads(device)); unchanged otherwise or when n is 0. Entries already equal to n count as padding (padding twice
    changes nothing)."""
    if not pad or n <= 0:
        return idx
    k = pad_size(idx.shape[0], n) - idx.shape[0]
    if k <= 0:
        return idx
    return torch.cat([idx, idx.new_full((k,), int(n))])


def _which(mask: torch.Tensor, pack: bool, pad: Optional[bool] = None) -> torch.Tensor:
    """The flat indices to compute: where mask is set (one host sync), padded (pad_index; pad None = pads(mask's
    device)), when packing, else every index."""
    if pack:
        return pad_index(mask.reshape(-1).nonzero().squeeze(1), mask.numel(),
                         pads(mask.device) if pad is None else pad)
    return torch.arange(mask.numel(), device=mask.device)


# Optional batch keys: the packed (and padded) index lists of a batch, found ahead of time (plan_rows), e.g. on the
# CPU before the batch goes to the GPU. When present the model uses them instead of finding them (no host sync).
ROWS_OPT, ROWS_O_OPT, ROWS_FACT, ROWS_PRE = "_rows_opt", "_rows_o_opt", "_rows_fact", "_rows_pre"
ROW_KEYS = (ROWS_OPT, ROWS_O_OPT, ROWS_FACT, ROWS_PRE)


def option_used(ix: torch.Tensor, S: int) -> torch.Tensor:
    """Bool[B, 2, S]: the slot options some joint row names (ix Long[B, N, 2]); the rows the option scorer embeds. An
    index outside 0..S-1 names none."""
    to = torch.where((ix >= 0) & (ix < S), ix, torch.full_like(ix, S)).transpose(1, 2)       # [B, 2, N]: S = none
    mark = torch.zeros(ix.shape[0], 2, S + 1, dtype=torch.uint8, device=ix.device).scatter_(2, to, 1)
    return mark[..., :S] > 0


_FACT_CONSTS = None


def _fact_consts() -> tuple:
    global _FACT_CONSTS
    if _FACT_CONSTS is None:
        c = _cols("sopt_cat")
        _FACT_CONSTS = (_cols("fact_cat"), _schema()["vocabs"]["fact_group"].index("active"),
                        (c["fact_link1"], c["fact_link2"]))
    return _FACT_CONSTS


def fact_slots(fc: torch.Tensor, fmask: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """(slot, pool_ok) for fact rows fc [B, Fr, C] with mask fmask [B, Fr]: the fact token each row is pooled into,
    and whether it is pooled (active facts split by whose Pokémon attacks, then the other groups)."""
    cf, active, _ = _fact_consts()
    K = N_FACT_TOKENS
    grp = fc[..., cf["group"]]
    theirs = fc[..., cf["attacker"]] > 6                              # an opponent's Pokémon attacks
    slot = torch.where((grp == active) & theirs, torch.full_like(grp, K - 1), grp - 1)
    return slot, fmask & (grp > 0) & (slot < K)


def fact_need(b, pool_ok: Optional[torch.Tensor] = None) -> torch.Tensor:
    """Bool[B, Fr]: the fact rows something reads: the rows pooled into a fact token and the rows an option's fact
    link names (in either head). A row nothing reads changes no output."""
    fc = b["fact_cat"]
    B, Fr = fc.shape[0], fc.shape[1]
    if pool_ok is None:
        pool_ok = fact_slots(fc, b["fact_mask"])[1]
    _, _, lc = _fact_consts()
    need = pool_ok
    links = [b[k][..., [lc[0], lc[1]]].reshape(B, -1) for k in ("sopt_cat", "o_sopt_cat") if k in b]
    if links and Fr:
        ln = torch.cat(links, dim=1)                                    # [B, L]: 0 none, r + 1 = row r
        mark = torch.zeros(B, Fr + 1, dtype=torch.uint8, device=fc.device).scatter_(
            1, torch.where((ln >= 1) & (ln <= Fr), ln - 1, torch.full_like(ln, Fr)), 1)
        need = need | (mark[:, :Fr] > 0)
    return need


def row_masks(b) -> dict:
    """The masks plan_rows packs, per position (batch dimension first, so a minibatch's masks are rows of these):
    {ROWS_OPT: Bool[B, 2, S], ROWS_O_OPT (when the batch has opponent arrays), ROWS_FACT: Bool[B, Fr],
    ROWS_PRE: Bool[B]}."""
    out = {ROWS_OPT: option_used(b["joint"], b["sopt_cat"].shape[2]), ROWS_FACT: fact_need(b),
           ROWS_PRE: b["preview"].clone()}
    if "o_sopt_cat" in b:
        out[ROWS_O_OPT] = option_used(b["o_joint"], b["o_sopt_cat"].shape[2])
    return out


def plan_from_masks(masks: dict, device=None) -> dict:
    """The index lists (the masks' set entries, flat; padded when pads(device), device None = the masks' own) for the
    batch keys ROW_KEYS, for a forward pass on `device`."""
    return {k: _which(m, True, pads(device if device is not None else m.device)) for k, m in masks.items()}


def plan_rows(b, device=None) -> dict:
    """The packed index lists of batch b (computed on b's device), padded for a forward pass on `device` (None: b's
    device): add them to the batch (b.update(plan_rows(b, "mps"))) before copying it to the GPU and the forward pass
    finds no rows itself (no host sync). Same outputs."""
    return plan_from_masks(row_masks(b), device)


# ---------------------------------------------------------------------------------------------- the scorers
class OptionScorer(nn.Module):
    """Scores a decision's joint options by what each slot option is [A5, C6].

    forward(p, sopt_cat, sopt_num, ix) -> (s1, s2, inter), each [B, N] (fp32)
      p: the trunk's dict: h (token states [B, 12, D]), mv (move embeddings [B, 12, 4, D]), mv_id / mv_vec / mv_mask
      ([B, 12, 4]: the move lists' ids, description rows and mask, for matching), rows (fact row embeddings [B, Fr,
      Df]), ctx (position summary [B, D]), desc (the squeezed description table [R + 1, k]), move_table (the shared
      move-id embedding weight).

    Every token-referenced part (actor, target, switch-in, the matched move's properties) is one multi-hot batched
    matmul over the stacked projections [actor(h) | target(h) | switch(h) | props(mv)], and both fact links one more
    over the fact rows: exact sums, two kernels."""

    def __init__(self, width: int, fact_width: int, rank: int = RANK):
        super().__init__()
        D = width
        c = _cols("sopt_cat")
        self.c = c
        self.small = MultiHot("sopt_cat", ("kind", "target_code"), D, num_tensor="sopt_num", extra=2)  # + slot a/b
        self.move_gain = nn.Parameter(torch.ones(D))
        self.desc = nn.Linear(SQUEEZE, D, bias=False)
        self.actor = nn.Linear(D, D, bias=False)
        self.target = nn.Linear(D, D, bias=False)
        self.switch = nn.Linear(D, D, bias=False)
        self.props = nn.Linear(D, D, bias=False)
        self.fact = nn.Linear(fact_width, D, bias=False)
        self.ctx = nn.Parameter(torch.ones(D))   # a per-head gain on the shared position summary
        self.in_ln = nn.LayerNorm(D)
        self.mlp = MLP(D, 2 * D)
        self.out_ln = nn.LayerNorm(D)   # bounds what the score and interaction projections see
        self.score = nn.Linear(D, 1)
        self.u = nn.Linear(D, rank, bias=False)
        self.v = nn.Linear(D, rank, bias=False)
        # the interaction starts small: u(e) and v(e) have entries of about 0.1 for a unit-variance e
        nn.init.normal_(self.u.weight, std=0.1 / math.sqrt(D))
        nn.init.normal_(self.v.weight, std=0.1 / math.sqrt(D))
        self.rank = rank

    def embed(self, p: dict, fp: torch.Tensor, nump: torch.Tensor, b_of: torch.Tensor,
              slot_b: torch.Tensor) -> torch.Tensor:
        """Embeddings [P, D] of P slot options given as rows: fp Long[P, C] (their sopt_cat rows), nump [P, K] (their
        sopt_num rows), b_of Long[P] (the batch row each belongs to), slot_b Bool[P] (slot b). Each depends only on
        its own slot option and its position."""
        c = self.c
        T = N_TOKENS
        h, mv = p["h"], p["mv"]
        B, _, D = h.shape
        actor, move, mvec = fp[:, c["actor"]], fp[:, c["move"]], fp[:, c["move_vec"]]
        target, switch_in = fp[:, c["target"]], fp[:, c["switch_in"]]
        # the move's properties, matched in the actor's own move list by id and description row (both, so it holds
        # when names are hidden and every id reads 2)
        # (match_moves on the option rows: the actor's move list read at its token's row)
        tok = b_of * T
        ti = tok + (actor - 1).clamp(min=0)
        match = (p["mv_mask"].reshape(B * T, -1)[ti] & (p["mv_id"].reshape(B * T, -1)[ti] == move.unsqueeze(-1))
                 & (p["mv_vec"].reshape(B * T, -1)[ti] == mvec.unsqueeze(-1))
                 & (actor > 0).unsqueeze(-1) & (move > 0).unsqueeze(-1))                    # [P, 4]
        # token-referenced parts: the actor's, the target's and the switch-in's token rows (none for 0) and the
        # matched moves' property rows, each read by index from its own projection of the tokens
        a_ok = (actor >= 1) & (actor <= T)
        e_tok = (_rows(self.actor(h).reshape(B * T, D), tok + actor - 1, a_ok)
                 + _rows(self.target(h).reshape(B * T, D), tok + target - 1, (target >= 1) & (target <= T))
                 + _rows(self.switch(h).reshape(B * T, D), tok + switch_in - 1, (switch_in >= 1) & (switch_in <= T)))
        # (props has no bias, so props(sum of the matched move rows) = the sum of their props rows)
        m_ok = match & a_ok.unsqueeze(-1)
        base = (tok + actor - 1) * 4
        one = PROPS_SINGLE and (p["props_one"] or (_checks_itself(fp.device) and not bool((m_ok.sum(1) > 1).any())))
        # props in fp32 whatever the autocast setting (fix 2026-12-21: a sum of up to 4 move rows, projected, is the
        # largest value the scorer forms)
        with torch.autocast(device_type=fp.device.type, enabled=False):
            mrows = mv.reshape(B * T * 4, D)
            if one:
                mrow = _matched_row(mrows, base, m_ok)
            else:
                mrow = _rows(mrows, base.unsqueeze(-1) + _arange(4, fp.device), m_ok).sum(1)
            e_tok = e_tok + self.props(mrow.float())
        # the linked fact rows (fact_link1/2: 0 none, r + 1 = row r; a row named twice counts once)
        rows, row_map, Fr = p["rows_p"], p["row_map"], p["Fr"]
        if Fr:
            l1, l2 = fp[:, c["fact_link1"]], fp[:, c["fact_link2"]]
            ok1 = (l1 >= 1) & (l1 <= Fr)
            ok2 = (l2 >= 1) & (l2 <= Fr) & (l2 != l1)
            r1 = row_map[(b_of * Fr + l1 - 1).clamp(0, B * Fr - 1)]
            r2 = row_map[(b_of * Fr + l2 - 1).clamp(0, B * Fr - 1)]
            e_fact = _rows(rows, r1, ok1 & (r1 >= 0)) + _rows(rows, r2, ok2 & (r2 >= 0))
        else:
            e_fact = rows.new_zeros(fp.shape[0], rows.shape[-1])
        sl = [(~slot_b).unsqueeze(-1), slot_b.unsqueeze(-1)]
        e = (self.small(fp, nump, sl)
             + e_tok
             + self.fact(e_fact)
             + F.embedding(move, p["move_table"]) * self.move_gain
             + self.desc(F.embedding(mvec, p["desc"]))
             + (p["ctx"] * self.ctx).index_select(0, b_of))
        return self.mlp(self.in_ln(e))

    def forward_in(self, p: dict, i: dict, k: str) -> torch.Tensor:
        """forward for a batch's worked-out inputs i, head k (inputs.HEADS): [3, B, N], the three parts before their soft
        cap."""
        h, S, ix = p["h"], i[k + "_S"], i[k + "_ix"]
        B, _, D = h.shape
        # the actor's, target's and switch-in's tokens and the linked fact rows, each "none" a row of zeros
        if FAST_GPU:        # one product for the three projections; a token's three rows then lie side by side
            toks = F.linear(h, torch.cat([self.actor.weight, self.target.weight, self.switch.weight])).reshape(-1, D)
            e_tok = metal.read_sum(torch.cat([toks.new_zeros(1, D), toks]), _side_by_side(i[k + "_tok"]).view(3, -1))
        else:
            actor = self.actor(h)
            toks = torch.cat([actor.new_zeros(B, 1, D), actor, self.target(h), self.switch(h)], dim=1)
            e_tok = _sum0(toks.reshape(-1, D).index_select(0, i[k + "_tok"]).view(3, -1, D))
        with torch.autocast(device_type=h.device.type, enabled=False):
            at = i[k + "_mv"]
            if FAST_GPU:
                mrow = metal.read_sum(p["mv_z"], p["mv_at"].index_select(0, at.reshape(-1)).view(at.shape[0], -1).t())
            else:
                mrow = p["mv_z"].index_select(0, at.reshape(-1))
                if at.dim() == 2:
                    mrow = mrow.view(-1, 4, D).sum(1)
            e_tok = e_tok + self.props(mrow.float())
        if FAST_GPU:
            e_fact = metal.read_sum(p["rows_z"], torch.stack([i[k + "_f1"], i[k + "_f2"]]))
            move = metal.read_sum(p["move_table"] * self.move_gain, i[k + "_move"].unsqueeze(0), none=False)
            vec = metal.read_sum(p["desc"], i[k + "_vec"].unsqueeze(0), none=False)
        else:
            e_fact = p["rows_z"].index_select(0, i[k + "_f1"]) + p["rows_z"].index_select(0, i[k + "_f2"])
            move = F.embedding(i[k + "_move"], p["move_table"]) * self.move_gain
            vec = F.embedding(i[k + "_vec"], p["desc"])
        e = (self.small.lin(i[k + "_in"])
             + e_tok
             + self.fact(e_fact)
             + move
             + self.desc(vec)
             + (p["ctx"] * self.ctx).index_select(0, i[k + "_of"]))
        e = self.mlp(_ln(self.in_ln, e)).float()
        with torch.autocast(device_type=e.device.type, enabled=False):
            e = _ln(self.out_ln, e)
            suv = torch.cat([self.score(e), torch.where(i[k + "_b"], self.v(e), self.u(e))], dim=-1)
            n = B * 2 * S
            if i["pack"]:
                suv = suv.new_zeros(n + 1, suv.shape[-1]).index_copy(0, i[k + "_at"], suv)[:n]
            a, b = suv.reshape(B, 2, S, -1).unbind(1)
            if FAST_GPU:
                s1, s2, inter = metal.pairs(a, b, ix).unbind(0)
                return torch.stack([s1, s2, inter / self.rank ** 0.5])
            (sa, ua), (sb, vb) = a.split([1, self.rank], dim=-1), b.split([1, self.rank], dim=-1)
            q = torch.bmm(ua, vb.transpose(1, 2))
            ha, hb = _onehot(ix, S, e.dtype).unbind(0)                                                 # [B, N, S]
            s1 = torch.bmm(ha, sa).squeeze(-1)
            s2 = torch.bmm(hb, sb).squeeze(-1)
            inter = (torch.bmm(ha, q) * hb).sum(-1)
            return torch.stack([s1, s2, inter / self.rank ** 0.5])

    def forward(self, p: dict, cat, num, ix, pidx: Optional[torch.Tensor] = None):
        """Only the slot options some joint row names are embedded (each joint row reads its slot-a and slot-b option;
        an option no row names changes no output); the others' rows of the per-option table stay zero. pidx: the
        flat indices (into B * 2S) to embed, found ahead of time (plan_rows), else found here; entries equal to B * 2S
        are padding (pad_index): they embed a copy of the last option and write to a row of the table nothing reads."""
        B, _, S, C = cat.shape
        M = 2 * S
        n = B * M
        if pidx is None:
            pidx = _which(option_used(ix, S), p["pack"])           # the options to embed
        g = pidx.clamp(max=n - 1)                                  # padding reads a real row (its result is dropped)
        b_of = torch.div(g, M, rounding_mode="floor")
        slot_b = (g % M) >= S
        e = self.embed(p, cat.reshape(n, C).index_select(0, g), num.reshape(n, -1).index_select(0, g),
                       b_of, slot_b).float()                       # [P, D]
        with torch.autocast(device_type=e.device.type, enabled=False):   # fp32 from here, whatever the autocast
            e = self.out_ln(e)
            # [score | u | v] for every embedded option; slot a keeps u, slot b keeps v
            suv = torch.cat([self.score(e), torch.where(slot_b.unsqueeze(-1), self.v(e), self.u(e))], dim=-1)
            # (row n of the table takes the padding entries and is cut off)
            tab = e.new_zeros(n + 1, suv.shape[-1]).index_copy(0, pidx, suv)[:n].reshape(B, 2, S, -1)
            a, b = tab[:, 0], tab[:, 1]                            # [B, S, 1 + r]
            q = torch.bmm(a[..., 1:], b[..., 1:].transpose(1, 2))  # [B, S, S]: u(slot-a option) . v(slot-b option)
            # row i's parts [B, N]: its slot-a option's score, its slot-b option's, their q (0 for an index outside 0..S-1)
            ha, hb = _onehot(ix[..., 0], S, e.dtype), _onehot(ix[..., 1], S, e.dtype)                # [B, N, S]
            s1 = torch.bmm(ha, a[..., :1]).squeeze(-1)
            s2 = torch.bmm(hb, b[..., :1]).squeeze(-1)
            inter = (torch.bmm(ha, q) * hb).sum(-1)
            inter = inter / self.rank ** 0.5
            return soft_cap(s1), soft_cap(s2), soft_cap(inter)


class PreviewScorer(nn.Module):
    """Scores team-preview options [B, N, 4] (lead, lead, back, back as token references) from the tokens."""

    def __init__(self, width: int, rank: int = RANK):
        super().__init__()
        D = width
        self.ctx = nn.Parameter(torch.ones(D))
        self.mlp = MLP(D, 2 * D)
        self.out_ln = nn.LayerNorm(D)
        self.lead = nn.Linear(D, 1)
        self.back = nn.Linear(D, 1)
        self.u = nn.Linear(D, rank, bias=False)
        self.v = nn.Linear(D, rank, bias=False)
        nn.init.normal_(self.u.weight, std=0.1 / math.sqrt(D))
        nn.init.normal_(self.v.weight, std=0.1 / math.sqrt(D))
        self.rank = rank

    def forward(self, p: dict, pv: torch.Tensor):
        s1, s2, inter = self.parts(p, pv)
        with torch.autocast(device_type=s1.device.type, enabled=False):
            return soft_cap(s1), soft_cap(s2), soft_cap(inter)

    def parts(self, p: dict, pv: torch.Tensor):
        """The three parts before their soft cap."""
        z = self.mlp(p["h"] + (p["ctx"] * self.ctx).unsqueeze(1)).float()      # [B, 12, D]
        with torch.autocast(device_type=z.device.type, enabled=False):
            z = _ln(self.out_ln, z)
            r = self.rank
            if FAST_GPU:            # score and both vectors of the leads (their product is taken both ways), the score of the back two
                u, v, at = self.u(z), self.v(z), (pv - 1).permute(2, 0, 1)
                lead, back = self.lead(z), self.back(z)
                l0, l1, both = metal.pairs(torch.cat([lead, u, v], dim=-1), torch.cat([lead, v, u], dim=-1), at[:2]).unbind(0)
                b0, b1, _ = metal.pairs(back, back, at[2:]).unbind(0)
                return l0 + l1, b0 + b1, both / (2 * r ** 0.5)
            hot = _onehot(pv - 1, z.shape[1], z.dtype)              # [B, N, 4, 12] (zero rows for "none")
            h0, h1, h2, h3 = hot.unbind(2)
            s1 = torch.bmm(h0 + h1, self.lead(z)).squeeze(-1)       # the two leads' scores, added
            s2 = torch.bmm(h2 + h3, self.back(z)).squeeze(-1)       # the two brought to the back
            u, v = self.u(z), self.v(z)                             # [B, 12, r]
            q = torch.bmm(u, v.transpose(1, 2))                     # q[i, j] = u_i . v_j
            q = q + q.transpose(1, 2)                               # u_i . v_j + u_j . v_i
            inter = (torch.bmm(h0, q) * h1).sum(-1) / (2 * r ** 0.5)   # lead 1 with lead 2, both ways
            return s1, s2, inter


# ---------------------------------------------------------------------------------------------- the model
class FullNet(nn.Module):
    reads_inputs = True             # forward takes inputs.make_inputs' result as well as a batch

    def __init__(self, width: int = DEFAULT_ARCH["width"], layers: int = DEFAULT_ARCH["layers"], skip_empty: bool = False):
        super().__init__()
        self.skip_empty = bool(skip_empty)         # the transformer leaves the empty tokens out (live_tokens)
        if width <= 0 or width % HEAD_DIM:
            raise ArchError(f"width must be a positive multiple of {HEAD_DIM}, got {width}")
        if layers < 1:
            raise ArchError(f"layers must be at least 1, got {layers}")
        D, Df = width, FACT_WIDTH
        self.width, self.layers = width, layers
        dic = _dictionary()
        # ---- shared layers ----
        self.register_buffer("desc_table", torch.from_numpy(_desc_table().copy()), persistent=False)
        self.desc_squeeze = nn.Linear(DESC_DIM, SQUEEZE)
        nn.init.normal_(self.desc_squeeze.weight, std=1.0)   # rows have length 1: squeezed entries of about 1
        nn.init.zeros_(self.desc_squeeze.bias)
        # one table for every learned name (species, items, abilities, types, moves: each its own rows), read
        # with one lookup per tensor; a per-use gain says which column an embedding came from
        self.offsets = {}
        n = 0
        for v in NAME_VOCABS:
            self.offsets[v] = n
            n += dic.capacity(v)
        self.names = nn.Embedding(n, D)
        self.gain = nn.Parameter(torch.ones(len(GAIN_KEYS), D))
        for key, spec in (("mon", MON_NAMES), ("move", MOVE_NAMES), ("act", ACT_NAMES)):
            tensor = {"mon": "mon_cat", "move": "move_cat", "act": "hist_act_cat"}[key]
            # hist_mon_cat's columns follow mon_cat's in the tensor _names reads (torch.cat of the two)
            cols = [_cols(tensor)[col] if t is None else len(_cols(tensor)) + _cols(t)[col] for col, _, _, t in spec]
            self.register_buffer(f"{key}_cols", torch.tensor(cols), persistent=False)
            self.register_buffer(f"{key}_off", torch.tensor([self.offsets[v] for _, v, _, _ in spec]),
                                 persistent=False)
            self.register_buffer(f"{key}_gain", torch.tensor([GAIN_KEYS.index(g) for _, _, g, _ in spec]),
                                 persistent=False)
        self.register_buffer("mon_desc_cols", torch.tensor([_cols("mon_cat")[c] for c in MON_DESC]),
                             persistent=False)
        self.mon_desc = nn.Parameter(torch.empty(len(MON_DESC), SQUEEZE, D).uniform_(-SQUEEZE ** -0.5,
                                                                                     SQUEEZE ** -0.5))
        self.move_desc = nn.Linear(SQUEEZE, D, bias=False)
        # Pokémon tokens
        self.mon_small = MultiHot("mon_cat", ("status", "state", "seen", "active_pos", "side"), D,
                                  num_tensor="mon_num")
        self.mv_small = MultiHot("move_cat", ("category", "target"), D, num_tensor="move_num")
        self.mv_ln = nn.LayerNorm(D)
        self.mv_mlp = MLP(D, 2 * D)
        # bounds the move rows (fix 2026-12-21: unnormalised, they grew to ~2,900 in a 90-minute run and the option
        # scorers' props projection of them passed fp16's 65,504, so every update went NaN)
        self.mv_out_ln = nn.LayerNorm(D)
        self.mv_pool = nn.Linear(D, D)
        self.hmon_num = MultiHot(None, (), D, num_tensor="hist_mon_num")
        self.mon_ln = nn.LayerNorm(D)
        # history of the last two turns: each action gets its turn (2) and field position (own a, own b, opp a,
        # opp b) as one-hot inputs
        self.act_small = MultiHot("hist_act_cat", ("act_kind", "act_target"), D, num_tensor="hist_act_num",
                                  extra=6)
        self.turn_small = MultiHot("hist_turn_cat", ("hist_first",), D, num_tensor="hist_turn_num")
        self.act_to_mon = nn.Linear(D, D, bias=False)
        self.act_to_field = nn.Linear(D, D, bias=False)
        # field token
        self.field_small = MultiHot("field_cat", ("weather", "terrain", "rules", "regulation", "mechanic"), D,
                                    num_tensor="field_num")
        self.hfield_num = MultiHot(None, (), D, num_tensor="hist_field_num", bias=False)
        self.field_ln = nn.LayerNorm(D)
        # fact rows (narrow: there are up to 288 per position) and fact tokens
        self.fact_small = MultiHot("fact_cat", ("group", "target_status", "whatif", "whatif_pos", "kind"), Df,
                                   num_tensor="fact_num")
        self.fact_move = nn.Linear(D, Df, bias=False)        # applied to the move table, then looked up
        self.fact_desc = nn.Linear(SQUEEZE, Df, bias=False)  # applied to the squeezed table, then looked up
        self.fact_att = nn.Linear(D, Df, bias=False)
        self.fact_tgt = nn.Linear(D, Df, bias=False)
        self.fact_ln = nn.LayerNorm(Df)
        self.fact_mlp = MLP(Df, 2 * Df)
        self.ftok_lin = nn.Linear(Df, D)
        self.ftok_type = nn.Parameter(torch.randn(N_FACT_TOKENS, D))
        self.ftok_count = nn.Parameter(torch.randn(D))
        self.ftok_ln = nn.LayerNorm(D)
        # transformer
        self.blocks = nn.ModuleList([Block(D, D // HEAD_DIM) for _ in range(layers)])
        self.norm = nn.LayerNorm(D)
        self.ctx_proj = nn.Linear(4 * D, D)        # the position summary every head reads
        self._heads = ("policy", "preview_head", "value_head", "pred_turn", "pred_preview")
        # ---- heads ----
        self.policy = OptionScorer(D, Df)
        self.preview_head = PreviewScorer(D)
        self.value_head = nn.Sequential(nn.Linear(D, D), nn.GELU(), nn.Linear(D, 1))
        self.pred_turn = OptionScorer(D, Df)        # opponent-action prediction [C9]
        self.pred_preview = PreviewScorer(D)
        self.has_pred = True
        self._c = {t: _cols(t) for t in ("move_cat", "hist_act_cat", "fact_cat")}
        self._name_parts = [n * len({g for _, _, g, _ in spec}) for spec in (MON_NAMES, MOVE_NAMES, ACT_NAMES)]
        self._group_active = _schema()["vocabs"]["fact_group"].index("active")
        self._link_cols = (_cols("sopt_cat")["fact_link1"], _cols("sopt_cat")["fact_link2"])

    # ---- layout ----
    @staticmethod
    def token_layout() -> dict:
        return {"mons": N_TOKENS, "field": 1, "facts": N_FACT_TOKENS}

    # ---- trunk ----
    def trunk(self, b) -> dict:
        """The position: token states h [B, 12, D], move embeddings, fact row embeddings, position summary ctx."""
        kept = self._tables()
        # (made here and below, each where it was always made: the order fixes the order gradients are summed in)
        desc = self.desc_squeeze(self.desc_table) if kept is None else kept[0]   # [R + 1, k] (row 0: the bias, "none")
        mc = b["mon_cat"]
        B = mc.shape[0]
        dev = mc.device
        pack = packs(dev, B) or ROWS_FACT in b   # (index lists found ahead of time: packed)
        # Pokémon: its names and types, the Mega form's, and its history's moves [C7] (one lookup), the description
        # vectors of its item, ability and Mega ability (one lookup), the small columns and the numbers
        both = torch.cat([mc, b["hist_mon_cat"]], dim=-1)
        names = self._name_table() if kept is None else kept[1]
        x = (self._names(both, "mon", names)
             + torch.einsum("btck,ckd->btd", F.embedding(mc[..., self.mon_desc_cols], desc), self.mon_desc)
             + self.mon_small(mc, b["mon_num"]) + self.hmon_num(None, b["hist_mon_num"]))
        # moves: each through a small network, then an order-free average per Pokémon
        # A move's embedding reads only its own row (move_cat, move_num), so each distinct row is embedded once and
        # copied to every place it appears (the same numbers as embedding every row).
        vc, cv = b["move_cat"], self._c["move_cat"]
        vn = b["move_num"]
        R = vc.shape[0] * vc.shape[1] * vc.shape[2]
        uc, un = vc.reshape(R, vc.shape[-1]), vn.reshape(R, vn.shape[-1])
        rows_of = move_rows(b, find=merges_moves(dev, B))
        if rows_of is not None:
            # [U, ...]: the distinct rows; padding entries (pad_index) embed a copy of a real row that inv never reads
            first = pad_index(rows_of[0], R, pads(dev)).clamp(max=R - 1)
            uc, un = uc.index_select(0, first), un.index_select(0, first)
        mv = (self._names(uc, "move", names) + self.move_desc(F.embedding(uc[:, cv["move_vec"]], desc))
              + self.mv_small(uc, un))
        mv = self.mv_out_ln(self.mv_mlp(self.mv_ln(mv)))            # [U, D]
        if rows_of is not None:
            mv = mv.index_select(0, rows_of[1])
        mv = mv.reshape(*vc.shape[:3], -1)                         # [B, 12, 4, D]
        mmask = b["move_mask"]
        mw = mmask.unsqueeze(-1).to(mv.dtype)
        x = x + self.mv_pool((mv * mw).sum(2) / mw.sum(2).clamp(min=1.0))
        # the last two turns' actions: to the acting Pokémon's token and to the field token
        ac, ca = b["hist_act_cat"], self._c["hist_act_cat"]            # [B, 2, 4, 4]
        turn = self.turn_small(b["hist_turn_cat"], b["hist_turn_num"])  # [B, 2, D]
        where = _const("action places", dev, _action_places).expand(B, 2, 4, 6)
        act = self.act_small(ac, b["hist_act_num"], [where]) + self._names(ac, "act", names) + turn.unsqueeze(2)
        act = act.reshape(B, 8, -1)
        actor = ac[..., ca["act_actor"]].reshape(B, 8)
        a_hot = ((actor.unsqueeze(1) - 1) == _arange(N_TOKENS, dev).view(1, -1, 1))
        x = x + self.act_to_mon(torch.bmm(a_hot.to(act.dtype), act))   # [B, 12, D]
        x = self.mon_ln(x)
        # field token
        f = (self.field_small(b["field_cat"][:, 0], b["field_num"][:, 0]) + self.hfield_num(None, b["hist_field_num"])
             + self.act_to_field(act.sum(1)))
        f = self.field_ln(f).unsqueeze(1)                               # [B, 1, D]
        # fact rows (width Df), then fact tokens by group
        # Only the rows something reads are embedded: the rows pooled into a fact token and the rows an option's
        # fact link names (in either head); a row nothing reads changes no output.
        fc, cf = b["fact_cat"], self._c["fact_cat"]
        Fr = fc.shape[1]
        nf = B * Fr
        T, K = N_TOKENS, N_FACT_TOKENS
        slot, pool_ok = fact_slots(fc, b["fact_mask"])                    # pool_ok: the rows pooled into `slot`
        if ROWS_FACT in b:
            fidx = b[ROWS_FACT]
        else:
            fidx = _which(fact_need(b, pool_ok), pack)                      # [Pf]
        # padding entries (pad_index: index nf) read the last real row, map to row nf of row_map (cut off) and pool
        # into the discard bucket B * K, so nothing reads what they compute
        real = fidx < nf
        fg = fidx.clamp(max=max(nf - 1, 0))
        row_map = torch.full((nf + 1,), -1, dtype=torch.long, device=dev)
        row_map[fidx] = torch.arange(fidx.shape[0], device=dev)
        row_map = row_map[:nf]
        fb = torch.div(fg, Fr, rounding_mode="floor") if Fr else fg
        fcp = fc.reshape(nf, fc.shape[-1]).index_select(0, fg)             # [Pf, C]
        att, tgt = fcp[:, cf["attacker"]], fcp[:, cf["target"]]
        who = torch.cat([self.fact_att(x), self.fact_tgt(x)], dim=1).reshape(B * 2 * T, -1)   # [B * 24, Df]
        fnum = b["fact_num"]
        rows = (self.fact_small(fcp, fnum.reshape(nf, fnum.shape[-1]).index_select(0, fg))
                + F.embedding(fcp[:, cf["move"]], self.fact_move(self._move_table()) if kept is None else kept[2])
                + F.embedding(fcp[:, cf["move_vec"]], self.fact_desc(desc) if kept is None else kept[3])
                + (_rows(who, fb * 2 * T + att - 1, (att >= 1) & (att <= T))
                   + _rows(who, fb * 2 * T + T + tgt - 1, (tgt >= 1) & (tgt <= T))))
        rows = self.fact_mlp(self.fact_ln(rows))                         # [Pf, Df]
        # fact tokens: the mean of each group's rows (summed in fp32), and the count of rows
        key = torch.where(pool_ok.reshape(-1).index_select(0, fg) & real, fb * K + slot.reshape(-1).index_select(0, fg),
                          torch.full_like(fb, B * K))
        acc = torch.zeros(B * K + 1, rows.shape[-1], dtype=torch.float32, device=dev).index_add(0, key, rows.float())
        cnt = torch.zeros(B * K + 1, dtype=torch.float32, device=dev).index_add(
            0, key, torch.ones(key.shape[0], dtype=torch.float32, device=dev))[:B * K].view(B, K, 1)
        pooled = (acc[:B * K].view(B, K, -1) / cnt.clamp(min=1.0)).to(rows.dtype)
        cnt = cnt.to(rows.dtype)
        ft = self.ftok_ln(self.ftok_lin(pooled) + self.ftok_type + torch.log1p(cnt) * self.ftok_count)
        # transformer over 12 + 1 + 7 tokens
        z = torch.cat([x, f, ft], dim=1)
        live = live_tokens(mc, cnt) if self.skip_empty else None
        for blk in self.blocks:
            z = blk(z, live)
        z = self.norm(z)
        if live is not None:
            z = z * live.unsqueeze(-1)
        h = z[:, :N_TOKENS]
        ctx = self.ctx_proj(torch.cat([_mean(h[:, :6], live, 0), h[:, 6:].mean(1), z[:, N_TOKENS],
                                       _mean(z[:, N_TOKENS + 1:], live, N_TOKENS + 1)], dim=-1))
        return {"h": h, "mv": mv, "mv_id": vc[..., cv["move"]], "mv_vec": vc[..., cv["move_vec"]], "mv_mask": mmask,
                "rows_p": rows, "row_map": row_map, "Fr": Fr, "ctx": ctx, "desc": desc, "pack": pack,
                "props_one": bool(b.get(PROPS_ONE, False)), "move_table": self._move_table()}

    def _inputs(self, b):
        """b's worked-out inputs (MERGE_INPUTS), or None for the old path. A batch may be them already."""
        from vespasian.model5 import inputs

        if isinstance(b, inputs.Inputs):
            return b
        if not MERGE_INPUTS or torch.compiler.is_compiling():
            return None
        return inputs.make_inputs(b, skip_empty=self.skip_empty)

    def _trunk_in(self, i: dict) -> dict:
        """trunk for worked-out inputs i: each line does what trunk's does, in its order (gradients are summed in it)."""
        kept = self._tables()
        desc = self.desc_squeeze(self.desc_table) if kept is None else kept[0]
        B, D = i["B"], self.width
        T, K = N_TOKENS, N_FACT_TOKENS
        names = self._name_table() if kept is None else kept[1]
        # Pokémon, moves and actions read different gains' rows of the table: each its own part, so that each one's gradient
        # is as large as its part and they are joined instead of added
        with torch.autocast(device_type=names.device.type, enabled=False):
            mon_t, mv_t, act_t = names.split(self._name_parts)
            mon_n, mv_n = (F.embedding_bag(i[k], t, mode="sum") if i.get(o) is None else
                           F.embedding_bag(i[k].reshape(-1), t, i[o], mode="sum")
                           for k, o, t in (("mon_names", "mon_off", mon_t), ("mv_names", "mv_off", mv_t)))
            act_n = (F.embedding(i["act_names"].reshape(-1), act_t) if LEAN_PLAY and not torch.is_grad_enabled() else
                     F.embedding_bag(i["act_names"], act_t, mode="sum"))
        x = (mon_n.view(B, T, D)
             + torch.einsum("btck,ckd->btd", metal.read_sum(desc, i["mon_desc"].reshape(1, -1), none=False).view(B, T, 3, SQUEEZE)
                            if FAST_GPU else F.embedding(i["mon_desc"], desc), self.mon_desc)
             + self.mon_small.lin(i["mon_in"]) + self.hmon_num.lin(i["hmon_in"]))
        mv = mv_n + self.move_desc(F.embedding(i["mv_vec"], desc)) + self.mv_small.lin(i["mv_in"])
        mv = _ln(self.mv_out_ln, self.mv_mlp(_ln(self.mv_ln, mv)))
        if FAST_GPU:        # each distinct move stays one row: mv_at says where a position's "none" and its 48 moves are
            mv_z, inv = torch.cat([mv.new_zeros(1, D), mv]), i["mv_inv"]
            at = (_arange(B * T * 4, mv.device) if inv is None else inv).view(B, T * 4) + 1
            mv_at = torch.cat([at.new_zeros(B, 1), at], dim=1).reshape(-1)
            has = (at * i["mv_w"].view(B, T * 4).to(at.dtype)).view(-1, 4).t()
            pool = metal.read_sum(mv_z, has).view(B, T, D) / i["mv_n"]
        else:
            if i["mv_inv"] is not None:
                mv = mv.index_select(0, i["mv_inv"])
            mv = mv.reshape(B, T, 4, D)
            mv_z, mv_at = torch.cat([mv.new_zeros(B, 1, D), mv.view(B, T * 4, D)], dim=1).reshape(-1, D), None
            pool = (mv * i["mv_w"].to(mv.dtype)).sum(2) / i["mv_n"].to(mv.dtype)
        x = x + self.mv_pool(pool)
        turn = self.turn_small.lin(i["turn_in"])
        act = self.act_small.lin(i["act_in"]) + act_n.view(B, 2, 4, D) + turn.unsqueeze(2)
        act = act.reshape(B, 8, D)
        if FAST_GPU:        # (act_to: which of the position's 8 actions are this Pokémon's)
            at = torch.arange(1, B * 8 + 1, device=act.device).view(B, 1, 8) * i["act_to"].to(torch.long)
            mine = metal.read_sum(torch.cat([act.new_zeros(1, D), act.reshape(-1, D)]), at.view(-1, 8).t()).view(B, T, D)
        else:
            mine = torch.bmm(i["act_to"].to(act.dtype), act)
        x = x + self.act_to_mon(mine)
        x = _ln(self.mon_ln, x)
        f = self.field_small.lin(i["field_in"]) + self.hfield_num.lin(i["hfield_in"]) + self.act_to_field(act.sum(1))
        f = _ln(self.field_ln, f).unsqueeze(1)
        att = self.fact_att(x)
        who = torch.cat([att.new_zeros(B, 1, FACT_WIDTH), att, self.fact_tgt(x)], dim=1).reshape(-1, FACT_WIDTH)
        move_t, desc_t = (self.fact_move(self._move_table()), self.fact_desc(desc)) if kept is None else kept[2:]
        if FAST_GPU:
            rows = (metal.wide(self.fact_small.lin, i["f_in"]) + metal.read_sum(move_t, i["f_move"].unsqueeze(0), none=False)
                    + metal.read_sum(desc_t, i["f_vec"].unsqueeze(0), none=False)
                    + metal.read_sum(who, i["f_who"].view(2, -1)))
        else:
            rows = (self.fact_small.lin(i["f_in"]) + F.embedding(i["f_move"], move_t) + F.embedding(i["f_vec"], desc_t)
                    + _sum0(who.index_select(0, i["f_who"]).view(2, -1, FACT_WIDTH)))
        rows = self.fact_mlp(_ln(self.fact_ln, rows))
        acc = torch.zeros(B * K + 1, FACT_WIDTH, dtype=torch.float32, device=rows.device).index_add(0, i["f_key"], rows.float())
        pooled = (acc[:B * K].view(B, K, -1) / i["f_cnt1"]).to(rows.dtype)
        ft = _ln(self.ftok_ln, self.ftok_lin(pooled) + self.ftok_type
                 + torch.log1p(i["f_cnt"].to(rows.dtype)) * self.ftok_count)
        z = torch.cat([x, f, ft], dim=1)
        live = None
        if self.skip_empty:
            z = z.reshape(-1, D).index_select(0, i["tok_at"])
            for blk in self.blocks:
                z = blk.some(z, i["tok_seg"])
            z = _ln(self.norm, z)
            z, back = torch.cat([z.new_zeros(1, D), z]), i["tok_back"]
            z = (metal.read_sum(z, back.unsqueeze(0)) if FAST_GPU else z.index_select(0, back)).view(B, T + 1 + K, D)
            live = back.view(B, -1) > 0
        else:
            # (as many positions at a time as one matrix product takes)
            parts = z.split(metal.WIDE // z.shape[1]) if FAST_GPU and z.device.type == "mps" else (z,)
            for blk in self.blocks:
                parts = [blk(q) for q in parts]
            z = _ln(self.norm, torch.cat(parts) if len(parts) > 1 else parts[0])
        h, f, ft = z.split([T, 1, K], dim=1)
        own, opp = h.split(6, dim=1)
        ctx = self.ctx_proj(torch.cat([_mean(own, live, 0), opp.mean(1), f.squeeze(1), _mean(ft, live, T + 1)], dim=-1))
        # the moves and the fact rows with a row of zeros in front: what "none" reads
        return {"h": h, "ctx": ctx, "desc": desc, "move_table": self._move_table(),
                "mv_z": mv_z, "mv_at": mv_at,
                "rows_z": torch.cat([rows.new_zeros(1, FACT_WIDTH), rows])}

    @staticmethod
    def _parts_in(turn, preview, i: dict, p: dict, k: str) -> torch.Tensor:
        """_parts for worked-out inputs i, head k: [3, B, N], soft-capped (once, after the preview rows are put in)."""
        t = turn.forward_in(p, i, k)
        if LEAN_PLAY and i.get("no_pre") and not torch.is_grad_enabled():
            return soft_cap(t)
        pre, pv = i["pre"], i[k + "_pv"]
        if not i["pack"]:                           # every row: the preview scorer's where the position is a team preview
            return soft_cap(torch.where(pre.unsqueeze(-1), torch.stack(preview.parts(p, pv)), t))
        if pre.shape[0] == 0:                       # (its parameters still get their zero gradients)
            q = preview({"h": p["h"][:1], "ctx": p["ctx"][:1]}, pv)
            return soft_cap(t) + 0.0 * torch.stack(q).sum()
        B, N = t.shape[1:]
        g = p.get("pre_g")
        if g is None:
            g = p["pre_g"] = pre.clamp(max=B - 1)   # (each head reads its own rows: their gradients are summed as before)
        q = torch.stack(preview.parts({"h": p["h"].index_select(0, g), "ctx": p["ctx"].index_select(0, g)}, pv))
        return soft_cap(torch.cat([t, t.new_zeros(3, 1, N)], dim=1).index_copy(1, pre, q)[:, :B])

    def _side_heads(self, i: dict, p: dict, predict: bool = True) -> tuple:
        value = torch.sigmoid(self.value_head(p["ctx"]).float().squeeze(-1))
        pred = None
        if predict and self.has_pred and "o_ix" in i:
            pred = self._parts_in(self.pred_turn, self.pred_preview, i, p, "o").sum(0).masked_fill(i["o_no"], float("-inf"))
        return value, pred

    def _forward_in(self, i: dict, predict: bool, p: Optional[dict] = None) -> NetOut5:
        p = self._trunk_in(i) if p is None else p
        logits = self._parts_in(self.policy, self.preview_head, i, p, "p").sum(0).masked_fill(i["p_no"], float("-inf"))
        return NetOut5(logits, *self._side_heads(i, p, predict))

    def with_sides(self, i) -> tuple:
        """(forward's output for worked-out inputs i, sides' for the same pass)."""
        p = self._trunk_in(i)
        return self._forward_in(i, True, p), self.sides(i, p)

    def sides(self, i, p: Optional[dict] = None) -> NetOut5:
        """The win estimate and the opponent guess alone (no logits), whose gradients end at their own weights (SIDE_HEADS): the
        rest of the network runs without any, or has run (p)."""
        if p is None:
            with torch.no_grad():
                p = self._trunk_in(i)
        return NetOut5(None, *self._side_heads(i, {k: v.detach() if torch.is_tensor(v) else v for k, v in p.items()}))

    # ---- the tables made from the weights alone (KEEP_TABLES) ----
    def _make_tables(self) -> tuple:
        """(desc [R + 1, k] (row 0: the bias, "none"), names (_name_table), the fact rows' move table [moves, Df], their
        description table [R + 1, Df])."""
        desc = self.desc_squeeze(self.desc_table)
        return desc, self._name_table(), self.fact_move(self._move_table()), self.fact_desc(desc)

    def _table_sources(self) -> tuple:
        return (self.desc_table, self.desc_squeeze.weight, self.desc_squeeze.bias, self.names.weight, self.gain,
                self.fact_move.weight, self.fact_desc.weight)

    def _tables(self) -> Optional[tuple]:
        """_make_tables' result, kept from an earlier pass while its sources are unchanged; None when this pass must make
        its own: training, gradients on, autocast on, compiling, or a source whose changes cannot be followed."""
        if (not KEEP_TABLES or self.training or torch.is_grad_enabled() or torch.compiler.is_compiling()
                or torch.is_autocast_enabled(self.desc_table.device.type)):
            TABLE_COUNTS["not_kept"] += 1
            return None
        src = self._table_sources()
        try:
            key = (torch.get_num_threads(), tuple((t._version, t.data_ptr(), t.device, t.dtype) for t in src))
        except RuntimeError:                              # e.g. a weight made in inference mode has no version counter
            self.clear_tables()
            TABLE_COUNTS["not_kept"] += 1
            return None
        got = self.__dict__.get(_KEPT)
        if got is not None and got[0] == key and all(a is b for a, b in zip(got[1], src)):
            TABLE_COUNTS["kept"] += 1
            if VERIFY_TABLES and not all(torch.equal(a, b) for a, b in zip(got[3], self._make_tables())):
                raise KeptTablesError("a kept table differs from the one the weights give now: a weight was written "
                                      "in place through .data without clear_tables()")
            return got[3]
        # plain tensors even when the pass runs in inference mode, so any later pass may read them
        with torch.inference_mode(False), torch.no_grad():
            # the sources and their storages are held, so neither an object's identity nor an address can come back
            # as another tensor's while they are compared against
            entry = (key, src, tuple(t.detach() for t in src), self._make_tables())
        self.__dict__[_KEPT] = entry                      # a plain attribute: in no state_dict, parameter or buffer list
        TABLE_COUNTS["made"] += 1
        return entry[3]

    def clear_tables(self) -> None:
        self.__dict__.pop(_KEPT, None)
        self.__dict__.pop(KEPT_CHOOSER, None)

    def __getstate__(self) -> dict:                       # copies and pickles carry no kept table
        return {k: v for k, v in self.__dict__.items() if k not in (_KEPT, KEPT_CHOOSER)}

    def load_state_dict(self, *args, **kw):
        self.clear_tables()
        return super().load_state_dict(*args, **kw)

    def _apply(self, *args, **kw):
        self.clear_tables()
        return super()._apply(*args, **kw)

    def train(self, mode: bool = True):
        self.clear_tables()
        return super().train(mode)

    def _name_table(self) -> torch.Tensor:
        """[G * V, D]: row g * V + i = name embedding i x gain g (every gain times every name row), fp32."""
        W = self.names.weight
        return (W.unsqueeze(0) * self.gain.unsqueeze(1)).reshape(-1, W.shape[1])

    def _names(self, cat: torch.Tensor, key: str, table: Optional[torch.Tensor] = None) -> torch.Tensor:
        """Sum over the named columns (MON_NAMES / MOVE_NAMES / ACT_NAMES) of name embedding x that column's gain:
        one summing lookup (embedding_bag) in the gain-scaled table, so the [..., n, D] products are never stored."""
        if table is None:
            table = self._name_table()
        V = self.names.weight.shape[0]
        idx = cat[..., getattr(self, f"{key}_cols")] + getattr(self, f"{key}_off") + getattr(self, f"{key}_gain") * V
        with torch.autocast(device_type=idx.device.type, enabled=False):   # fp32, as the products were
            e = F.embedding_bag(idx.reshape(-1, idx.shape[-1]), table, mode="sum")
        return e.reshape(*idx.shape[:-1], table.shape[1])

    def _move_table(self) -> torch.Tensor:
        o = self.offsets["moves"]
        return self.names.weight[o:o + _dictionary().capacity("moves")]

    # ---- heads ----
    @staticmethod
    def _parts(turn, preview, b, p, cat, num, ix, pv, key):
        """The turn scorer's parts, with the team-preview positions' rows replaced by the preview scorer's. The
        preview scorer runs on the preview positions only (its rows for other positions were never used). key: the
        batch key of the turn scorer's index list found ahead of time (ROWS_OPT / ROWS_O_OPT), if any."""
        t = turn(p, cat, num, ix, b.get(key) if p["pack"] else None)
        if not p["pack"]:   # every row: the preview scorer's rows where the position is a team preview
            q = preview(p, pv)
            pre = b["preview"].unsqueeze(-1)
            return tuple(torch.where(pre, qq, tt).float() for tt, qq in zip(t, q))
        pre = p.get("pre_idx")
        if pre is None:
            pre = b.get(ROWS_PRE)
            if pre is None:
                pre = _which(b["preview"], True)                       # (one host sync per forward)
            p["pre_idx"] = pre
        if pre.shape[0] == 0:
            # no team-preview position (and no padding): every preview output is unused; run it on one row at weight
            # zero so its parameters still get their (zero) gradients, as when it ran on every row
            q = preview({"h": p["h"][:1], "ctx": p["ctx"][:1]}, pv[:1])
            return tuple(tt.float() + 0.0 * qq.sum() for tt, qq in zip(t, q))
        # padding entries (index B) score a copy of the last position into an extra row B that is cut off
        B = pv.shape[0]
        g = pre.clamp(max=B - 1)
        q = preview({"h": p["h"].index_select(0, g), "ctx": p["ctx"].index_select(0, g)}, pv.index_select(0, g))
        return tuple(torch.cat([tt.float(), tt.new_zeros(1, tt.shape[1], dtype=torch.float32)])
                     .index_copy(0, pre, qq.float())[:B] for tt, qq in zip(t, q))

    def _policy_parts(self, b, p):
        return self._parts(self.policy, self.preview_head, b, p, b["sopt_cat"], b["sopt_num"], b["joint"],
                           b["preview_opt"], ROWS_OPT)

    def _pred_parts(self, b, p):
        return self._parts(self.pred_turn, self.pred_preview, b, p, b["o_sopt_cat"], b["o_sopt_num"], b["o_joint"],
                           b["o_preview_opt"], ROWS_O_OPT)

    @staticmethod
    def _mask(parts, mask):
        s1, s2, inter = parts
        return (s1 + s2 + inter).masked_fill(~mask, float("-inf"))

    def pair_parts(self, b):
        """(s1, s2, inter), each Float[B, N]; logits of legal options = s1 + s2 + inter."""
        i = self._inputs(b)
        if i is not None:
            return self._parts_in(self.policy, self.preview_head, i, self._trunk_in(i), "p").unbind(0)
        return self._policy_parts(b, self.trunk(b))

    def forward(self, b, predict: bool = True) -> NetOut5:
        if hasattr(b, "play"):                                # rschooser.chooser.Blocks: the same pass, in Rust
            return NetOut5(*b.play(self), None)
        i = self._inputs(b)
        if i is not None:
            return self._forward_in(i, predict)
        p = self.trunk(b)
        logits = self._mask(self._policy_parts(b, p), b["opt_mask"])
        value = torch.sigmoid(self.value_head(p["ctx"]).float().squeeze(-1))
        pred = None
        if predict and self.has_pred and "o_sopt_cat" in b:
            pred = self._mask(self._pred_parts(b, p), b["o_opt_mask"])
        return NetOut5(logits, value, pred)

    # ---- bookkeeping ----
    def shared_parameters(self) -> list[nn.Parameter]:
        """Embeddings + transformer: what the prediction loss and the policy and value losses all reach."""
        heads = tuple(f"{h}." for h in self._heads)
        return [p for n, p in self.named_parameters() if not n.startswith(heads)]

    def drop_prediction_head(self) -> "FullNet":
        """A copy without the prediction head (same weights otherwise); its pred_logits are always None."""
        bare = copy.deepcopy(self)
        del bare.pred_turn
        del bare.pred_preview
        bare.has_pred = False
        bare._heads = tuple(h for h in bare._heads if not h.startswith("pred"))
        return bare

    def param_count(self) -> int:
        return sum(p.numel() for p in self.parameters())


# ---------------------------------------------------------------------------------------------- construction
def _arch(arch: Optional[dict]) -> dict:
    a = dict(DEFAULT_ARCH)
    if arch:
        extra = set(arch) - ARCH_KEYS
        if extra:
            raise ArchError(f"arch keys {sorted(extra)} are not on the attempt menu (only width, layers, and skip_empty)")
        a.update({k: int(v) for k, v in arch.items()})
    return a


def arch_param_count(arch: Optional[dict] = None) -> int:
    a = _arch(arch)
    with torch.device("meta"):
        m = FullNet(width=a["width"], layers=a["layers"])
    return m.param_count()


def check_arch(arch: Optional[dict] = None) -> int:
    """The parameter count of the arch; ArchError unless it is within 4.5-5.5M [B6]."""
    n = arch_param_count(arch)
    lo, hi = PARAM_RANGE
    if not lo <= n <= hi:
        raise ArchError(f"model {_arch(arch)} has {n:,} parameters, outside the 4.5-5.5M range [B6]")
    return n


def make_model5(seed: int, arch: Optional[dict] = None, *, any_size: bool = False) -> FullNet:
    """Fresh random weights from the seed, on the CPU, the same in every process."""
    a = _arch(arch)
    if not any_size:
        check_arch(a)
    state = torch.random.get_rng_state()
    torch.manual_seed(int(seed))
    try:
        return FullNet(width=a["width"], layers=a["layers"])
    finally:
        torch.random.set_rng_state(state)


__all__ = ["FullNet", "NetOut5", "make_model5", "check_arch", "arch_param_count", "ArchError", "DEFAULT_ARCH",
           "PARAM_RANGE", "LOGIT_CAP", "soft_cap", "match_moves"]
