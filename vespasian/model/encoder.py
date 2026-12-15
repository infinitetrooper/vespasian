"""The thin encoder (Phase 2): a decision from the engine (obs + structured options, JSON from the worker) ->
the model's input rows (vespasian/model/batch.py's EncodedBatch).

    enc = Encoder()                           vocabulary from `node engine/tools/dex_dump.js` (Showdown's
                                              Champions ids), read once per process
    pos = enc.encode(obs, opts, opp=None)     one position (a Position: plain numpy arrays, cheap to make)
    batch = enc.collate([pos, ...])           -> EncodedBatch (one row per position, option lists padded)
    shuffle_position(obs, opts, opp, seed)    -> (obs, opts, opp) with each side's Pokémon order and each
                                              Pokémon's move order shuffled and the options rewritten to
                                              match (same options, same order) [C6], for check 2.2e

Inputs (engine/src/obs.js and engine/src/opts.js; the decide frames of the worker's match mode and the rows
of engine/tools/sample_positions.js carry both):
    obs    the player's observation: own[6] in request order (own[i] is request index i), opp[6] in open-
           sheet order, field, megaUsed, turn
    opts   opts[i] describes actions[i] (the legal joint options, in the order the engine listed them)
    opp    the opponent's decision in the same round, {obs, opts, ...} (its own observation and options), or
           None. Used only for the opponent-prediction rows (osopt / oopt_ix / opv) [C9]; nothing the model
           reads to choose its action comes from it (the policy reads only tokens and the player's options).

Option order is kept: option i of the batch row is actions[i] (and the opponent's option j is its
actions[j]), so a policy index is an index into the frame's actions list and a label is an index into the
opponent's.

Tokens (no position embedding anywhere: list order carries no meaning):
    0-5    the player's Pokémon in obs.own order        6-11   the opponent's in obs.opp order
    12     the field
Pokémon token, categorical (batch.TOK_CAT_COLUMNS): species, item, ability, type1, type2 (current types),
    status, state (STATE_*), position (0 off the field, 1 / 2 = field slot a / b), side (0 own, 1 opponent),
    last move used since it came in. Ids not in the vocabulary read UNK (1); 0 means none.
Pokémon token, numeric (TOK_NUM): HP fraction, the 7 boosts / 6, base stats / 150, own stats / 250 and own
    max HP / 250 (0 for the opponent: its spread is hidden [B2, C11]), Mega flags (is Mega, can Mega, holds a
    Mega Stone, fainted), rule counters (Protect streak, turns on the field, locked into a move), and the Mega
    form a stone would give (present, attack, special attack, mean defence, speed / 150).
Field token: weather and terrain (categorical); numeric FIELD_NUM: Trick Room, Tailwind and screens per side,
    turn / 150, Mega used per side, other side conditions per side, other field effects, team preview.
Moves (mv_*): move id, type, category, target kind; numeric MOVE_NUM: base power / 150, accuracy / 100,
    always hits, priority / 5, PP fraction and whether it is known, disabled, the move it is locked into.

Options. A turn option's slot part is (kind, actor, move, other, tcode, mega) (batch.OPT_FIELDS):
    actor  the token standing in that field slot (found by its position, so it survives a shuffle)
    move   the actor's move with the option's move id (by id, not by the request's move index: a locked
           Pokémon's request lists only the locked move, and Struggle is on no list; such a move gets -1)
    other  the target token of a move, or the token switched in
    tcode  TC_*: the target read from the acting side's point of view (no target, a foe, the ally, itself,
           an empty foe slot, an empty ally slot)
The opponent's options are mapped onto the player's opponent tokens by species (the base-species `key`,
unique within a team) and onto moves by move id. Showdown's target locations are given from the acting
side's point of view, so for the opponent they are flipped: its positive locations (its foes) are the
player's own field slots, its negative ones its own (the player's opponent tokens).
Team preview: pv[i] = (lead, lead, back, back) as own token indices; the opponent's opv as tokens 6-11.
"""
from __future__ import annotations

import copy
import hashlib
import json
import random
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import torch

from vespasian.model.batch import (
    C_MV, C_TOK, F_FIELD, F_MV, F_TOK, FIELD, FIELD_CAT_SIZES, K, KIND_MOVE, KIND_PASS, KIND_SWITCH, MV_CAT_SIZES,
    N_MONS, N_MOVES, N_TOKENS, OPT_PAD, TOK_CAT_COLUMNS, TOK_CAT_SIZES, EncodedBatch,
)

ROOT = Path(__file__).resolve().parents[2]
DEX_DUMP = ROOT / "engine" / "tools" / "dex_dump.js"

NONE, UNK = 0, 1  # every vocabulary: 0 = none / not applicable, 1 = unknown id, known ids from 2

# target codes (batch.TCODE_SIZE = 8)
TC_NA, TC_NOTARGET, TC_FOE, TC_ALLY, TC_SELF, TC_FOE_EMPTY, TC_ALLY_EMPTY = 0, 1, 2, 3, 4, 5, 6

# state column
STATE_OWN_IN, STATE_OWN_LEFT, STATE_OWN_FAINTED = 2, 3, 4
STATE_OPP_FIELD, STATE_OPP_BROUGHT, STATE_OPP_UNSEEN, STATE_OPP_FAINTED = 5, 6, 7, 8

STATUS = {"": NONE, "brn": 2, "par": 3, "slp": 4, "frz": 5, "psn": 6, "tox": 7}
WEATHER = {"": NONE, "sunnyday": 2, "raindance": 3, "sandstorm": 4, "snowscape": 5, "snow": 5, "hail": 5,
           "desolateland": 6, "primordialsea": 7, "deltastream": 8}
TERRAIN = {"": NONE, "electricterrain": 2, "grassyterrain": 3, "mistyterrain": 4, "psychicterrain": 5}
CATEGORY = {"Physical": 1, "Special": 2, "Status": 3}  # MV_CAT_SIZES[2] = 4; anything else 0
MOVE_TARGETS = ("normal", "any", "self", "allAdjacentFoes", "allAdjacent", "adjacentAlly", "adjacentAllyOrSelf",
                "adjacentFoe", "all", "allySide", "foeSide", "allies", "randomNormal", "scripted")
TARGET = {t: i + 2 for i, t in enumerate(MOVE_TARGETS)}
SCREENS = ("reflect", "lightscreen", "auroraveil")
BOOSTS = ("atk", "def", "spa", "spd", "spe", "accuracy", "evasion")
STATS6 = ("hp", "atk", "def", "spa", "spd", "spe")
STATS5 = ("atk", "def", "spa", "spd", "spe")

# numeric columns, in order (len == F_TOK / F_FIELD / F_MV)
TOK_NUM = (("hp_frac",) + tuple(f"boost_{b}" for b in BOOSTS) + tuple(f"base_{s}" for s in STATS6)
           + tuple(f"stat_{s}" for s in STATS5) + ("maxhp", "is_mega", "can_mega", "mega_stone", "fainted",
                                                   "protect_streak", "turns_on_field", "locked",
                                                   "mega_form", "mega_atk", "mega_spa", "mega_def", "mega_spe"))
FIELD_NUM = ("trick_room", "tailwind_own", "tailwind_opp") + tuple(f"{s}_own" for s in SCREENS) \
    + tuple(f"{s}_opp" for s in SCREENS) + ("turn", "mega_used_own", "mega_used_opp", "side_other_own",
                                             "side_other_opp", "pseudo_other", "preview")
MOVE_NUM = ("power", "accuracy", "always_hits", "priority", "pp_frac", "pp_known", "disabled", "locked")
assert len(TOK_NUM) == F_TOK and len(FIELD_NUM) == F_FIELD and len(MOVE_NUM) == F_MV

_COL = {name: i for i, name in enumerate(TOK_CAT_COLUMNS)}


class EncodeError(ValueError):
    """A decision that can't be encoded faithfully (for example an opponent Pokémon missing from the
    player's view of the opponent's sheet). Never silently encoded as something else."""


# ---------------------------------------------------------------------------------------------- vocabulary
@lru_cache(maxsize=1)
def dex_ids() -> dict:
    """Showdown's Champions ids, from engine/tools/dex_dump.js (sorted lists per kind)."""
    out = subprocess.run(["node", str(DEX_DUMP)], cwd=ROOT, capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        raise RuntimeError(f"dex_dump.js failed: {out.stderr.strip()}")
    return json.loads(out.stdout)


def _toid(s) -> str:
    return "".join(ch for ch in str(s or "").lower() if ch.isalnum())


class Vocab:
    """id -> index: 0 for '' (none), 1 for an id not in the list (UNK), 2.. for the list's ids in order."""

    def __init__(self, ids, size: int, name: str):
        ids = list(ids)
        if len(ids) + 2 > size:
            raise ValueError(f"{name} vocabulary has {len(ids)} ids; the model's table holds {size - 2}")
        self.name, self.size = name, size
        self.index = {x: i + 2 for i, x in enumerate(ids)}
        self.unknown: dict[str, int] = {}
        self._alias: dict[str, int] = {}  # other spellings ('Fire' for 'fire') -> index, filled on first use

    def known(self, x) -> bool:
        return x in self.index or _toid(x) in self.index

    def __call__(self, x, note: bool = True) -> int:
        if not x:
            return NONE
        i = self.index.get(x)
        if i is None:
            i = self._alias.get(x)
            if i is None:
                i = self._alias[x] = self.index.get(_toid(x), UNK)
        if i == UNK:
            if note:
                self.unknown[x] = self.unknown.get(x, 0) + 1
            return UNK
        return i


# ---------------------------------------------------------------------------------------------- positions
@dataclass
class Position:
    """One encoded position (numpy arrays; see EncodedBatch for the meaning of each)."""
    tok_cat: np.ndarray      # int64 [13, C_TOK]
    tok_num: np.ndarray      # float32 [13, F_TOK]
    mv_cat: np.ndarray       # int64 [12, 4, C_MV]
    mv_num: np.ndarray       # float32 [12, 4, F_MV]
    mv_mask: np.ndarray      # bool [12, 4]
    preview: bool
    sopt: np.ndarray         # int64 [2, S, K]
    opt_ix: np.ndarray       # int64 [N, 2]
    pv: np.ndarray           # int64 [N, 4]
    osopt: np.ndarray        # int64 [2, So, K]
    oopt_ix: np.ndarray      # int64 [P, 2]
    opv: np.ndarray          # int64 [P, 4]

    @property
    def n_options(self) -> int:
        return int(self.opt_ix.shape[0])

    @property
    def n_opp_options(self) -> int:
        return int(self.oopt_ix.shape[0])

    def key(self) -> str:
        """A hash of this position as the model sees it, the same whatever the order of each side's
        Pokémon, of each Pokémon's moves and of the option list (the model can't tell those orders apart
        [C6]). Two positions with the same key are the same input. The opponent's options are not part of
        it (they are a training target's support, not an input to the policy)."""
        mv = [b"".join(sorted(self.mv_cat[t, j].tobytes() + self.mv_num[t, j].tobytes() + bytes([int(self.mv_mask[t, j])])
                              for j in range(N_MOVES))) for t in range(N_MONS)]
        tok = [self.tok_cat[t].tobytes() + self.tok_num[t].tobytes() + mv[t] for t in range(N_MONS)]
        th = [hashlib.sha256(x).hexdigest() for x in tok]

        def ref(t):
            return th[t] if 0 <= t < N_MONS else "-"

        def move_ref(t, m):
            if t < 0 or m < 0:
                return "-"
            return hashlib.sha256(self.mv_cat[t, m].tobytes() + self.mv_num[t, m].tobytes()).hexdigest()

        def slot(o):
            kind, actor, move, other, tcode, mega = (int(x) for x in o)
            return (kind, ref(actor), move_ref(actor, move), ref(other), tcode, mega)

        if self.preview:
            options = sorted(json.dumps([sorted(ref(int(t)) for t in row[:2]), sorted(ref(int(t)) for t in row[2:])])
                             for row in self.pv)
        else:
            options = sorted(json.dumps([slot(self.sopt[0, a]), slot(self.sopt[1, b])]) for a, b in self.opt_ix)
        payload = json.dumps({"own": sorted(th[:6]), "opp": sorted(th[6:]),
                              "field": [self.tok_cat[FIELD].tolist(), self.tok_num[FIELD].tolist()],
                              "preview": bool(self.preview), "options": options})
        return hashlib.sha256(payload.encode()).hexdigest()


def _factor(joint) -> tuple[np.ndarray, np.ndarray]:
    """Explicit joint options [(slot_a, slot_b), ...] -> (sopt [2, S, K], ix [N, 2]); as batch.factor_options."""
    lists = ([], [])
    where = ({}, {})
    ix = np.zeros((len(joint), 2), dtype=np.int64)
    for n, pair in enumerate(joint):
        for s in (0, 1):
            key = pair[s]
            i = where[s].get(key)
            if i is None:
                i = where[s][key] = len(lists[s])
                lists[s].append(key)
            ix[n, s] = i
    S = max(len(lists[0]), len(lists[1]))
    sopt = np.tile(np.array(OPT_PAD, dtype=np.int64), (2, S, 1))
    for s in (0, 1):
        if lists[s]:
            sopt[s, :len(lists[s])] = np.array(lists[s], dtype=np.int64)
    return sopt, ix


_EMPTY_SOPT = np.zeros((2, 0, K), dtype=np.int64)


# ---------------------------------------------------------------------------------------------- the encoder
class Encoder:
    def __init__(self, ids: dict | None = None):
        ids = ids or dex_ids()
        self.species = Vocab(ids["species"], TOK_CAT_SIZES[_COL["species"]], "species")
        self.items = Vocab(ids["items"], TOK_CAT_SIZES[_COL["item"]], "items")
        self.abilities = Vocab(ids["abilities"], TOK_CAT_SIZES[_COL["ability"]], "abilities")
        self.types = Vocab(ids["types"], min(TOK_CAT_SIZES[_COL["type1"]], MV_CAT_SIZES[1]), "types")
        self.moves = Vocab(ids["moves"], min(MV_CAT_SIZES[0], TOK_CAT_SIZES[_COL["last_move"]]), "moves")
        self.unmapped: dict[str, int] = {}  # option move ids not on the actor's move list (e.g. Struggle)
        self.by_base: dict[str, int] = {}  # species ids read as their base species, with counts
        self.counts = {"positions": 0, "unmapped_moves": 0, "unmapped_opp_moves": 0, "species_by_base": 0}

    # ---- public ----
    def encode(self, obs: dict, opts: list, opp: dict | None = None) -> Position:
        if len(obs["own"]) != 6 or len(obs["opp"]) != 6:
            raise EncodeError(f"an observation has 6 Pokémon a side, got {len(obs['own'])} / {len(obs['opp'])}")
        if not opts:
            raise EncodeError("a decision has at least one option")
        # filled as Python lists (much faster than item-by-item numpy writes), converted once at the end
        tok_cat = [[0] * C_TOK for _ in range(N_TOKENS)]
        tok_num = [[0.0] * F_TOK for _ in range(N_TOKENS)]
        mv_cat = [[[0] * C_MV for _ in range(N_MOVES)] for _ in range(N_MONS)]
        mv_num = [[[0.0] * F_MV for _ in range(N_MOVES)] for _ in range(N_MONS)]
        mv_mask = [[False] * N_MOVES for _ in range(N_MONS)]
        for t, mon in enumerate(obs["own"]):
            self._mon(mon, t, 0, tok_cat, tok_num, mv_cat, mv_num, mv_mask)
        for j, mon in enumerate(obs["opp"]):
            self._mon(mon, 6 + j, 1, tok_cat, tok_num, mv_cat, mv_num, mv_mask)
        preview = opts[0].get("kind") == "preview"
        self._field(obs, preview, tok_cat, tok_num)
        tok_cat = np.array(tok_cat, dtype=np.int64)
        tok_num = np.array(tok_num, dtype=np.float32)
        mv_cat = np.array(mv_cat, dtype=np.int64)
        mv_num = np.array(mv_num, dtype=np.float32)
        mv_mask = np.array(mv_mask, dtype=bool)

        view = _View(obs)
        if preview:
            pv = np.array([_preview_row(o, lambda i: i) for o in opts], dtype=np.int64)
            sopt, ix = _EMPTY_SOPT, np.zeros((len(opts), 2), dtype=np.int64)
        else:
            joint = [tuple(self._slot(o["slots"][p], p, view, foe_side=False) for p in (0, 1)) for o in opts]
            sopt, ix = _factor(joint)
            pv = np.zeros((len(opts), 4), dtype=np.int64)

        osopt, oix, opv = self._opp_arrays(obs, preview, opp, view)
        self.counts["positions"] += 1
        return Position(tok_cat, tok_num, mv_cat, mv_num, mv_mask, preview, sopt, ix, pv, osopt, oix, opv)

    def opp_part(self, obs: dict, opts: list, opp: dict | None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Only the opponent-prediction arrays (osopt, oopt_ix, opv) of encode(obs, opts, opp), without
        encoding the rest again: the self-play actor encodes a decision with opp=None when it acts (the
        action never depends on the opponent's options) and adds these once the opponent's decision of the
        same round is known. encode(obs, opts, opp) gives exactly the same arrays."""
        if not opts:
            raise EncodeError("a decision has at least one option")
        return self._opp_arrays(obs, opts[0].get("kind") == "preview", opp, _View(obs))

    def _opp_arrays(self, obs, preview, opp, view):
        if opp is None or not opp.get("opts"):
            return _EMPTY_SOPT, np.zeros((0, 2), dtype=np.int64), np.zeros((0, 4), dtype=np.int64)
        oopts = opp["opts"]
        if (oopts[0].get("kind") == "preview") != preview:
            raise EncodeError("the opponent's decision in the same round is of a different kind")
        okey = _OppKeys(obs, opp["obs"])
        if preview:
            opv = np.array([_preview_row(o, okey.token) for o in oopts], dtype=np.int64)
            return _EMPTY_SOPT, np.zeros((len(oopts), 2), dtype=np.int64), opv
        joint = [tuple(self._opp_slot(o["slots"][p], p, view, okey) for p in (0, 1)) for o in oopts]
        osopt, oix = _factor(joint)
        return osopt, oix, np.zeros((len(oopts), 4), dtype=np.int64)

    def collate(self, positions) -> EncodedBatch:
        return collate(positions)

    def batch(self, rows) -> EncodedBatch:
        """rows: dicts with obs, opts and optionally opp -> EncodedBatch."""
        return collate([self.encode(r["obs"], r["opts"], r.get("opp")) for r in rows])

    def unknown_ids(self) -> dict:
        """Ids met that are not in the vocabulary (each encoded as UNK), with counts."""
        return {v.name: dict(v.unknown) for v in (self.species, self.items, self.abilities, self.types, self.moves)
                if v.unknown}

    # ---- tokens ----
    def _mon(self, mon, t, side, tok_cat, tok_num, mv_cat, mv_num, mv_mask):
        c = tok_cat[t]
        sp = self.species(mon.get("species"), note=False)
        if sp == UNK and mon.get("key") and self.species.known(mon["key"]):
            # a cosmetic form (e.g. Florges-Yellow) is not in Showdown's species list; it plays exactly as
            # its base species, so it is read as that species (counted)
            sp = self.species(mon["key"])
            self.counts["species_by_base"] += 1
            self.by_base[mon.get("species")] = self.by_base.get(mon.get("species"), 0) + 1
        elif sp == UNK:
            self.species(mon.get("species"))  # noted as unknown
        c[_COL["species"]] = sp
        c[_COL["item"]] = self.items(mon.get("item"))
        c[_COL["ability"]] = self.abilities(mon.get("ability"))
        types = mon.get("types") or []
        c[_COL["type1"]] = self.types(types[0]) if len(types) > 0 else NONE
        c[_COL["type2"]] = self.types(types[1]) if len(types) > 1 else NONE
        c[_COL["status"]] = STATUS.get(mon.get("status") or "", UNK)
        fainted = bool(mon.get("fainted"))
        if side == 0:
            state = STATE_OWN_FAINTED if fainted else (STATE_OWN_IN if mon.get("brought", True) else STATE_OWN_LEFT)
        else:
            seen = mon.get("seen")
            state = STATE_OPP_FAINTED if fainted else {"field": STATE_OPP_FIELD, "brought": STATE_OPP_BROUGHT,
                                                       "unseen": STATE_OPP_UNSEEN}.get(seen, UNK)
        c[_COL["state"]] = state
        pos = mon.get("position")
        c[_COL["position"]] = 0 if pos is None else int(pos) + 1
        c[_COL["side"]] = side
        ctr = mon.get("counters") or {}
        c[_COL["last_move"]] = self.moves(ctr.get("lastMove") or "")

        x = tok_num[t]
        x[0] = float(mon.get("hpFrac") or 0.0)
        boosts = mon.get("boosts") or {}
        for i, b in enumerate(BOOSTS):
            x[1 + i] = float(boosts.get(b, 0)) / 6.0
        base = mon.get("baseStats") or {}
        for i, s in enumerate(STATS6):
            x[8 + i] = float(base.get(s, 0)) / 150.0
        stats = mon.get("stats") or {}
        if side == 0:
            for i, s in enumerate(STATS5):
                x[14 + i] = float(stats.get(s, 0) or 0) / 250.0
            x[19] = float(mon.get("maxhp") or 0) / 250.0
        x[20] = float(bool(mon.get("isMega")))
        x[21] = float(bool(mon.get("canMega")))
        x[22] = float(bool(mon.get("megaStone")))
        x[23] = float(fainted)
        x[24] = min(float(ctr.get("protectStreak") or 0), 3.0) / 3.0
        x[25] = min(float(ctr.get("turnsOnField") or 0), 10.0) / 10.0
        locked = ctr.get("locked") or ""
        x[26] = float(bool(locked))
        mf = mon.get("megaForm")
        if mf:
            mb = mf.get("baseStats") or {}
            x[27] = 1.0
            x[28] = float(mb.get("atk", 0)) / 150.0
            x[29] = float(mb.get("spa", 0)) / 150.0
            x[30] = (float(mb.get("def", 0)) + float(mb.get("spd", 0))) / 300.0
            x[31] = float(mb.get("spe", 0)) / 150.0

        moves = mon.get("moves") or []
        if len(moves) > N_MOVES:
            raise EncodeError(f"{mon.get('species')} has {len(moves)} moves")
        for j, mv in enumerate(moves):
            mv_mask[t][j] = True
            mc = mv_cat[t][j]
            mc[0] = self.moves(mv.get("id"))
            mc[1] = self.types(mv.get("type"))
            mc[2] = CATEGORY.get(mv.get("category"), NONE)
            mc[3] = TARGET.get(mv.get("target"), UNK) if mv.get("target") else NONE
            mn = mv_num[t][j]
            mn[0] = float(mv.get("basePower") or 0) / 150.0
            mn[1] = float(mv.get("accuracy") or 0) / 100.0
            mn[2] = float(bool(mv.get("alwaysHits")))
            mn[3] = float(mv.get("priority") or 0) / 5.0
            pp, maxpp = mv.get("pp"), mv.get("maxpp")
            if pp is not None and maxpp:
                mn[4] = float(pp) / float(maxpp)
                mn[5] = 1.0
            mn[6] = float(bool(mv.get("disabled")))
            mn[7] = float(bool(locked) and mv.get("id") == locked)

    def _field(self, obs, preview, tok_cat, tok_num):
        f = obs.get("field") or {}
        tok_cat[FIELD][0] = WEATHER.get(_toid(f.get("weather")), UNK)
        tok_cat[FIELD][1] = TERRAIN.get(_toid(f.get("terrain")), UNK)
        assert FIELD_CAT_SIZES == (16, 16)
        x = tok_num[FIELD]
        x[0] = float(bool(f.get("trickRoom")))
        tw = f.get("tailwind") or {}
        x[1], x[2] = float(bool(tw.get("own"))), float(bool(tw.get("opp")))
        scr = f.get("screens") or {}
        for i, s in enumerate(SCREENS):
            x[3 + i] = float(s in (scr.get("own") or []))
            x[6 + i] = float(s in (scr.get("opp") or []))
        x[9] = min(float(obs.get("turn") or 0), 150.0) / 150.0
        mu = obs.get("megaUsed") or {}
        x[10], x[11] = float(bool(mu.get("own"))), float(bool(mu.get("opp")))
        sc = f.get("sideConditions") or {}
        known = set(SCREENS) | {"tailwind"}
        x[12] = len([c for c in (sc.get("own") or []) if c not in known]) / 3.0
        x[13] = len([c for c in (sc.get("opp") or []) if c not in known]) / 3.0
        x[14] = len([p for p in (f.get("pseudo") or []) if p != "trickroom"]) / 3.0
        x[15] = float(preview)

    # ---- options ----
    def _move_index(self, mon, move_id) -> int:
        for j, mv in enumerate(mon.get("moves") or []):
            if mv.get("id") == move_id:
                return j
        return -1

    def _slot(self, s, p, view, foe_side):
        """The player's own slot option s for field slot p."""
        typ = s.get("type")
        if typ == "pass":
            return (KIND_PASS, -1, -1, -1, 0, 0)
        actor = view.own_at(p)
        if actor < 0:
            raise EncodeError(f"no own Pokémon in field slot {p} for a {typ} option")
        if typ == "switch":
            to = int(s["to"])
            if not 0 <= to < 6:
                raise EncodeError(f"switch to request index {to}")
            return (KIND_SWITCH, actor, -1, to, 0, 0)
        if typ != "move":
            raise EncodeError(f"unknown slot option type {typ!r}")
        move = self._move_index(view.obs["own"][actor], s.get("id"))
        if move < 0:
            self.counts["unmapped_moves"] += 1
            self.unmapped[s.get("id")] = self.unmapped.get(s.get("id"), 0) + 1
        other, tcode = _target(s.get("target"), p, actor, foe_at=view.opp_at, ally_at=view.own_at, foe_base=6,
                               ally_base=0)
        return (KIND_MOVE, actor, move, other, tcode, int(bool(s.get("mega"))))

    def _opp_slot(self, s, p, view, okey):
        """The opponent's slot option s for its field slot p, in the player's tokens (sides flipped)."""
        typ = s.get("type")
        if typ == "pass":
            return (KIND_PASS, -1, -1, -1, 0, 0)
        actor = okey.actor(p)
        if typ == "switch":
            return (KIND_SWITCH, actor, -1, okey.token(int(s["to"])), 0, 0)
        if typ != "move":
            raise EncodeError(f"unknown slot option type {typ!r}")
        move = self._move_index(view.obs["opp"][actor - 6], s.get("id"))
        if move < 0:
            self.counts["unmapped_opp_moves"] += 1
            self.unmapped[s.get("id")] = self.unmapped.get(s.get("id"), 0) + 1
        # the opponent's foes are the player's own slots; its allies are the player's opponent tokens
        other, tcode = _target(s.get("target"), p, actor, foe_at=view.own_at, ally_at=view.opp_at, foe_base=0,
                               ally_base=6)
        return (KIND_MOVE, actor, move, other, tcode, int(bool(s.get("mega"))))


def _target(loc, p, actor, foe_at, ally_at, foe_base, ally_base):
    """Showdown's target location (from the acting side's point of view) -> (target token, target code).
    foe_at / ally_at(slot) give the token on that side's field slot (-1 if empty)."""
    if loc is None:
        return -1, TC_NOTARGET
    loc = int(loc)
    if loc > 0:
        t = foe_at(loc - 1)
        return (t, TC_FOE) if t >= 0 else (-1, TC_FOE_EMPTY)
    if loc < 0:
        slot = -loc - 1
        if slot == p:
            return actor, TC_SELF
        t = ally_at(slot)
        return (t, TC_ALLY) if t >= 0 else (-1, TC_ALLY_EMPTY)
    raise EncodeError("target location 0")


def _preview_row(o, token) -> list[int]:
    """A preview option {bring: [4], lead: [2]} (request indices) -> (lead, lead, back, back) tokens."""
    bring, lead = list(o["bring"]), list(o["lead"])
    if len(bring) != 4 or len(lead) != 2 or not set(lead) <= set(bring):
        raise EncodeError(f"bad preview option {o}")
    back = [i for i in bring if i not in lead]
    return [token(int(i)) for i in lead + back]


class _View:
    """Field-slot lookups in the player's observation (tokens 0-5 own, 6-11 opponent)."""

    def __init__(self, obs):
        self.obs = obs
        self._own = {m.get("position"): i for i, m in enumerate(obs["own"]) if m.get("position") is not None}
        self._opp = {m.get("position"): i for i, m in enumerate(obs["opp"]) if m.get("position") is not None}

    def own_at(self, slot: int) -> int:
        return self._own.get(slot, -1)

    def opp_at(self, slot: int) -> int:
        i = self._opp.get(slot, -1)
        return i + 6 if i >= 0 else -1


class _OppKeys:
    """The opponent's own request indices -> the player's opponent tokens, by species key."""

    def __init__(self, obs, opp_obs):
        where = {m["key"]: 6 + j for j, m in enumerate(obs["opp"])}
        self.tok = []
        for m in opp_obs["own"]:
            t = where.get(m["key"])
            if t is None:
                raise EncodeError(f"the opponent's {m['key']} is not in the player's view of its sheet")
            self.tok.append(t)
        self.at = {m.get("position"): i for i, m in enumerate(opp_obs["own"]) if m.get("position") is not None}

    def token(self, i: int) -> int:
        if not 0 <= i < len(self.tok):
            raise EncodeError(f"opponent request index {i}")
        return self.tok[i]

    def actor(self, slot: int) -> int:
        i = self.at.get(slot)
        if i is None:
            raise EncodeError(f"no opponent Pokémon in its field slot {slot}")
        return self.tok[i]


# ---------------------------------------------------------------------------------------------- collate
def collate(positions) -> EncodedBatch:
    """Positions -> EncodedBatch (option lists padded: OPT_PAD slot options, index 0, mask False)."""
    ps = list(positions)
    if not ps:
        raise ValueError("collate needs at least one position")
    B = len(ps)
    N = max(p.opt_ix.shape[0] for p in ps)
    P = max(p.oopt_ix.shape[0] for p in ps)
    S = max(p.sopt.shape[1] for p in ps)
    So = max(p.osopt.shape[1] for p in ps)
    pad = np.array(OPT_PAD, dtype=np.int64)
    sopt = np.tile(pad, (B, 2, S, 1))
    osopt = np.tile(pad, (B, 2, So, 1))
    opt_ix = np.zeros((B, N, 2), dtype=np.int64)
    oopt_ix = np.zeros((B, P, 2), dtype=np.int64)
    opt_mask = np.zeros((B, N), dtype=bool)
    oopt_mask = np.zeros((B, P), dtype=bool)
    pv = np.zeros((B, N, 4), dtype=np.int64)
    opv = np.zeros((B, P, 4), dtype=np.int64)
    for b, p in enumerate(ps):
        n, o = p.opt_ix.shape[0], p.oopt_ix.shape[0]
        sopt[b, :, :p.sopt.shape[1]] = p.sopt
        osopt[b, :, :p.osopt.shape[1]] = p.osopt
        opt_ix[b, :n] = p.opt_ix
        oopt_ix[b, :o] = p.oopt_ix
        opt_mask[b, :n] = True
        oopt_mask[b, :o] = True
        pv[b, :n] = p.pv
        opv[b, :o] = p.opv
    t = torch.from_numpy
    return EncodedBatch(
        tok_cat=t(np.stack([p.tok_cat for p in ps])), tok_num=t(np.stack([p.tok_num for p in ps])),
        mv_cat=t(np.stack([p.mv_cat for p in ps])), mv_num=t(np.stack([p.mv_num for p in ps])),
        mv_mask=t(np.stack([p.mv_mask for p in ps])), preview=torch.tensor([bool(p.preview) for p in ps]),
        sopt=t(sopt), opt_ix=t(opt_ix), opt_mask=t(opt_mask), pv=t(pv),
        osopt=t(osopt), oopt_ix=t(oopt_ix), oopt_mask=t(oopt_mask), opv=t(opv),
    )


# ---------------------------------------------------------------------------------------------- the shuffle
def _shuffle_side(mons, rng):
    """-> (new list, inv) with inv[old index] = new index; each Pokémon's moves shuffled too."""
    order = list(range(len(mons)))
    rng.shuffle(order)
    out = []
    for old in order:
        m = mons[old]
        mv = list(m.get("moves") or [])
        rng.shuffle(mv)
        m["moves"] = mv
        out.append(m)
    inv = [0] * len(mons)
    for new, old in enumerate(order):
        inv[old] = new
    return out, inv


def _remap_opts(opts, inv, own_after):
    """Rewrite request indices in opts after the own list was reordered (inv[old] = new). A move's index
    follows its move id when the id is in the actor's (shuffled) move list."""
    out = []
    for o in opts:
        o = copy.deepcopy(o)
        if o.get("kind") == "preview":
            o["bring"] = [inv[i] for i in o["bring"]]
            o["lead"] = [inv[i] for i in o["lead"]]
        else:
            for p, s in enumerate(o["slots"]):
                if s.get("type") == "switch":
                    s["to"] = inv[s["to"]]
                elif s.get("type") == "move":
                    actor = next((m for m in own_after if m.get("position") == p), None)
                    if actor is not None:
                        ids = [mv.get("id") for mv in actor.get("moves") or []]
                        if s.get("id") in ids:
                            s["move"] = ids.index(s["id"])
        out.append(o)
    return out


def shuffle_position(obs: dict, opts: list, opp: dict | None, seed: int):
    """(obs, opts, opp) -> the same decision with the player's Pokémon order, the opponent's order (in the
    player's view and in the opponent's own observation) and every Pokémon's move order shuffled, and every
    option rewritten to match. Option order is unchanged. The inputs are not modified."""
    rng = random.Random(int(seed))
    obs = copy.deepcopy(obs)
    obs["own"], inv = _shuffle_side(obs["own"], rng)
    obs["opp"], _ = _shuffle_side(obs["opp"], rng)
    opts = _remap_opts(opts, inv, obs["own"])
    if opp is not None:
        opp = copy.deepcopy(opp)
        oobs = opp.get("obs")
        if oobs is not None:
            oobs["own"], oinv = _shuffle_side(oobs["own"], rng)
            oobs["opp"], _ = _shuffle_side(oobs["opp"], rng)
            if opp.get("opts"):
                opp["opts"] = _remap_opts(opp["opts"], oinv, oobs["own"])
    return obs, opts, opp
