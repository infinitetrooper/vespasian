"""Fact rows (checks 4.8, 4.14, 4.15) from Phase 3's fact API: the decide frame's `facts`, in the wire form of
engine/src/calc/wire.js ({fields, groups: {group: [row, ...] | null}}).

Each fact becomes one of 288 slots (decisions.md, Phase 4 reading 9) with a mask. Identity: group, attacker and target
as token references (so they survive any reordering), the move, the target's status (seen / brought / unseen), the
what-if placement (a bench Pokémon placed, or a Pokémon Mega Evolved, in a field position). Values: the guaranteed
damage range and the crit range as fractions of the target's HP (own target: its exact max HP; opponent target: the
range over every legal spread, from its species alone, so the low end is divided by the highest possible max HP and
the high end by the lowest; saturating at 4), the values after Showdown's damage step where known, KO flags and odds,
accuracy, the type multiplier, faster/slower odds, multi-hit, and the 'not computed' marker [C12].

Closed sheets (reading 8): a fact is kept only if nothing it depends on is unrevealed. Rows for an unrevealed opponent
move, and the what-if Mega rows of an opponent whose item is unrevealed, are left out altogether (their number would
tell the opponent's moves or stone); every remaining fact involving an opponent Pokémon whose item or ability is
unrevealed, or computed while an opponent Pokémon on the field has an unrevealed item or ability, carries the neutral
value with `known` = 0.

Closed sheets with beliefs (schema version 2, docs/v2-plan.md 2.6): the facts were computed from the believed sheet. No
row is left out; `move_known` is the confidence of an opponent attacker's move, and `known` the lowest confidence of
that move and of the item and ability of every opponent Pokémon in the row (attacker, target, the one that Mega Evolves)
or on the field. The values are written whenever `known` is above 0; a move nobody shown or guessed reads unknown.

    rows(ctx, obs4, tok) -> list[Row]           the kept rows, in a canonical order (by content, not list position)
    fill(ctx, rows, out)                        fact_cat, fact_num, fact_mask
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from . import schema as S
from .board import Ctx, Tokens, toid
from .markers import EncodeError, believed, details, rules

GROUP_ORDER = {g: i for i, g in enumerate(S.VOCABS["fact_group"])}


@dataclass
class Row:
    group: str
    att: int  # token
    tgt: int
    move: str
    target_status: str
    whatif: str  # '' | 'place' | 'mega'
    whatif_pos: str  # '' | 'a' | 'b'
    f: dict  # the raw fact
    known: float = 1.0
    move_known: float = 1.0
    name: str = ""

    def sort_key(self):
        values = json.dumps({k: v for k, v in self.f.items() if k not in ("attacker", "target", "whatIf")},
                            sort_keys=True, default=str)
        return (GROUP_ORDER.get(self.group, 99), self.att, self.tgt, self.move, self.whatif, self.whatif_pos, values)


def _ref(ref, side: str, tok: Tokens) -> int:
    """'p1a' (a field slot) or 'p2:3' (a sheet entry) -> token index."""
    if not isinstance(ref, str) or len(ref) < 3 or ref[:2] not in ("p1", "p2"):
        raise EncodeError(f"fact reference {ref!r} not understood")
    own = ref[:2] == side
    if ref[2] == ":":
        idx = int(ref[3:])
        table = tok.own_sheet if own else tok.opp_sheet
    else:
        idx = "ab".index(ref[2])
        table = tok.own_pos if own else tok.opp_pos
    if idx not in table:
        raise EncodeError(f"fact reference {ref!r} names no Pokémon in the observation")
    return table[idx]


def _decoded(facts: dict):
    fields = facts.get("fields")
    groups = facts.get("groups") or {}
    for g, lst in groups.items():
        if g not in GROUP_ORDER:
            raise EncodeError(f"unknown fact group {g!r}")
        for r in lst or []:
            if isinstance(r, dict):
                yield g, r
            else:
                if not fields or len(r) != len(fields):
                    raise EncodeError("fact row does not match the wire fields")
                yield g, dict(zip(fields, r))


def _opp_unrevealed(m: dict) -> bool:
    return m.get("item") is None or m.get("ability") is None


def _illusion_not_computed(f: dict) -> bool:
    nc = f.get("notComputed")
    return isinstance(nc, dict) and nc.get("cause") == "illusion"


def rows(ctx: Ctx, obs4: dict, tok: Tokens, stats: dict | None = None) -> list[Row]:
    facts = obs4.get("facts")
    if not facts:
        return []
    side = obs4["side"]
    closed = rules(obs4) == "closed"
    guessing = closed and believed(obs4)
    lowest, move_p = {}, {}  # with beliefs: token -> confidence of its item and ability, and of each of its moves
    if guessing:
        for k in range(6, 12):
            if tok.mons[k] is not None:
                d = details(obs4, tok.mons[k])
                lowest[k] = d.lowest
                move_p[k] = {**dict(d.guesses), **{mv["id"]: 1.0 for mv in tok.mons[k].get("moves") or []}}
    on_field = min([p for k, p in lowest.items() if tok.mons[k].get("position") is not None], default=1.0)
    revealed_moves = {}
    for k in range(6, 12):
        m = tok.mons[k]
        if m is not None:
            revealed_moves[k] = {mv["id"] for mv in m.get("moves") or []}
    field_unrevealed = closed and any(
        tok.mons[k] is not None and tok.mons[k].get("position") is not None and _opp_unrevealed(tok.mons[k])
        for k in range(6, 12))
    out = []
    dropped = 0
    for g, f in _decoded(facts):
        try:
            att, tgt = _ref(f["attacker"], side, tok), _ref(f["target"], side, tok)
        except EncodeError:
            # Illusion (decisions.md, "Phase 4 Illusion beside its disguise"): the fact path may name a field slot the
            # view cannot fill. Such a fact carries only the 'not computed' value (C12), so it is left out and
            # counted; a computed fact naming nobody is still refused.
            if _illusion_not_computed(f):
                dropped += 1
                continue
            raise
        mv = toid(f["move"])
        # team-preview facts all place the two Pokémon face to face in the first field position: the group says so,
        # so they carry no what-if of their own
        wi = None if g == "preview" else f.get("whatIf")
        whatif = "" if not wi else ("mega" if wi.get("mega") else "place")
        wpos = "" if not wi else "ab"[wi["pos"]]
        placed = None
        if closed and wi and wi.get("mega") and wi.get("side") != side:
            placed = tok.opp_sheet.get(wi["index"])
        if closed and not guessing:
            if att >= 6 and mv not in revealed_moves.get(att, set()):
                continue
            if wi and wi.get("mega") and wi.get("side") != side:
                if placed is None or tok.mons[placed].get("item") is None:
                    continue
        r = Row(g, att, tgt, mv, f.get("targetStatus") or "", whatif, wpos, f)
        if guessing:
            r.move_known = 1.0 if att < 6 else move_p[att].get(mv, 0.0)
            r.known = min([r.move_known, on_field] + [lowest[t] for t in (att, tgt, placed) if t is not None and t >= 6])
        elif closed:
            involved = [t for t in (att, tgt) if t >= 6]
            if field_unrevealed or any(_opp_unrevealed(tok.mons[t]) for t in involved):
                r.known = 0.0
        out.append(r)
    out.sort(key=Row.sort_key)
    if stats is not None:
        stats["facts_dropped_illusion"] = dropped
    if len(out) > S.N_FACTS:
        raise EncodeError(f"{len(out)} facts, more than the {S.N_FACTS} slots")
    seen = {}
    for r in out:
        base = f"fact[{r.group}|{tok.names[r.att]}|{tok.names[r.tgt]}|{r.move}"
        if r.whatif:
            base += f"|{r.whatif}@{r.whatif_pos}"
        n = seen.get(base, 0) + 1
        seen[base] = n
        r.name = base + ("]" if n == 1 else f"#{n}]")
    return out


def _hp_bounds(tok: Tokens, t: int) -> tuple[float, float]:
    """(lowest, highest) max HP of the target token: exact for own Pokémon, over legal spreads for the opponent's."""
    m = tok.mons[t]
    if t < 6:
        hp = m.get("maxhp")
        if not hp:
            stats = m.get("stats") or {}
            hp = stats.get("hp")
        if not hp:
            raise EncodeError(f"no max HP for {m.get('name')}")
        return float(hp), float(hp)
    b = m["baseStats"]["hp"]
    return float(b + 75), float(b + 107)


def _sat(x: float) -> float:
    return max(0.0, min(S.SAT, x))


def fill(ctx: Ctx, rows_: list[Row], tok: Tokens, out: dict) -> None:
    C = ctx.cols
    fc, fn = C["fact_cat"], C["fact_num"]
    for i, r in enumerate(rows_):
        out["fact_mask"][i] = True
        cat, num = out["fact_cat"][i], out["fact_num"][i]
        cat[fc["group"]] = ctx.loc("fact_group", r.group)
        cat[fc["attacker"]] = r.att + 1
        cat[fc["target"]] = r.tgt + 1
        move = r.move if r.move_known > 0 else None
        cat[fc["move"]] = ctx.did("moves", move)
        cat[fc["move_vec"]] = ctx.desc("moves", move)
        cat[fc["target_status"]] = ctx.loc("target_status", r.target_status)
        cat[fc["whatif"]] = ctx.loc("whatif", r.whatif)
        cat[fc["whatif_pos"]] = ctx.loc("active_pos", r.whatif_pos)
        num[fn["move_known"]] = r.move_known
        num[fn["known"]] = r.known
        if not r.known > 0:
            continue
        f = r.f
        nc = f.get("notComputed")
        num[fn["not_computed"]] = float(bool(nc))
        if nc:
            continue
        kind = f.get("kind")
        cat[fc["kind"]] = ctx.loc("fact_kind", kind or "")
        lo_hp, hi_hp = _hp_bounds(tok, r.tgt)
        rng = f.get("range")
        if rng:
            num[fn["dmg_lo"]] = _sat(rng["lo"] / hi_hp)
            num[fn["dmg_hi"]] = _sat(rng["hi"] / lo_hp)
            num[fn["crit_lo"]] = _sat(rng["critLo"] / hi_hp)
            num[fn["crit_hi"]] = _sat(rng["critHi"] / lo_hp)
            dealt = rng.get("dealt")
            if dealt and r.tgt < 6:
                num[fn["dealt_known"]] = 1.0
                num[fn["dealt_lo"]] = _sat(dealt["lo"] / hi_hp)
                num[fn["dealt_hi"]] = _sat(dealt["hi"] / lo_hp)
        num[fn["certain_ko"]] = float(bool(f.get("certainKO")))
        num[fn["possible_ko"]] = float(bool(f.get("possibleKO")))
        prob = f.get("prob")
        if isinstance(prob, dict) and not prob.get("notComputed") and prob.get("certainKO") is not None:
            num[fn["prob_known"]] = 1.0
            num[fn["p_certain_ko"]] = max(0.0, min(1.0, float(prob["certainKO"])))
            num[fn["p_possible_ko"]] = max(0.0, min(1.0, float(prob["possibleKO"])))
        acc = f.get("accuracy")
        if acc is True:
            num[fn["accuracy"]] = 1.0
            num[fn["always_hits"]] = 1.0
        elif isinstance(acc, (int, float)) and not isinstance(acc, bool):
            num[fn["accuracy"]] = max(0.0, min(1.0, acc / 100.0))
        tm = f.get("typeMod")
        if isinstance(tm, (int, float)) and not isinstance(tm, bool):
            num[fn["type_mod"]] = max(-4.0, min(4.0, float(tm)))
        fa = f.get("faster")
        if isinstance(fa, dict) and not fa.get("notComputed") and fa.get("faster") is not None:
            num[fn["faster_known"]] = 1.0
            num[fn["p_faster"]] = max(0.0, min(1.0, float(fa["faster"])))
            num[fn["p_slower"]] = max(0.0, min(1.0, float(fa["slower"])))
        num[fn["multi_hit"]] = float(bool(f.get("multiHit")))
