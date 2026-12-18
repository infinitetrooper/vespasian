"""FullNet: the Phase 5 model (part A) [B6, A5, C5, C6, C7, C8, C9]. Reads a Batch5 (vespasian.model5.batch).

    make_model5(seed, arch=None, *, any_size=False) -> FullNet
        Fresh random weights from the seed, on the CPU, the same in every process (the global random state is left as
        it was). arch None = DEFAULT_ARCH. The attempt menu may change "width" and "layers" only, and the model must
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
scored once and joint options pick their parts by index. Bounded scores (Phase 2's fix): every scorer's output
step (LayerNorm, score and interaction projections, the pair selection, the interaction product) runs in fp32 under
fp16 autocast, and each part is soft-capped at 30.
"""
from __future__ import annotations

import copy
import math
from typing import NamedTuple, Optional

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

from vespasian.model5.layout import N_TOKENS

# ---------------------------------------------------------------------------------------------------- settings
# DEFAULT_ARCH: width 224 (7 heads of 32) at 4 layers: 5,014,343 parameters (check 5.1a; decisions.md, Phase 5 block).
DEFAULT_ARCH = {"width": 224, "layers": 4}
ARCH_KEYS = frozenset(DEFAULT_ARCH)     # the attempt menu may change these two only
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
    from vespasian import dictionary as dmod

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
def _select(x: torch.Tensor, idx: torch.Tensor, valid: Optional[torch.Tensor] = None) -> torch.Tensor:
    """x [B, T, D], idx Long[B, ...] -> [B, ..., D]: row idx of x, zeros where not valid (or idx < 0). A one-hot
    batched matmul: an exact copy, with a matmul backward (a gather's backward is a scatter-add, slow on MPS)."""
    B, T, D = x.shape
    ok = idx >= 0 if valid is None else valid & (idx >= 0)
    hot = (idx.unsqueeze(-1) == torch.arange(T, device=idx.device)) & ok.unsqueeze(-1)
    n = math.prod(idx.shape[1:])
    return torch.bmm(hot.reshape(B, n, T).to(x.dtype), x).reshape(*idx.shape, D)


def _ref(x: torch.Tensor, ref: torch.Tensor) -> torch.Tensor:
    """A token reference column (0 none, t + 1 = token t) -> rows of x [B, T, D] (zeros for none)."""
    return _select(x, ref - 1)


class MLP(nn.Module):
    """x + W2 gelu(W1 LN(x)) (a residual feed-forward step)."""

    def __init__(self, width: int, hidden: int):
        super().__init__()
        self.ln = nn.LayerNorm(width)
        self.fc1 = nn.Linear(width, hidden)
        self.fc2 = nn.Linear(hidden, width)

    def forward(self, x):
        return x + self.fc2(F.gelu(self.fc1(self.ln(x))))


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

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        B, T, D = x.shape
        q, k, v = self.qkv(self.ln1(x)).view(B, T, 3, self.heads, D // self.heads).permute(2, 0, 3, 1, 4)
        # attention written out (softmax(q k^T / sqrt(d)) v, the same maths as F.scaled_dot_product_attention):
        # on the Mac's GPU its backward took 17 ms per layer at B = 512 against 25 ms for the fused call
        a = torch.softmax((q @ k.transpose(-1, -2)) * self.scale, dim=-1) @ v
        x = x + self.proj(a.transpose(1, 2).reshape(B, T, D))
        return x + self.ff2(F.gelu(self.ff1(self.ln2(x))))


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
            parts.append((cat[..., c].unsqueeze(-1) == torch.arange(n, device=cat.device)).to(dt))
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

    def embed(self, p: dict, cat: torch.Tensor, num: torch.Tensor) -> torch.Tensor:
        """Slot-option embeddings [B, 2, S, D]: each depends only on its own slot option and the position."""
        c = self.c
        B, _, S, _ = cat.shape
        M = 2 * S
        T = N_TOKENS
        dev = cat.device
        h, mv = p["h"], p["mv"]
        flat = cat.reshape(B, M, -1)
        actor, move, mvec = flat[..., c["actor"]], flat[..., c["move"]], flat[..., c["move_vec"]]
        target, switch_in = flat[..., c["target"]], flat[..., c["switch_in"]]
        links = flat[..., [c["fact_link1"], c["fact_link2"]]]
        ar = torch.arange(T, device=dev)
        # the move's properties, matched in the actor's own move list by id and description row (both, so it holds
        # when names are hidden and every id reads 2)
        match = match_moves(actor, move, mvec, p["mv_id"], p["mv_vec"], p["mv_mask"])          # [B, M, 4]
        a_hot = (actor - 1).unsqueeze(-1) == ar                                              # [B, M, 12]
        hot = torch.cat([a_hot, (target - 1).unsqueeze(-1) == ar, (switch_in - 1).unsqueeze(-1) == ar,
                         (a_hot.unsqueeze(-1) & match.unsqueeze(-2)).reshape(B, M, T * 4)], dim=-1)
        vals = torch.cat([self.actor(h), self.target(h), self.switch(h), self.props(mv).reshape(B, T * 4, -1)], 1)
        rows = p["rows"]
        fhot = ((links.unsqueeze(-1) - 1) == torch.arange(rows.shape[1], device=dev)).any(-2)   # [B, M, Fr]
        slot = (torch.arange(M, device=dev) >= S).to(torch.long).view(1, M).expand(B, M)
        sl = [(slot == 0).unsqueeze(-1), (slot == 1).unsqueeze(-1)]
        e = (self.small(flat, num.reshape(B, M, -1), sl)
             + torch.bmm(hot.to(vals.dtype), vals)
             + self.fact(torch.bmm(fhot.to(rows.dtype), rows))
             + F.embedding(move, p["move_table"]) * self.move_gain
             + self.desc(F.embedding(mvec, p["desc"]))
             + (p["ctx"] * self.ctx).unsqueeze(1))
        return self.mlp(self.in_ln(e)).reshape(B, 2, S, -1)

    def forward(self, p: dict, cat, num, ix):
        e = self.embed(p, cat, num).float()                         # [B, 2, S, D]
        with torch.autocast(device_type=e.device.type, enabled=False):   # fp32 from here, whatever the autocast
            e = self.out_ln(e)
            s = self.score(e)                                      # [B, 2, S, 1]
            a = torch.cat([s[:, 0], self.u(e[:, 0])], dim=-1)     # [B, S, 1 + r]
            b = torch.cat([s[:, 1], self.v(e[:, 1])], dim=-1)
            ga, gb = _select(a, ix[..., 0]), _select(b, ix[..., 1])   # [B, N, 1 + r]
            inter = (ga[..., 1:] * gb[..., 1:]).sum(-1) / self.rank ** 0.5
            return soft_cap(ga[..., 0]), soft_cap(gb[..., 0]), soft_cap(inter)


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
        z = self.mlp(p["h"] + (p["ctx"] * self.ctx).unsqueeze(1)).float()      # [B, 12, D]
        with torch.autocast(device_type=z.device.type, enabled=False):
            z = self.out_ln(z)
            per = torch.cat([self.lead(z), self.back(z), self.u(z), self.v(z)], dim=-1)  # [B, 12, 2 + 2r]
            g = _ref(per, pv)                                       # [B, N, 4, 2 + 2r]
            r = self.rank
            s1 = g[:, :, 0, 0] + g[:, :, 1, 0]                      # the two leads
            s2 = g[:, :, 2, 1] + g[:, :, 3, 1]                      # the two brought to the back
            ua, va = g[:, :, 0, 2:2 + r], g[:, :, 0, 2 + r:]
            ub, vb = g[:, :, 1, 2:2 + r], g[:, :, 1, 2 + r:]
            inter = ((ua * vb).sum(-1) + (ub * va).sum(-1)) / (2 * r ** 0.5)
            return soft_cap(s1), soft_cap(s2), soft_cap(inter)


# ---------------------------------------------------------------------------------------------- the model
class FullNet(nn.Module):
    def __init__(self, width: int = DEFAULT_ARCH["width"], layers: int = DEFAULT_ARCH["layers"]):
        super().__init__()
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
        self._group_active = _schema()["vocabs"]["fact_group"].index("active")

    # ---- layout ----
    @staticmethod
    def token_layout() -> dict:
        return {"mons": N_TOKENS, "field": 1, "facts": N_FACT_TOKENS}

    # ---- trunk ----
    def trunk(self, b) -> dict:
        """The position: token states h [B, 12, D], move embeddings, fact row embeddings, position summary ctx."""
        desc = self.desc_squeeze(self.desc_table)                  # [R + 1, k] (row 0: the bias, "none")
        mc = b["mon_cat"]
        B = mc.shape[0]
        dev = mc.device
        # Pokémon: its names and types, the Mega form's, and its history's moves [C7] (one lookup), the description
        # vectors of its item, ability and Mega ability (one lookup), the small columns and the numbers
        both = torch.cat([mc, b["hist_mon_cat"]], dim=-1)
        x = (self._names(both, "mon")
             + torch.einsum("btck,ckd->btd", F.embedding(mc[..., self.mon_desc_cols], desc), self.mon_desc)
             + self.mon_small(mc, b["mon_num"]) + self.hmon_num(None, b["hist_mon_num"]))
        # moves: each through a small network, then an order-free average per Pokémon
        vc, cv = b["move_cat"], self._c["move_cat"]
        mv = (self._names(vc, "move") + self.move_desc(F.embedding(vc[..., cv["move_vec"]], desc))
              + self.mv_small(vc, b["move_num"]))
        mv = self.mv_mlp(self.mv_ln(mv))                            # [B, 12, 4, D]
        mmask = b["move_mask"]
        mw = mmask.unsqueeze(-1).to(mv.dtype)
        x = x + self.mv_pool((mv * mw).sum(2) / mw.sum(2).clamp(min=1.0))
        # the last two turns' actions: to the acting Pokémon's token and to the field token
        ac, ca = b["hist_act_cat"], self._c["hist_act_cat"]            # [B, 2, 4, 4]
        turn = self.turn_small(b["hist_turn_cat"], b["hist_turn_num"])  # [B, 2, D]
        tr = torch.arange(2, device=dev).view(1, 2, 1, 1) == torch.arange(2, device=dev).view(1, 1, 1, 2)
        rr = torch.arange(4, device=dev).view(1, 1, 4, 1) == torch.arange(4, device=dev).view(1, 1, 1, 4)
        where = torch.cat([tr.expand(B, 2, 4, 2), rr.expand(B, 2, 4, 4)], dim=-1)
        act = self.act_small(ac, b["hist_act_num"], [where]) + self._names(ac, "act") + turn.unsqueeze(2)
        act = act.reshape(B, 8, -1)
        actor = ac[..., ca["act_actor"]].reshape(B, 8)
        a_hot = ((actor.unsqueeze(1) - 1) == torch.arange(N_TOKENS, device=dev).view(1, -1, 1))
        x = x + self.act_to_mon(torch.bmm(a_hot.to(act.dtype), act))   # [B, 12, D]
        x = self.mon_ln(x)
        # field token
        f = (self.field_small(b["field_cat"][:, 0], b["field_num"][:, 0]) + self.hfield_num(None, b["hist_field_num"])
             + self.act_to_field(act.sum(1)))
        f = self.field_ln(f).unsqueeze(1)                               # [B, 1, D]
        # fact rows (width Df), then fact tokens by group
        fc, cf = b["fact_cat"], self._c["fact_cat"]
        ar = torch.arange(N_TOKENS, device=dev)
        at_hot = torch.cat([(fc[..., cf["attacker"]] - 1).unsqueeze(-1) == ar,
                            (fc[..., cf["target"]] - 1).unsqueeze(-1) == ar], dim=-1)      # [B, Fr, 24]
        who = torch.cat([self.fact_att(x), self.fact_tgt(x)], dim=1)                       # [B, 24, Df]
        rows = (self.fact_small(fc, b["fact_num"])
                + F.embedding(fc[..., cf["move"]], self.fact_move(self._move_table()))
                + F.embedding(fc[..., cf["move_vec"]], self.fact_desc(desc))
                + torch.bmm(at_hot.to(who.dtype), who))
        rows = self.fact_mlp(self.fact_ln(rows))                         # [B, Fr, Df]
        grp = fc[..., cf["group"]]
        theirs = fc[..., cf["attacker"]] > 6                              # an opponent's Pokémon attacks
        slot = torch.where((grp == self._group_active) & theirs, torch.full_like(grp, N_FACT_TOKENS - 1), grp - 1)
        f_hot = ((slot.unsqueeze(1) == torch.arange(N_FACT_TOKENS, device=dev).view(1, -1, 1))
                 & b["fact_mask"].unsqueeze(1) & (grp > 0).unsqueeze(1))             # [B, 7, Fr]
        cnt = f_hot.sum(-1, keepdim=True).to(rows.dtype)
        pooled = torch.bmm(f_hot.to(rows.dtype), rows) / cnt.clamp(min=1.0)
        ft = self.ftok_ln(self.ftok_lin(pooled) + self.ftok_type + torch.log1p(cnt) * self.ftok_count)
        # transformer over 12 + 1 + 7 tokens
        z = torch.cat([x, f, ft], dim=1)
        for blk in self.blocks:
            z = blk(z)
        z = self.norm(z)
        h = z[:, :N_TOKENS]
        ctx = self.ctx_proj(torch.cat([h[:, :6].mean(1), h[:, 6:].mean(1), z[:, N_TOKENS],
                                       z[:, N_TOKENS + 1:].mean(1)], dim=-1))
        return {"h": h, "mv": mv, "mv_id": vc[..., cv["move"]], "mv_vec": vc[..., cv["move_vec"]], "mv_mask": mmask,
                "rows": rows, "ctx": ctx, "desc": desc, "move_table": self._move_table()}

    def _names(self, cat: torch.Tensor, key: str) -> torch.Tensor:
        """Sum over the named columns (MON_NAMES / MOVE_NAMES / ACT_NAMES) of name embedding x that column's gain."""
        idx = cat[..., getattr(self, f"{key}_cols")] + getattr(self, f"{key}_off")
        e = F.embedding(idx, self.names.weight)                    # [..., n, D]
        return (e * self.gain[getattr(self, f"{key}_gain")]).sum(-2)

    def _move_table(self) -> torch.Tensor:
        o = self.offsets["moves"]
        return self.names.weight[o:o + _dictionary().capacity("moves")]

    # ---- heads ----
    @staticmethod
    def _choose(preview, t, p):
        pre = preview.unsqueeze(-1)
        return tuple(torch.where(pre, pp, tt).float() for tt, pp in zip(t, p))

    def _policy_parts(self, b, p):
        t = self.policy(p, b["sopt_cat"], b["sopt_num"], b["joint"])
        q = self.preview_head(p, b["preview_opt"])
        return self._choose(b["preview"], t, q)

    def _pred_parts(self, b, p):
        t = self.pred_turn(p, b["o_sopt_cat"], b["o_sopt_num"], b["o_joint"])
        q = self.pred_preview(p, b["o_preview_opt"])
        return self._choose(b["preview"], t, q)

    @staticmethod
    def _mask(parts, mask):
        s1, s2, inter = parts
        return (s1 + s2 + inter).masked_fill(~mask, float("-inf"))

    def pair_parts(self, b):
        """(s1, s2, inter), each Float[B, N]; logits of legal options = s1 + s2 + inter."""
        return self._policy_parts(b, self.trunk(b))

    def forward(self, b, predict: bool = True) -> NetOut5:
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
            raise ArchError(f"arch keys {sorted(extra)} are not on the attempt menu (only width and layers)")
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
