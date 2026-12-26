"""The Phase 4 observation encoder (closed-sheet ready) [C5, C7, C10-C12, C14].

    Encoder4(dictionary=None, schema=None)
        .encode(obs4, opts, *, hide_names=False) -> Position4 (a dict of numpy arrays, names and shapes from the
                                                    schema; .meta holds the names explain() uses)
        .explain(pos) -> {name: value}      names as tests/phase4/scripted.py describes them
        .shapes() -> {tensor: shape}
    shuffle_position(obs4, opts, seed) -> (obs4, opts)   team order and move order shuffled, options rewritten
    EncodeError                                          raised rather than encode anything unfaithfully

obs4 comes from engine/src/obs4 (only what the player is shown), opts from its options4 (the structured legal list).
Parts: schema (every tensor and column), board (Pokémon, moves, field), facts (fact rows and the closed-sheet rule),
options (option inputs), markers (known/unknown and the rules flag), history (track E2: the last two turns and the
counters), names (track E2: name hiding).

explain() names:
    <own|opp>:<Species>.<field>                   a Pokémon token column (Species as the sheet writes it)
    <own|opp>:<Species>.move[<moveid>].<field>    one of its moves; an unknown move under closed sheets is move[?1]...
    field.<field>
    fact[<group>|<attacker>|<target>|<moveid>].<field>       one fact row; a what-if row adds |place@a, |mega@b ...
    opt[<a|b>: <option>].<field>                  one field slot's option ('move nightshade 2', 'switch Incineroar')
    opt[<a option>, <b option>]                   a joint option: True
    opt[team <lead>+<lead>/<back>+<back>]         a team-preview option: True
    and the history track's names (hist[...]) when its module provides explain_history.
Values: categorical columns as their vocabulary key ('' none, '<unknown>', '<hidden>'; token references as the
token's name; fact links as the fact's name), numbers as the encoded float, flags as booleans, a confidence (schema
version 2: item_known, ability_known, move_known, a fact's known) as a boolean at 0 and 1 and as the number between.
"""
from __future__ import annotations

import copy
import random

import numpy as np

from .markers import EncodeError

__all__ = ["Encoder4", "EncodeError", "Position4", "shuffle_position"]

DTYPES = {"int64": np.int64, "float32": np.float32, "bool": np.bool_}


class Position4(dict):
    """A dict of numpy arrays (the schema's tensors) with `.meta`: the names explain() needs."""

    meta: dict


class Encoder4:
    def __init__(self, dictionary=None, schema=None):
        from . import board
        from . import schema as schema_mod

        if dictionary is None:
            from vespasian import dictionary as dmod

            dictionary = dmod.load()
        self.dictionary = dictionary
        self.schema = schema if schema is not None else schema_mod.build()
        if self.schema.get("dictionary_sha256") != dictionary.sha256:
            raise EncodeError("the schema was built for another dictionary")
        self.ctx = board.Ctx(dictionary, self.schema)
        self._shapes = {k: tuple(v["shape"]) for k, v in self.schema["tensors"].items()}
        self._fields_by_tensor: dict[str, list] = {}
        for f in self.schema["fields"]:
            self._fields_by_tensor.setdefault(f["tensor"], []).append(f)

    def shapes(self) -> dict:
        return dict(self._shapes)

    def _blank(self) -> Position4:
        pos = Position4()
        for k, t in self.schema["tensors"].items():
            pos[k] = np.zeros(t["shape"], dtype=DTYPES[t["dtype"]])
        return pos

    def encode(self, obs4: dict, opts: list, *, hide_names: bool = False) -> Position4:
        from . import board, facts, options

        if not isinstance(obs4, dict) or obs4.get("v") != 1:
            raise EncodeError("not a version-1 obs4")
        if obs4.get("side") not in ("p1", "p2"):
            raise EncodeError(f"obs4.side {obs4.get('side')!r}")
        pos = self._blank()
        meta: dict = {}
        tok = board.tokens(obs4)
        meta["tokens"] = list(tok.names)
        board.mons(self.ctx, obs4, pos, tok, meta)
        board.field(self.ctx, obs4, pos)
        rows = facts.rows(self.ctx, obs4, tok, meta)
        facts.fill(self.ctx, rows, tok, pos)
        meta["facts"] = [r.name for r in rows]
        options.fill(self.ctx, obs4, opts or [], tok, rows, pos, meta)
        self._history(obs4, tok, pos, meta)
        if hide_names:
            from . import names

            pos = _keep_meta(names.mask_names(pos, self.schema), meta)
        pos.meta = meta
        return pos

    def _history(self, obs4, tok, pos, meta) -> None:
        from . import history, schema_history

        if not schema_history.TENSORS:
            return
        token_of = {key: k for key, k in tok.by_key.items()}
        arrays = history.encode_history(obs4.get("history") or {}, token_of)
        for name, t in schema_history.TENSORS.items():
            if name not in arrays:
                raise EncodeError(f"history tensor {name} missing")
            a = np.asarray(arrays[name], dtype=DTYPES[t["dtype"]])
            if tuple(a.shape) != tuple(t["shape"]):
                raise EncodeError(f"history tensor {name} has shape {a.shape}, not {t['shape']}")
            pos[name] = a

    # ------------------------------------------------------------------------------------------ explain
    def _cat_value(self, f: dict, v: int, meta: dict):
        from . import schema as schema_mod

        vocab = f["vocab"]
        v = int(v)
        if vocab in schema_mod.DICT_VOCABS:
            if v == 0:
                return ""
            if v == 1:
                return "<unknown>"
            if v == 2:
                return "<hidden>"
            return self.ctx.names[vocab].get(v, f"<id {v}>")
        if vocab == "desc_vectors":
            return self.ctx.desc_name.get(v, "") if v else ""
        if vocab == "token":
            return meta["tokens"][v - 1] if v else ""
        if vocab == "fact_row":
            return meta["facts"][v - 1] if v else ""
        if vocab == "sopt_index":
            return v
        return schema_mod.VOCABS[vocab][v]

    def _value(self, f: dict, v, meta: dict):
        if f["kind"] == "cat":
            return self._cat_value(f, v, meta)
        if f["kind"] == "flag":
            return bool(v)
        if f["version"] == 2 and v in (0, 1):  # a confidence: known or unknown, no guess
            return bool(v)
        return float(v)

    def explain(self, pos: Position4) -> dict:
        meta = getattr(pos, "meta", None)
        if meta is None:
            raise EncodeError("explain() needs a Position4 from encode()")
        out: dict = {}
        tokens = meta["tokens"]
        for tensor in ("mon_cat", "mon_num"):
            for f in self._fields_by_tensor[tensor]:
                col = pos[tensor][:, f["column"]]
                for k, name in enumerate(tokens):
                    if name:
                        out[f"{name}.{f['name']}"] = self._value(f, col[k], meta)
        for tensor in ("move_cat", "move_num"):
            for f in self._fields_by_tensor[tensor]:
                col = pos[tensor][..., f["column"]]
                for k, name in enumerate(tokens):
                    for j, mid in enumerate(meta["moves"][k]):
                        if name and mid and pos["move_mask"][k, j]:
                            out[f"{name}.move[{mid}].{f['name']}"] = self._value(f, col[k, j], meta)
        for tensor in ("field_cat", "field_num"):
            for f in self._fields_by_tensor[tensor]:
                out[f"field.{f['name']}"] = self._value(f, pos[tensor][0, f["column"]], meta)
        for tensor in ("fact_cat", "fact_num"):
            for f in self._fields_by_tensor[tensor]:
                for i, name in enumerate(meta["facts"]):
                    out[f"{name}.{f['name']}"] = self._value(f, pos[tensor][i, f["column"]], meta)
        for tensor in ("sopt_cat", "sopt_num"):
            for f in self._fields_by_tensor[tensor]:
                for p in range(2):
                    for k, name in enumerate(meta["slot_opts"][p]):
                        out[f"opt[{'ab'[p]}: {name}].{f['name']}"] = self._value(f, pos[tensor][p, k, f["column"]], meta)
        for name in meta["joint"]:
            out[f"opt[{name}]"] = True
        for name in meta["preview"]:
            out[f"opt[{name}]"] = True
        from . import history

        if hasattr(history, "explain_history"):
            out.update(history.explain_history(pos, meta["tokens"]))
        return out


def _keep_meta(pos, meta):
    p = Position4(pos)
    p.meta = meta
    return p


# ---------------------------------------------------------------------------------------------- shuffle (4.26b)
def shuffle_position(obs4: dict, opts: list, seed: int):
    """The same position with each side's Pokémon list and each Pokémon's move list in a random order (seeded), and
    every option rewritten to match (request indexes and move indexes). Field positions, sheet indexes (the facts'
    references) and every value stay as they are."""
    rng = random.Random(seed)
    o = copy.deepcopy(obs4)
    own_perm = list(range(len(o["own"])))
    rng.shuffle(own_perm)  # new position i holds old own_perm[i]
    o["own"] = [o["own"][i] for i in own_perm]
    opp_perm = list(range(len(o["opp"])))
    rng.shuffle(opp_perm)
    o["opp"] = [o["opp"][i] for i in opp_perm]
    if o.get("revealed") is not None:
        o["revealed"] = [o["revealed"][i] for i in opp_perm]
    new_of_old = {old: new for new, old in enumerate(own_perm)}
    move_maps = {}
    for side in ("own", "opp"):
        for i, m in enumerate(o[side]):
            mv = m.get("moves") or []
            perm = list(range(len(mv)))
            rng.shuffle(perm)
            m["moves"] = [mv[j] for j in perm]
            belief = m.get("belief")
            if side == "opp" and belief and belief.get("moves"):
                rng.shuffle(belief["moves"])
            if side == "own":
                move_maps[i] = {old: new for new, old in enumerate(perm)}
    out_opts = []
    for op in copy.deepcopy(opts):
        if op.get("kind") == "preview":
            op["bring"] = [new_of_old[b] for b in op["bring"]]
            op["lead"] = [new_of_old[b] for b in op["lead"]]
        else:
            for pos, s in enumerate(op.get("slots") or []):
                if s.get("type") == "switch":
                    s["to"] = new_of_old[s["to"]]
                elif s.get("type") == "move":
                    actor = next((i for i, m in enumerate(o["own"]) if m.get("position") == pos), None)
                    if actor is not None and s.get("move") is not None:
                        s["move"] = move_maps[actor][s["move"]]
        op.pop("choice", None)
        out_opts.append(op)
    return o, out_opts
