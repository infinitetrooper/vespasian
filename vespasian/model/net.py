"""ThinNet: the thin slice's model (Phase 2). The parts later phases keep are in their final form [A5, C6, C8, C9].

    trunk        embeddings of the 12 Pokémon tokens (with their moves pooled in) and the field token, then a
                 small pre-norm transformer over the 13 tokens. No position embedding: the model can't tell
                 list order, so shuffling team slots or move slots changes nothing (check 2.2e) [C6].
    policy       every joint option is scored by what it is [A5, C6]: each slot option gets a score s from
                 its actor token, its move's content, its target token or target code, Mega and the
                 position summary; the pair's score is s1 + s2 + a low-rank interaction of the two slot
                 options (pair_parts() returns the three parts; check 2.2d). Each distinct slot option is
                 scored once (EncodedBatch.sopt) and joint options pick their two parts by index (opt_ix),
                 which gives the same numbers as scoring every pair but at a fraction of the cost. Team
                 preview scores the 90 options from the 6 own tokens: two lead scores + two bring scores +
                 a lead interaction.
    value        one win chance in [0, 1] for the position (sigmoid) [C8].
    pred*        the opponent-action prediction head [C9]: the same scorer shape with its own weights, over
                 the opponent's options. It reads the trunk but nothing reads it, so it can't change the
                 action (check 2.9b). Its parameters all have "pred" in their names and are not in
                 shared_parameters().

forward(batch, predict=True) -> NetOut(logits Float[B, N] (-inf where illegal or padding), value Float[B],
pred_logits Float[B, P] or None). A row with no legal option at all is all -inf (sampling.full_probs gives it
zeros).

Bounded, full-precision scores (fix after the first 2.4 run, docs/verification/phase-2.md "2.4 run stopped
for a defect"). In every scorer (policy and prediction, turn and preview) the option embedding goes through
a LayerNorm (out_ln) before the score and interaction projections, and those projections, the selection of
the pair's parts and the interaction product run in fp32 even under fp16 autocast [B6: the trunk and the
scorers' MLPs stay fp16]. Each of the three parts is then soft-capped: cap(x) = LOGIT_CAP x tanh(x /
LOGIT_CAP), so |s1|, |s2|, |inter| < LOGIT_CAP and a logit is the exact sum of its three (capped) parts
(check 2.2d). Without this the scores grew without limit under Adam (prediction scores past 10^5 within 15
minutes; policy preview scores past 10^7 by 1.5 hours), overflowed fp16's 65,504 and turned the losses and
the gradient share into NaN.

The shared layers (shared_parameters(): embeddings + transformer) are what the gradient share of the
prediction loss is measured on (check 2.9d, reading "Phase 2 gradient share").
"""
from __future__ import annotations

import copy
import math
from typing import NamedTuple, Optional

import torch
import torch.nn.functional as F
from torch import nn

from vespasian.model.batch import (
    C_TOK, F_FIELD, F_MV, F_TOK, FIELD_CAT_SIZES, LAST_MOVE_COL, MV_CAT_SIZES, N_KINDS, N_MONS, N_MOVES,
    TCODE_SIZE, TOK_CAT_SIZES, EncodedBatch,
)

# ThinNet(width=DEFAULT_WIDTH) has 1.0-2.0M parameters (check 2.0b); attempt 1 uses this width (U3 records
# it in vespasian.selfplay.attempt.ATTEMPT_1). Width is on the attempt menu; layers, heads and rank are not.
DEFAULT_WIDTH = 128
LAYERS = 3
HEAD_DIM = 32
RANK = 16
# Soft cap on each part of a score (s1, s2, inter). A legal logit lies in (-3 x 30, 3 x 30), so two options'
# probabilities can still differ by a factor up to e^180: no limit on how sure the policy can be in practice,
# but every score fits fp16 and fp32 with room to spare.
LOGIT_CAP = 30.0


def soft_cap(x: torch.Tensor, cap: float = LOGIT_CAP) -> torch.Tensor:
    """cap x tanh(x / cap): about x for |x| much smaller than cap, never reaching +-cap; smooth everywhere."""
    return cap * torch.tanh(x / cap)


def _fp32(x: torch.Tensor):
    """(x as fp32, a context with autocast off on x's device): the scorers' output projections run in it."""
    return x.float(), torch.autocast(device_type=x.device.type, enabled=False)


class NetOut(NamedTuple):
    logits: torch.Tensor
    value: torch.Tensor
    pred_logits: Optional[torch.Tensor]


def _select(x: torch.Tensor, idx: torch.Tensor, valid: Optional[torch.Tensor] = None) -> torch.Tensor:
    """x [B, T, D], idx Long[B, ...] -> [B, ..., D]: row idx of x, or zeros where not valid (or idx < 0).
    Done as a one-hot batched matmul, not a gather: the copy is exact (1 x value + zeros), and its backward
    is a matmul too, where a gather's backward is a scatter-add that runs slowly on the Mac's GPU."""
    B, T, D = x.shape
    ok = idx >= 0 if valid is None else valid & (idx >= 0)
    hot = (idx.unsqueeze(-1) == torch.arange(T, device=idx.device)) & ok.unsqueeze(-1)
    n = math.prod(idx.shape[1:])
    return torch.bmm(hot.reshape(B, n, T).to(x.dtype), x).reshape(*idx.shape, D)


def _emb(table: nn.Embedding, idx: torch.Tensor) -> torch.Tensor:
    """Embedding lookup. Small tables (<= 64 rows) are read through a one-hot matmul: a plain lookup's
    backward is a scatter-add, which is slow on the Mac's GPU when many indices hit the same few rows."""
    n = table.num_embeddings
    if n > 64:
        return table(idx)
    hot = (idx.unsqueeze(-1) == torch.arange(n, device=idx.device)).to(table.weight.dtype)
    return hot @ table.weight


class Block(nn.Module):
    """Pre-norm transformer block (self-attention over the 13 tokens, then a 4x feed-forward)."""

    def __init__(self, width: int, heads: int):
        super().__init__()
        self.heads = heads
        self.ln1 = nn.LayerNorm(width)
        self.qkv = nn.Linear(width, 3 * width)
        self.proj = nn.Linear(width, width)
        self.ln2 = nn.LayerNorm(width)
        self.ff1 = nn.Linear(width, 4 * width)
        self.ff2 = nn.Linear(4 * width, width)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        B, T, D = x.shape
        q, k, v = self.qkv(self.ln1(x)).view(B, T, 3, self.heads, D // self.heads).permute(2, 0, 3, 1, 4)
        a = F.scaled_dot_product_attention(q, k, v)
        x = x + self.proj(a.transpose(1, 2).reshape(B, T, D))
        return x + self.ff2(F.gelu(self.ff1(self.ln2(x))))


class OptionScorer(nn.Module):
    """Scores joint options by what each slot option is. Input: the distinct slot options sopt [B, 2, S, K]
    and the joint options as index pairs ix [B, N, 2] (EncodedBatch.sopt / opt_ix). Returns (s1, s2, inter),
    each [B, N]: s1 is slot a's score, s2 slot b's, inter the low-rank interaction of the two."""

    def __init__(self, width: int, rank: int = RANK):
        super().__init__()
        D = width
        self.kind = nn.Embedding(N_KINDS, D)
        self.slot = nn.Embedding(2, D)
        self.tcode = nn.Embedding(TCODE_SIZE, D)
        self.mega = nn.Embedding(2, D)
        self.actor = nn.Linear(D, D, bias=False)
        self.move = nn.Linear(D, D, bias=False)
        self.other = nn.Linear(D, D, bias=False)
        self.ctx = nn.Linear(3 * D, D)
        self.ln = nn.LayerNorm(D)
        self.mlp1 = nn.Linear(D, D)
        self.mlp2 = nn.Linear(D, D)
        self.out_ln = nn.LayerNorm(D)   # bounds what the score and interaction projections see
        self.score = nn.Linear(D, 1)
        self.u = nn.Linear(D, rank, bias=False)
        self.v = nn.Linear(D, rank, bias=False)
        nn.init.normal_(self.u.weight, std=0.02)  # the interaction starts small
        nn.init.normal_(self.v.weight, std=0.02)
        self.rank = rank

    def embed(self, h, m, ctx, sopt):
        """Slot-option embeddings [B, 2, S, D]: each depends only on its own slot option and the position."""
        B = h.shape[0]
        ha, ho = self.actor(h), self.other(h)                     # project, then select (same result)
        mp = self.move(m).reshape(B, N_MONS * N_MOVES, -1)
        kind, actor, move, other, tcode, mega = sopt.unbind(-1)
        m_ok = (actor >= 0) & (move >= 0)
        e = (_emb(self.kind, kind) + _emb(self.tcode, tcode) + _emb(self.mega, mega)
             + _select(ha, actor)
             + _select(mp, actor * N_MOVES + move, m_ok)
             + _select(ho, other)
             + self.slot.weight.view(1, 2, 1, -1)
             + self.ctx(ctx).view(B, 1, 1, -1))
        return e + self.mlp2(F.gelu(self.mlp1(self.ln(e))))

    def forward(self, h, m, ctx, sopt, ix):
        e, no_autocast = _fp32(self.embed(h, m, ctx, sopt))       # [B, 2, S, D]
        with no_autocast:                                          # fp32 from here on, whatever the autocast
            e = self.out_ln(e)
            s = self.score(e)                                      # [B, 2, S, 1]
            a = torch.cat([s[:, 0], self.u(e[:, 0])], dim=-1)     # [B, S, 1 + r]
            b = torch.cat([s[:, 1], self.v(e[:, 1])], dim=-1)
            ga, gb = _select(a, ix[..., 0]), _select(b, ix[..., 1])   # [B, N, 1 + r]
            inter = (ga[..., 1:] * gb[..., 1:]).sum(-1) / self.rank ** 0.5
            return soft_cap(ga[..., 0]), soft_cap(gb[..., 0]), soft_cap(inter)


class PreviewScorer(nn.Module):
    """Scores the 90 preview options [B, N, 4] (lead, lead, back, back token indices) from the tokens."""

    def __init__(self, width: int, rank: int = RANK):
        super().__init__()
        D = width
        self.ctx = nn.Linear(3 * D, D)
        self.ln = nn.LayerNorm(D)
        self.mlp1 = nn.Linear(D, D)
        self.mlp2 = nn.Linear(D, D)
        self.out_ln = nn.LayerNorm(D)   # bounds what the score and interaction projections see
        self.lead = nn.Linear(D, 1)
        self.back = nn.Linear(D, 1)
        self.u = nn.Linear(D, rank, bias=False)
        self.v = nn.Linear(D, rank, bias=False)
        nn.init.normal_(self.u.weight, std=0.02)
        nn.init.normal_(self.v.weight, std=0.02)
        self.rank = rank

    def forward(self, h, ctx, pv):
        z = h + self.ctx(ctx).unsqueeze(1)
        z = z + self.mlp2(F.gelu(self.mlp1(self.ln(z))))          # [B, 13, D]
        z, no_autocast = _fp32(z)
        with no_autocast:                                          # fp32 from here on, whatever the autocast
            z = self.out_ln(z)
            per = torch.cat([self.lead(z), self.back(z), self.u(z), self.v(z)], dim=-1)  # [B, 13, 2 + 2r]
            g = _select(per, pv)                                   # [B, N, 4, 2 + 2r]
            r = self.rank
            s1 = g[:, :, 0, 0] + g[:, :, 1, 0]                     # the two leads
            s2 = g[:, :, 2, 1] + g[:, :, 3, 1]                     # the two brought to the back
            ua, va = g[:, :, 0, 2:2 + r], g[:, :, 0, 2 + r:]
            ub, vb = g[:, :, 1, 2:2 + r], g[:, :, 1, 2 + r:]
            inter = ((ua * vb).sum(-1) + (ub * va).sum(-1)) / (2 * r ** 0.5)
            return soft_cap(s1), soft_cap(s2), soft_cap(inter)


class ThinNet(nn.Module):
    def __init__(self, width: int = DEFAULT_WIDTH, layers: int = LAYERS, rank: int = RANK):
        super().__init__()
        if width <= 0 or width % HEAD_DIM:
            raise ValueError(f"width must be a positive multiple of {HEAD_DIM}, got {width}")
        D = width
        self.width = width
        # ---- shared layers: embeddings + transformer ----
        self.mv_emb = nn.ModuleList([nn.Embedding(s, D) for s in MV_CAT_SIZES])   # [0] = move id table
        self.mv_lin = nn.Linear(F_MV, D)
        self.tok_emb = nn.ModuleList([nn.Embedding(s, D) for c, s in enumerate(TOK_CAT_SIZES)
                                      if c != LAST_MOVE_COL])  # last move uses the move id table
        self.tok_lin = nn.Linear(F_TOK, D)
        self.mv_pool = nn.Linear(D, D)
        self.field_emb = nn.ModuleList([nn.Embedding(s, D) for s in FIELD_CAT_SIZES])
        self.field_lin = nn.Linear(F_FIELD, D)
        self.blocks = nn.ModuleList([Block(D, D // HEAD_DIM) for _ in range(layers)])
        self.norm = nn.LayerNorm(D)
        self._shared_names = ("mv_emb", "mv_lin", "tok_emb", "tok_lin", "mv_pool", "field_emb", "field_lin",
                              "blocks", "norm")
        # ---- heads ----
        self.policy = OptionScorer(D, rank)
        self.preview_head = PreviewScorer(D, rank)
        self.value_head = nn.Sequential(nn.Linear(3 * D, D), nn.GELU(), nn.Linear(D, 1))
        self.pred = OptionScorer(D, rank)            # opponent-action prediction [C9]
        self.pred_preview = PreviewScorer(D, rank)
        self.has_pred = True

    # ---- parts ----
    def trunk(self, b: EncodedBatch):
        """Token states h [B, 13, D], move content m [B, 12, 4, D], position summary ctx [B, 3D]."""
        mvc = b.mv_cat
        m = self.mv_lin(b.mv_num)
        for c, emb in enumerate(self.mv_emb):
            m = m + _emb(emb, mvc[..., c])
        mmask = b.mv_mask.unsqueeze(-1).to(m.dtype)
        m = m * mmask
        pooled = m.sum(2) / mmask.sum(2).clamp(min=1.0)           # order-free pooling of each mon's moves

        tc = b.tok_cat[:, :N_MONS]
        x = self.tok_lin(b.tok_num[:, :N_MONS]) + self.mv_pool(pooled) + self.mv_emb[0](tc[..., LAST_MOVE_COL])
        cols = [c for c in range(C_TOK) if c != LAST_MOVE_COL]
        for c, emb in zip(cols, self.tok_emb):
            x = x + _emb(emb, tc[..., c])
        f = self.field_lin(b.tok_num[:, N_MONS, :F_FIELD])
        for c, emb in enumerate(self.field_emb):
            f = f + _emb(emb, b.tok_cat[:, N_MONS, c])
        x = torch.cat([x, f.unsqueeze(1)], dim=1)
        for blk in self.blocks:
            x = blk(x)
        h = self.norm(x)
        ctx = torch.cat([h[:, :6].mean(1), h[:, 6:N_MONS].mean(1), h[:, N_MONS]], dim=-1)
        return h, m, ctx

    def _parts(self, scorer, pscorer, h, m, ctx, sopt, ix, pv, preview):
        t1, t2, ti = scorer(h, m, ctx, sopt, ix)
        p1, p2, pi = pscorer(h, ctx, pv)
        pre = preview.unsqueeze(-1)
        return (torch.where(pre, p1, t1).float(), torch.where(pre, p2, t2).float(),
                torch.where(pre, pi, ti).float())

    @staticmethod
    def _mask(parts, mask):
        s1, s2, inter = parts
        return (s1 + s2 + inter).masked_fill(~mask, float("-inf"))

    def _policy_parts(self, b, h, m, ctx):
        return self._parts(self.policy, self.preview_head, h, m, ctx, b.sopt, b.opt_ix, b.pv, b.preview)

    def _pred_parts(self, b, h, m, ctx):
        return self._parts(self.pred, self.pred_preview, h, m, ctx, b.osopt, b.oopt_ix, b.opv, b.preview)

    def pair_parts(self, b: EncodedBatch):
        """(s1, s2, inter), each Float[B, N]: logits of legal options = s1 + s2 + inter. On turn positions s1
        depends only on the slot-a option and s2 only on the slot-b option; on preview positions s1 is the
        two leads' scores, s2 the two back Pokémon's and inter the lead interaction."""
        h, m, ctx = self.trunk(b)
        return self._policy_parts(b, h, m, ctx)

    def forward(self, b: EncodedBatch, predict: bool = True) -> NetOut:
        h, m, ctx = self.trunk(b)
        logits = self._mask(self._policy_parts(b, h, m, ctx), b.opt_mask)
        value = torch.sigmoid(self.value_head(ctx).float().squeeze(-1))
        pred = None
        if predict and self.has_pred:
            pred = self._mask(self._pred_parts(b, h, m, ctx), b.oopt_mask)
        return NetOut(logits, value, pred)

    # ---- bookkeeping ----
    def shared_parameters(self) -> list[nn.Parameter]:
        """The shared layers (embeddings + transformer): what both the prediction loss and the policy and
        value losses reach."""
        return [p for name in self._shared_names for p in getattr(self, name).parameters()]

    def drop_prediction_head(self) -> "ThinNet":
        """A copy without the prediction head (same weights otherwise); its pred_logits are always None."""
        bare = copy.deepcopy(self)
        del bare.pred
        del bare.pred_preview
        bare.has_pred = False
        return bare

    def param_count(self) -> int:
        return sum(p.numel() for p in self.parameters())
