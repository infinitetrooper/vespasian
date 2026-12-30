"""What FullNet reads from a batch, worked out apart from the weights (net.MERGE_INPUTS, ppo5.INPUTS_ONCE; decisions.md
"Model inputs worked out once").

Nearly half of a forward pass's operations used to depend on no weight: one-hot rows, scaled numbers, index arithmetic. On
the Mac's GPU each is a job of its own. Here they are few, and a rollout's are done once, before its first training step:

    make_inputs(b, device=None, skip_empty=False) -> Inputs     one batch's (on b's device, for a pass on `device`, default the same). The model
                                              calls it itself on a plain Batch5. Called on the CPU before the batch goes to a
                                              GPU, it leaves that GPU none of this work: the move chooser does (selfplay.actor,
                                              cpu_inputs).
    one_copy(d, device) -> (same mapping, copies)     d's tensors on a GPU by one copy per number type, waiting for none
    RolloutInputs(batch, perms, minibatch, device)     a whole rollout's, for the minibatches perms names:
        .minibatch(i, idx) -> Inputs          the i-th one's (idx: its rows, on the device): only reads by index
    InputsAhead(batch, perm, minibatch, each, device)     the same for one pass, `each` minibatches at a time: the GPU works on
        the first ones while the CPU makes the next

Both give the model the same tensors: every number in them is a copy, a 0 or 1, a count, or one product, so it does not matter
where or in what company it is worked out. (log1p of the counts is left to the pass: its last bit might.)

Inputs, a dict (B positions, U move rows, Pf fact rows, P options, T = 12 tokens, S options per slot):
    mon_names [B * T, 14], act_names [B * 8, 1], mv_names [U, 2]     rows of FullNet._name_table to add up, each counted from
                               the first of its token type's gains (GAIN_KEYS lists the Pokémon's, then the moves', the actions')
    mon_desc, mon_in, hmon_in, turn_in, act_in, act_to, field_in, hfield_in, mv_w, mv_n     the tokens' inputs
    mv_in, mv_vec, mv_inv      the move rows' inputs and which row each of the B * 48 moves is (None: its own)
    f_in, f_move, f_vec, f_who [2 * Pf], f_key, f_cnt, f_cnt1      the fact rows' inputs, places read, fact token, counts
    mon_off, mv_off    where each summing lookup's rows start in the flat lists (one batch's inputs only)
    no_pre             True: known on the CPU that no position is a team preview (one batch's inputs only)
    pre, and per head (HEADS) h_at (table place; the padding's is B * 2S), h_in, h_move, h_vec, h_of (position), h_b (slot b),
    h_tok [3 * P], h_mv [P] or [P, 4], h_f1, h_f2, h_ix [2, B, N], h_no (not an option), h_pv
Places are counted with a zero row in front, so "none" is a plain 0 and needs no masking: row 0 of each position's tokens
(1 + 12 per projection) and moves (1 + 48), row 0 of all fact rows.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import torch

from vespasian.model5 import net as N
from vespasian.model5.layout import N_TOKENS as T

K = N.N_FACT_TOKENS
MOVES = 4
MV = 1 + T * MOVES                      # move places per position: "none", then its 48 moves
HEADS = (("p", "", N.ROWS_OPT), ("o", "o_", N.ROWS_O_OPT))      # (key prefix, batch key prefix, index list's batch key)
_CODE = 1 << 20                         # move id x this + description row: one number per move (both are far smaller)


class Inputs(dict):
    """See the module's text. Knows its batch size as "B"; .to(device) copies its tensors."""

    def to(self, device, non_blocking: bool = False) -> "Inputs":
        return Inputs({k: v.to(device, non_blocking=non_blocking) if torch.is_tensor(v) else v for k, v in self.items()})


_ALIGN = 256                            # bytes: where each window starts, more than any Metal buffer offset asks for


def one_copy(d, device) -> tuple:
    """(d's tensors on `device` in a mapping of d's type, how many copies that took). In torch 2.15 every plain
    .to("mps") ends the GPU's current work package and waits until the GPU is done with it, behind whatever the learner has
    queued there: some 40 waits per batch. Here all tensors of one type are laid side by side in a new CPU tensor, that goes
    over in one copy nobody waits for (torch holds its memory until the GPU has read it, and nothing writes into it; what is
    queued later runs later), and each tensor is a window on it. Values, types and shapes are d's own."""
    dev = torch.device(device)
    groups: dict = {}
    for k, v in d.items():
        if torch.is_tensor(v):
            groups.setdefault(v.dtype, []).append((k, v))
    out = {k: v for k, v in d.items()}
    for dtype, items in groups.items():
        step = max(1, _ALIGN // items[0][1].element_size())
        at, n = [], 0
        for _, v in items:
            at.append(n)
            n += -(-v.numel() // step) * step
        flat = torch.zeros(max(n, 1), dtype=dtype)
        for (_, v), a in zip(items, at):
            flat[a:a + v.numel()].view(v.shape).copy_(v)
        there = flat.to(dev, non_blocking=True)
        for (k, v), a in zip(items, at):
            out[k] = there[a:a + v.numel()].view(v.shape)
    return type(d)(out), len(groups)


# ---------------------------------------------------------------------------------------------- constants of the schema
def _long(name, dev, values) -> torch.Tensor:
    return N._const(("inputs", name), dev, lambda d: torch.tensor(values(), dtype=torch.long, device=d))


# (what net.MultiHot reads: tensor, its small-vocabulary columns, the numbers' tensor)
_HOT = {"mon": ("mon_cat", ("status", "state", "seen", "active_pos", "side"), "mon_num"),
        "move": ("move_cat", ("category", "target"), "move_num"), "hmon": (None, (), "hist_mon_num"),
        "act": ("hist_act_cat", ("act_kind", "act_target"), "hist_act_num"),
        "turn": ("hist_turn_cat", ("hist_first",), "hist_turn_num"),
        "field": ("field_cat", ("weather", "terrain", "rules", "regulation", "mechanic"), "field_num"),
        "hfield": (None, (), "hist_field_num"),
        "fact": ("fact_cat", ("group", "target_status", "whatif", "whatif_pos", "kind"), "fact_num"),
        "opt": ("sopt_cat", ("kind", "target_code"), "sopt_num")}


def _hot_map(key: str, which: int) -> list:
    """For each one-hot place of `key`: 0 = the column it looks at, 1 = the value it stands for."""
    tensor, names, _ = _HOT[key]
    cols = N._cols(tensor)
    return [(cols[n], v)[which] for n in names for v in range(N._vocab_size(tensor, n))]


def _hot(key: str, cat: Optional[torch.Tensor], num: torch.Tensor, extra: tuple = ()) -> torch.Tensor:
    """net.MultiHot's input row: [one-hot of each column | numbers x scale | extra], fp32, in one comparison."""
    dev = num.device
    scaled = num.float() * N._const(("inputs", "scale", key), dev, lambda d: N._num_scale(_HOT[key][2]).to(d))
    if cat is None:
        return scaled
    hot = cat.index_select(-1, _long(("col", key), dev, lambda: _hot_map(key, 0))) == _long(
        ("val", key), dev, lambda: _hot_map(key, 1))
    return torch.cat([hot.float(), scaled, *extra], dim=-1)


_NAMES = {"mon": ("mon_cat", N.MON_NAMES), "move": ("move_cat", N.MOVE_NAMES), "act": ("hist_act_cat", N.ACT_NAMES)}


def _name_cols(key: str) -> list:
    t, spec = _NAMES[key]
    return [N._cols(t)[c] if h is None else len(N._cols(t)) + N._cols(h)[c] for c, _, _, h in spec]


def _name_adds(key: str) -> list:
    """What turns a column's value into its row of this type's part of FullNet._name_table: the vocabulary's offset + gain x
    all rows."""
    gains = [N.GAIN_KEYS.index(g) for _, _, g, _ in _NAMES[key][1]]
    off, n = {}, 0
    for v in N.NAME_VOCABS:
        off[v] = n
        n += N._dictionary().capacity(v)
    return [off[v] + (g - min(gains)) * n for g, (_, v, _, _) in zip(gains, _NAMES[key][1])]


def _name_rows(key: str, cat: torch.Tensor) -> torch.Tensor:
    dev = cat.device
    return (cat.index_select(-1, _long(("names", key), dev, lambda: _name_cols(key)))
            + _long(("adds", key), dev, lambda: _name_adds(key)))


def _token_places(tokens: torch.Tensor, name: str) -> torch.Tensor:
    """tokens Long[..., C] (0 none, 1..12) read through C projections laid side by side behind one zero row ->
    their places 0..12C."""
    C = tokens.shape[-1]
    dev = tokens.device
    # (a token past 12 names nothing, as before)
    table = _long(("places", name), dev, lambda: [0 if not 1 <= t <= T else 1 + c * T + t - 1 for c in range(C)
                                                  for t in range(T + 2)])
    row = _long(("rows", name), dev, lambda: [c * (T + 2) for c in range(C)])
    return table[tokens.clamp(0, T + 1) + row]


# ---------------------------------------------------------------------------------------------- parts, row by row
def position_inputs(b) -> dict:
    """The inputs with one entry per position (batch dimension first)."""
    mc, ac = b["mon_cat"], b["hist_act_cat"]
    B, dev = mc.shape[0], mc.device
    act_actor = N._cols("hist_act_cat")["act_actor"]
    where = N._const("action places fp32", dev, lambda d: N._action_places(d).float()).expand(B, 2, 4, 6)
    w = b["move_mask"].unsqueeze(-1).float()
    return {"mon_names": _name_rows("mon", torch.cat([mc, b["hist_mon_cat"]], dim=-1)).reshape(B * T, -1),
            "act_names": _name_rows("act", ac).reshape(B * 8, 1),
            "mon_desc": mc.index_select(-1, _long("mon desc", dev, lambda: [N._cols("mon_cat")[c] for c in N.MON_DESC])),
            "mon_in": _hot("mon", mc, b["mon_num"]), "hmon_in": _hot("hmon", None, b["hist_mon_num"]),
            "turn_in": _hot("turn", b["hist_turn_cat"], b["hist_turn_num"]),
            "act_in": _hot("act", ac, b["hist_act_num"], (where,)),
            "act_to": (ac[..., act_actor].reshape(B, 1, 8)
                       == _long("tokens", dev, lambda: range(1, T + 1)).view(1, T, 1)).float(),
            "field_in": _hot("field", b["field_cat"][:, 0], b["field_num"][:, 0]),
            "hfield_in": _hot("hfield", None, b["hist_field_num"]), "mv_w": w, "mv_n": w.sum(2).clamp(min=1.0)}


def move_inputs(cat: torch.Tensor, num: torch.Tensor) -> dict:
    """Move rows [U, C], [U, C'] -> their name rows and inputs."""
    return {"mv_names": _name_rows("move", cat), "mv_vec": cat[:, N._cols("move_cat")["move_vec"]],
            "mv_in": _hot("move", cat, num)}


def fact_inputs(cat: torch.Tensor, num: torch.Tensor) -> dict:
    """Fact rows [Pf, C], [Pf, C'] -> their inputs; "who" [2, Pf]: the attacker's and the target's place (0..24)."""
    c = N._cols("fact_cat")
    who = _token_places(cat[:, c["attacker"]:c["target"] + 1], "fact") if c["target"] == c["attacker"] + 1 else \
        _token_places(cat[:, [c["attacker"], c["target"]]], "fact")
    return {"f_in": _hot("fact", cat, num), "f_move": cat[:, c["move"]], "f_vec": cat[:, c["move_vec"]], "who": who.t()}


def _move_codes(b) -> torch.Tensor:
    """Long[B, 13, 4]: one number for each token's moves (its id and description row; -1 none), token 0 without any."""
    c, vc = N._cols("move_cat"), b["move_cat"]
    code = torch.where(b["move_mask"], vc[..., c["move"]] * _CODE + vc[..., c["move_vec"]], -1)
    return torch.cat([N._const("no moves", vc.device, lambda d: torch.full((1, 1, MOVES), -1, device=d))
                      .expand(code.shape[0], 1, MOVES), code], dim=1)


def option_inputs(cat: torch.Tensor, num: torch.Tensor, slot_b: torch.Tensor, of: torch.Tensor, codes: torch.Tensor,
                  Fr: int) -> dict:
    """Slot options given as rows [P, C], [P, C'] (slot_b Bool[P], of Long[P]: the position each belongs to) -> their
    inputs; "tok" [3, P]: the actor's, target's and switch-in's place (0..36); "mv4" [P, 4]: the matched moves' places
    (0..48; net.match_moves' rule); "l1", "l2": the fact rows named (0 none; a row named twice counts once)."""
    c = N._cols("sopt_cat")
    actor, move, vec = cat[:, c["actor"]], cat[:, c["move"]], cat[:, c["move_vec"]]
    sb = slot_b.float().unsqueeze(-1)
    known = torch.where(actor <= T, actor, 0)
    match = (codes.reshape(-1, MOVES).index_select(0, of * (T + 1) + known) == (move * _CODE + vec).unsqueeze(-1)
             ) & (move > 0).unsqueeze(-1)
    places = known.unsqueeze(-1) * MOVES + _long("move places", cat.device, lambda: range(1 - MOVES, 1))
    links = cat[:, [c["fact_link1"], c["fact_link2"]]]
    l1, l2 = (links * (links <= Fr)).unbind(-1)
    return {"in": _hot("opt", cat, num, (1.0 - sb, sb)), "move": move, "vec": vec, "b": slot_b,
            "tok": _token_places(cat.index_select(1, _long("opt tokens", cat.device, lambda: [
                c["actor"], c["target"], c["switch_in"]])), "opt").t(),
            "mv4": places * match, "l1": l1, "l2": l2 * (l2 != cat[:, c["fact_link1"]])}


def _one(mv4: torch.Tensor) -> torch.Tensor:
    """The matched move's place when each option matches at most one (net.PROPS_SINGLE)."""
    return mv4.sum(-1)


# ---------------------------------------------------------------------------------------------- one batch
def _token_lists(live: torch.Tensor, size) -> dict:
    """What a pass over the live tokens alone reads (net.live_tokens: live Bool[B, 20]). tok_at Long[size]: the live tokens' places
    among all B * 20, position by position, then copies of place 0 that nothing reads; tok_seg Long[B, 2]: where each position's
    begin in it, and how many; tok_back Long[B * 20]: each token's place in it, from 1 (0: left out)."""
    n, count = live.numel(), live.sum(1)
    back = live.reshape(-1).cumsum(0) * live.reshape(-1)
    at = torch.zeros(n + 1, dtype=torch.long, device=live.device).index_copy_(0, back, torch.arange(n, device=live.device))
    at[0] = 0
    at = at[1:]
    if size > n:                                                                # (a padded size may pass the end)
        at = torch.cat([at, at.new_zeros(size - n)])
    return {"tok_at": at[:size], "tok_seg": torch.stack([count.cumsum(0) - count, count], dim=1), "tok_back": back}


def make_inputs(b, device=None, skip_empty: bool = False) -> Inputs:
    """The inputs of one batch, for a forward pass on `device` (default: the batch's): which rows are computed and padded
    is decided for it exactly as the model did (net.packs, merges_moves, pads; index lists the batch carries are used).
    skip_empty: also what a model with that setting reads."""
    here = b["mon_cat"].device
    dev = here if device is None else torch.device(device)
    B = b["mon_cat"].shape[0]
    looks = N._checks_itself(here) or (device is not None and here.type == "cpu")     # reading a value here stops no GPU
    pack = N.packs(dev, B) or N.ROWS_FACT in b
    pad = N.pads(dev)
    out = Inputs(B=B, pack=pack)
    out.update(position_inputs(b))
    # move rows: each distinct one once
    vc, vn = b["move_cat"], b["move_num"]
    R = B * T * MOVES
    vc, vn = vc.reshape(R, vc.shape[-1]), vn.reshape(R, vn.shape[-1])
    rows_of = N.move_rows(b, find=N.merges_moves(dev, B))
    out["mv_inv"] = None
    if rows_of is not None:
        first = N.pad_index(rows_of[0], R, pad).clamp(max=R - 1)
        vc, vn, out["mv_inv"] = vc.index_select(0, first), vn.index_select(0, first), rows_of[1]
    out.update(move_inputs(vc, vn))
    for k in ("mon", "mv"):                      # (what embedding_bag would make on the pass's device)
        n = out[f"{k}_names"]
        out[f"{k}_off"] = torch.arange(0, n.numel(), n.shape[1], device=here)
    # fact rows
    fc, fn = b["fact_cat"], b["fact_num"]
    Fr = fc.shape[1]
    nf = B * Fr
    slot, pool_ok = N.fact_slots(fc, b["fact_mask"])
    fidx = b[N.ROWS_FACT] if N.ROWS_FACT in b else N._which(N.fact_need(b, pool_ok), pack, pad)
    key = torch.where(pool_ok, slot + torch.arange(B, device=here).unsqueeze(1) * K, B * K).reshape(-1)
    fg = fidx
    if pack:
        fg = fidx.clamp(max=max(nf - 1, 0))
        fc, fn = fc.reshape(nf, fc.shape[-1]).index_select(0, fg), fn.reshape(nf, fn.shape[-1]).index_select(0, fg)
        key = torch.where(fidx < nf, key.index_select(0, fg), B * K)
        place = torch.zeros(nf + 2, dtype=torch.long, device=here).index_copy_(         # (0: none; the padding's is cut off)
            0, fidx + 1, torch.arange(1, fidx.shape[0] + 1, device=here))
    else:
        fc, fn, place = fc.reshape(nf, fc.shape[-1]), fn.reshape(nf, fn.shape[-1]), None
    fact = fact_inputs(fc, fn)
    fb = torch.div(fg, Fr, rounding_mode="floor") if Fr else fg
    out["f_who"] = (fact.pop("who") + fb * (1 + 2 * T)).reshape(-1)
    out.update(fact, f_key=key)
    cnt = torch.bincount(key, minlength=B * K + 1) if here.type == "cpu" else torch.zeros(B * K + 1, device=here).index_add_(
        0, key, torch.ones(key.shape[0], device=here))
    out["f_cnt"] = cnt[:B * K].view(B, K, 1).float()
    out["f_cnt1"] = out["f_cnt"].clamp(min=1.0)
    if skip_empty:
        live = N.live_tokens(b["mon_cat"], out["f_cnt"])
        size = int(live.sum()) if pack else live.numel()
        out.update(_token_lists(live, N.pad_size(size, live.numel()) if pack and pad else size))
    # the heads
    codes = _move_codes(b)
    pre = None
    if pack:
        pre = b[N.ROWS_PRE] if N.ROWS_PRE in b else N._which(b["preview"], True, pad)
    out["pre"] = b["preview"] if pre is None else pre
    out["no_pre"] = looks and not bool(b["preview"].any())
    for h, o, listed in HEADS:
        if f"{o}sopt_cat" not in b:
            continue
        cat, num, ix = b[f"{o}sopt_cat"], b[f"{o}sopt_num"], b[f"{o}joint"]
        S = cat.shape[2]
        M, n = 2 * S, B * 2 * S
        at = b.get(listed) if pack else None
        if at is None:
            at = N._which(N.option_used(ix, S), True, pad) if pack else torch.arange(n, device=here)
        g = at.clamp(max=n - 1) if pack else at
        cat, num = cat.reshape(n, cat.shape[-1]), num.reshape(n, num.shape[-1])
        if pack:
            cat, num = cat.index_select(0, g), num.index_select(0, g)
        of = torch.div(g, M, rounding_mode="floor")
        q = option_inputs(cat, num, g - of * M >= S, of, codes, Fr)
        mv4 = q["mv4"]
        one = N.PROPS_SINGLE and (bool(b.get(N.PROPS_ONE, False))
                                  or (looks and not bool(((mv4 > 0).sum(-1) > 1).any())))
        links = {}
        for f in ("l1", "l2"):
            l = q[f]
            at_row = (of * Fr + l) * (l > 0)
            links[f] = at_row if place is None else place.index_select(0, at_row)
        out.update({f"{h}_at": at, f"{h}_in": q["in"], f"{h}_move": q["move"], f"{h}_vec": q["vec"], f"{h}_of": of,
                    f"{h}_b": q["b"].unsqueeze(-1), f"{h}_tok": (q["tok"] + of * (1 + 3 * T)).reshape(-1),
                    f"{h}_mv": (_one(mv4) + of * MV) if one else mv4 + (of * MV).unsqueeze(-1),
                    f"{h}_f1": links["l1"], f"{h}_f2": links["l2"], f"{h}_ix": ix.permute(2, 0, 1), f"{h}_S": S,
                    f"{h}_no": ~b[f"{o}opt_mask"]})
        pv = b[f"{o}preview_opt"]
        out[f"{h}_pv"] = _preview_rows(pv, pre)
    return out


def _preview_rows(pv: torch.Tensor, pre: Optional[torch.Tensor]) -> torch.Tensor:
    """The preview options the preview scorer reads: every position's (pre None), the listed ones' (padding: the last
    position's), or, with none listed, the first position's."""
    if pre is None:
        return pv
    return pv[:1] if pre.shape[0] == 0 else pv.index_select(0, pre.clamp(max=pv.shape[0] - 1))


# ---------------------------------------------------------------------------------------------- a whole rollout
_CHUNK = 1024                          # positions worked on at a time (the sources are int64: the workspace stays small)
_POS = ("mon_in", "hmon_in", "turn_in", "act_in", "act_to", "field_in", "hfield_in", "mv_w", "mv_n", "f_cnt", "f_cnt1")


def _chunks(n: int, f, size: int) -> dict:
    """f(slice) for `size` rows at a time -> each of its tensors over all n rows."""
    out: dict = {}
    for i in range(0, n, size):
        for k, v in f(slice(i, i + size)).items():
            if k not in out:
                out[k] = v.new_empty(n * (v.shape[0] // min(size, n - i)), *v.shape[1:])
            m = v.shape[0] // min(size, n - i)
            out[k][i * m:i * m + v.shape[0]] = v
    return out


def _ranges(start: np.ndarray, count: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The numbers start[i] .. start[i] + count[i] - 1 of every i, one after the other; the i of each; where each i begins."""
    begin = np.cumsum(count) - count
    of = np.repeat(np.arange(len(count)), count)
    return np.repeat(start - begin, count) + np.arange(len(of)), of, begin


def _filled(x: np.ndarray, size: int, value: int) -> np.ndarray:
    if len(x) == size:
        return x
    out = np.full(size, value, dtype=np.int64)
    out[:len(x)] = x
    return out


class RolloutInputs:
    """batch: the rollout's on the CPU; perms Long[passes, n] on the CPU. The tables (one row per position, distinct move,
    fact row read, option used) go to the device once, and so do, in one copy, the index lists of every minibatch."""

    def __init__(self, batch, perms: torch.Tensor, minibatch: int, device, send: bool = True, skip_empty: bool = False):
        dev = self.dev = torch.device(device)
        self.batch_keys = [h for h in HEADS if f"{h[1]}sopt_cat" in batch]
        n, Fr = len(batch), batch["fact_cat"].shape[1]
        self.Fr, self.pad = Fr, N.pads(dev)
        # ---- the tables ----
        slot, pool_ok = N.fact_slots(batch["fact_cat"], batch["fact_mask"])
        need = N.fact_need(batch, pool_ok)

        def positions(s):
            d = position_inputs({k: batch[k][s] for k in ("mon_cat", "hist_mon_cat", "hist_act_cat", "mon_num",
                                                          "hist_mon_num", "hist_act_num", "hist_turn_cat", "hist_turn_num",
                                                          "field_cat", "field_num", "hist_field_num", "move_mask")})
            of = torch.where(pool_ok[s], slot[s], K)
            d["f_cnt"] = torch.zeros(of.shape[0], K + 1).scatter_add_(1, of, torch.ones(of.shape))[:, :K].unsqueeze(-1)
            d["f_cnt1"] = d["f_cnt"].clamp(min=1.0)
            return d

        pos = _chunks(n, positions, _CHUNK)
        table = {k: pos[k] for k in _POS}
        self._live = N.live_tokens(batch["mon_cat"], pos["f_cnt"]) if skip_empty else None
        self._mon_names = pos["mon_names"].reshape(n, -1).numpy()
        self._act_names, self._mon_desc = pos["act_names"].reshape(n, -1).numpy(), pos["mon_desc"].numpy()
        # move rows
        ids, count = N.move_row_ids(batch["move_cat"], batch["move_num"])
        flat = ids.reshape(-1)
        at = np.empty(count, dtype=np.int64)
        at[flat[::-1]] = np.arange(len(flat) - 1, -1, -1)
        at = torch.from_numpy(at)
        mv = move_inputs(batch["move_cat"].flatten(0, 2)[at], batch["move_num"].flatten(0, 2)[at])
        self._ids, self._count = ids, count
        self._mv_names, self._mv_vec = mv["mv_names"].numpy(), mv["mv_vec"].numpy()
        table["mv_in"] = mv["mv_in"]
        # fact rows something reads, and a last one of zeros for the padding
        rows = need.reshape(-1).nonzero().squeeze(1)
        fc, fn = batch["fact_cat"].flatten(0, 1), batch["fact_num"].flatten(0, 1)

        def facts(s):
            r = rows[s]
            cat, num = (torch.cat([x.index_select(0, r), x.new_zeros(int(s.stop > len(rows)), x.shape[1])]) for x in (fc, fn))
            d = fact_inputs(cat, num)
            return {**d, "who": d["who"].t()}

        fact = _chunks(len(rows) + 1, facts, _CHUNK * 32)
        table["f_in"] = fact["f_in"]
        self._fact = {"f_move": fact["f_move"].numpy(), "f_vec": fact["f_vec"].numpy(), "who": fact["who"].t().numpy()}
        self._fact["slot"] = torch.cat([torch.where(pool_ok, slot, -1).reshape(-1)[rows], torch.tensor([-1])]).numpy()
        self._f_count = need.sum(1).numpy()
        self._f_start = np.cumsum(self._f_count) - self._f_count
        rank = torch.cat([torch.zeros(n, 1, dtype=torch.long), need.long().cumsum(1)], dim=1)      # [n, 1 + Fr]: from 1
        # options some joint row names, and one of zeros
        self._opt: dict = {}
        self.one = bool(N.PROPS_SINGLE)
        codes = _move_codes(batch)
        for h, o, _ in self.batch_keys:
            cat, num = batch[f"{o}sopt_cat"], batch[f"{o}sopt_num"]
            S = cat.shape[2]
            used = N.option_used(batch[f"{o}joint"], S).reshape(n, 2 * S)
            of, rel = used.nonzero(as_tuple=True)
            of, rel = torch.cat([of, torch.tensor([0])]), torch.cat([rel, torch.tensor([0])])
            cat, num = cat.reshape(n, 2 * S, -1)[of, rel], num.reshape(n, 2 * S, -1)[of, rel]
            cat[-1], num[-1] = 0, 0
            q = option_inputs(cat, num, rel >= S, of, codes, Fr)
            self.one = self.one and not bool(((q["mv4"] > 0).sum(-1) > 1).any())
            table[f"{h}_in"] = q["in"]
            cnt = used.sum(1).numpy()
            self._opt[h] = {"S": S, "count": cnt, "start": np.cumsum(cnt) - cnt, "rel": rel.numpy(), "tok": q["tok"].numpy(),
                            "mv4": q["mv4"], "move": q["move"].numpy(), "vec": q["vec"].numpy(),
                            "l1": rank[of, q["l1"]].numpy() * (q["l1"] > 0).numpy(),
                            "l2": rank[of, q["l2"]].numpy() * (q["l2"] > 0).numpy()}
            table[f"{h}_ix"] = batch[f"{o}joint"].permute(2, 0, 1).contiguous()
            table[f"{h}_no"] = ~batch[f"{o}opt_mask"]
        for q in self._opt.values():
            q["mv"] = (_one(q["mv4"]) if self.one else q["mv4"]).numpy()
            del q["mv4"]
        self._preview = batch["preview"].numpy()
        pre_at = np.flatnonzero(self._preview)
        self._pre_row = np.zeros(n, dtype=np.int64)                         # a preview position's row of the tables below
        self._pre_row[pre_at] = np.arange(len(pre_at))
        some = torch.from_numpy(pre_at if len(pre_at) else np.zeros(1, dtype=np.int64))
        for h, o, _ in self.batch_keys:
            table[f"{h}_pv"] = batch[f"{o}preview_opt"][some]
        # ---- every minibatch's index lists, in one copy ----
        self._sizes, plans = [], []
        for perm in perms:
            for ic in perm.split(minibatch):
                lists, size = self._lists(ic.numpy())
                plans.append(lists)
                self._sizes.append(size)
        self._plans = [{k: torch.from_numpy(np.ascontiguousarray(v)) for k, v in p.items()} for p in plans]
        self.table_bytes = sum(v.numel() * v.element_size() for v in table.values())
        self.list_bytes = 8 * sum(v.numel() for p in self._plans for v in p.values())
        self.table = table
        if send:
            self.send()

    def send(self) -> None:
        """To the device, waiting for none of it. (send=False leaves it to the caller: a thread beside the training may work the
        inputs out, but only the training's own thread uses the GPU.)"""
        dev = self.dev
        if dev.type != "cpu":
            cpu = [v.reshape(-1) for p in self._plans for v in p.values()]
            cut = iter(torch.cat(cpu).to(dev, non_blocking=True).split([v.shape[0] for v in cpu]))
            # (windows on the packed copy, no job each: what reads them, index_select, index_add, index_copy, embedding and
            # embedding_bag and their backward passes, are kernels that start at a buffer's offset in torch 2.15's source)
            self._plans = [{k: next(cut).view(v.shape) for k, v in p.items()} for p in self._plans]
            self.table = one_copy(self.table, dev)[0]

    def _padded(self, count: int, n: int) -> int:
        return max(count, N.pad_size(count, n)) if self.pad and n > 0 else count

    def _lists(self, ic: np.ndarray) -> tuple[dict, dict]:
        """One minibatch's index lists (numpy) and its sizes; ic: its positions."""
        B, Fr = len(ic), self.Fr
        first, inv = N.first_inv(self._ids[ic].reshape(-1), self._count)
        mine = self._ids[ic].reshape(-1)
        # (the padding is the last move's row, as make_inputs has it: what a summing lookup reads fixes the order its gradient
        # is summed in, also for the other rows)
        mv = _filled(mine[first.numpy()], self._padded(len(first), len(mine)), mine[-1])
        out = {"mon_names": self._mon_names[ic].reshape(B * T, -1), "act_names": self._act_names[ic].reshape(-1, 1),
               "mv_names": self._mv_names[mv], "mon_desc": self._mon_desc[ic], "mv_row": mv, "mv_vec": self._mv_vec[mv],
               "mv_inv": inv.numpy()}
        f, of, f_begin = _ranges(self._f_start[ic], self._f_count[ic])
        size = self._padded(len(f), B * Fr)
        f, of = _filled(f, size, len(self._fact["f_move"]) - 1), _filled(of, size, B - 1)
        s = self._fact["slot"][f]
        out.update(f_row=f, f_move=self._fact["f_move"][f], f_vec=self._fact["f_vec"][f],
                   f_who=(self._fact["who"][:, f] + of * (1 + 2 * T)).reshape(-1), f_key=np.where(s >= 0, of * K + s, B * K))
        pre = np.flatnonzero(self._preview[ic])
        padded = self._padded(len(pre), B)
        rows = _filled(self._pre_row[ic[pre]], max(padded, 1), 0)           # (padding and "none": any row; nothing reads it)
        out.update(pre=_filled(pre, padded, B), pre_row=rows)
        for h, q in self._opt.items():
            M = 2 * q["S"]
            g, of, _ = _ranges(q["start"][ic], q["count"][ic])
            size = self._padded(len(g), B * M)
            at = _filled(of * M + q["rel"][g], size, B * M)
            g, of = _filled(g, size, len(q["rel"]) - 1), _filled(of, size, B - 1)
            m = q["mv"][g]
            out.update({f"{h}_at": at, f"{h}_row": g, f"{h}_move": q["move"][g], f"{h}_vec": q["vec"][g], f"{h}_of": of,
                        f"{h}_tok": (q["tok"][:, g] + of * (1 + 3 * T)).reshape(-1),
                        f"{h}_mv": m + (of * MV if m.ndim == 1 else (of * MV)[:, None])})
            for l in ("1", "2"):
                r = q[f"l{l}"][g]
                out[f"{h}_f{l}"] = np.where(r > 0, f_begin[of] + r, 0)
        if self._live is not None:
            live = self._live[torch.from_numpy(ic)]
            out.update({k: v.numpy() for k, v in _token_lists(live, self._padded(int(live.sum()), live.numel())).items()})
        return out, {"B": B, "pack": True}

    def minibatch(self, i: int, idx: torch.Tensor) -> Inputs:
        """The i-th minibatch's inputs; idx: its positions, on the device. One read by index per table."""
        out, t = Inputs(self._plans[i], **self._sizes[i]), self.table
        for k in _POS:
            out[k] = t[k].index_select(0, idx)
        out["mv_in"] = t["mv_in"].index_select(0, out.pop("mv_row"))
        out["f_in"] = t["f_in"].index_select(0, out.pop("f_row"))
        pre = out.pop("pre_row")
        for h, q in self._opt.items():
            out[f"{h}_in"] = t[f"{h}_in"].index_select(0, out.pop(f"{h}_row"))
            out[f"{h}_ix"], out[f"{h}_no"] = t[f"{h}_ix"].index_select(1, idx), t[f"{h}_no"].index_select(0, idx)
            out[f"{h}_pv"], out[f"{h}_S"] = t[f"{h}_pv"].index_select(0, pre), q["S"]
            # slot b: the last of the option's inputs, a 0 or 1
            out[f"{h}_b"] = out[f"{h}_in"][:, -1:] > 0
        return out


class InputsAhead:
    """A rollout's inputs for one pass over it, made `each` minibatches at a time, when the first of them is asked for (the very
    first at once). No copy waits for the GPU, so it learns from one part while the CPU makes the next. (With more passes a row
    would be made in each: RolloutInputs makes it once.) perm Long[n] on the CPU: the pass's order."""

    def __init__(self, batch, perm: torch.Tensor, minibatch: int, each: int, device, skip_empty: bool = False):
        self.batch, self.parts, self.size, self.each, self.dev = batch, perm.split(minibatch * each), minibatch, each, device
        self.skip_empty = skip_empty
        self.rows, self.now = None, self._part(0)                      # (the first: before the training starts)

    def _part(self, part: int) -> RolloutInputs:
        rows = self.parts[part]
        return RolloutInputs(self.batch.index(rows), torch.arange(len(rows))[None], self.size, self.dev, send=False,
                             skip_empty=self.skip_empty)

    def minibatch(self, i: int, idx: torch.Tensor) -> Inputs:
        """The i-th minibatch's inputs, asked for in order; idx: its positions in the rollout."""
        part, k = divmod(i, self.each)
        if k == 0:
            if part:
                self.now = self._part(part)
            else:
                self.rows = torch.arange(self.size * self.each, device=self.dev)
            self.now.send()
        return self.now.minibatch(k, self.rows[k * self.size:k * self.size + len(idx)])


__all__ = ["Inputs", "make_inputs", "one_copy", "RolloutInputs", "InputsAhead"]
