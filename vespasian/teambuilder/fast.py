"""The team-preview estimate, many times faster (docs/team-builder-decisions.md, "Going wide").

    FastPreview(judge, pool, roster=None, exact=False, capacity=CAPACITY)     a provider like matchups.PreviewMatchups
        .estimate(pairs)         the same matchups. exact: the model's own 32-bit maths, the slow judge's values to about
                                 a millionth; else 16-bit maths where the processor has it, about three times faster and good to about 0.002
        .prepare(sets, teams)    learn packed sets against packed teams ahead of time, which is cheaper in one go
        .counts                  {"positions", "blocks", "facts", "engine_s", "model_s"} so far

What the model reads at team preview comes in pieces, and each piece depends on little:
    a Pokemon's vector       its own set (the viewer's side), or what an open sheet shows of it (the other side)
    a fact row               one Pokemon of each side, and whether the other team has Illusion (its facts are then
                             marked "not computed"); the rows only count through their mean, so a sum per pair will do
    the field's vector       whether each side has a Mega Stone
So each piece is worked out once, by the engine and the model's own layers, and kept. A position is then 12 + 36 lookups
and the model's transformer; nothing of the policy, which the estimate never uses, is computed. Teams made of parts that
met before never reach the engine at all.
"""
from __future__ import annotations

import copy
import os
import time
from concurrent.futures import ThreadPoolExecutor
from math import comb
from pathlib import Path
from typing import NamedTuple

import numpy as np

from vespasian.teambuilder.judge import PLACES, one_thread
from vespasian.teambuilder.matchups import Matchup

SIX, FOUR = 6, 4             # a team, and how many of it are brought to a game
CAPACITY = 16_000_000       # pairs of Pokemon kept (about 4 GB); when full, all are forgotten and made again as needed
BATCH = 64                  # positions per pass of the transformer, one pass per core at a time (faster than one pass
                            # over every core); the last batch is filled up, so a position's value does not depend on
                            # how many others were asked for
ENGINE_BATCH = 64
TEAMS_KEPT = 300_000
PREPARE = 1200              # sets learned at a time by prepare
MARKS = ("move_known", "known", "not_computed")
SPREAD_FIELDS = (5, 6, 8)   # nature, evs, ivs in a packed set: not on an open team sheet


class PairTable:
    """int64 key -> row number, for arrays of keys at once (open addressing)."""

    def __init__(self, capacity: int):
        self.size = 1 << (2 * capacity - 1).bit_length()
        self.keys = np.full(self.size, -1, dtype=np.int64)
        self.rows = np.zeros(self.size, dtype=np.int32)

    def _home(self, keys: np.ndarray) -> np.ndarray:
        h = keys.astype(np.uint64) * np.uint64(0x9E3779B97F4A7C15)
        return ((h ^ (h >> np.uint64(29))) >> np.uint64(8)).astype(np.int64) & (self.size - 1)

    def find(self, keys: np.ndarray) -> np.ndarray:
        """Each key's row, -1 for a key that is not here."""
        out = np.full(len(keys), -1, dtype=np.int64)
        at, left = self._home(keys), np.arange(len(keys))
        while len(left):
            there = self.keys[at]
            hit = there == keys[left]
            out[left[hit]] = self.rows[at[hit]]
            on = ~hit & (there != -1)
            left, at = left[on], (at[on] + 1) & (self.size - 1)
        return out

    def add(self, keys: np.ndarray, rows: np.ndarray) -> None:
        """New, distinct keys."""
        at, left = self._home(keys), np.arange(len(keys))
        while len(left):
            free = self.keys[at] == -1
            self.keys[at[free]] = keys[left[free]]          # of several that want one place, the last one written stays
            won = free & (self.keys[at] == keys[left])
            self.rows[at[won]] = rows[left[won]]
            left, at = left[~won], (at[~won] + 1) & (self.size - 1)


def _has_bf16() -> bool:
    """Whether this processor multiplies 16-bit numbers itself (without that they are slower than 32-bit ones)."""
    try:
        return " amx_bf16" in Path("/proc/cpuinfo").read_text() or " avx512_bf16" in Path("/proc/cpuinfo").read_text()
    except OSError:
        return False


class _Stop(Exception):
    pass


class Pieces:
    """The model cut in two: blocks -> the vectors its first layers make of them, and vectors -> win chance."""

    def __init__(self, model, exact: bool):
        import torch
        from vespasian.model5 import net
        self.model = model
        self.dtype = torch.float32 if exact or not _has_bf16() else torch.bfloat16
        self.linear = [{k: getattr(b, k).to(self.dtype) for k in ("qkv", "proj", "ff1", "ff2")}
                       for b in copy.deepcopy(model.blocks)]
        self.slot = net._schema()["vocabs"]["fact_group"].index("preview") - 1
        self.stone = net._cols("mon_num")["mega_stone"]
        self.available = [net._cols("field_num")[k] for k in ("mega_available_own", "mega_available_opp")]
        self.columns = {k: net._cols("fact_cat")[k] for k in ("attacker", "target", "group", "kind")}
        # what a marked row still says; all its other numbers are zero
        self.marks = {k: net._cols("fact_num")[k] for k in MARKS}
        self.width, self.fact_width = model.width, net.FACT_WIDTH
        self.empty = None           # the fact tokens of the groups that have no rows at team preview
        self.fields = None          # the field's vector, [2 x (I have a Mega Stone) + (they have one)]

    def first_layers(self, blocks: list[bytes], sizes: list[int], hide: bool = False) -> dict:
        """{"mon": [B, 12, D], "sums": [B, 6, 6, Df], "counts": [B, 6, 6], "mega": Bool[B, 12]}: the fact rows summed
        per (own, other) Pokemon, and who holds its Mega Stone. sizes: how many Pokemon the viewer has."""
        import torch
        from vespasian.model5.fastbatch import batch_from_blocks
        options = [comb(n, 2) * comb(n - 2, 2) for n in sizes]      # two leads, then two more
        batch = batch_from_blocks(blocks, options, None)
        if batch is None:
            raise ValueError("a block that is not a team-preview decision")
        mega = batch["mon_num"][:, :, self.stone] > 0
        has = torch.stack([mega[:, :SIX].any(1), mega[:, SIX:].any(1)], dim=1)
        if not torch.equal(batch["field_num"][:, 0, self.available] > 0, has):
            raise ValueError("the field does not say who has a Mega Stone the way the Pokemon do")
        if self.fields is None:
            four = batch_from_blocks(blocks[:1] * 4, options[:1] * 4, None)
            four["field_num"] = four["field_num"].clone()
            four["field_num"][:, 0, self.available] = torch.tensor([[0., 0.], [0., 1.], [1., 0.], [1., 1.]])
            self.fields = self._run(four)["field_ln"].reshape(4, -1).clone()
        if hide:
            num, cat = (batch[k].clone() for k in ("fact_num", "fact_cat"))
            num[..., self.marks["not_computed"]] = 1
            num[..., [c for c in range(num.shape[-1]) if c not in self.marks.values()]] = 0
            cat[..., self.columns["kind"]] = 0
            batch["fact_num"], batch["fact_cat"] = num, cat
        seen = self._run(batch)
        mask, cat = batch["fact_mask"], batch["fact_cat"]
        cat, where = cat[mask], mask.nonzero()[:, 0]
        a, t = cat[:, self.columns["attacker"]], cat[:, self.columns["target"]]
        if (cat[:, self.columns["group"]] != self.slot + 1).any() or ((a <= SIX) == (t <= SIX)).any() or \
                len(cat) != len(seen["fact_mlp"]):
            raise ValueError("fact rows that are not of a team-preview decision")
        place = where * SIX * SIX + (torch.minimum(a, t) - 1) * SIX + torch.maximum(a, t) - SIX - 1
        n = len(blocks) * SIX * SIX
        sums = torch.zeros(n, self.fact_width).index_add_(0, place, seen["fact_mlp"])
        if self.empty is None:
            self.empty = seen["ftok_ln"][0].clone()
        return {"mon": seen["mon_ln"], "sums": sums.view(-1, SIX, SIX, self.fact_width),
                "counts": torch.bincount(place, minlength=n).view(-1, SIX, SIX), "mega": mega}

    def hidden(self, blocks: list[bytes], sizes: list[int]):
        """The same as first_layers' "sums", had the other team a set with Illusion: every fact is there and marked."""
        return self.first_layers(blocks, sizes, hide=True)["sums"]

    def _run(self, batch) -> dict:
        """What the layers before the transformer give for a batch."""
        import torch
        seen = {}

        def keep(name):
            return lambda module, args, out: seen.__setitem__(name, out)

        def stop(module, args):
            raise _Stop
        m = self.model
        hooks = [getattr(m, k).register_forward_hook(keep(k)) for k in ("mon_ln", "field_ln", "fact_mlp", "ftok_ln")]
        hooks.append(m.blocks[0].register_forward_pre_hook(stop))
        try:
            with torch.no_grad():
                m(batch, predict=False)
            raise RuntimeError("the model did not reach its transformer")
        except _Stop:
            pass
        finally:
            for h in hooks:
                h.remove()
        return seen

    def _block(self, block, linear: dict, x):
        """net.Block.forward with its matrix products in self.dtype; the running sum stays in 32 bits."""
        import torch.nn.functional as F
        B, T, D = x.shape
        q, k, v = linear["qkv"](block.ln1(x).to(self.dtype)).view(B, T, 3, block.heads, -1).permute(2, 0, 3, 1, 4)
        a = F.scaled_dot_product_attention(q, k, v)
        x = x + linear["proj"](a.transpose(1, 2).reshape(B, T, D))
        return x + linear["ff2"](F.gelu(linear["ff1"](block.ln2(x).to(self.dtype))))

    def value(self, mon, field, sums, counts):
        """[B, 12, D], [B, D], [B, Df], [B] -> [B]: the model from its transformer on."""
        import torch
        m = self.model
        count = counts.to(torch.float32).unsqueeze(1)
        fact = m.ftok_ln(m.ftok_lin(sums / count.clamp(min=1.0)) + m.ftok_type[self.slot] + torch.log1p(count) * m.ftok_count)
        facts = self.empty.unsqueeze(0).repeat(len(mon), 1, 1)
        facts[:, self.slot] = fact
        z = torch.cat([mon, field.unsqueeze(1), facts], dim=1)
        for block, linear in zip(m.blocks, self.linear):
            z = self._block(block, linear, z)
        z = m.norm(z)
        ctx = m.ctx_proj(torch.cat([z[:, :SIX].mean(1), z[:, SIX:2 * SIX].mean(1), z[:, 2 * SIX],
                                    z[:, 2 * SIX + 1:].mean(1)], dim=-1))
        return torch.sigmoid(m.value_head(ctx).squeeze(-1))


class Sets:
    """Numbers for sets, and each one's vector."""

    def __init__(self, width: int):
        import torch
        self.number: dict[str, int] = {}
        self.packed: list[str] = []                 # one full set that gives this number
        self.vectors = torch.empty(1024, width)
        self.have = np.zeros(1024, dtype=bool)
        self.mega = np.zeros(1024, dtype=bool)

    def __call__(self, key: str, packed: str) -> int:
        import torch
        i = self.number.setdefault(key, len(self.packed))
        if i == len(self.packed):
            self.packed.append(packed)
            if i == len(self.have):
                self.vectors = torch.cat([self.vectors, torch.empty_like(self.vectors)])
                self.have, self.mega = (np.concatenate([x, np.zeros_like(x)]) for x in (self.have, self.mega))
        return i


class Side(NamedTuple):
    numbers: list[int]
    sets: list[str]             # these numbers' sets, and any that fill up the team


class FastPreview:
    def __init__(self, judge, pool, roster: dict | None = None, exact: bool = False, capacity: int = CAPACITY):
        import torch
        self.judge, self.pool, self.capacity = judge, pool, capacity
        self.roster = {} if roster is None else roster
        self.pieces = Pieces(copy.deepcopy(judge.model).to("cpu"), exact)
        self.own, self.other = Sets(self.pieces.width), Sets(self.pieces.width)
        self.sums = torch.empty(capacity, self.pieces.fact_width)           # memory is only taken as it is filled
        self.pair_counts = torch.empty(capacity, dtype=torch.int32)
        self.teams: dict[str, tuple] = {}
        self.illusions: set[int] = set()    # the other-side numbers of sets with Illusion
        self.plain: dict[int, int] = {}     # the other-side number of a set beside Illusion -> of the set alone
        self.hidden: dict[int, int] = {}    # and back
        self.counts = {"positions": 0, "blocks": 0, "facts": 0, "engine_s": 0.0, "model_s": 0.0}
        self._forget()

    def _forget(self) -> None:
        self.table, self.used = PairTable(self.capacity), 0

    # ---- teams as numbers ----
    def _set(self, packed: str, hidden: bool) -> tuple[int, int]:
        """(own number, other-side number) of a set; hidden: it stands beside a set with Illusion."""
        f = packed.split("|")
        shown = "|".join(x for k, x in enumerate(f) if k not in SPREAD_FIELDS)
        illusion = f[3].lower() == "illusion"
        other = self.other(shown, packed)
        if illusion:
            self.illusions.add(other)
        elif hidden:
            twin = self.other("hidden|" + shown, packed)
            self.plain[twin], self.hidden[other] = other, twin
            other = twin
        return self.own(packed, packed), other

    def _team(self, packed: str) -> tuple:
        """(own numbers, other-side numbers) of a team."""
        if packed not in self.teams:
            sets = packed.split("]")
            hidden = any(s.split("|", 4)[3].lower() == "illusion" for s in sets)
            self.teams[packed] = tuple(zip(*(self._set(s, hidden) for s in sets)))
        return self.teams[packed]

    # ---- the engine: what is not known yet ----
    @staticmethod
    def _sides(numbers: list[int], sets: Sets) -> list[Side]:
        """These sets dealt out over "teams" of six; a small one is filled up with its first set again."""
        out = []
        for i in range(0, len(numbers), SIX):
            part = numbers[i:i + SIX]
            packed = [sets.packed[n] for n in part]
            out.append(Side(part, packed + packed[:1] * (FOUR - len(packed))))
        return out

    def prepare(self, sets: list[str], teams: list[str], log=lambda text: None) -> None:
        """Learn these packed sets against the teams' sets, both ways and with and without Illusion beside them, so that
        teams made of them need no engine to meet those teams."""
        ours = np.array([self._set(s, False) for s in sets])
        hidden = np.array([self._set(s, True)[1] for s in sets])
        theirs = np.array([self._team(t) for t in teams])
        own, other = (np.unique(theirs[:, k]) for k in (0, 1))
        for i in range(0, len(ours), PREPARE):
            mine = np.unique(ours[i:i + PREPARE, 0])
            shown = np.unique(np.concatenate([ours[i:i + PREPARE, 1], hidden[i:i + PREPARE]]))
            keys = np.concatenate([(mine[:, None] << 32 | other[None]).reshape(-1), (own[:, None] << 32 | shown[None]).reshape(-1)])
            keys = np.unique(keys[self.table.find(keys) < 0])
            if len(keys):
                with one_thread():
                    self._learn(keys)
            log(f"{min(i + PREPARE, len(ours))} of {len(ours)} sets")

    def _learn(self, keys: np.ndarray) -> None:
        """Ask the engine for these (own << 32 | other) pairs and keep what the first layers make of the answers."""
        import torch
        if self.used + len(keys) > self.capacity:
            raise MemoryError(f"{len(keys)} more pairs of Pokemon do not fit in {self.capacity}")
        keys = np.sort(keys)
        wanted = set(keys.tolist())
        lists = []
        own, start = np.unique(keys >> 32, return_index=True)
        for i, part in zip(own.tolist(), np.split(keys & 0xFFFFFFFF, start[1:])):
            # the engine is asked about the set itself; what Illusion beside it hides is hidden here
            lists.append((sorted({self.plain.get(o, o) for o in part.tolist()}), i))
        lists.sort()                            # sets that must meet the same ones share their blocks
        asked = []                                                  # (Side, Side)
        for i in range(0, len(lists), SIX):
            [row] = self._sides([n for _, n in lists[i:i + SIX]], self.own)
            others = dict.fromkeys(o for part, _ in lists[i:i + SIX] for o in part)
            for illusion in (False, True):      # a set with Illusion hides the facts of the sets around it
                part = [o for o in others if (o in self.illusions) == illusion]
                asked += [(row, b) for b in self._sides(part, self.other)]
        blocks = (b for chunk in self.pool.first_views([("]".join(a.sets), "]".join(b.sets)) for a, b in asked])
                  for b in chunk)
        for i in range(0, len(asked), ENGINE_BATCH):
            part = asked[i:i + ENGINE_BATCH]
            raw, sizes = [next(blocks) for _ in part], [len(a.sets) for a, _ in part]
            got = self.pieces.first_layers(raw, sizes)
            at, new = ([], []), ([], [])                            # [as they are, hidden]: places in got, and their keys
            for k, (a, b) in enumerate(part):
                for sets, numbers, first in ((self.own, a.numbers, 0), (self.other, b.numbers, SIX)):
                    for j, n in enumerate(numbers):
                        for x in (n, self.hidden.get(n)) if sets is self.other else (n,):
                            if x is not None and not sets.have[x]:
                                sets.vectors[x], sets.have[x] = got["mon"][k, first + j], True
                                sets.mega[x] = bool(got["mega"][k, first + j])
                for j, n in enumerate(a.numbers):
                    for h, o in enumerate(b.numbers):
                        for hide, x in enumerate((o, self.hidden.get(o))):
                            if x is not None and (n << 32 | x) in wanted:
                                at[hide].append((k, j, h))
                                new[hide].append(n << 32 | x)
            for hide in (0, 1):
                if new[hide]:
                    k, j, h = torch.tensor(at[hide]).T
                    rows = slice(self.used, self.used + len(new[hide]))
                    self.sums[rows] = (self.pieces.hidden(raw, sizes) if hide else got["sums"])[k, j, h]
                    self.pair_counts[rows] = got["counts"][k, j, h].int()
                    self.table.add(np.array(new[hide], dtype=np.int64), np.arange(rows.start, rows.stop))
                    self.used = rows.stop
        self.counts["blocks"] += len(asked)
        self.counts["facts"] += len(keys)

    # ---- the estimate ----
    def values(self, positions: list[tuple[str, str]]) -> np.ndarray:
        """The win chance of the first packed team against the second as the first sees it."""
        import torch
        if not positions:
            return np.zeros(0)
        t0 = time.monotonic()
        if len(self.teams) > TEAMS_KEPT:
            self.teams.clear()
        place = {t: i for i, t in enumerate(dict.fromkeys(x for pair in positions for x in pair))}
        numbers = np.array([self._team(t) for t in place])                      # [teams, own or other side, 6]
        at = np.array([(place[a], place[b]) for a, b in positions])
        own, other = numbers[at[:, 0], 0], numbers[at[:, 1], 1]
        keys = (own[:, :, None] << 32 | other[:, None, :]).reshape(-1)
        rows = self.table.find(keys)
        missing = np.unique(keys[rows < 0])
        if len(missing):
            if self.used + len(missing) > self.capacity:
                self._forget()
                missing = np.unique(keys)
            with one_thread():          # the Node processes have the cores
                self._learn(missing)
            rows = self.table.find(keys)
        rows = torch.from_numpy(rows).view(-1, SIX * SIX)
        t1 = time.monotonic()
        field = self.pieces.fields[torch.from_numpy(2 * self.own.mega[own].any(1) + self.other.mega[other].any(1))]
        own, other = torch.from_numpy(own), torch.from_numpy(other)

        def one(i):
            n = min(BATCH, len(rows) - i)
            part = i + torch.arange(BATCH) % n
            r = rows[part]
            with torch.inference_mode():
                return self.pieces.value(torch.cat([self.own.vectors[own[part]], self.other.vectors[other[part]]], dim=1),
                                         field[part], self.sums[r].sum(1), self.pair_counts[r].sum(1))[:n]
        with one_thread(), ThreadPoolExecutor(os.cpu_count() or 1, initializer=torch.set_num_threads, initargs=(1,)) as cores:
            out = list(cores.map(one, range(0, len(rows), BATCH)))
        self.counts["positions"] += len(rows)
        self.counts["engine_s"] += t1 - t0
        self.counts["model_s"] += time.monotonic() - t1
        return torch.cat(out).numpy()

    def estimate(self, pairs: list[tuple[str, str]]) -> list[Matchup]:
        packed = [(self.roster[a].packed, self.roster[b].packed) for a, b in pairs]
        v = [round(x, PLACES) for x in self.values([q for a, b in packed for q in ((a, b), (b, a))]).tolist()]
        return [Matchup(round((v_a + 1 - v_b) / 2, PLACES + 1), 1.0, v_a, v_b) for v_a, v_b in zip(v[0::2], v[1::2])]
