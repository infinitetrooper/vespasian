"""The thin model's input: a batch of encoded positions, plus synthetic positions and the slot shuffle for tests.

One position is 13 tokens and its option lists:

    tokens 0-5     the player's own 6 Pokémon        (tok_cat / tok_num rows, with their moves in mv_*)
    tokens 6-11    the opponent's 6 Pokémon
    token 12       the field
    opt            the player's legal joint options at a turn: each is two slot options (slot a, slot b)
    pv             the player's 90 team-preview options: (lead, lead, back, back) as own token indices
    oopt / opv     the opponent's options at the same round (turn / preview); used only by the opponent-
                   prediction loss [C9], never to pick the player's action

There is no position embedding anywhere: a token's index carries no meaning beyond "which Pokémon this row
is", and option fields refer to tokens and moves by index. permute_batch() shuffles each side's Pokémon and
each Pokémon's moves and remaps every reference, which must leave the model's outputs unchanged [C6].

Tensor layout (batch dimension first; B positions, N player options, P opponent options):

    tok_cat    Long[B, 13, C_TOK]   categorical features, one embedding table per column (TOK_CAT_SIZES for
                                    Pokémon tokens, FIELD_CAT_SIZES for the field token, whose other
                                    columns are 0). 0 means "none"; the encoder may use 1 for "unknown".
    tok_num    Float[B, 13, F_TOK]  numeric features (the field token uses the first F_FIELD columns)
    mv_cat     Long[B, 12, 4, C_MV] each Pokémon's moves, by content (MV_CAT_SIZES)
    mv_num     Float[B, 12, 4, F_MV]
    mv_mask    Bool[B, 12, 4]       the move exists
    preview    Bool[B]              team-preview position (then pv / opv are the options, else opt / oopt)
    opt        Long[B, N, 2, K]     joint options, slot a then slot b; each slot option is OPT_FIELDS:
                                      kind   0 padding, 1 pass, 2 move, 3 switch
                                      actor  the token acting in that slot (0-11), -1 none (pass)
                                      move   move index 0-3 on the actor, -1 none
                                      other  the target token of a move, or the token switched in; -1 none
                                      tcode  target code (TCODE_SIZE values; 0 none / not applicable), so a
                                             move whose target is not one token (spread, self, an empty
                                             slot) is still described
                                      mega   1 = Mega Evolve with this action
    opt_mask   Bool[B, N]           legal option (False for padding)
    pv         Long[B, N, 4]        preview options (rows where preview is True; padding elsewhere)
    oopt       Long[B, P, 2, K]     the opponent's joint options (actor / other refer to tokens 6-11 / 0-11)
    oopt_mask  Bool[B, P]           all False when the opponent had nothing to choose (no label)
    opv        Long[B, P, 4]        the opponent's preview options (tokens 6-11)

How joint options are stored. A joint option is a pair of slot options, and each slot option appears in many
pairs. The batch stores each side's slot options once, per slot, and each joint option as two indices:

    sopt       Long[B, 2, S, K]     slot a's and slot b's distinct slot options (padding rows are OPT_PAD)
    opt_ix     Long[B, N, 2]        joint option n = (sopt[b, 0, opt_ix[b, n, 0]], sopt[b, 1, opt_ix[b, n, 1]])
    osopt / oopt_ix                 the same for the opponent's options

`opt` and `oopt` above are read-only views built from these (padding entries read OPT_PAD). The model scores
each distinct slot option once (its score can only depend on that slot option and the position, check
2.2d), which keeps the cost per position near the number of slot options instead of the number of pairs.
factor_options() turns an explicit joint list into this form.

synthetic_batch(n, seed, preview_fraction=0.2) gives n distinct random positions with legal-looking option
lists, and targets {"action", "value", "opp_label"}; it is for tests and the fast fit check only.
Treat a batch as immutable (opt / oopt are cached views).
"""
from __future__ import annotations

import dataclasses
import functools
import hashlib
import itertools
from dataclasses import dataclass

import torch

# ---- layout ------------------------------------------------------------------------------------------
N_TOKENS = 13
N_MONS = 12
N_MOVES = 4
FIELD = 12

# Pokémon token categorical columns and their vocabulary sizes. The sizes hold Showdown's Champions data
# (1,518 species, 954 moves, 587 items, 322 abilities, 19 types at the pinned commit) plus 0 = none and
# 1 = unknown, with spare room.
TOK_CAT_COLUMNS = ("species", "item", "ability", "type1", "type2", "status", "state", "position", "side",
                   "last_move")
TOK_CAT_SIZES = (2048, 768, 512, 32, 32, 16, 16, 4, 2, 1024)
C_TOK = len(TOK_CAT_COLUMNS)
LAST_MOVE_COL = TOK_CAT_COLUMNS.index("last_move")
# The field token's categorical columns (the rest of its tok_cat row is 0).
FIELD_CAT_COLUMNS = ("weather", "terrain")
FIELD_CAT_SIZES = (16, 16)
F_TOK = 32
F_FIELD = 16

MV_CAT_COLUMNS = ("move", "type", "category", "target")
MV_CAT_SIZES = (1024, 32, 4, 16)
C_MV = len(MV_CAT_COLUMNS)
F_MV = 8

OPT_FIELDS = ("kind", "actor", "move", "other", "tcode", "mega")
K = len(OPT_FIELDS)
KIND_PAD, KIND_PASS, KIND_MOVE, KIND_SWITCH = 0, 1, 2, 3
N_KINDS = 4
TCODE_SIZE = 8
OPT_PAD = (KIND_PAD, -1, -1, -1, 0, 0)

# The 90 team-preview options [A5]: an unordered lead pair, then an unordered pair of the remaining four to
# bring. Indices are own token indices 0-5 (the opponent's are these + 6).
PREVIEW_COMBOS = tuple(
    (a, b, c, d)
    for a, b in itertools.combinations(range(6), 2)
    for c, d in itertools.combinations([x for x in range(6) if x not in (a, b)], 2)
)
assert len(PREVIEW_COMBOS) == 90

_STORED = ("tok_cat", "tok_num", "mv_cat", "mv_num", "mv_mask", "preview", "sopt", "opt_ix", "opt_mask", "pv",
           "osopt", "oopt_ix", "oopt_mask", "opv")


def _expand(sopt: torch.Tensor, ix: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
    """[B, 2, S, K] + [B, N, 2] -> explicit joint options [B, N, 2, K] (OPT_PAD where mask is False)."""
    B, N = ix.shape[0], ix.shape[1]
    if sopt.shape[2] == 0 or N == 0:
        out = torch.empty(B, N, 2, K, dtype=torch.long, device=ix.device)
        out[...] = torch.tensor(OPT_PAD, device=ix.device)
        return out
    a = sopt[:, 0].gather(1, ix[..., 0:1].expand(-1, -1, K))
    b = sopt[:, 1].gather(1, ix[..., 1:2].expand(-1, -1, K))
    out = torch.stack([a, b], dim=2)
    pad = torch.tensor(OPT_PAD, device=ix.device).view(1, 1, 1, K)
    return torch.where(mask.view(B, N, 1, 1), out, pad)


@dataclass(eq=False)
class EncodedBatch:
    tok_cat: torch.Tensor
    tok_num: torch.Tensor
    mv_cat: torch.Tensor
    mv_num: torch.Tensor
    mv_mask: torch.Tensor
    preview: torch.Tensor
    sopt: torch.Tensor
    opt_ix: torch.Tensor
    opt_mask: torch.Tensor
    pv: torch.Tensor
    osopt: torch.Tensor
    oopt_ix: torch.Tensor
    oopt_mask: torch.Tensor
    opv: torch.Tensor

    def __len__(self) -> int:
        return int(self.tok_cat.shape[0])

    @functools.cached_property
    def opt(self) -> torch.Tensor:
        return _expand(self.sopt, self.opt_ix, self.opt_mask & ~self.preview[:, None])

    @functools.cached_property
    def oopt(self) -> torch.Tensor:
        return _expand(self.osopt, self.oopt_ix, self.oopt_mask & ~self.preview[:, None])

    def _map(self, fn) -> "EncodedBatch":
        return EncodedBatch(**{name: fn(getattr(self, name)) for name in _STORED})

    def index(self, idx) -> "EncodedBatch":
        """Rows idx (a LongTensor, list, slice or int) as a new batch; the batch dimension is kept."""
        if isinstance(idx, int):
            idx = [idx]
        if isinstance(idx, list):
            idx = torch.tensor(idx, dtype=torch.long)
        if isinstance(idx, torch.Tensor):
            idx = idx.to(self.tok_cat.device)
        return self._map(lambda t: t[idx])

    def to(self, device, non_blocking: bool = False) -> "EncodedBatch":
        return self._map(lambda t: t.to(device, non_blocking=non_blocking))

    @property
    def device(self) -> torch.device:
        return self.tok_cat.device

    def validate(self) -> None:
        """Assert the layout above (shapes, dtypes, index ranges). For the encoder's tests and the actor."""
        B = len(self)
        N, P = self.opt_ix.shape[1], self.oopt_ix.shape[1]
        S, So = self.sopt.shape[2], self.osopt.shape[2]
        exp = {
            "tok_cat": ((B, N_TOKENS, C_TOK), torch.long), "tok_num": ((B, N_TOKENS, F_TOK), None),
            "mv_cat": ((B, N_MONS, N_MOVES, C_MV), torch.long), "mv_num": ((B, N_MONS, N_MOVES, F_MV), None),
            "mv_mask": ((B, N_MONS, N_MOVES), torch.bool), "preview": ((B,), torch.bool),
            "sopt": ((B, 2, S, K), torch.long), "opt_ix": ((B, N, 2), torch.long),
            "opt_mask": ((B, N), torch.bool), "pv": ((B, N, 4), torch.long),
            "osopt": ((B, 2, So, K), torch.long), "oopt_ix": ((B, P, 2), torch.long),
            "oopt_mask": ((B, P), torch.bool), "opv": ((B, P, 4), torch.long),
        }
        for name, (shape, dtype) in exp.items():
            t = getattr(self, name)
            assert tuple(t.shape) == shape, (name, tuple(t.shape), shape)
            if dtype is not None:
                assert t.dtype == dtype, (name, t.dtype)
            else:
                assert t.is_floating_point(), (name, t.dtype)
        for c, size in enumerate(TOK_CAT_SIZES):
            col = self.tok_cat[:, :N_MONS, c]
            assert int(col.min()) >= 0 and int(col.max()) < size, ("tok_cat", TOK_CAT_COLUMNS[c])
        for c, size in enumerate(FIELD_CAT_SIZES):
            col = self.tok_cat[:, FIELD, c]
            assert int(col.min()) >= 0 and int(col.max()) < size, ("field", FIELD_CAT_COLUMNS[c])
        assert int(self.tok_cat[:, FIELD, len(FIELD_CAT_SIZES):].abs().sum()) == 0
        for c, size in enumerate(MV_CAT_SIZES):
            col = self.mv_cat[..., c]
            assert int(col.min()) >= 0 and int(col.max()) < size, ("mv_cat", MV_CAT_COLUMNS[c])
        turn = ~self.preview[:, None]
        for ix, sz, mask in ((self.opt_ix, S, self.opt_mask), (self.oopt_ix, So, self.oopt_mask)):
            if ix.numel():
                assert int(ix.min()) >= 0 and (sz == 0 or int(ix.max()) < sz)
        for opts, mask in ((self.opt, self.opt_mask), (self.oopt, self.oopt_mask)):
            o = opts[mask & turn]
            if o.numel():
                assert int(o[:, :, 0].min()) >= KIND_PASS and int(o[:, :, 0].max()) < N_KINDS
                assert int(o[:, :, 1:4].min()) >= -1 and int(o[:, :, 1].max()) < N_MONS
                assert int(o[:, :, 2].max()) < N_MOVES and int(o[:, :, 3].max()) < N_MONS
                assert int(o[:, :, 4].min()) >= 0 and int(o[:, :, 4].max()) < TCODE_SIZE
                assert int(o[:, :, 5].min()) >= 0 and int(o[:, :, 5].max()) <= 1
        for pvs, mask, lo in ((self.pv, self.opt_mask, 0), (self.opv, self.oopt_mask, 6)):
            rows = pvs[mask & self.preview[:, None]]
            if rows.numel():
                assert int(rows.min()) >= lo and int(rows.max()) < lo + 6


def factor_options(joint) -> tuple[torch.Tensor, torch.Tensor]:
    """One position's explicit joint options (a list of (slot_a, slot_b) K-tuples, or Long[N, 2, K]) ->
    (sopt Long[2, S, K], ix Long[N, 2]): each slot's distinct slot options in first-seen order, and each
    joint option as two indices. Inverse of the expansion done by EncodedBatch.opt."""
    if isinstance(joint, torch.Tensor):
        joint = [tuple(map(tuple, j)) for j in joint.tolist()]
    lists = ([], [])
    where = ({}, {})
    ix = []
    for pair in joint:
        row = []
        for s in (0, 1):
            key = tuple(int(x) for x in pair[s])
            if len(key) != K:
                raise ValueError(f"a slot option has {K} fields, got {key}")
            if key not in where[s]:
                where[s][key] = len(lists[s])
                lists[s].append(key)
            row.append(where[s][key])
        ix.append(row)
    S = max(len(lists[0]), len(lists[1]))
    sopt = torch.tensor(OPT_PAD, dtype=torch.long).repeat(2, S, 1)
    for s in (0, 1):
        if lists[s]:
            sopt[s, :len(lists[s])] = torch.tensor(lists[s], dtype=torch.long)
    return sopt, torch.tensor(ix, dtype=torch.long).reshape(len(ix), 2)


def _pad_dim(t: torch.Tensor, dim: int, n: int, value) -> torch.Tensor:
    if t.shape[dim] == n:
        return t
    shape = list(t.shape)
    shape[dim] = n - t.shape[dim]
    pad = torch.empty(shape, dtype=t.dtype, device=t.device)
    if isinstance(value, tuple):
        pad[...] = torch.tensor(value, dtype=t.dtype, device=t.device)
    else:
        pad.fill_(value)
    return torch.cat([t, pad], dim=dim)


def collate(batches) -> EncodedBatch:
    """Concatenate batches (for example one-position batches from the encoder), padding the option lists."""
    batches = list(batches)
    if not batches:
        raise ValueError("collate needs at least one batch")
    N = max(b.opt_ix.shape[1] for b in batches)
    P = max(b.oopt_ix.shape[1] for b in batches)
    S = max(b.sopt.shape[2] for b in batches)
    So = max(b.osopt.shape[2] for b in batches)
    parts = {name: [] for name in _STORED}
    for b in batches:
        padded = {
            "sopt": _pad_dim(b.sopt, 2, S, OPT_PAD), "opt_ix": _pad_dim(b.opt_ix, 1, N, 0),
            "opt_mask": _pad_dim(b.opt_mask, 1, N, False), "pv": _pad_dim(b.pv, 1, N, 0),
            "osopt": _pad_dim(b.osopt, 2, So, OPT_PAD), "oopt_ix": _pad_dim(b.oopt_ix, 1, P, 0),
            "oopt_mask": _pad_dim(b.oopt_mask, 1, P, False), "opv": _pad_dim(b.opv, 1, P, 0),
        }
        for name in _STORED:
            parts[name].append(padded.get(name, getattr(b, name)))
    return EncodedBatch(**{name: torch.cat(ts, dim=0) for name, ts in parts.items()})


# ---- the slot shuffle [C6] -------------------------------------------------------------------------------
def permute_batch(batch: EncodedBatch, seed: int) -> EncodedBatch:
    """Shuffle each side's Pokémon tokens and each Pokémon's moves, row by row, and remap every reference
    (option actors, targets, switch-ins, moves, preview picks). Option order is unchanged, so option i of
    the result is the same action as option i of the input."""
    g = torch.Generator().manual_seed(int(seed))
    B = len(batch)
    dev = batch.device
    # order[b, new] = old token; the field stays at 12
    own = torch.rand(B, 6, generator=g).argsort(-1)
    opp = torch.rand(B, 6, generator=g).argsort(-1) + 6
    order = torch.cat([own, opp, torch.full((B, 1), FIELD, dtype=torch.long)], dim=1).to(dev)
    inv = order.argsort(-1)  # inv[b, old] = new
    # mperm[b, old_token, new_slot] = old move slot ; minv[b, old_token, old_slot] = new slot
    mperm = torch.rand(B, N_MONS, N_MOVES, generator=g).argsort(-1).to(dev)
    minv = mperm.argsort(-1)

    ar = torch.arange(B, device=dev)[:, None]

    def moves(t):  # [B, 12, 4, ...] -> new token order, then each token's own move order
        t = t[ar, order[:, :N_MONS]]                 # row new_t holds old token order[new_t]
        perm = mperm[ar, order[:, :N_MONS]]          # [B, 12 (new), 4]
        idx = perm.reshape(B, N_MONS, N_MOVES, *([1] * (t.dim() - 3))).expand_as(t)
        return t.gather(2, idx)

    def remap_opts(opts):
        if opts.numel() == 0:
            return opts.clone()
        o = opts.clone()
        actor, move, other = opts[..., 1], opts[..., 2], opts[..., 3]
        flat = lambda x: x.reshape(B, -1)  # noqa: E731
        a_ok, m_ok, t_ok = actor >= 0, (move >= 0) & (actor >= 0), other >= 0
        new_actor = inv.gather(1, flat(actor.clamp(min=0))).reshape(actor.shape)
        new_other = inv.gather(1, flat(other.clamp(min=0))).reshape(other.shape)
        mflat = minv.reshape(B, N_MONS * N_MOVES)
        new_move = mflat.gather(1, flat(actor.clamp(min=0) * N_MOVES + move.clamp(min=0))).reshape(move.shape)
        o[..., 1] = torch.where(a_ok, new_actor, actor)
        o[..., 2] = torch.where(m_ok, new_move, move)
        o[..., 3] = torch.where(t_ok, new_other, other)
        return o

    def remap_tokens(p):
        if p.numel() == 0:
            return p.clone()
        return inv.gather(1, p.reshape(B, -1)).reshape(p.shape)

    return EncodedBatch(
        tok_cat=batch.tok_cat[ar, order], tok_num=batch.tok_num[ar, order],
        mv_cat=moves(batch.mv_cat), mv_num=moves(batch.mv_num), mv_mask=moves(batch.mv_mask),
        preview=batch.preview.clone(),
        sopt=remap_opts(batch.sopt), opt_ix=batch.opt_ix.clone(), opt_mask=batch.opt_mask.clone(),
        pv=remap_tokens(batch.pv),
        osopt=remap_opts(batch.osopt), oopt_ix=batch.oopt_ix.clone(), oopt_mask=batch.oopt_mask.clone(),
        opv=remap_tokens(batch.opv),
    )


# ---- synthetic positions (tests and the fast fit check) ----------------------------------------------------
def _slot_options(g, actor, n_moves, foes, allies, bench, mega_ok):
    """Plausible slot options for one active Pokémon: each move at a foe, at the ally or with no single
    target, optional Mega copies, and a switch to each bench Pokémon."""
    out = []
    for j in range(n_moves):
        style = int(torch.randint(0, 3, (1,), generator=g))
        if style == 0:      # single target: either foe
            targets = [(t, 1) for t in foes]
        elif style == 1:    # single target incl. the ally
            targets = [(t, 1) for t in foes] + [(t, 2) for t in allies]
        else:               # spread / self: no target token
            targets = [(-1, 3)]
        for other, tcode in targets:
            out.append((KIND_MOVE, actor, j, other, tcode, 0))
            if mega_ok:
                out.append((KIND_MOVE, actor, j, other, tcode, 1))
    for b in bench:
        out.append((KIND_SWITCH, actor, -1, b, 0, 0))
    return out


def _joint_options(g, base, actives, foes, n_moves, max_options):
    """Joint options for one side (token indices offset by base): pairs of slot options, no two switches to
    the same Pokémon and at most one Mega, then a random subset (at least 2 options)."""
    bench = [base + i for i in range(6) if base + i not in actives][:2]
    mega_slot = int(torch.randint(0, 3, (1,), generator=g))  # 2 = nobody can Mega
    if int(torch.randint(0, 6, (1,), generator=g)) == 0:     # one Pokémon left on this side: slot b passes
        s1 = _slot_options(g, actives[0], n_moves[actives[0]], foes, [], bench, mega_slot == 0)
        s2 = [(KIND_PASS, -1, -1, -1, 0, 0)]
    else:
        s1 = _slot_options(g, actives[0], n_moves[actives[0]], foes, [actives[1]], bench, mega_slot == 0)
        s2 = _slot_options(g, actives[1], n_moves[actives[1]], foes, [actives[0]], bench, mega_slot == 1)
    pairs = [(a, b) for a in s1 for b in s2
             if not (a[0] == KIND_SWITCH and b[0] == KIND_SWITCH and a[3] == b[3]) and not (a[5] and b[5])]
    n = int(torch.randint(2, max_options + 1, (1,), generator=g))
    n = min(n, len(pairs))
    pick = torch.randperm(len(pairs), generator=g)[:n].tolist()
    return [pairs[i] for i in pick]


def _one(row: dict) -> EncodedBatch:
    """One synthetic position as a one-row batch."""
    if row["preview"]:
        empty_s = torch.tensor(OPT_PAD, dtype=torch.long).repeat(1, 2, 0, 1)
        combos = torch.tensor(PREVIEW_COMBOS, dtype=torch.long)
        sopt, ix, osopt, oix = empty_s, torch.zeros(1, 90, 2, dtype=torch.long), empty_s.clone(), \
            torch.zeros(1, 90, 2, dtype=torch.long)
        pv, opv = combos[None], combos[None] + 6
        mask = omask = torch.ones(1, 90, dtype=torch.bool)
    else:
        s, i = factor_options(row["opt"])
        os_, oi = factor_options(row["oopt"])
        sopt, ix, osopt, oix = s[None], i[None], os_[None], oi[None]
        pv = torch.zeros(1, ix.shape[1], 4, dtype=torch.long)
        opv = torch.zeros(1, oix.shape[1], 4, dtype=torch.long)
        mask = torch.ones(1, ix.shape[1], dtype=torch.bool)
        omask = torch.ones(1, oix.shape[1], dtype=torch.bool)
    return EncodedBatch(
        tok_cat=row["tok_cat"][None], tok_num=row["tok_num"][None], mv_cat=row["mv_cat"][None],
        mv_num=row["mv_num"][None], mv_mask=row["mv_mask"][None],
        preview=torch.tensor([row["preview"]]),
        sopt=sopt, opt_ix=ix, opt_mask=mask, pv=pv, osopt=osopt, oopt_ix=oix, oopt_mask=omask, opv=opv,
    )


def synthetic_batch(n: int, seed: int, preview_fraction: float = 0.2, max_options: int = 48):
    """n distinct random positions (a preview_fraction share of them team previews) and random targets:
    {"action": Long[n] legal option, "value": Float[n] in {0, 0.5, 1}, "opp_label": Long[n] legal
    opponent option}. Every position has opponent options (so every position has a label)."""
    if n < 1:
        raise ValueError("n must be at least 1")
    g = torch.Generator().manual_seed(int(seed))
    preview = torch.rand(n, generator=g) < preview_fraction
    if n >= 2 and 0 < preview_fraction < 1:  # both kinds present
        if not preview.any():
            preview[0] = True
        if preview.all():
            preview[-1] = False

    rows, seen = [], set()
    for i in range(n):
        while True:
            row = _synthetic_position(g, bool(preview[i]), max_options)
            key = hashlib.sha256(row["tok_cat"].numpy().tobytes() + row["tok_num"].numpy().tobytes()
                                 + row["mv_cat"].numpy().tobytes()).hexdigest()
            if key not in seen:
                seen.add(key)
                break
        rows.append(row)
    batch = collate(_one(r) for r in rows)
    n_opt = batch.opt_mask.sum(1)
    n_oopt = batch.oopt_mask.sum(1)
    action = (torch.rand(n, generator=g) * n_opt).long().clamp(max=n_opt - 1)
    opp_label = (torch.rand(n, generator=g) * n_oopt).long().clamp(max=n_oopt - 1)
    value = torch.tensor([0.0, 0.5, 1.0])[torch.randint(0, 3, (n,), generator=g)]
    return batch, {"action": action, "value": value, "opp_label": opp_label}


def _synthetic_position(g, is_preview: bool, max_options: int) -> dict:
    tok_cat = torch.zeros(N_TOKENS, C_TOK, dtype=torch.long)
    for c, size in enumerate(TOK_CAT_SIZES):
        tok_cat[:N_MONS, c] = torch.randint(1, size, (N_MONS,), generator=g)
    tok_cat[:6, TOK_CAT_COLUMNS.index("side")] = 0
    tok_cat[6:N_MONS, TOK_CAT_COLUMNS.index("side")] = 1
    pos_col = TOK_CAT_COLUMNS.index("position")
    tok_cat[:N_MONS, pos_col] = 0
    for c, size in enumerate(FIELD_CAT_SIZES):
        tok_cat[FIELD, c] = int(torch.randint(0, size, (1,), generator=g))
    tok_num = torch.rand(N_TOKENS, F_TOK, generator=g)
    tok_num[FIELD, F_FIELD:] = 0.0
    mv_cat = torch.stack([torch.randint(1, size, (N_MONS, N_MOVES), generator=g) for size in MV_CAT_SIZES], -1)
    mv_num = torch.rand(N_MONS, N_MOVES, F_MV, generator=g)
    n_moves = [4 if float(torch.rand(1, generator=g)) < 0.8 else int(torch.randint(1, 4, (1,), generator=g))
               for _ in range(N_MONS)]
    mv_mask = torch.zeros(N_MONS, N_MOVES, dtype=torch.bool)
    for t, m in enumerate(n_moves):
        mv_mask[t, :m] = True
    mv_cat[~mv_mask] = 0
    mv_num[~mv_mask] = 0.0
    row = {"tok_cat": tok_cat, "tok_num": tok_num, "mv_cat": mv_cat, "mv_num": mv_num, "mv_mask": mv_mask,
           "preview": is_preview, "opt": [], "oopt": []}
    if is_preview:
        tok_cat[:N_MONS, LAST_MOVE_COL] = 0
        return row
    own = torch.randperm(6, generator=g)[:2].tolist()
    opp = (torch.randperm(6, generator=g)[:2] + 6).tolist()
    tok_cat[own[0], pos_col], tok_cat[own[1], pos_col] = 1, 2
    tok_cat[opp[0], pos_col], tok_cat[opp[1], pos_col] = 1, 2
    row["opt"] = _joint_options(g, 0, own, opp, n_moves, max_options)
    row["oopt"] = _joint_options(g, 6, opp, own, n_moves, max_options)
    return row
