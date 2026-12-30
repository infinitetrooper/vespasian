"""Check 6.5: the opponent mix of training games [A10, C4] (reading 12 of docs/verification/phase-6.md).

    OpponentMix(seed, weighting="struggle" | "uniform", past_share=0.20, max_loaded=4, redraw_every=50, floor=FLOOR,
                half_life=None, power=2)                 settings of a run: models/<name>.json, "opponent_mix"
        .add_version(v)               a promoted version joins the past opponents
        .record(v, learner_score)     a finished training game against v (1 / 0 / 0.5, the learner's side)
        .win_rate(v)                  the learner's measured win rate against v: (score + 1) / (games + 2). With a
                                      half_life a game counts half as much after that many more games against v, so a
                                      version that beats the learner again is seen soon; without one all count alike
        .weights() -> {v: weight}     struggle: max((1 - win_rate)^2, floor); uniform: 1 each. With another power:
                                      max(1/4 x (2 (1 - win_rate))^power, floor), so an even game weighs 1/4 at every power,
                                      and a higher one leans more to the versions that still win
        .loaded -> sorted list        the past versions loaded now (at most max_loaded)
        .next_game() -> {"game": i, "opponent": "self" | v}
            Game i is a past-version game exactly when floor((i + 1) x share) > floor(i x share) and a version
            exists (the share is exact, spread evenly: Phase 2's reading; the share is used as an exact fraction).
            Its opponent is drawn from the loaded set by weight. The loaded set is drawn by weight without
            replacement (all versions when there are at most max_loaded) at the first past-version game, again
            every `redraw_every` past-version games, and at the next past-version game after add_version while
            the set has room.
        .to_json() / OpponentMix.from_json(d, **settings)   everything above survives a restart (7.2), and `settings`,
            when given, replace all the saved ones, so a run whose configuration changed plays by it; the draws are made from
            sha256(seed, what, counter), never from a random-number state, so a restored mix continues exactly.
    FLOOR = 0.05
    training_sides(game) -> the seats whose experience is trained on: ("p1", "p2") for "self", only the learner's
        seat for a past version; game = {"opponent", "learner_seat"}
    sampling_mode(player, purpose) -> "train" only for the learner in a training game, else "trimmed" [C4]
    assert_sampling(roles)          ValueError if a frozen opponent would sample anything but "trimmed", or the
        learner in a training game anything but "train"; roles = {"learner": mode, "frozen": mode}
    FrozenPool(max_loaded=4)        frozen opponents: .load(key, path) -> model (loaded through versions.load_version,
        every parameter requires_grad False, eval mode; never given to an optimiser), .get(key), .drop(key), .keys(),
        .sync({key: path}) drops the others and loads the missing ones. Loading a 5th raises ValueError.

If the struggle weighting ever fails its tests, A10's uniform choice is the fallback (weighting="uniform"; logged,
not a phase failure).
"""
from __future__ import annotations

import hashlib
import math
from fractions import Fraction

FLOOR = 0.05
WEIGHTINGS = ("struggle", "uniform")
SEATS = ("p1", "p2")


def _u(seed: int, what: str, n: int) -> float:
    h = hashlib.sha256(f"vespasian.league.mix:{int(seed)}:{what}:{int(n)}".encode()).digest()
    return int.from_bytes(h[:8], "big") / 2.0 ** 64


def _pick(items: list, weights: list, u: float):
    total = math.fsum(weights)
    x = u * total
    acc = 0.0
    for it, w in zip(items, weights):
        acc += w
        if x < acc:
            return it
    return items[-1]


class OpponentMix:
    def __init__(self, seed: int, weighting: str = "struggle", past_share: float = 0.20, max_loaded: int = 4,
                 redraw_every: int = 50, floor: float = FLOOR, half_life: int | None = None,
                 power: float = 2) -> None:
        if weighting not in WEIGHTINGS:
            raise ValueError(f"weighting must be one of {WEIGHTINGS}, got {weighting!r}")
        if not 0 <= past_share <= 1:
            raise ValueError(f"past_share must be in [0, 1], got {past_share!r}")
        if max_loaded < 1 or redraw_every < 1:
            raise ValueError("max_loaded and redraw_every must be at least 1")
        if not 0 < floor <= 1:
            raise ValueError(f"floor must be above 0 and at most 1, got {floor!r}")
        if half_life is not None and half_life < 1:
            raise ValueError(f"half_life must be at least 1 game, or None, got {half_life!r}")
        if not 0 < power <= 16:
            raise ValueError(f"power must be above 0 and at most 16, got {power!r}")
        self.floor, self.half_life, self.power = floor, half_life, power
        self.seed = int(seed)
        self.weighting = weighting
        self.past_share = past_share
        self._share = Fraction(str(past_share))
        self.max_loaded = int(max_loaded)
        self.redraw_every = int(redraw_every)
        self.versions: list = []
        self.stats: dict = {}            # v -> [score, games]
        self.i = 0                       # training games issued
        self.past_games = 0              # past-version games issued
        self.since_draw = 0              # past-version games since the loaded set was drawn
        self.set_draws = 0               # loaded-set draws made
        self._loaded: list = []
        self._pending = False            # a version was added since the last draw

    # ---- bookkeeping
    def add_version(self, v) -> None:
        if v in self.stats:
            raise ValueError(f"version {v!r} is already a past opponent")
        self.versions.append(v)
        self.stats[v] = [0.0, 0]
        self._pending = True

    def record(self, v, learner_score) -> None:
        if v not in self.stats:
            raise KeyError(f"version {v!r} is not a past opponent")
        s = float(learner_score)
        if s not in (0.0, 0.5, 1.0):
            raise ValueError(f"a game's score is 0, 0.5 or 1, got {learner_score!r}")
        if self.half_life is not None:
            keep = 0.5 ** (1.0 / self.half_life)
            self.stats[v] = [x * keep for x in self.stats[v]]
        self.stats[v][0] += s
        self.stats[v][1] += 1

    def win_rate(self, v) -> float:
        score, games = self.stats[v]
        return (score + 1.0) / (games + 2.0)

    def weights(self) -> dict:
        if self.weighting == "uniform":
            return {v: 1.0 for v in self.versions}
        if self.power == 2:
            return {v: max((1.0 - self.win_rate(v)) ** 2, self.floor) for v in self.versions}
        return {v: max(0.25 * (2.0 * (1.0 - self.win_rate(v))) ** self.power, self.floor) for v in self.versions}

    @property
    def loaded(self) -> list:
        return sorted(self._loaded, key=lambda v: (str(type(v)), v))

    # ---- the schedule
    def is_past_game(self, i: int) -> bool:
        return math.floor((i + 1) * self._share) > math.floor(i * self._share)

    def _draw_set(self) -> None:
        w = self.weights()
        pool = list(self.versions)
        k = min(self.max_loaded, len(pool))
        chosen = []
        for j in range(k):
            v = _pick(pool, [w[x] for x in pool], _u(self.seed, f"set:{self.set_draws}", j))
            chosen.append(v)
            pool.remove(v)
        self._loaded = chosen
        self.set_draws += 1
        self.since_draw = 0
        self._pending = False

    def next_game(self) -> dict:
        i = self.i
        self.i += 1
        if not self.versions or not self.is_past_game(i):
            return {"game": i, "opponent": "self"}
        if (not self._loaded or self.since_draw >= self.redraw_every
                or (self._pending and len(self._loaded) < self.max_loaded)):
            self._draw_set()
        w = self.weights()
        cand = self.loaded
        v = _pick(cand, [w[x] for x in cand], _u(self.seed, "opponent", self.past_games))
        self.past_games += 1
        self.since_draw += 1
        return {"game": i, "opponent": v}

    # ---- restart
    def to_json(self) -> dict:
        return {"seed": self.seed, "weighting": self.weighting, "past_share": self.past_share,
                "max_loaded": self.max_loaded, "redraw_every": self.redraw_every,
                "versions": [[v, self.stats[v][0], self.stats[v][1]] for v in self.versions],
                "i": self.i, "past_games": self.past_games, "since_draw": self.since_draw,
                "set_draws": self.set_draws, "loaded": list(self._loaded), "pending": self._pending,
                **({} if self.floor == FLOOR else {"floor": self.floor}),
                **({} if self.half_life is None else {"half_life": self.half_life}),
                **({} if self.power == 2 else {"power": self.power})}

    @classmethod
    def from_json(cls, d: dict, **settings) -> "OpponentMix":
        saved = {k: d[k] for k in ("weighting", "past_share", "max_loaded", "redraw_every", "floor", "half_life", "power")
                 if k in d}
        mx = cls(d["seed"], **(settings or saved))
        for v, score, games in d["versions"]:
            mx.versions.append(v)
            mx.stats[v] = [float(score), games]
        mx.i = int(d["i"])
        mx.past_games = int(d["past_games"])
        mx.since_draw = int(d["since_draw"])
        mx.set_draws = int(d["set_draws"])
        mx._loaded = list(d["loaded"]) if len(d["loaded"]) <= mx.max_loaded else []      # (too many now: drawn again)
        mx._pending = bool(d["pending"])
        return mx


# ---------------------------------------------------------------------------------------------- who trains, who samples
def training_sides(game: dict) -> tuple:
    seat = game.get("learner_seat")
    if game.get("opponent") == "self":
        return SEATS
    if seat not in SEATS:
        raise ValueError(f"the learner's seat must be p1 or p2, got {seat!r}")
    return (seat,)


_PLAYERS = {"learner": "learner", "frozen": "frozen", "snapshot": "frozen"}
_PURPOSES = ("train", "eval")


def sampling_mode(player: str, purpose: str) -> str:
    if player not in _PLAYERS:
        raise ValueError(f"unknown player {player!r} (learner or frozen)")
    if purpose not in _PURPOSES:
        raise ValueError(f"unknown purpose {purpose!r} (train or eval)")
    return "train" if (_PLAYERS[player] == "learner" and purpose == "train") else "trimmed"


def assert_sampling(roles: dict) -> None:
    """A training game's sides [C4]: the learner samples its full distribution, a frozen opponent trimmed."""
    if "frozen" in roles and roles["frozen"] != sampling_mode("frozen", "train"):
        raise ValueError(f"a frozen opponent must sample 'trimmed' [C4], not {roles['frozen']!r}")
    if "learner" in roles and roles["learner"] != sampling_mode("learner", "train"):
        raise ValueError(f"the learner in a training game must sample 'train' (its full distribution) [C4], "
                         f"not {roles['learner']!r}")


class FrozenPool:
    def __init__(self, max_loaded: int = 4) -> None:
        self.max_loaded = int(max_loaded)
        self._models: dict = {}
        self.meta: dict = {}

    def load(self, key, path, finishing: int = 0):
        """finishing: loaded versions that are no longer drawn and only finish their games; they take no place."""
        from vespasian.league import versions

        if key in self._models:
            return self._models[key]
        if len(self._models) - int(finishing) >= self.max_loaded:
            raise ValueError(f"{len(self._models)} frozen versions are loaded already (at most {self.max_loaded}); "
                             f"drop one first")
        model, meta = versions.load_version(path)
        for p in model.parameters():
            p.requires_grad_(False)
        model.eval()
        self._models[key] = model
        self.meta[key] = meta
        return model

    def get(self, key):
        return self._models[key]

    def drop(self, key) -> None:
        self._models.pop(key, None)
        self.meta.pop(key, None)

    def keys(self) -> list:
        return list(self._models)

    def sync(self, wanted: dict) -> None:
        for k in [k for k in self._models if k not in wanted]:
            self.drop(k)
        for k, path in wanted.items():
            self.load(k, path)


__all__ = ["OpponentMix", "FLOOR", "training_sides", "sampling_mode", "assert_sampling", "FrozenPool"]


# ---------------------------------------------------------------------------------------------- verify jobs (6.5a-e)
def _result(cid: str, ok: bool, measured, threshold) -> dict:
    return {"id": cid, "pass": bool(ok), "measured": measured, "threshold": threshold}


def run_checks(seed: int, out_dir, dev: bool = True) -> list:
    """6.5a-e. The counts are the plan's in both modes (they are cheap); the frozen opponent of 6.5d is the tiny
    model in development and the standard one formally. -> [{"id", "pass", "measured", "threshold"}]"""
    from pathlib import Path

    import torch

    from vespasian.league import model_api, purity, versions
    from vespasian.verify.thresholds6 import THRESHOLDS as T

    M = T["6.5"]
    res = []
    # 6.5a: shares over 10,000 games
    mx = OpponentMix(seed=seed)
    for v in range(5):
        mx.add_version(v)
    games = [mx.next_game() for _ in range(M["games"])]
    past = sum(1 for g in games if g["opponent"] != "self") / M["games"]
    res.append(_result("6.5a", abs(past - M["past_share"]) <= M["tolerance"]
                       and abs((1 - past) - M["self_share"]) <= M["tolerance"],
                       {"past_share": past, "self_share": 1 - past, "games": M["games"]},
                       {"past_share": M["past_share"], "tolerance": M["tolerance"]}))
    # 6.5b: weighting monotone in the learner's measured win rate, none drawn zero times, at most 4 loaded
    rates = {0: 0.95, 1: 0.70, 2: 0.50, 3: 0.30, 4: 0.10}
    mx = OpponentMix(seed=seed + 1)
    for v in rates:
        mx.add_version(v)
    for v, r in rates.items():
        wins = round(r * 200)
        for i in range(200):
            mx.record(v, 1 if i < wins else 0)
    counts = {v: 0 for v in rates}
    most_loaded = 0
    for _ in range(M["games"]):
        g = mx.next_game()
        most_loaded = max(most_loaded, len(mx.loaded))
        if g["opponent"] != "self":
            counts[g["opponent"]] += 1
    by_rate = [counts[v] for v in sorted(rates, key=rates.get)]
    res.append(_result("6.5b", by_rate == sorted(by_rate, reverse=True) and min(by_rate) > 0
                       and most_loaded <= M["max_loaded"],
                       {"counts_by_learner_win_rate_low_to_high": by_rate, "most_loaded": most_loaded},
                       {"monotone": True, "min_count": 1, "max_loaded": M["max_loaded"]}))
    # 6.5c: only the learner's side of a past-version game is trained on (here and in the training feed)
    sides_ok = (training_sides({"opponent": "self", "learner_seat": "p1"}) == ("p1", "p2")
                and training_sides({"opponent": 3, "learner_seat": "p2"}) == ("p2",)
                and training_sides({"opponent": 0, "learner_seat": "p1"}) == ("p1",))
    feed = purity.TrainingFeed()
    got = feed.add({"kind": "train_past", "learner_seat": "p2", "positions": {"p1": ["x"], "p2": ["y", "z"]}})
    res.append(_result("6.5c", sides_ok and got == ["y", "z"], {"training_sides": sides_ok, "feed": got},
                       "learner's seat only"))
    # 6.5d: a frozen opponent is byte-identical after 100 learner updates
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cfg = model_api.tiny_config() if dev else model_api.standard_config()
    learner = model_api.build(cfg, seed=seed)
    versions.save_version(out / "V0.pt", learner, version=0, training_step=0)
    pool = FrozenPool(max_loaded=M["max_loaded"])
    frozen = pool.load("V0", out / "V0.pt")
    before = model_api.weights_sha256(frozen)
    opt = torch.optim.Adam(learner.parameters(), lr=1e-2)
    pos = model_api.fixed_positions(8, seed % 1_000_003)
    for _ in range(M["frozen_updates"]):
        opt.zero_grad()
        logits, value = model_api.forward(learner, pos)
        with torch.no_grad():
            model_api.forward(frozen, pos)
        loss = value.mean() + torch.where(torch.isfinite(logits), logits, torch.zeros_like(logits)).mean()
        loss.backward()
        opt.step()
    moved = model_api.weights_sha256(learner) != before
    same = model_api.weights_sha256(frozen) == before
    no_grad = all(not p.requires_grad for p in frozen.parameters()) and not frozen.training
    res.append(_result("6.5d", moved and same and no_grad,
                       {"learner_changed": moved, "frozen_identical": same, "frozen_no_grad_eval": no_grad,
                        "updates": M["frozen_updates"]}, "byte-identical"))
    # 6.5e: who samples how [C4]
    e_ok = (sampling_mode("learner", "train") == "train" and sampling_mode("frozen", "train") == "trimmed"
            and sampling_mode("learner", "eval") == "trimmed" and sampling_mode("frozen", "eval") == "trimmed")
    refused = 0
    for roles in ({"learner": "train", "frozen": "train"}, {"learner": "trimmed", "frozen": "trimmed"}):
        try:
            assert_sampling(roles)
        except ValueError:
            refused += 1
    assert_sampling({"learner": "train", "frozen": "trimmed"})
    from vespasian.league import play
    try:
        play.play_games(learner, "random", [{"team_seed": {"A": 2 ** 31, "B": 2 ** 31 + 1}, "battle_seed": 2 ** 31,
                                             "seat_of": {"A": "p1", "B": "p2"}}], sampling_a="train")
        play_refuses = False
    except ValueError:
        play_refuses = True
    res.append(_result("6.5e", e_ok and refused == 2 and play_refuses,
                       {"modes": e_ok, "bad_roles_refused": refused, "league_play_refuses_train": play_refuses},
                       "frozen trimmed, learner full"))
    return res
