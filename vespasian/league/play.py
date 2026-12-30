"""League games on the real engine (checks 6.1d / 6.6c's one-forward-pass part; the games behind 6.3, 6.6, 6.8 and
6.13) and the forward-pass counter.

    The one-forward-pass count is 5.12's counter (vespasian.model5.onepass.PassCounter wraps each model; every batch
    carries its rows' decision keys (game, side, q) as batch["_keys"], as Phase 5's actor does; one_pass_report judges
    it: exactly one pass per decision with more than one option, the action one that pass can give in its sampling
    mode, no pass for a forced decision, no pass over a row no decision was played for). Since the integration step;
    before it the league's own ForwardCounter (below) stood in for it. ForwardCounter is kept as a second, independent
    ledger: a decision counts as one pass in the result only when both agree.
    ForwardCounter()          the league's own ledger. A decision is "one pass" when exactly one model forward pass
                              computed a row for it and the action played came from that row.
        .asked(key, n_options)    the engine asked for this decision; only decisions with more than one option count
                                  (a forced decision never reaches the model: ValueError)
        .forward(keys)            one forward pass computed one row for each key
        .played(key, row)         the action played for `key` came from the row of `row` (None: from no pass)
        .summary() -> {"decisions", "one_pass", "share", "extra_passes": [...], "no_pass": [...],
                       "wrong_row": [...], "forward_passes"}
    teams_for_seeds(seeds, pool=None, added=()) -> {seed: packed team}   the team generator's team for each team seed;
        added: folders of teams that were added to the run (league/teampool.py)
                              (engine/src/harness/teamseeds.js -> teamFromSeed, Phase 4), the same on every call
    play_games(a, b, schedule, *, sampling_a="trimmed", sampling_b="trimmed", max_in_flight=1, pool=None, ...)
        a: a model; b: a model or "random" | "maxdamage". Plays every game of `schedule` (league/schedule.py's game
        dicts: team_seed {A, B}, seat_of {A, B}, battle_seed) through the bridge in match mode with the frozen
        settings (8 workers, TCP loopback; the workers' Rust encoder with facts, model_api.bridge_options()), at most
        max_in_flight games at once, every game sent with purpose "evaluation" (names never hidden) and open sheets.
        The models play on model_api.play_device() (copies are moved there; the caller's models are not touched).
        A forced decision (one legal option) is answered without the model. Teams come from the team seeds,
        the battle from the battle seed, the bots' seeds from the battle seed, and each model side samples from a
        generator seeded by the battle seed and its seat, so a game's actions do not depend on which other games
        shared its forward passes. Sampling is "trimmed" (every league evaluation game [C4]) or "top" (the
        top-choice games of 6.6); "train" is refused: full sampling belongs to the learner in training games only.
        A game the engine discards (crash, hang) is replayed with the same spec, at most 3 times. When no game ends for
        stall_s, the worker processes that hold games are killed, so their games count as discarded and are replayed too.
        A game discarded a 4th time raises UnplayableGame: it is never left out, and trying again would end the same way.
        Its record is then in <log_dir>/unplayable/<battle seed>.json, and one line for engine/src/replay.js beside it.
        -> {"scores": [A's score per game, in schedule order], "games": [{"battle_seed", "team_seed", "seat_of",
            "reason", "result", "turns", "replays"}], "decisions" (with more than one option), "one_pass_share"
            (the share both counters agree came from one pass), "counter_kind": "5.12", "onepass": 5.12's report,
            "counter": the league ledger's summary, "seconds", "replays", "tainted"}
        look_ahead={"A": block or None, "B": ...} (docs/think-ahead-plan.md 4.1; a block's keys are those of
        look_ahead.play, the ones left out have their defaults): that side's turn decisions are looked ahead. The model
        rows this takes join the same forward passes. None, or depth 0 on both sides, is exactly the game without it. The
        result then has "look_ahead": {"A", "B": the blocks, "decisions": turn decisions of these seats, and the counts of
        vespasian.lookahead.driver.Driver.summary()}, and each entry of "games" has "depth" {"A", "B"}. Always: "depth" {"A", "B"},
        0 for a side that does not look ahead. A side in a closed game needs inputs that play by guesses. keep: a list that gets every look-ahead's record. on_result(i, r):
        called as each game ends, with its index in the schedule and its result.
        rust_threads: games of two models with the same believed inputs and no look-ahead are played by that many threads of this
        process (vespasian/rsbattles) in place of the Node workers: the same games. Any others are the workers' as without it.
    play_one_game(version_path, opponent="random", seed=...) -> {"finished", "reason", "decisions",
        "one_pass_share", "score", "result", "turns", "version", ...}  the golden fixture's game (6.4d)

    With record=True (the league loop always asks for it; check 6.15e) the workers also send each finished game's
    record (Game.record(): the seed the battle was built from and the two packed teams it played) and every game
    in the result carries "logged_seed" (that seed string) and "teams_ok": both logged teams equal the scheduled
    teams once the per-game shuffle of team and move order is undone (canonical_team). seed_string(n) is the
    engine's own seed string for a battle seed (engine/src/teams.js seedString).

MD V2 (docs/v2-plan.md 2.4 and 2.7); without these arguments every game is what it was:
    play_games(..., pool=, rules="open", inputs=None)
        pool    also "pack:<path>" (a team pack with the plan's own shares), or pack_pool()'s answer for other settings
        rules   "open", "closed" or a function (game dict) -> "open" | "closed". A model with open_only=True in a closed game
                raises ValueError before any game starts
        inputs  {"A": profile, "B": profile} (vespasian.models.profile; only "A" against a bot): each side's bucket table,
                set odds and kind of closed facts
        Each entry of "games" also has "rules", with inputs "inputs" ({"A": name, "B": name}), and with teams of a pack
        "tiers" ({"A": "common" | "rare", "B": ...}).
    pack_pool(teams, odds) -> "full" | "pack:<path>" | {"source", "settings"}     the pool of a model's settings
        (settings["teams"], settings["odds"]); the last form carries shares or odds that are not the generator's defaults
    drawn_teams(seeds, pool) -> ({seed: packed team}, {seed: {"section", "split", "tier", "packId"}}; {} without a pack)
    bridge_profiles(*profiles) -> BridgeServer's profiles and default_profile (the first one), each file checked against
        its sha256; {} without a profile
"""
from __future__ import annotations

import contextlib
import json
import math
import re
import subprocess
import tempfile
import threading
import time
from collections import defaultdict
from pathlib import Path

import torch

from vespasian import models
from vespasian.league import model_api

ROOT = Path(__file__).resolve().parents[2]
TEAMSEEDS_JS = ROOT / "engine" / "src" / "harness" / "teamseeds.js"
BOTS = ("random", "maxdamage")
EVAL_MODES = ("trimmed", "top")
MAX_REPLAYS = 3
STALL_S = 900.0
PACK = "pack:"
# what engine/src/teamgen/pack.js draws with when it is not told otherwise
PACK_SHARES = models.SHARES


class UnplayableGame(RuntimeError):
    """A scheduled game was discarded on every try. `game`: what is known of it (schedule entry, spec, reasons, record)."""

    def __init__(self, message: str, game: dict):
        super().__init__(message)
        self.game = game
        self.path = None                         # where play_games saved it


def save_unplayable(log_dir, game: dict) -> Path:
    d = Path(log_dir) / "unplayable"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{game['battle_seed']}.json"
    path.write_text(json.dumps(game, indent=1, sort_keys=True, default=str) + "\n")
    if game["record"]:
        path.with_suffix(".jsonl").write_text(json.dumps(game["record"]) + "\n")
    return path


# ---------------------------------------------------------------------------------------------- the counter
class ForwardCounter:
    def __init__(self) -> None:
        self._order: list = []
        self._n: dict = {}
        self._passes: dict = defaultdict(int)
        self._played: dict = {}
        self.forward_passes = 0

    def asked(self, key, n_options: int) -> None:
        if int(n_options) <= 1:
            raise ValueError(f"decision {key!r} has {n_options} option(s); a forced decision never reaches the model")
        if key in self._n:
            raise ValueError(f"decision {key!r} asked twice")
        self._n[key] = int(n_options)
        self._order.append(key)

    def forward(self, keys) -> None:
        self.forward_passes += 1
        for k in keys:
            self._passes[k] += 1

    def played(self, key, row) -> None:
        self._played[key] = row

    def summary(self) -> dict:
        extra, none, wrong = [], [], []
        one = 0
        for k in self._order:
            p = self._passes.get(k, 0)
            r = self._played.get(k, None)
            if p > 1:
                extra.append(k)
            elif p == 0 or r is None:
                none.append(k)
            elif r != k:
                wrong.append(k)
            else:
                one += 1
        n = len(self._order)
        return {"decisions": n, "one_pass": one, "share": (one / n) if n else None, "extra_passes": extra,
                "no_pass": none, "wrong_row": wrong, "forward_passes": self.forward_passes}


# ---------------------------------------------------------------------------------------------- teams
def _pool_arg(pool) -> str:
    if pool is None or pool == "full":
        return "full"
    if isinstance(pool, str):
        return pool
    return ",".join(str(x) for x in pool)


def pack_pool(teams: dict, odds: dict):
    if teams["source"] != "pack":
        return "full"
    source = PACK + teams["pack"]
    beside = Path(teams["pack"]).with_name("buckets.json.gz") == Path(odds["buckets"])
    if beside and all(teams[k] == v for k, v in PACK_SHARES.items()):
        return source
    return {"source": source, "settings": {"teams": dict(teams), "odds": {k: odds.get(k) for k in ("buckets", "buckets_sha256")}}}


def teams_for_seeds(seeds, pool=None, added=()) -> dict:
    return drawn_teams(seeds, pool, added)[0]


def drawn_teams(seeds, pool=None, added=()) -> tuple:
    if not (uniq := _seeds(seeds)):
        return {}, {}
    with TeamMaker(pool) as maker:
        return maker.drawn(uniq, added)


def _seeds(seeds) -> list[int]:
    uniq = sorted({int(s) for s in seeds})
    for s in uniq:
        if not 0 <= s <= 0xFFFFFFFF:
            raise ValueError(f"team seed must be a 32-bit unsigned integer, got {s}")
    return uniq


class TeamMaker:
    """The teams of team seeds, from one helper process (teamseeds.js --serve) that starts at the first ask and stays until
    close(): starting it and reading its pack takes about a second. One ask at a time."""

    def __init__(self, pool=None) -> None:
        self.pool = pool
        self._p = self._dir = None
        self._closed = False
        self._lock = threading.Lock()                         # starting and closing may come from two threads

    def __enter__(self) -> "TeamMaker":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _start(self) -> None:
        settings = self.pool["settings"] if isinstance(self.pool, dict) else None
        source = self.pool["source"] if isinstance(self.pool, dict) else self.pool
        self._dir = tempfile.TemporaryDirectory(prefix="vespasian-teams-")
        how = ["--source", source] if isinstance(source, str) and source.startswith(PACK) else ["--pool", _pool_arg(source)]
        if settings is not None:
            (Path(self._dir.name) / "settings.json").write_text(json.dumps(settings))
            how += ["--settings", str(Path(self._dir.name) / "settings.json")]
        with open(Path(self._dir.name) / "errors", "wb") as errors:
            self._p = subprocess.Popen(["node", str(TEAMSEEDS_JS), "--serve", *how], cwd=ROOT, text=True, stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=errors)

    def drawn(self, seeds, added=()) -> tuple:
        """({seed: packed team}, {seed: where it came from})."""
        if not (uniq := _seeds(seeds)):
            return {}, {}
        with self._lock:
            if self._closed:
                raise RuntimeError("the team maker is closed")
            if self._p is None:
                self._start()
            p, folder, line = self._p, self._dir, ""
        with contextlib.suppress(BrokenPipeError, ValueError):         # ValueError: closed by another thread
            p.stdin.write(json.dumps({"seeds": uniq, "added": [str(Path(a).resolve()) for a in added]}) + "\n")
            p.stdin.flush()
            line = p.stdout.readline()
        if not line.endswith("\n"):
            p.wait()
            errors = Path(folder.name) / "errors"
            why = errors.read_text(errors="replace")[-2000:] if errors.exists() else "it was closed"
            self._end()
            raise RuntimeError(f"teamseeds.js failed: {why}")
        out = json.loads(line)
        teams = {int(k): v for k, v in out["teams"].items()}
        missing = [s for s in uniq if s not in teams]
        if missing:
            raise RuntimeError(f"teamseeds.js returned no team for seeds {missing[:5]}")
        return teams, {int(k): v for k, v in out.get("meta", {}).items()}

    def close(self) -> None:
        self._closed = True
        self._end()

    def _end(self) -> None:
        with self._lock:
            p, self._p = self._p, None
        if p is not None:
            p.kill()                                          # first: an ask that waits on another thread ends with it
            p.wait()
            for pipe in (p.stdin, p.stdout):
                with contextlib.suppress(BrokenPipeError):
                    pipe.close()
            self._dir.cleanup()


# ---------------------------------------------------------------------------------------------- sheets and inputs (MD V2)
def bridge_profiles(*profiles) -> dict:
    from vespasian.league.export import checked_profile

    out: dict = {}
    for p in profiles:
        if p is None:
            continue
        checked = checked_profile(p)
        seen = out.setdefault(p["name"], checked)
        if seen != checked:
            raise ValueError(f"two different inputs are called {p['name']!r}")
    if not out:
        return {}
    return {"profiles": {name: {"buckets": str(ROOT / p["buckets"]), "sets": None if p["sets"] is None else str(ROOT / p["sets"]),
                                "closed": p["closed"]} for name, p in out.items()},
            "default_profile": next(iter(out))}


def _one_believed(inputs: dict | None) -> bool:
    """Whether both sides have the same inputs, of the kind that the games in Rust make."""
    return bool(inputs) and inputs["A"] == inputs["B"] and inputs["A"]["closed"] == "believed"


def rules_of(schedule: list, rules, players=()) -> list:
    """Each game's sheets; ValueError when a closed game would be played by a model that may only play open ones."""
    out = [rules(g) for g in schedule] if callable(rules) else [rules] * len(schedule)
    bad = [r for r in out if r not in ("open", "closed")]
    if bad:
        raise ValueError(f"rules must be 'open' or 'closed', got {bad[0]!r}")
    if "closed" in out and any(getattr(m, "open_only", False) for m in players):
        raise ValueError(f"{out.count('closed')} of {len(out)} games have closed sheets, but a model in them may play open "
                         f"sheets only: it was made for an older version of the inputs")
    return out


# ---------------------------------------------------------------------------------------------- the player
def _subseed(seed: int, *names) -> int:
    from vespasian.selfplay.actor import subseed

    return subseed(seed, *names)


class _Game:
    __slots__ = ("g", "index", "spec", "sides", "gens", "tainted", "worker")

    def __init__(self, g, index, spec, sides, gens, worker=None):
        self.g, self.index, self.spec, self.sides, self.gens = g, index, spec, sides, gens
        self.worker = worker
        self.tainted = 0


class LeaguePlayer:
    """The bridge's scheduler and batch policy for one list of scheduled games (BridgeServer match mode)."""

    def __init__(self, models: dict, modes: dict, bot_b, schedule: list, teams: dict, max_in_flight: int,
                 encoder, counter: ForwardCounter, record: bool = False, rules: list | None = None,
                 inputs: dict | None = None, team_meta: dict | None = None, look=None, look_ahead=None) -> None:
        self.models = models                    # "A" / "B" -> model
        self.modes = modes                      # "A" / "B" -> sampling mode
        self.bot_b = bot_b                      # None or the bot playing side B
        self.schedule = schedule
        self.teams = teams
        self.max_in_flight = int(max_in_flight)
        self.enc = encoder
        self.counter = counter
        self.played: list = []                  # 5.12's record of every decision answered: key, n, action, mode
        self.side_of: dict = {}                 # (game id, seat) -> "A" | "B"
        self.record = bool(record)
        self.rules = rules                      # each game's sheets, in schedule order (None: all open)
        self.inputs = inputs                    # "A" / "B" -> the name of its input profile, or None
        self.team_meta = team_meta or {}        # team seed -> what the pack says of the team
        self.look = look                        # None or a vespasian.lookahead.driver.Driver
        self.look_ahead = look_ahead            # "A" / "B" -> look_ahead.play block or None
        self.queue = list(range(len(schedule)))[::-1]
        self.games: dict[str, _Game] = {}
        self.results: dict[int, dict] = {}
        self.replays: dict[int, int] = defaultdict(int)
        self.discards: dict[int, list] = defaultdict(list)      # game -> why each try was discarded
        self._died: list = []                   # the games of the worker process that died last
        self.c = {"issued": 0, "ended": 0, "discarded": 0, "tainted_games": 0, "encode_errors": 0,
                  "rows_nonfinite": 0, "forced_rows": 0}
        self._n = 0
        self.last_end = time.monotonic()

    def done(self) -> bool:
        return len(self.results) == len(self.schedule)

    # ---- scheduler
    def next_game(self, worker):
        if not self.queue or len(self.games) >= self.max_in_flight:
            return None
        i = self.queue.pop()
        game = self.schedule[i]
        sa, sb = game["seat_of"]["A"], game["seat_of"]["B"]
        if {sa, sb} != {"p1", "p2"}:
            raise ValueError(f"game {i}: seats {game['seat_of']} are not p1 and p2")
        bs = int(game["battle_seed"])
        teams = {sa: self.teams[int(game["team_seed"]["A"])], sb: self.teams[int(game["team_seed"]["B"])]}
        players = {sa: "py", sb: self.bot_b if self.bot_b else "py"}
        sides = {sa: "A"} if self.bot_b else {sa: "A", sb: "B"}
        g = f"lg{self._n}"
        for seat, lab in sides.items():
            self.side_of[(g, seat)] = lab
        gens = {s: torch.Generator().manual_seed(_subseed(bs, "league-sampling", s)) for s in sides}
        self._n += 1
        spec = {"g": g, "seed": bs, "teams": teams, "players": players,
                "botSeeds": {"p1": _subseed(bs, "bot", "p1"), "p2": _subseed(bs, "bot", "p2")}, "shuffle": True}
        if getattr(self.enc, "arrays", False):      # the workers' Rust encoder: evaluation never hides names
            spec.update(purpose="evaluation", rules=self.rules[i] if self.rules else "open")
        if self.inputs:
            spec["inputs"] = {seat: self.inputs[lab] for seat, lab in sides.items()}
        if self.record:
            spec["record"] = True
        if self.look is not None:
            self.look.open(spec, {s: self.look_ahead.get(lab) for s, lab in sides.items()})
        self.games[g] = _Game(g, i, spec, sides, gens, worker)
        self.c["issued"] += 1
        return spec

    def on_begin(self, msg) -> None:
        pass

    def on_end(self, msg) -> None:
        from vespasian.selfplay.trajectory import FINISH_REASONS, reward_for

        G = self.games.get(str(msg["g"]))
        if G is None:
            return
        if msg.get("worker_died") and G not in self._died:
            self._died = [o for o in self.games.values() if o.worker == G.worker]
        del self.games[G.g]
        self.last_end = time.monotonic()
        if self.look is not None:
            self.look.close(G.g)
        i = G.index
        game = self.schedule[i]
        if msg.get("reason") not in FINISH_REASONS or msg.get("result") is None:
            self.c["discarded"] += 1
            self.replays[i] += 1
            died = bool(msg.get("worker_died"))
            self.discards[i].append("its worker process died" if died else str(msg.get("reason")))
            if self.replays[i] > MAX_REPLAYS:
                raise self._unplayable(G, msg, died)
            self.queue.append(i)
            return
        self.c["ended"] += 1
        if G.tainted:
            self.c["tainted_games"] += 1
        res = msg["result"]
        self.results[i] = {"battle_seed": int(game["battle_seed"]),
                           "team_seed": {"A": int(game["team_seed"]["A"]), "B": int(game["team_seed"]["B"])},
                           "seat_of": dict(game["seat_of"]), "reason": msg["reason"], "result": res,
                           "turns": res.get("turns"), "score": reward_for(res, game["seat_of"]["A"]),
                           "replays": self.replays.get(i, 0), "rules": G.spec.get("rules", "open")}
        if self.inputs:
            self.results[i]["inputs"] = {lab: G.spec["inputs"][seat] for seat, lab in G.sides.items()}
        if self.team_meta:
            self.results[i]["tiers"] = {s: self.team_meta[int(game["team_seed"][s])]["tier"] for s in "AB"}
        if self.record:
            rec = msg.get("record") or {}
            logged = rec.get("teams") or {}
            sa, sb = game["seat_of"]["A"], game["seat_of"]["B"]
            want = {sa: self.teams[int(game["team_seed"]["A"])], sb: self.teams[int(game["team_seed"]["B"])]}
            ok = all(isinstance(logged.get(s), str) and canonical_team(logged[s]) == canonical_team(want[s])
                     for s in ("p1", "p2"))
            self.results[i].update(logged_seed=rec.get("seed"), teams_ok=bool(ok))
            if isinstance(rec, dict) and rec:
                self.results[i]["replay"] = rec        # seed, validated teams, every choice: the full log [A13, A14]

    def _unplayable(self, G: _Game, msg: dict, died: bool) -> UnplayableGame:
        i, game = G.index, self.schedule[G.index]
        others = [o.spec for o in self._died if died and o is not G]
        why = f"game {i} (battle seed {game['battle_seed']}) was discarded {self.replays[i]} times " \
              f"({', '.join(dict.fromkeys(self.discards[i]))})"
        if others:
            why += f"; {len(others)} other games were in the same process, so one of them may be the cause"
        return UnplayableGame(why, {"what": why, "game": i, "battle_seed": int(game["battle_seed"]), "schedule": game,
                                    "spec": G.spec, "discards": list(self.discards[i]),
                                    "record": msg.get("record") if isinstance(msg.get("record"), dict) else None,
                                    "in_the_same_process": others})

    # ---- batch policy
    def __call__(self, msgs):
        from vespasian.model.encoder import EncodeError
        from vespasian.model.sampling import choose, full_probs
        from vespasian.rsenc.wire import WireError

        answers = [0] * len(msgs)
        groups: dict[str, list] = defaultdict(list)
        for i, m in enumerate(msgs):
            G = self.games[str(m["g"])]
            label = G.sides[m["s"]]
            if self.look is not None and m["t"] != "decide":
                answers[i] = self.look.frame(m, label, i)
                continue
            n = int(m["n"]) if "n" in m else len(m["actions"])
            key = (G.g, int(m["q"]), m["s"])
            pkey = (G.g, m["s"], int(m["q"]))        # 5.12's key order, as Phase 5's actor writes it
            mode = self.modes[label]
            if n <= 1:                               # forced: never reaches the model
                self.c["forced_rows"] += 1
                answers[i] = 0
                self.played.append({"key": pkey, "n": n, "action": 0, "mode": mode})
                continue
            self.counter.asked(key, n)
            try:
                pos = self.enc.position(m) if getattr(self.enc, "arrays", False) else self.enc.encode(
                    m["obs"], m["opts"], None)
            except (EncodeError, WireError, ValueError):
                self.c["encode_errors"] += 1
                G.tainted += 1
                answers[i] = int(torch.randint(n, (1,), generator=G.gens[m["s"]]))
                self.counter.played(key, None)
                self.played.append({"key": pkey, "n": n, "action": answers[i], "mode": mode})
                continue
            groups[label].append((i, m, G, key, pkey, n, pos))
        if self.look is not None:
            self.look.predict(lambda label, *a: model_api.predict(self.models[label], self.enc, *a), answers)
            for label in self.look.groups():
                groups[label]                    # a pass for the look-aheads' rows alone, if need be
        for label, rows in groups.items():
            more = self.look.rows(label) if self.look is not None else []
            batch = self.enc.collate([r[6] for r in rows] + [r.pos for r in more])
            batch["_keys"] = [r[4] for r in rows] + [r.key for r in more]
            with torch.no_grad():
                logits, value = model_api.forward(self.models[label], batch)
            self.counter.forward([r[3] for r in rows])
            if more:
                self.look.answer(more, logits, value, len(rows), answers)
            logits = logits.detach()[:len(rows)].float().cpu()
            value = value.detach()[:len(rows)].float().cpu()
            probs = full_probs(logits)
            for j, (i, m, G, key, pkey, n, pos) in enumerate(rows):
                row = logits[j, :n]
                ok = bool(torch.isfinite(row).all()) and bool(torch.isfinite(value[j]))
                if not ok:
                    self.c["rows_nonfinite"] += 1
                    G.tainted += 1
                    answers[i] = int(torch.randint(n, (1,), generator=G.gens[m["s"]]))
                    self.counter.played(key, None)
                else:
                    answers[i] = int(choose(probs[j, :n], self.modes[label], G.gens[m["s"]]))
                    self.counter.played(key, key)
                self.played.append({"key": pkey, "n": n, "action": answers[i], "mode": self.modes[label]})
                if self.look is not None and ok:
                    answers[i] = self.look.decide(m, probs[j, :n], value[j], self.modes[label], raw=answers[i],
                                                  entry=self.played[-1])
        return answers


def seed_string(n: int) -> str:
    """The engine's seed string for a battle seed (engine/src/teams.js seedString): what a game's record logs."""
    return f"sodium,{int(n) & 0xFFFFFFFF:032x}"


def _to_id(x: str) -> str:
    """Showdown's toID: lower case, letters and digits only ("High Horsepower", "HighHorsepower" -> "highhorsepower")."""
    return re.sub(r"[^a-z0-9]", "", str(x).lower())


_ID_FIELDS = (0, 1, 2, 3, 5, 7)   # nickname, species, item, ability, nature, gender (moves: 4, each one)


def canonical_team(packed: str) -> tuple:
    """A packed team with the per-game shuffle undone: its sets in sorted order, each with its moves sorted (the
    worker shuffles team order and move order before every game, engine/src/shuffle.js). Names are compared as
    Showdown IDs: the generator writes move IDs, the engine's record writes the packed names."""
    mons = []
    for mon in str(packed).split("]"):
        f = mon.split("|")
        for k in _ID_FIELDS:
            if k < len(f):
                f[k] = _to_id(f[k])
        if len(f) > 4:
            f[4] = ",".join(sorted(_to_id(m) for m in f[4].split(",")))
        mons.append("|".join(f))
    return tuple(sorted(mons))


def _is_model(x) -> bool:
    return isinstance(x, torch.nn.Module)


def _on(model, device: torch.device):
    """The model on `device`: itself when it is already there, else a copy (the caller's model is not moved)."""
    import copy

    cur = next(iter(model.parameters())).device if any(True for _ in model.parameters()) else torch.device("cpu")
    m = model if cur == device else copy.deepcopy(model).to(device)
    m.eval()
    return m


def _played_by(p: dict, player: LeaguePlayer, pc, models: dict) -> bool:
    """Whether decision p was the model `pc`'s (by the side that made it)."""
    G_side = player.side_of.get((p["key"][0], p["key"][1]))
    return G_side is not None and models.get(G_side) is pc


def one_pass_share(summ: dict, rep5: dict):
    """The share of decisions (with more than one option) that came from exactly one forward pass, by both counters:
    5.12's (drawn from its one pass / decisions) and the league ledger's; 0.0 when 5.12's report has a failure that is
    not tied to one decision (a pass over rows without a key, a pass for no played decision, a forced decision with a
    pass) or when the two counters do not count the same decisions. None when there was no such decision."""
    n = summ["decisions"]
    if not n:
        return None
    if rep5["multi_option"] != n or rep5["unkeyed_rows"] or rep5["unplayed_passes"] or rep5["single_with_pass"]:
        return 0.0
    return min(summ["one_pass"], rep5["drawn_from_pass"]) / n


def _merge_reports(reps: list) -> dict:
    if len(reps) == 1:
        return reps[0]
    out = {"decisions": sum(r["decisions"] for r in reps), "multi_option": sum(r["multi_option"] for r in reps),
           "max_passes": max(r["max_passes"] for r in reps), "min_passes": min(r["min_passes"] for r in reps),
           "drawn_from_pass": sum(r["drawn_from_pass"] for r in reps),
           "single_with_pass": sum(r["single_with_pass"] for r in reps),
           "unplayed_passes": sum(r["unplayed_passes"] for r in reps),
           "unkeyed_rows": sum(r["unkeyed_rows"] for r in reps),
           "forward_calls": sum(r["forward_calls"] for r in reps),
           "modes": {}, "failures": [f for r in reps for f in r["failures"]][:20],
           "passed": all(r["passed"] for r in reps)}
    for r in reps:
        for k, v in r["modes"].items():
            out["modes"][k] = out["modes"].get(k, 0) + v
    looks = [r["look_ahead"] for r in reps if "look_ahead" in r]
    if looks:
        out["look_ahead"] = {k: (max if k == "most_rows" else sum)(x[k] for x in looks) for k in looks[0]}
    return out


def play_games(a, b, schedule, *, sampling_a: str = "trimmed", sampling_b: str = "trimmed", max_in_flight: int = 1,
               pool=None, counter: ForwardCounter | None = None, progress=None, progress_every_s: float = 60.0,
               log_dir=None, stall_s: float = STALL_S, record: bool = False, label=None, device=None,
               rules="open", inputs: dict | None = None, look_ahead: dict | None = None, keep: list | None = None,
               on_result=None, rust_threads: int | None = None) -> dict:
    if not _is_model(a):
        raise ValueError("side A must be a model")
    for side, mode in (("A", sampling_a), ("B", sampling_b)):
        if mode not in EVAL_MODES:
            raise ValueError(f"side {side} would sample {mode!r}: league games sample 'trimmed' (or 'top' for the "
                             f"top-choice games); full sampling ('train') is for the learner in training games only [C4]")
    if isinstance(b, str):
        if b not in BOTS:
            raise ValueError(f"side B must be a model or one of {BOTS}, got {b!r}")
    elif not _is_model(b):
        raise ValueError("side B must be a model or a bot name")
    if int(max_in_flight) < 1:
        raise ValueError("max_in_flight must be at least 1")
    schedule = list(schedule)
    if not schedule:
        raise ValueError("an empty schedule")
    sides = {"A": a} if isinstance(b, str) else {"A": a, "B": b}
    rules = rules_of(schedule, rules, sides.values())
    if inputs is not None and set(inputs) != set(sides):
        raise ValueError(f"inputs must name a profile for each model ({', '.join(sides)}), got {sorted(inputs)}")
    profiles = bridge_profiles(*(inputs or {}).values())

    look = None
    if any(c and c.get("depth") for c in (look_ahead or {}).values()):      # nothing of the look-ahead is loaded before
        from vespasian.lookahead import driver, settings

        look_ahead = settings.seats({s: look_ahead.get(s) and {"play": look_ahead[s]} for s in ("A", "B")})
        for side, model in (("A", a), ("B", b)):
            if (cfg := look_ahead[side]) and isinstance(model, str):
                raise ValueError(f"side {side} is the bot {model!r}: only a model can look ahead")
            if cfg and cfg["opp_model"] == "predict" and model_api.config_of(model).get("predict") is False:
                raise ValueError(f"side {side}: opp_model 'predict' needs a model with the prediction head")
            if cfg and "closed" in rules and (inputs is None or inputs[side]["closed"] != "believed"):
                raise ValueError(f"side {side}: a look-ahead in closed games needs inputs that play them by guesses "
                                 f"(a model settings file with sheets.closed_facts \"believed\")")
        look = driver.Driver(keep=keep)
    depth = {s: (look_ahead[s] or {}).get("depth", 0) if look is not None else 0 for s in ("A", "B")}

    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config

    from vespasian.model5.onepass import PassCounter, one_pass_report

    counter = counter if counter is not None else ForwardCounter()
    t0 = time.monotonic()
    seeds = [s for g in schedule for s in (g["team_seed"]["A"], g["team_seed"]["B"])]
    if isinstance(pool, dict) or (isinstance(pool, str) and pool.startswith(PACK)):
        teams, meta = drawn_teams(seeds, pool)
    else:
        teams, meta = teams_for_seeds(seeds, pool=pool), None
    device = torch.device(device or model_api.play_device())
    on_dev: dict = {}

    def placed(m):
        if id(m) not in on_dev:                  # a model playing both sides is placed (and counted) once
            on_dev[id(m)] = PassCounter(_on(m, device)).eval()
        return on_dev[id(m)]
    models = {"A": placed(a)} if isinstance(b, str) else {"A": placed(a), "B": placed(b)}
    player = LeaguePlayer(models, {"A": sampling_a, "B": sampling_b}, b if isinstance(b, str) else None, schedule,
                          teams, max_in_flight, model_api.play_encoder(), counter, record=record, rules=rules,
                          inputs={s: p["name"] for s, p in inputs.items()} if inputs else None, team_meta=meta,
                          look=look, look_ahead=look_ahead)
    cfg = run_config(seed=_subseed(int(schedule[0]["battle_seed"]), "league-bridge"))
    workers = cfg["workers"]
    threads = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        if rust_threads is not None and look is None and not isinstance(b, str) and _one_believed(inputs):
            from vespasian.rsbattles.pool import Server, decide_frames

            srv = Server(lambda batch, names: (player(decide_frames(batch, names)), None), player, threads=rust_threads,
                         games=int(max_in_flight), profile=inputs["A"], purpose="evaluation")
        else:
            srv = BridgeServer(cfg, mode="match", batch_policy=player, scheduler=player,
                               games_per_worker=max(1, math.ceil(int(max_in_flight) / workers)), log_dir=log_dir,
                               **model_api.bridge_options(), **profiles)
        with srv:
            srv.wait_ready()
            srv.go()
            player.last_end = time.monotonic()
            next_progress = time.monotonic() + progress_every_s
            told: set = set()
            while not player.done():
                srv.pump(0.01)
                now = time.monotonic()
                if on_result is not None and len(player.results) > len(told):
                    for i in sorted(set(player.results) - told):
                        told.add(i)
                        on_result(i, player.results[i])
                if now - player.last_end > stall_s:
                    stuck = sorted({G.worker for G in player.games.values()}) if isinstance(srv, BridgeServer) else []
                    if not stuck:
                        raise RuntimeError(f"no league game ended for {stall_s:.0f} s ({len(player.results)} of "
                                           f"{len(schedule)} done)")
                    for w in stuck:                 # their games come back as discarded, and are replayed
                        with contextlib.suppress(ProcessLookupError):
                            srv.kill_worker(w)
                    player.last_end = now
                if progress is not None and now >= next_progress:
                    progress(len(player.results), len(schedule))
                    next_progress = now + progress_every_s
            bridge = srv.totals()
    except UnplayableGame as e:
        if log_dir is None:
            raise
        e.path = save_unplayable(log_dir, e.game)
        raise
    finally:
        torch.set_num_threads(threads)
    summ = counter.summary()
    reps = [one_pass_report(pc, [p for p in player.played if _played_by(p, player, pc, models)])
            for pc in {id(x): x for x in models.values()}.values()]
    rep5 = _merge_reports(reps)
    games = []
    for i in range(len(schedule)):
        r = player.results[i]
        games.append({k: r[k] for k in ("battle_seed", "team_seed", "seat_of", "reason", "result", "turns",
                                        "replays", "logged_seed", "teams_ok", "replay", "rules", "inputs", "tiers") if k in r}
                     | ({"depth": depth} if look is not None else {}))
    return {"scores": [player.results[i]["score"] for i in range(len(schedule))], "games": games,
            "decisions": summ["decisions"], "one_pass_share": one_pass_share(summ, rep5), "depth": depth,
            "counter_kind": "5.12", "onepass": rep5, "device": str(device),
            "counter": {**summ, "extra_passes": [list(k) for k in summ["extra_passes"]],
                        "no_pass": [list(k) for k in summ["no_pass"]], "wrong_row": [list(k) for k in summ["wrong_row"]]},
            "seconds": round(time.monotonic() - t0, 3), "replays": player.c["discarded"],
            "tainted": player.c["tainted_games"], "player": dict(player.c),
            **({"look_ahead": {**look_ahead, **look.summary()}} if look is not None else {}),
            "bridge": {k: bridge[k] for k in ("decisions", "deaths", "discarded_games") if k in bridge}}


# ---------------------------------------------------------------------------------------------- one game
def _top_bit(x: int) -> int:
    return (int(x) & 0x7FFFFFFF) | 0x80000000


def play_one_game(version_path, opponent: str = "random", seed: int = 0, *, pool=None, log_dir=None) -> dict:
    """The golden version (or any stored version) plays one full game against a bot, trimmed, one game in flight."""
    from vespasian.league import versions

    model, meta = versions.load_version(version_path)
    game = {"kind": "golden", "index": 0, "pair": 0, "half": 0,
            "team_seed": {"A": _top_bit(_subseed(seed, "golden", "team", "A")),
                          "B": _top_bit(_subseed(seed, "golden", "team", "B"))},
            "seat_of": {"A": "p1", "B": "p2"}, "battle_seed": _top_bit(_subseed(seed, "golden", "battle"))}
    r = play_games(model, opponent, [game], sampling_a="trimmed", max_in_flight=1, pool=pool, log_dir=log_dir)
    g = r["games"][0]
    from vespasian.selfplay.trajectory import FINISH_REASONS

    return {"finished": g["reason"] in FINISH_REASONS, "reason": g["reason"], "result": g["result"],
            "turns": g["turns"], "score": r["scores"][0], "decisions": r["decisions"],
            "one_pass_share": r["one_pass_share"], "version": meta.get("version"),
            "model_kind": meta["model_config"]["kind"], "battle_seed": game["battle_seed"],
            "team_seed": game["team_seed"], "opponent": opponent, "seconds": r["seconds"], "tainted": r["tainted"]}


__all__ = ["ForwardCounter", "teams_for_seeds", "play_games", "play_one_game", "LeaguePlayer", "seed_string",
           "canonical_team", "pack_pool", "drawn_teams", "bridge_profiles", "rules_of"]


# ---------------------------------------------------------------------------------------------- verify job (counter)
def _dev_schedule(seed: int, pairs: int, kind: str) -> list:
    """Team-swapped pairs in league/schedule.py's game format, every seed with bit 31 set (development only; the
    real checks use Part A's schedule module)."""
    out = []
    for k in range(pairs):
        x = _top_bit(_subseed(seed, kind, k, "team", 0))
        y = _top_bit(_subseed(seed, kind, k, "team", 1))
        seat = {"A": "p1", "B": "p2"} if k % 2 == 0 else {"A": "p2", "B": "p1"}
        for half, (ta, tb) in enumerate(((x, y), (y, x))):
            out.append({"kind": kind, "index": 0, "pair": k, "half": half, "team_seed": {"A": ta, "B": tb},
                        "seat_of": dict(seat), "battle_seed": _top_bit(_subseed(seed, kind, k, "battle", half))})
    return out


def _brief(rep: dict) -> dict:
    return {k: rep[k] for k in ("passed", "decisions", "multi_option", "drawn_from_pass", "max_passes", "min_passes",
                                "single_with_pass", "unplayed_passes", "unkeyed_rows", "forward_calls")}


def run_checks(seed: int, out_dir=None, dev: bool = True, pairs: int = 2, max_in_flight: int = 1) -> list:
    """The counter parts of 6.1d (model against model, both trimmed, as in a gate check) and 6.6c (model against
    each yardstick bot), at `pairs` team-swapped pairs each, plus a self-test that the counter catches a second pass
    and a decision answered without a pass. Development only: the full-size measurements (one whole check, one
    whole yardstick measurement) run in the formal call. Every game is counted by 5.12's counter and the league's
    ledger; a check passes only when 5.12's report passes too.
    -> [{"id", "pass", "measured", "threshold"}]"""
    cfg = model_api.tiny_config() if dev else model_api.standard_config()
    a = model_api.build(cfg, seed=_subseed(seed, "model", "a"))
    b = model_api.build(cfg, seed=_subseed(seed, "model", "b"))
    log = (Path(out_dir) / "workers") if out_dir else None
    c = ForwardCounter()
    x, y, z = ("g", 1, "p1"), ("g", 2, "p1"), ("g", 3, "p1")
    for k in (x, y, z):
        c.asked(k, 2)
    c.forward([x, y])
    c.forward([x])
    c.played(x, x)
    c.played(y, y)
    c.played(z, None)
    s = c.summary()
    self_test = s["extra_passes"] == [x] and s["no_pass"] == [z] and s["one_pass"] == 1
    res = []
    g = play_games(a, b, _dev_schedule(seed, pairs, "gate"), max_in_flight=max_in_flight, log_dir=log)
    res.append({"id": "6.1d", "pass": bool(self_test and g["one_pass_share"] == 1.0 and g["decisions"] > 0
                                           and g["onepass"]["passed"]),
                "measured": {"games": len(g["scores"]), "decisions": g["decisions"],
                             "one_pass_share": g["one_pass_share"], "counter_self_test": self_test,
                             "counter_kind": g["counter_kind"], "onepass_5_12": _brief(g["onepass"]),
                             "seconds": g["seconds"], "full_check": False},
                "threshold": {"one_pass_share": 1.0}})
    ys = {}
    for bot in BOTS:
        r = play_games(a, bot, _dev_schedule(seed, pairs, f"yardstick:{bot}"), max_in_flight=max_in_flight,
                       log_dir=log)
        ys[bot] = {"games": len(r["scores"]), "decisions": r["decisions"], "one_pass_share": r["one_pass_share"],
                   "seconds": r["seconds"], "counter_kind": r["counter_kind"], "onepass_5_12": _brief(r["onepass"])}
    res.append({"id": "6.6c", "pass": bool(self_test and all(v["one_pass_share"] == 1.0 and v["decisions"] > 0
                                                             and v["onepass_5_12"]["passed"] for v in ys.values())),
                "measured": {**ys, "counter_self_test": self_test, "full_measurement": False},
                "threshold": {"one_pass_share": 1.0}})
    return res
