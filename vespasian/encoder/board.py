"""Pokémon tokens, their moves and the field token (checks 4.7, 4.8, 4.11, 4.13, 4.14).

Tokens 0-5 are the player's own Pokémon in the observation's order (request order, then the two left behind), 6-11 the
opponent's in its sheet order. Every value comes from obs4 (engine/src/obs4): what the player is shown. Categorical
columns hold dictionary IDs (0 none, 1 unknown, 2 name hidden) or local vocabulary indexes (schema.VOCABS); numbers
are scaled into the schema's ranges. The opponent's spread has no column: its stats appear only as the range over
every legal spread, from its species alone.

    Ctx(dictionary, schema)        lookups shared by the encoder's parts
    mons(ctx, obs4, out, tok)      fills mon_cat, mon_num, move_cat, move_num, move_mask; tok = the token table
    field(ctx, obs4, out)          fills field_cat, field_num
    tokens(obs4) -> Tokens         names and lookups of the 12 tokens
"""
from __future__ import annotations

from dataclasses import dataclass, field as dfield

from . import schema as S
from .markers import EncodeError, UNKNOWN_SLOT, details, rules

STAT_SCALE = 400.0
BASE_SCALE = 255.0
CHAMPIONS_SP_MAX = 32  # Stat Points per stat


def toid(s) -> str:
    return "".join(ch for ch in str(s or "").lower() if ch.isalnum())


class Ctx:
    def __init__(self, dictionary, sch: dict):
        from vespasian.dictionary import vectors

        self.d = dictionary
        self.schema = sch
        self.cols = S.columns(sch)
        _, meta = vectors.load()
        self.desc_row = {(r["category"], r["key"]): i + 1 for i, r in enumerate(meta["rows"])}
        self.desc_name = {i + 1: f'{r["category"]}:{r["key"]}' for i, r in enumerate(meta["rows"])}
        self.vocab_index = {k: {v: i for i, v in enumerate(vals)} for k, vals in S.VOCABS.items()}
        self.entries = {c: {e["key"]: e for e in dictionary.entries(c)} for c in ("species", "moves", "items", "abilities")}
        self.species_n = {e["n"]: e for e in self.entries["species"].values()}
        self.names = {c: {e["n"]: e["key"] for e in dictionary.entries(c)} for c in S.DICT_VOCABS}

    def did(self, category: str, key) -> int:
        """Dictionary ID: None = unknown (1), '' = none (0)."""
        if key is None:
            return self.d.reserved["unknown"]
        if key == "":
            return self.d.reserved["none"]
        n = self.d.id(category, key)
        if n == self.d.reserved["unknown"]:
            raise EncodeError(f"{category} {key!r} is not in the dictionary")
        return n

    def desc(self, category: str, key) -> int:
        if not key:
            return 0
        n = self.desc_row.get((category, key))
        if n is None:
            raise EncodeError(f"no description row for {category} {key!r}")
        return n

    def is_stone(self, item: str) -> bool:
        return bool(self.entries["items"].get(item, {}).get("megaStone"))

    def mega_form(self, item: str, species: str) -> dict | None:
        """The Mega form a held item gives a species that is not Mega: {species, types, baseStats, ability}, the rule of
        engine/src/obs.js megaForm on the dictionary's own entries (a guessed item has no megaForm in the observation)."""
        forms = {f["from"]: f for f in self.entries["items"].get(item, {}).get("mega_forms") or []}
        s = self.species_n[self.did("species", species)]
        return forms.get(s["name"]) or forms.get(s["baseSpecies"])

    def loc(self, vocab: str, value) -> int:
        v = "" if value is None else value
        try:
            return self.vocab_index[vocab][v]
        except KeyError:
            raise EncodeError(f"{v!r} is not in the {vocab} vocabulary") from None


@dataclass
class Tokens:
    names: list = dfield(default_factory=lambda: [""] * S.N_TOKENS)  # 'own:Garchomp' ...
    mons: list = dfield(default_factory=lambda: [None] * S.N_TOKENS)
    by_key: dict = dfield(default_factory=dict)  # 'own:<key>' / 'opp:<key>' -> token
    own_sheet: dict = dfield(default_factory=dict)  # own sheet index -> token
    opp_sheet: dict = dfield(default_factory=dict)
    own_pos: dict = dfield(default_factory=dict)  # field position -> token
    opp_pos: dict = dfield(default_factory=dict)


def tokens(obs4: dict) -> Tokens:
    t = Tokens()
    own, opp = obs4.get("own") or [], obs4.get("opp") or []
    if len(own) > 6 or len(opp) > 6:
        raise EncodeError("more than 6 Pokémon on a side")
    for base, side, mons, sheet, pos in ((0, "own", own, t.own_sheet, t.own_pos), (6, "opp", opp, t.opp_sheet, t.opp_pos)):
        for i, m in enumerate(mons):
            k = base + i
            name = f"{side}:{m['name']}"
            if name in t.names:
                raise EncodeError(f"two tokens named {name}")
            t.names[k] = name
            t.mons[k] = m
            t.by_key[f"{side}:{m['key']}"] = k
            if m.get("sheet") is not None and m["sheet"] >= 0:
                sheet[m["sheet"]] = k
            if m.get("position") is not None:
                if m["position"] in pos:
                    raise EncodeError(f"two {side} Pokémon in field position {m['position']}")
                pos[m["position"]] = k
    return t


def stat_range(base: dict) -> tuple[dict, dict]:
    """The lowest and highest value of each stat over every legal Champions spread (level 50): HP = base + SP + 75;
    others = floor((base + SP + 20) x nature), SP 0..32, nature 0.9..1.1."""
    lo, hi = {}, {}
    for s in S.STATS6:
        b = base[s]
        if s == "hp":
            lo[s], hi[s] = b + 75, b + CHAMPIONS_SP_MAX + 75
        else:
            lo[s], hi[s] = int((b + 20) * 0.9), int((b + CHAMPIONS_SP_MAX + 20) * 1.1)
    return lo, hi


def _types(ctx: Ctx, types) -> tuple[int, int]:
    ids = [ctx.did("types", toid(x)) for x in (types or [])][:2]
    while len(ids) < 2:
        ids.append(0)
    return ids[0], ids[1]


def _state(m: dict, own: bool, preview: bool) -> str:
    if preview:
        return "preview"
    if m.get("fainted"):
        return "fainted"
    if m.get("position") is not None:
        return "active"
    if own:
        return "bench" if m.get("brought") else "not_brought"
    return "off_field"


def _move_props(ctx: Ctx, mid: str) -> dict:
    e = ctx.entries["moves"].get(mid)
    if e is None:
        raise EncodeError(f"move {mid!r} is not in the dictionary")
    return e


def _frac(x) -> float:
    if isinstance(x, list) and len(x) == 2 and x[1]:
        return x[0] / x[1]
    return float(x or 0)


def mons(ctx: Ctx, obs4: dict, out: dict, tok: Tokens, meta: dict) -> None:
    C = ctx.cols
    mc, mn = C["mon_cat"], C["mon_num"]
    vc, vn = C["move_cat"], C["move_num"]
    preview = bool(obs4.get("preview"))
    closed = rules(obs4) == "closed"
    mega_used = obs4.get("megaUsed") or {}
    revealed_opp = obs4.get("revealed") or []
    meta["moves"] = [[""] * S.N_MOVES for _ in range(S.N_TOKENS)]
    for k in range(S.N_TOKENS):
        m = tok.mons[k]
        if m is None:
            continue
        own = k < 6
        cat, num = out["mon_cat"][k], out["mon_num"][k]
        if own:
            item, item_p, ability, ability_p, guesses = m.get("item"), 1.0, m.get("ability"), 1.0, []
            rev = m.get("revealed") or {}
        else:
            d = details(obs4, m)
            item, item_p, ability, ability_p, guesses = d.item, d.item_p, d.ability, d.ability_p, d.guesses
            rev = revealed_opp[k - 6] if k - 6 < len(revealed_opp) else None
            if rev is None:
                raise EncodeError(f"no revealed-so-far record for {m.get('name')}")
        # names and their description rows
        cat[mc["species"]] = ctx.did("species", m["species"])
        cat[mc["item"]] = ctx.did("items", item)
        cat[mc["item_vec"]] = ctx.desc("items", item)
        cat[mc["ability"]] = ctx.did("abilities", ability)
        cat[mc["ability_vec"]] = ctx.desc("abilities", ability)
        cat[mc["type1"]], cat[mc["type2"]] = _types(ctx, m.get("types"))
        cat[mc["status"]] = ctx.loc("status", m.get("status") or "")
        cat[mc["state"]] = ctx.loc("state", _state(m, own, preview))
        cat[mc["seen"]] = ctx.loc("seen", "" if own else ("unseen" if preview else m.get("seen")))
        pos = m.get("position")
        cat[mc["active_pos"]] = ctx.loc("active_pos", "" if pos is None else "ab"[pos])
        cat[mc["side"]] = ctx.loc("side", "own" if own else "opp")
        stone, mf = bool(m.get("megaStone")), m.get("megaForm")
        if not own and m.get("item") is None and item_p > 0:  # a guess: the observer gave no Mega form for it
            stone = ctx.is_stone(item)
            mf = ctx.mega_form(item, m["species"]) if stone and not m.get("isMega") else None
        if not item_p > 0:
            for c in ("mega_species", "mega_ability"):
                cat[mc[c]] = 1
            cat[mc["mega_type1"]] = cat[mc["mega_type2"]] = 1
            cat[mc["mega_ability_vec"]] = 0
        elif mf:
            cat[mc["mega_species"]] = ctx.did("species", toid(mf["species"]))
            cat[mc["mega_type1"]], cat[mc["mega_type2"]] = _types(ctx, mf.get("types"))
            ab = toid(mf.get("ability"))
            cat[mc["mega_ability"]] = ctx.did("abilities", ab)
            cat[mc["mega_ability_vec"]] = ctx.desc("abilities", ab)
        # numbers
        num[mn["hp_frac"]] = float(m.get("hpFrac") or 0.0)
        boosts = m.get("boosts") or {}
        for b in S.BOOSTS:
            num[mn[f"boost_{b}"]] = max(-6, min(6, boosts.get(b, 0))) / 6.0
        base = m.get("baseStats") or {}
        if set(base) != set(S.STATS6):
            raise EncodeError(f"{m.get('name')}: base stats incomplete")
        lo, hi = stat_range(base)
        for s in S.STATS6:
            num[mn[f"base_{s}"]] = base[s] / BASE_SCALE
            num[mn[f"range_lo_{s}"]] = min(1.0, lo[s] / STAT_SCALE)
            num[mn[f"range_hi_{s}"]] = min(1.0, hi[s] / STAT_SCALE)
        if own:
            stats = m.get("stats") or {}
            if m.get("maxhp"):
                num[mn["own_stat_hp"]] = min(1.0, m["maxhp"] / STAT_SCALE)
            for s in S.STATS6[1:]:
                if s in stats:
                    num[mn[f"own_stat_{s}"]] = min(1.0, stats[s] / STAT_SCALE)
        num[mn["species_known"]] = 1.0
        num[mn["item_known"]] = item_p
        num[mn["ability_known"]] = ability_p
        num[mn["item_revealed"]] = float(bool(rev.get("item")))
        num[mn["ability_revealed"]] = float(bool(rev.get("ability")))
        num[mn["is_mega"]] = float(bool(m.get("isMega")))
        if item_p > 0:
            num[mn["mega_stone"]] = float(stone)
            if own:
                can = bool(m.get("canMega"))
            else:
                can = bool(stone and mf and not m.get("isMega") and not m.get("fainted") and not mega_used.get("opp"))
            num[mn["can_mega"]] = float(can)
            if mf:
                for s in S.STATS6:
                    num[mn[f"mega_base_{s}"]] = mf["baseStats"][s] / BASE_SCALE
        vols = m.get("volatiles") or {}
        for v in S.VOLATILES:
            if v in vols:
                num[mn[f"vol_{v}"]] = min(1.0, vols[v] / 3.0) if v == "perish" else 1.0
        # moves
        mlist = list(m.get("moves") or [])
        if len(mlist) > S.N_MOVES:
            raise EncodeError(f"{m.get('name')} has {len(mlist)} moves")
        slots = [(mv["id"], mv, 1.0) for mv in mlist] + [(mid, None, p) for mid, p in guesses]
        if len(slots) > S.N_MOVES:
            raise EncodeError(f"{m.get('name')} has {len(mlist)} shown and {len(guesses)} guessed moves")
        if not own and closed:
            slots += [(None, None, 0.0)] * (S.N_MOVES - len(slots))
        rmoves = (rev.get("moves") or {}) if rev else {}
        unknown_n = 0
        for j, (mid, mv, p) in enumerate(slots):
            out["move_mask"][k, j] = True
            c, x = out["move_cat"][k, j], out["move_num"][k, j]
            if mid is None:
                unknown_n += 1
                meta["moves"][k][j] = f"{UNKNOWN_SLOT}{unknown_n}"
                c[vc["move"]] = 1
                for col in ("type", "category", "target"):
                    c[vc[col]] = 0
                c[vc["move_vec"]] = 0
                continue
            meta["moves"][k][j] = mid
            e = _move_props(ctx, mid)
            c[vc["move"]] = ctx.did("moves", mid)
            c[vc["move_vec"]] = ctx.desc("moves", mid)
            c[vc["type"]] = ctx.did("types", toid(e["type"]))
            c[vc["category"]] = ctx.loc("category", e["category"])
            c[vc["target"]] = ctx.loc("move_target", e["target"])
            acc = e["accuracy"]
            x[vn["power"]] = min(1.0, (e.get("basePower") or 0) / 250.0)
            x[vn["accuracy"]] = 1.0 if acc is True else float(acc) / 100.0
            x[vn["always_hits"]] = float(acc is True)
            x[vn["priority"]] = max(-7, min(7, e.get("priority") or 0)) / 7.0
            x[vn["crit_ratio"]] = min(1.0, (e.get("critRatio") or 0) / 4.0)
            mh = e.get("multihit")
            if mh:
                lo_, hi_ = (mh, mh) if isinstance(mh, int) else (mh[0], mh[1])
                x[vn["multihit_min"]] = min(1.0, lo_ / 10.0)
                x[vn["multihit_max"]] = min(1.0, hi_ / 10.0)
            x[vn["drain"]] = min(1.0, _frac(e.get("drain")))
            x[vn["recoil"]] = min(1.0, _frac(e.get("recoil")))
            x[vn["heal"]] = min(1.0, _frac(e.get("heal")))
            sec = e.get("secondaries") or []
            x[vn["secondary_chance"]] = max([min(100, s.get("chance") or 0) for s in sec] or [0]) / 100.0
            x[vn["self_switch"]] = float(bool(e.get("selfSwitch")))
            x[vn["breaks_protect"]] = float(bool(e.get("breaksProtect")))
            x[vn["ignore_ability"]] = float(bool(e.get("ignoreAbility")))
            flags = e.get("flags") or {}
            for fl in S.MOVE_FLAGS:
                x[vn[f"flag_{fl}"]] = float(bool(flags.get(fl)))
            if own:
                pp, maxpp = mv.get("pp"), mv.get("maxpp")
                x[vn["pp_frac"]] = max(0.0, min(1.0, pp / maxpp)) if (pp is not None and maxpp) else 1.0
                x[vn["disabled"]] = float(bool(mv.get("disabled")))
            x[vn["revealed"]] = float(bool(rmoves.get(mid)))
            x[vn["move_known"]] = p


def field(ctx: Ctx, obs4: dict, out: dict) -> None:
    C = ctx.cols
    fc, fn = C["field_cat"], C["field_num"]
    cat, num = out["field_cat"][0], out["field_num"][0]
    f = obs4.get("field") or {}
    cat[fc["weather"]] = ctx.loc("weather", f.get("weather") or "")
    cat[fc["terrain"]] = ctx.loc("terrain", f.get("terrain") or "")
    cat[fc["rules"]] = ctx.loc("rules", rules(obs4))
    cat[fc["regulation"]] = ctx.d.regulation_id(obs4.get("format") or "gen9championsvgc2026regmd")
    cat[fc["mechanic"]] = ctx.d.mechanic_id("mega")
    num[fn["turn"]] = min(1.0, max(0, obs4.get("turn") or 0) / 150.0)
    num[fn["preview"]] = float(bool(obs4.get("preview")))
    pseudo = set(f.get("pseudo") or [])
    for p in S.PSEUDO:
        num[fn["trick_room" if p == "trickroom" else p]] = float(p in pseudo)
    conds = f.get("conditions") or {}
    for s in ("own", "opp"):
        c = conds.get(s) or {}
        for name in S.SIDE_CONDITIONS:
            if name in c:
                num[fn[f"{name}_{s}"]] = min(1.0, c[name] / S.LAYERS[name]) if name in S.LAYERS else 1.0
    used = obs4.get("megaUsed") or {}
    avail = obs4.get("megaAvailable") or {}
    avail_known = obs4.get("megaAvailableKnown") or {}
    num[fn["mega_used_own"]] = float(bool(used.get("own")))
    num[fn["mega_used_opp"]] = float(bool(used.get("opp")))
    num[fn["mega_available_own"]] = float(bool(avail.get("own")))
    opp_known_ = bool(avail_known.get("opp", True))
    num[fn["mega_available_opp_known"]] = float(opp_known_)
    num[fn["mega_available_opp"]] = float(bool(avail.get("opp"))) if opp_known_ else 0.0
