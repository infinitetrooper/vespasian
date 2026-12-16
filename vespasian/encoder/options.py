"""Each legal option's inputs (check 4.7; reading 9), padded to fixed sizes with masks.

Turn decisions: each field slot's distinct options (up to 26: 4 moves x 3 targets x with / without Mega, plus 2
switches) with their inputs (kind, the acting token, the move and its description row, the target token and a target
code, the token switching in, the option's fact rows, Mega), and the joint options as pairs of indexes into the two
slots' lists (676 = 26 x 26 at most). Team preview: the 90 bring-4 / lead-2 choices as four tokens (two leads, two
in the back). Options come from engine/src/obs4's options4 (the structured legal list of engine/src/opts.js:
Pokémon by request index = the observation's own list, moves by index into the Pokémon's move list).

    fill(ctx, obs4, opts, tok, fact_rows, out, meta)
    slot_name(slot, tok, obs4) -> str     'move nightshade 2', 'move heatwave mega', 'switch Incineroar', 'pass'
"""
from __future__ import annotations

from . import schema as S
from .board import Ctx, Tokens, toid
from .markers import EncodeError


def slot_name(s: dict, tok: Tokens) -> str:
    t = s.get("type")
    if t == "move":
        out = f"move {toid(s['id'])}"
        if s.get("target") is not None:
            out += f" {s['target']}"
        if s.get("mega"):
            out += " mega"
        return out
    if t == "switch":
        return f"switch {tok.names[s['to']].split(':', 1)[1]}"
    if t == "pass":
        return "pass"
    raise EncodeError(f"unknown slot option {s!r}")


# Request move ids that are not moves of the dex (and so not in the dictionary, 4.21): encoded as move 'none'.
NOT_MOVES = frozenset({"recharge"})


def _target(s: dict, pos: int, tok: Tokens) -> tuple[int, str]:
    loc = s.get("target")
    if loc is None:
        return 0, "auto"
    if loc > 0:
        t = tok.opp_pos.get(loc - 1)
        return (t + 1, "foe") if t is not None else (0, "foe_empty")
    p = -loc - 1
    t = tok.own_pos.get(p)
    if p == pos:
        return (t + 1 if t is not None else 0), "self"
    return (t + 1, "ally") if t is not None else (0, "ally_empty")


def _links(rows, actor: int, move: str, code: str, target_tok: int, tok: Tokens) -> list[int]:
    """Fact rows (1-based slot numbers) of this move by this actor on the field as it stands: against the chosen foe,
    or, when the move has no chosen target, against the foe in field position a, then b. An option aimed at its own
    side has none (facts are about the foes)."""
    if code == "foe":
        foes = [target_tok - 1]
    elif code == "auto":
        foes = [tok.opp_pos[p] for p in (0, 1) if p in tok.opp_pos]
    else:
        return []
    out = []
    for t in foes:
        for i, r in enumerate(rows):
            if r.group == "active" and not r.whatif and r.att == actor and r.move == move and r.tgt == t:
                out.append(i + 1)
                break
    return out


def fill(ctx: Ctx, obs4: dict, opts: list, tok: Tokens, rows: list, out: dict, meta: dict) -> None:
    C = ctx.cols
    preview = bool(obs4.get("preview"))
    meta["slot_opts"] = [[], []]
    meta["joint"] = []
    meta["preview"] = []
    if preview:
        if len(opts) > S.N_PREVIEW:
            raise EncodeError(f"{len(opts)} team-preview options, more than {S.N_PREVIEW}")
        pc = C["preview_opt"]
        for i, o in enumerate(opts):
            if o.get("kind") != "preview":
                raise EncodeError("a turn option at team preview")
            lead, bring = list(o["lead"]), list(o["bring"])
            back = [b for b in bring if b not in lead]
            if len(lead) != 2 or len(back) != 2:
                raise EncodeError(f"team-preview option {o!r} is not bring 4, lead 2")
            out["preview_mask"][i] = True
            row = out["preview_opt"][i]
            for col, b in zip(("lead1", "lead2", "back1", "back2"), lead + back):
                if tok.mons[b] is None:
                    raise EncodeError(f"team-preview option names Pokémon {b}, not in the observation")
                row[pc[col]] = b + 1
            ln = sorted(tok.names[b].split(":", 1)[1] for b in lead)
            bn = sorted(tok.names[b].split(":", 1)[1] for b in back)
            meta["preview"].append(f"team {'+'.join(ln)}/{'+'.join(bn)}")
        return
    sc, sn = C["sopt_cat"], C["sopt_num"]
    index = [{}, {}]
    if len(opts) > S.N_JOINT:
        raise EncodeError(f"{len(opts)} joint options, more than {S.N_JOINT}")
    for j, o in enumerate(opts):
        slots = o.get("slots")
        if not slots or len(slots) != 2:
            raise EncodeError(f"turn option {o!r} does not have two slots")
        pair = []
        for pos, s in enumerate(slots):
            name = slot_name(s, tok)
            if name not in index[pos]:
                k = len(index[pos])
                if k >= S.N_SOPT:
                    raise EncodeError(f"more than {S.N_SOPT} options for field slot {pos}")
                index[pos][name] = k
                meta["slot_opts"][pos].append(name)
                out["sopt_mask"][pos, k] = True
                cat, num = out["sopt_cat"][pos, k], out["sopt_num"][pos, k]
                cat[sc["kind"]] = ctx.loc("opt_kind", s["type"])
                actor = tok.own_pos.get(pos)
                cat[sc["actor"]] = 0 if actor is None else actor + 1
                if s["type"] == "move":
                    if actor is None:
                        raise EncodeError(f"a move option for empty field slot {pos}")
                    mid = toid(s["id"])
                    # Showdown's 'Recharge' (the turn after Hyper Beam) is no move of the dex: move and vector 'none'
                    key = "" if mid in NOT_MOVES else mid
                    cat[sc["move"]] = ctx.did("moves", key)
                    cat[sc["move_vec"]] = ctx.desc("moves", key)
                    t, code = _target(s, pos, tok)
                    cat[sc["target"]] = t
                    cat[sc["target_code"]] = ctx.loc("target_code", code)
                    links = _links(rows, actor, mid, code, t, tok)
                    for col, v in zip(("fact_link1", "fact_link2"), links):
                        cat[sc[col]] = v
                    num[sn["mega"]] = float(bool(s.get("mega")))
                elif s["type"] == "switch":
                    to = s["to"]
                    if not (0 <= to < 6) or tok.mons[to] is None:
                        raise EncodeError(f"switch to Pokémon {to}, not in the observation")
                    cat[sc["switch_in"]] = to + 1
            pair.append(index[pos][name])
        out["joint_mask"][j] = True
        out["joint"][j, C["joint"]["a"]] = pair[0]
        out["joint"][j, C["joint"]["b"]] = pair[1]
        meta["joint"].append(", ".join(meta["slot_opts"][p][pair[p]] for p in range(2)))
