"""The answer key for FullNet's speed-ups: the forward code of vespasian/model5/net.py as it was before them (commit
84b4289, net.py last changed in 39b7f47), copied verbatim and run on the SAME module instances (same parameters).

    reference_forward(net, batch, predict=True) -> NetOut5     what FullNet.forward computed before the speed-ups
    reference_trunk(net, batch) -> dict                        what FullNet.trunk computed

tests/phase5/test_net5_speed.py compares FullNet's outputs, losses and gradients with these. Nothing outside the
tests imports this module.
"""
from __future__ import annotations

import math
from typing import Optional

import torch
import torch.nn.functional as F

from vespasian.model5.layout import N_TOKENS
from vespasian.model5.net import N_FACT_TOKENS, NetOut5, soft_cap


def _select(x: torch.Tensor, idx: torch.Tensor, valid: Optional[torch.Tensor] = None) -> torch.Tensor:
    B, T, D = x.shape
    ok = idx >= 0 if valid is None else valid & (idx >= 0)
    hot = (idx.unsqueeze(-1) == torch.arange(T, device=idx.device)) & ok.unsqueeze(-1)
    n = math.prod(idx.shape[1:])
    return torch.bmm(hot.reshape(B, n, T).to(x.dtype), x).reshape(*idx.shape, D)


def _ref(x: torch.Tensor, ref: torch.Tensor) -> torch.Tensor:
    return _select(x, ref - 1)


def _multihot(self, cat, num=None, extra=None):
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
    B, M = actor.shape
    a0 = (actor - 1).clamp(min=0).unsqueeze(-1).expand(B, M, mv_id.shape[-1])
    return (torch.gather(mv_mask, 1, a0) & (torch.gather(mv_id, 1, a0) == move.unsqueeze(-1))
            & (torch.gather(mv_vec, 1, a0) == mvec.unsqueeze(-1))
            & (actor > 0).unsqueeze(-1) & (move > 0).unsqueeze(-1))


def _mlp(m, x):
    return x + m.fc2(F.gelu(m.fc1(m.ln(x))))


def _block(blk, x):
    B, T, D = x.shape
    q, k, v = blk.qkv(blk.ln1(x)).view(B, T, 3, blk.heads, D // blk.heads).permute(2, 0, 3, 1, 4)
    a = torch.softmax((q @ k.transpose(-1, -2)) * blk.scale, dim=-1) @ v
    x = x + blk.proj(a.transpose(1, 2).reshape(B, T, D))
    return x + blk.ff2(F.gelu(blk.ff1(blk.ln2(x))))


def opt_embed(self, p: dict, cat: torch.Tensor, num: torch.Tensor) -> torch.Tensor:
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
    match = match_moves(actor, move, mvec, p["mv_id"], p["mv_vec"], p["mv_mask"])          # [B, M, 4]
    a_hot = (actor - 1).unsqueeze(-1) == ar                                              # [B, M, 12]
    hot = torch.cat([a_hot, (target - 1).unsqueeze(-1) == ar, (switch_in - 1).unsqueeze(-1) == ar,
                     (a_hot.unsqueeze(-1) & match.unsqueeze(-2)).reshape(B, M, T * 4)], dim=-1)
    with torch.autocast(device_type=dev.type, enabled=False):   # props in fp32 (fix 2026-12-21)
        pr = self.props(mv.float()).reshape(B, T * 4, -1)
    vals = torch.cat([self.actor(h), self.target(h), self.switch(h), pr], 1)
    rows = p["rows"]
    fhot = ((links.unsqueeze(-1) - 1) == torch.arange(rows.shape[1], device=dev)).any(-2)   # [B, M, Fr]
    slot = (torch.arange(M, device=dev) >= S).to(torch.long).view(1, M).expand(B, M)
    sl = [(slot == 0).unsqueeze(-1), (slot == 1).unsqueeze(-1)]
    e = (_multihot(self.small, flat, num.reshape(B, M, -1), sl)
         + torch.bmm(hot.to(vals.dtype), vals)
         + self.fact(torch.bmm(fhot.to(rows.dtype), rows))
         + F.embedding(move, p["move_table"]) * self.move_gain
         + self.desc(F.embedding(mvec, p["desc"]))
         + (p["ctx"] * self.ctx).unsqueeze(1))
    return _mlp(self.mlp, self.in_ln(e)).reshape(B, 2, S, -1)


def opt_forward(self, p: dict, cat, num, ix):
    e = opt_embed(self, p, cat, num).float()                         # [B, 2, S, D]
    with torch.autocast(device_type=e.device.type, enabled=False):
        e = self.out_ln(e)
        s = self.score(e)                                      # [B, 2, S, 1]
        a = torch.cat([s[:, 0], self.u(e[:, 0])], dim=-1)     # [B, S, 1 + r]
        b = torch.cat([s[:, 1], self.v(e[:, 1])], dim=-1)
        ga, gb = _select(a, ix[..., 0]), _select(b, ix[..., 1])   # [B, N, 1 + r]
        inter = (ga[..., 1:] * gb[..., 1:]).sum(-1) / self.rank ** 0.5
        return soft_cap(ga[..., 0]), soft_cap(gb[..., 0]), soft_cap(inter)


def preview_forward(self, p: dict, pv: torch.Tensor):
    z = _mlp(self.mlp, p["h"] + (p["ctx"] * self.ctx).unsqueeze(1)).float()      # [B, 12, D]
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


def _names(self, cat: torch.Tensor, key: str) -> torch.Tensor:
    idx = cat[..., getattr(self, f"{key}_cols")] + getattr(self, f"{key}_off")
    e = F.embedding(idx, self.names.weight)                    # [..., n, D]
    return (e * self.gain[getattr(self, f"{key}_gain")]).sum(-2)


def reference_trunk(self, b) -> dict:
    desc = self.desc_squeeze(self.desc_table)                  # [R + 1, k] (row 0: the bias, "none")
    mc = b["mon_cat"]
    B = mc.shape[0]
    dev = mc.device
    both = torch.cat([mc, b["hist_mon_cat"]], dim=-1)
    x = (_names(self, both, "mon")
         + torch.einsum("btck,ckd->btd", F.embedding(mc[..., self.mon_desc_cols], desc), self.mon_desc)
         + _multihot(self.mon_small, mc, b["mon_num"]) + _multihot(self.hmon_num, None, b["hist_mon_num"]))
    vc, cv = b["move_cat"], self._c["move_cat"]
    mv = (_names(self, vc, "move") + self.move_desc(F.embedding(vc[..., cv["move_vec"]], desc))
          + _multihot(self.mv_small, vc, b["move_num"]))
    mv = self.mv_out_ln(_mlp(self.mv_mlp, self.mv_ln(mv)))            # [B, 12, 4, D] (mv_out_ln: fix 2026-12-21)
    mmask = b["move_mask"]
    mw = mmask.unsqueeze(-1).to(mv.dtype)
    x = x + self.mv_pool((mv * mw).sum(2) / mw.sum(2).clamp(min=1.0))
    ac, ca = b["hist_act_cat"], self._c["hist_act_cat"]            # [B, 2, 4, 4]
    turn = _multihot(self.turn_small, b["hist_turn_cat"], b["hist_turn_num"])  # [B, 2, D]
    tr = torch.arange(2, device=dev).view(1, 2, 1, 1) == torch.arange(2, device=dev).view(1, 1, 1, 2)
    rr = torch.arange(4, device=dev).view(1, 1, 4, 1) == torch.arange(4, device=dev).view(1, 1, 1, 4)
    where = torch.cat([tr.expand(B, 2, 4, 2), rr.expand(B, 2, 4, 4)], dim=-1)
    act = _multihot(self.act_small, ac, b["hist_act_num"], [where]) + _names(self, ac, "act") + turn.unsqueeze(2)
    act = act.reshape(B, 8, -1)
    actor = ac[..., ca["act_actor"]].reshape(B, 8)
    a_hot = ((actor.unsqueeze(1) - 1) == torch.arange(N_TOKENS, device=dev).view(1, -1, 1))
    x = x + self.act_to_mon(torch.bmm(a_hot.to(act.dtype), act))   # [B, 12, D]
    x = self.mon_ln(x)
    f = (_multihot(self.field_small, b["field_cat"][:, 0], b["field_num"][:, 0])
         + _multihot(self.hfield_num, None, b["hist_field_num"]) + self.act_to_field(act.sum(1)))
    f = self.field_ln(f).unsqueeze(1)                               # [B, 1, D]
    fc, cf = b["fact_cat"], self._c["fact_cat"]
    ar = torch.arange(N_TOKENS, device=dev)
    at_hot = torch.cat([(fc[..., cf["attacker"]] - 1).unsqueeze(-1) == ar,
                        (fc[..., cf["target"]] - 1).unsqueeze(-1) == ar], dim=-1)      # [B, Fr, 24]
    who = torch.cat([self.fact_att(x), self.fact_tgt(x)], dim=1)                       # [B, 24, Df]
    rows = (_multihot(self.fact_small, fc, b["fact_num"])
            + F.embedding(fc[..., cf["move"]], self.fact_move(self._move_table()))
            + F.embedding(fc[..., cf["move_vec"]], self.fact_desc(desc))
            + torch.bmm(at_hot.to(who.dtype), who))
    rows = _mlp(self.fact_mlp, self.fact_ln(rows))                         # [B, Fr, Df]
    grp = fc[..., cf["group"]]
    theirs = fc[..., cf["attacker"]] > 6                              # an opponent's Pokémon attacks
    slot = torch.where((grp == self._group_active) & theirs, torch.full_like(grp, N_FACT_TOKENS - 1), grp - 1)
    f_hot = ((slot.unsqueeze(1) == torch.arange(N_FACT_TOKENS, device=dev).view(1, -1, 1))
             & b["fact_mask"].unsqueeze(1) & (grp > 0).unsqueeze(1))             # [B, 7, Fr]
    cnt = f_hot.sum(-1, keepdim=True).to(rows.dtype)
    pooled = torch.bmm(f_hot.to(rows.dtype), rows) / cnt.clamp(min=1.0)
    ft = self.ftok_ln(self.ftok_lin(pooled) + self.ftok_type + torch.log1p(cnt) * self.ftok_count)
    z = torch.cat([x, f, ft], dim=1)
    for blk in self.blocks:
        z = _block(blk, z)
    z = self.norm(z)
    h = z[:, :N_TOKENS]
    ctx = self.ctx_proj(torch.cat([h[:, :6].mean(1), h[:, 6:].mean(1), z[:, N_TOKENS],
                                   z[:, N_TOKENS + 1:].mean(1)], dim=-1))
    return {"h": h, "mv": mv, "mv_id": vc[..., cv["move"]], "mv_vec": vc[..., cv["move_vec"]], "mv_mask": mmask,
            "rows": rows, "ctx": ctx, "desc": desc, "move_table": self._move_table()}


def _choose(preview, t, p):
    pre = preview.unsqueeze(-1)
    return tuple(torch.where(pre, pp, tt).float() for tt, pp in zip(t, p))


def _mask(parts, mask):
    s1, s2, inter = parts
    return (s1 + s2 + inter).masked_fill(~mask, float("-inf"))


def reference_forward(net, b, predict: bool = True) -> NetOut5:
    p = reference_trunk(net, b)
    t = opt_forward(net.policy, p, b["sopt_cat"], b["sopt_num"], b["joint"])
    q = preview_forward(net.preview_head, p, b["preview_opt"])
    logits = _mask(_choose(b["preview"], t, q), b["opt_mask"])
    value = torch.sigmoid(net.value_head(p["ctx"]).float().squeeze(-1))
    pred = None
    if predict and net.has_pred and "o_sopt_cat" in b:
        t = opt_forward(net.pred_turn, p, b["o_sopt_cat"], b["o_sopt_num"], b["o_joint"])
        q = preview_forward(net.pred_preview, p, b["o_preview_opt"])
        pred = _mask(_choose(b["preview"], t, q), b["o_opt_mask"])
    return NetOut5(logits, value, pred)


__all__ = ["reference_forward", "reference_trunk"]
