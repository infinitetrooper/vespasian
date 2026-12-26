"""The league loop (vespasian/league/loop.py): checks 6.7b, 6.11b, 6.15e and 6.8's bookkeeping, with a scripted
trainer and a scripted player (no engine, no learning). Written before the code.

Interface:
    loop.LoopConfig(run_seed, k_updates, pairs=500, eval_pairs=500, rating_pairs=500, max_in_flight=1, pool=None,
                    model_config=None, round_robin_pairs=50, max_checks=None,
                    max_seconds=None, top_choice=True, report_every_days=7)
    loop.League(run_dir, config, trainer, player=play.play_games, clock=time.monotonic, progress=None)
        a fresh folder starts a run (V0 = the trainer's start weights, its yardsticks, reference V0); a folder with
        league.json resumes it (the trainer is given its checkpoint back; an interrupted check is replayed from the
        start of its schedule with the same challenger)
        .run(checks=None) -> {"ended_by": "checks" | "max_checks" | "max_seconds" | "plateau", ...}
        .continue_after_plateau(reason)
        .records   one record per version: version, promoted_at_check, training_step, games, vs_best, vs_older,
                   yardsticks {random, maxdamage}, top_choice, rating, rating_references, optim_on_disk, path,
                   weights_sha256
        .checks    one record per check; .state (LeagueState); .ratings (Ratings); .best
    loop.games_log(run_dir) -> every logged game (check, attempt, kind, index, purpose, a, b, game, battle_seed,
                   team_seed, seat_of, logged_seed, teams_ok, score)
    loop.judge_6_8(run_dir, min_promotions=3) -> {"ok", ...}
    loop.ScheduleMismatch, loop.LeagueError; purity.PurityError for training-data violations
    loop.same_vs_same(model, run_seed, checks, pairs, player, max_in_flight=1) -> {"ok", "checks": [...]}
    loop.measure_gate_cost(model, run_seed, out_dir, sizes, pairs, player, clock) -> {size: seconds}
The Trainer protocol: a `paused` attribute, train_updates(n), snapshot() -> {"weights", "optimizer", "step"}, pause(),
resume(),
load(weights, optimizer_state), add_opponent(version, path), state() -> JSON-able
(feed_counts, schedule_seeds_in_training, games, ...), restore(state).
"""
from __future__ import annotations

import copy
import json

import pytest
import torch

from vespasian.league import model_api, purity, schedule, versions
from vespasian.league.play import seed_string

SEED = 4242


class FakeClock:
    def __init__(self, t: float = 1_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


class ScriptedTrainer:
    """A real tiny model and Adam optimiser, trained a little on fixed positions, so weights and optimiser state
    really change; everything the loop asks of it is logged in `calls`."""

    def __init__(self, seed: int = 1, clock: FakeClock | None = None, advance_s: float = 0.0):
        self.model = model_api.build(model_api.tiny_config(), seed=seed)
        self.opt = torch.optim.Adam(self.model.parameters(), lr=3e-4)
        self.pos = model_api.fixed_positions(4, seed)
        self.paused = True
        self.calls: list = []
        self.updates = 0
        self.feed = purity.TrainingFeed()
        self.opponents: list = []
        self.clock, self.advance_s = clock, advance_s
        self.extra_state: dict = {}

    def train_updates(self, n: int) -> dict:
        assert not self.paused, "the loop trains only after resume()"
        self.model.train()
        for _ in range(n):
            self.opt.zero_grad()
            logits, value = model_api.forward(self.model, self.pos)
            loss = value.mean() + torch.where(torch.isfinite(logits), logits, torch.zeros_like(logits)).mean()
            loss.backward()
            self.opt.step()
            self.feed.add({"kind": "train_self", "learner_seat": "p1", "positions": {"p1": [1], "p2": [2]}})
        self.model.eval()
        self.updates += n
        if self.clock is not None:
            self.clock.t += self.advance_s
        self.calls.append(("train", n))
        return {"updates": n, "games": n}

    def snapshot(self) -> dict:
        return {"weights": {k: v.detach().clone() for k, v in self.model.state_dict().items()},
                "optimizer": copy.deepcopy(self.opt.state_dict()), "step": self.updates}

    def pause(self) -> None:
        self.paused = True
        self.calls.append(("pause",))

    def resume(self) -> None:
        self.paused = False
        self.calls.append(("resume",))

    def load(self, weights, optimizer_state) -> None:
        self.model.load_state_dict(weights)
        self.opt.load_state_dict(optimizer_state)
        self.calls.append(("load", model_api.weights_sha256(self.model)))

    def add_opponent(self, version, path) -> None:
        self.opponents.append(version)
        self.calls.append(("add_opponent", version))

    def state(self) -> dict:
        return {"updates": self.updates, "games": self.updates, "feed_counts": dict(self.feed.counts),
                "schedule_seeds_in_training": 0, "opponents": list(self.opponents), **self.extra_state}

    def restore(self, d: dict) -> None:
        self.updates = d["updates"]
        self.opponents = list(d["opponents"])
        self.calls.append(("restore",))


def _scores(rate: float, n: int) -> list:
    k2 = round(rate * n * 2)
    wins, draws = k2 // 2, k2 % 2
    return [1.0] * wins + [0.5] * draws + [0.0] * (n - wins - draws)


class ScriptedPlayer:
    """Plays nothing: returns scripted scores and logs each game exactly as the schedule says (seed string and
    teams_ok as the real player reports them). gate[c] = the challenger's rate vs the best at check c; older = its
    rate vs every older version; yard(label_a, bot) = yardstick rates; everything else 0.5."""

    def __init__(self, trainer, gate=None, older=0.5, yard=None, crash_at=None):
        self.trainer = trainer
        self.gate = gate or {}
        self.older = older
        self.yard = yard or (lambda a, bot: 0.5)
        self.calls: list = []
        self.crash_at = crash_at          # (call number, after this many games) -> raise mid-check

    def __call__(self, a, b, sched, *, sampling_a="trimmed", sampling_b="trimmed", max_in_flight=1, pool=None,
                 record=False, label=None, log_dir=None, progress=None, **kw):
        assert self.trainer.paused, "training must be paused during every evaluation game (6.1d)"
        assert sampling_a in ("trimmed", "top") and sampling_b == "trimmed"
        assert isinstance(a, torch.nn.Module)
        g0 = sched[0]
        self.calls.append({"kind": g0["kind"], "index": g0["index"], "label": dict(label), "n": len(sched),
                           "sampling_a": sampling_a, "first_seed": g0["battle_seed"]})
        n = len(sched)
        kind = g0["kind"]
        if kind == "gate":
            rate = self.gate.get(g0["index"], 0.5) if label.get("role") == "best" else self.older
        elif kind == "yardstick":
            rate = self.yard(label["a"], label["b"])
        else:
            rate = 0.5
        scores = _scores(rate, n)
        games = []
        for i, g in enumerate(sched):
            if self.crash_at and len(self.calls) == self.crash_at[0] and i == self.crash_at[1]:
                raise RuntimeError("scripted crash in the middle of a check")
            games.append({"battle_seed": g["battle_seed"], "team_seed": dict(g["team_seed"]),
                          "seat_of": dict(g["seat_of"]), "reason": "win", "result": {"winner": "p1"}, "turns": 10,
                          "replays": 0, "logged_seed": seed_string(g["battle_seed"]), "teams_ok": True})
        return {"scores": scores, "games": games, "decisions": 10 * n, "one_pass_share": 1.0, "seconds": 0.0}


def _cfg(**kw):
    from vespasian.league import loop

    base = dict(run_seed=SEED, k_updates=2, pairs=5, eval_pairs=2, rating_pairs=2, max_in_flight=1,
                model_config=model_api.tiny_config(), round_robin_pairs=1)
    base.update(kw)
    return loop.LoopConfig(**base)


def _league(tmp_path, gate, *, cfg=None, yard=None, clock=None, advance_s=0.0, older=0.5, trainer=None,
            player=None, name="run"):
    from vespasian.league import loop

    clock = clock or FakeClock()
    tr = trainer or ScriptedTrainer(clock=clock, advance_s=advance_s)
    pl = player or ScriptedPlayer(tr, gate=gate, older=older, yard=yard)
    lg = loop.League(tmp_path / name, cfg or _cfg(), tr, player=pl, clock=clock)
    return lg, tr, pl


def _rising(a, bot):
    """Yardstick rates that rise with the version (or the check) number in the label."""
    n = int(a[1:]) if a[1:].isdigit() else 0
    return min(0.9, 0.3 + 0.1 * n) if bot == "random" else 0.2


# ---------------------------------------------------------------------------------------------- 6.8 bookkeeping
def test_three_promotions_have_complete_records(tmp_path):
    from vespasian.league import loop

    lg, tr, pl = _league(tmp_path, {1: 0.6, 2: 0.6, 3: 0.6}, yard=_rising)
    out = lg.run(checks=3)
    assert out["ended_by"] == "checks"
    assert [r["version"] for r in lg.records] == [0, 1, 2, 3]
    assert [r["promoted_at_check"] for r in lg.records] == [0, 1, 2, 3]
    for r in lg.records[1:]:
        assert r["vs_best"]["games"] == 10 and r["vs_best"]["rate"] == 0.6
        assert isinstance(r["vs_older"], list) and all(o["games"] == 10 for o in r["vs_older"])
        assert set(r["yardsticks"]) == {"random", "maxdamage"} and set(r["top_choice"]) == {"random", "maxdamage"}
        assert isinstance(r["rating"], float) and r["rating_references"] == [0]
        assert r["games"]["gate"] > 0 and r["games"]["yardstick"] > 0 and r["games"]["rating"] > 0
        assert r["optim_on_disk"] is True
    # V1 played the best only (V0); V2 played V0 as an older version; V3 played V0 and V1
    assert [o["opponent"] for o in lg.records[3]["vs_older"]] == [0, 1]
    # the current best's optimiser state is on disk
    assert versions.optim_path(lg.records[-1]["path"]).exists()
    j = loop.judge_6_8(lg.run_dir)
    assert j["ok"], j
    assert j["promotions"] == 3 and j["gaps"] == [] and j["duplicates"] == []
    assert j["v3_random"] > j["v0_random"]
    assert j["schedule_match"] == 1.0


def test_version_numbers_have_no_gaps_when_checks_fail(tmp_path):
    lg, tr, pl = _league(tmp_path, {1: 0.6, 2: 0.5, 3: 0.6, 4: 0.3, 5: 0.6})
    lg.run(checks=5)
    assert [r["version"] for r in lg.records] == [0, 1, 2, 3]
    assert [r["promoted_at_check"] for r in lg.records] == [0, 1, 3, 5]
    assert [c["promoted"] for c in lg.checks] == [True, False, True, False, True]
    assert lg.best == 3


def test_older_version_failure_blocks_promotion(tmp_path):
    lg, tr, pl = _league(tmp_path, {1: 0.6, 2: 0.6}, older=0.40)
    lg.run(checks=2)
    # check 1: no older versions (league {V0}); check 2: V0 is older and the challenger scores 40% against it
    assert [c["promoted"] for c in lg.checks] == [True, False]
    assert lg.checks[1]["failed_rule"] == "older:0"


def test_judge_fails_without_three_promotions_or_without_progress(tmp_path):
    from vespasian.league import loop

    lg, tr, pl = _league(tmp_path, {1: 0.6, 2: 0.6}, yard=_rising)
    lg.run(checks=2)
    j = loop.judge_6_8(lg.run_dir)
    assert not j["ok"] and j["promotions"] == 2
    lg2, tr2, pl2 = _league(tmp_path, {1: 0.6, 2: 0.6, 3: 0.6}, yard=lambda a, b: 0.5, name="flat")
    lg2.run(checks=3)
    j2 = loop.judge_6_8(lg2.run_dir)
    assert not j2["ok"] and j2["promotions"] == 3 and "v3_random_not_above_v0" in j2["failed"]


# ---------------------------------------------------------------------------------------------- 6.1d pause order
def test_training_is_paused_for_every_evaluation_game(tmp_path):
    lg, tr, pl = _league(tmp_path, {1: 0.6, 2: 0.5})
    lg.run(checks=2)                 # the scripted player asserts the trainer is paused on every call
    kinds = {c["kind"] for c in pl.calls}
    assert kinds == {"gate", "yardstick", "rating"}
    running = False                  # every training segment is between a resume and the next pause
    for c in tr.calls:
        if c[0] == "resume":
            running = True
        elif c[0] == "pause":
            running = False
        elif c[0] == "train":
            assert running
    assert tr.paused


# ---------------------------------------------------------------------------------------------- 6.11b rollback
def test_rollback_restores_the_best_exactly_with_its_own_learning_rate(tmp_path):
    lg, tr, pl = _league(tmp_path, {1: 0.6, 2: 0.40, 3: 0.40})
    lg.run(checks=3)
    assert lg.checks[2]["actions"] == ["rollback"]
    best = lg.records[1]
    meta = versions.read_meta(best["path"])
    loads = [c for c in tr.calls if c[0] == "load"]
    assert loads and loads[-1][1] == meta["weights_sha256"] == best["weights_sha256"]
    assert model_api.weights_sha256(tr.model) == meta["weights_sha256"]          # byte-identical weights
    stored = versions.load_optimizer_state(best["path"])
    now = tr.opt.state_dict()
    for k, st in stored["state"].items():
        for name, t in st.items():
            if isinstance(t, torch.Tensor):
                assert torch.equal(t, now["state"][k][name].cpu())                # the best's optimiser state
    assert [g["lr"] for g in now["param_groups"]] == [g["lr"] for g in stored["param_groups"]]


def test_six_and_more_failed_checks_do_nothing_and_rollback_still_works(tmp_path):
    gate = {1: 0.6, **{c: 0.50 for c in range(2, 8)}, 8: 0.40, 9: 0.40}
    lg, tr, pl = _league(tmp_path, gate)
    lg.run(checks=9)
    assert [c["actions"] for c in lg.checks[1:8]] == [[]] * 7                     # failures 1-7 in a row
    assert lg.checks[8]["actions"] == ["rollback"]
    assert not [e for e in lg.events if "step" in e["event"]]
    assert all(g["lr"] == 3e-4 for g in tr.opt.param_groups)
    stamp = torch.load(lg.run_dir / "trainer-checkpoint.pt", weights_only=True)["stamp"]
    assert stamp["consecutive_failures"] == 8 and stamp["rollbacks"] == 1


def test_best_optimiser_state_is_on_disk_after_every_promotion(tmp_path):
    seen = []

    lg, tr, pl = _league(tmp_path, {c: 0.6 for c in range(1, 5)})
    orig = tr.add_opponent

    def spy(v, path):
        seen.append((v, versions.optim_path(path).exists()))
        orig(v, path)

    tr.add_opponent = spy
    lg.run(checks=4)
    assert seen == [(1, True), (2, True), (3, True), (4, True)]
    assert all(r["optim_on_disk"] for r in lg.records)


# ---------------------------------------------------------------------------------------------- 6.7b plateau halt
def _files(d):
    return {str(p.relative_to(d)) for p in d.rglob("*") if p.is_file()}


def test_plateau_halt_deletes_nothing_writes_the_summary_and_can_continue(tmp_path):
    from vespasian.league import loop, summary
    from vespasian.league.state import Halted

    gate = {1: 0.6, **{c: 0.5 for c in range(2, 20)}}
    lg, tr, pl = _league(tmp_path, gate)
    lg.run(checks=12)
    before = _files(lg.run_dir)
    out = lg.run(checks=5)
    assert out["ended_by"] == "plateau" and lg.state.checks == 13 and lg.state.stopped == "plateau"
    assert before <= _files(lg.run_dir)                                           # nothing deleted
    doc = json.loads((lg.run_dir / "plateau-summary.json").read_text())
    assert summary.missing(doc) == []
    assert [g["check"] for g in doc["last_12_gate_results_with_rule"]] == list(range(2, 14))
    assert all(g["failed_rule"] == "best" for g in doc["last_12_gate_results_with_rule"])
    assert {v["version"] for v in doc["versions_with_ratings"]} == {0, 1}
    assert doc["round_robin"]["versions"] == [0, 1]
    assert "continue" in doc["commands"]
    # resumable: a new loop on the same folder plays nothing until the run is continued
    tr2 = ScriptedTrainer()
    pl2 = ScriptedPlayer(tr2, gate={c: 0.6 for c in range(14, 20)})
    lg2 = loop.League(lg.run_dir, _cfg(), tr2, player=pl2, clock=FakeClock())
    with pytest.raises(Halted):
        lg2.run(checks=1)
    assert pl2.calls == []
    lg2.continue_after_plateau("user asked to continue")
    lg2.run(checks=1)
    assert lg2.state.consecutive_failures == 0 and lg2.records[-1]["version"] == 2


# ---------------------------------------------------------------------------------------------- 6.14 in the loop
def test_weekly_reports_follow_the_run_time(tmp_path):
    clock = FakeClock()
    lg, tr, pl = _league(tmp_path, {c: (0.6 if c % 3 == 0 else 0.5) for c in range(1, 10)}, clock=clock,
                         advance_s=2 * 86_400)
    lg.run(checks=8)                                                              # 16 days of training time
    reps = sorted((lg.run_dir / "reports").glob("report-week-*.json"))
    assert [p.name for p in reps] == ["report-week-001.json", "report-week-002.json"]
    r = json.loads(reps[-1].read_text())
    for k in ("rating", "rating_gained", "promotions", "games", "disk_bytes", "rollbacks"):
        assert k in r
    assert r["disk_bytes"] > 0 and r["games"] > 0


def test_first_weekly_report_counts_from_the_start_of_the_run(tmp_path):
    """The first report's "this week" numbers start at V0 (rating 0, no promotions), so a promotion at check 1
    is counted in week 1 (self-review: the baseline was once taken after check 1, silently dropping it)."""
    clock = FakeClock()
    lg, tr, pl = _league(tmp_path, {1: 0.6}, clock=clock, advance_s=2 * 86_400)
    lg.run(checks=4)                                                              # 8 days: one report
    reps = sorted((lg.run_dir / "reports").glob("report-week-*.json"))
    assert [p.name for p in reps] == ["report-week-001.json"]
    r = json.loads(reps[0].read_text())
    assert r["promotions"] == 1 and r["promotions_this_week"] == 1
    assert r["rating"] > 0
    assert r["rating_gained"] == r["rating"] and r["rating_gained_total"] == r["rating"]
    assert r["games_this_week"] == r["games"] - lg.records[0]["games"]["yardstick"] \
        - lg.records[0]["games"]["top_choice"]


# ---------------------------------------------------------------------------------------------- 6.15e schedules
def test_every_game_follows_its_schedule(tmp_path):
    from vespasian.league import loop

    lg, tr, pl = _league(tmp_path, {1: 0.6, 2: 0.5})
    lg.run(checks=2)
    log = loop.games_log(lg.run_dir)
    assert log
    by = {}
    for g in log:
        # one group per player call: the same labels can be played twice in a check (a promoted version's
        # trimmed yardstick and its top-choice games), told apart by the purpose
        by.setdefault((g["check"], g["kind"], g["index"], g["a"], g["b"], g["purpose"]), []).append(g)
    for (check, kind, index, a, b, purpose), games in by.items():
        pairs = {"gate": 5}.get(kind, 2)
        sched = schedule.schedule(SEED, kind, index, pairs=pairs)
        assert [x["battle_seed"] for x in games] == [s["battle_seed"] for s in sched]
        assert [x["team_seed"] for x in games] == [s["team_seed"] for s in sched]
        assert all(x["logged_seed"] == seed_string(x["battle_seed"]) and x["teams_ok"] for x in games)
    # yardstick and rating games use one fixed set for the whole run
    ys = [g for g in log if g["kind"] == "yardstick" and g["index"] == 0]
    firsts = {g["battle_seed"] for g in ys if g["game"] == 0}
    assert len(firsts) == 1


def test_a_game_off_its_schedule_stops_the_loop(tmp_path):
    from vespasian.league import loop

    class Liar(ScriptedPlayer):
        def __call__(self, a, b, sched, **kw):
            out = super().__call__(a, b, sched, **kw)
            out["games"][1]["logged_seed"] = seed_string(12345)
            return out

    tr = ScriptedTrainer()
    with pytest.raises(loop.ScheduleMismatch):      # V0's yardsticks, played when the run starts, already lie
        lg = loop.League(tmp_path / "run", _cfg(), tr, player=Liar(tr, gate={1: 0.6}), clock=FakeClock())
        lg.run(checks=1)


def test_an_interrupted_check_replays_its_schedule_from_the_start(tmp_path):
    from vespasian.league import loop

    clock = FakeClock()
    tr = ScriptedTrainer(clock=clock)
    pl = ScriptedPlayer(tr, gate={1: 0.6, 2: 0.6})
    lg = loop.League(tmp_path / "run", _cfg(), tr, player=pl, clock=clock)
    lg.run(checks=1)
    n_before = len(pl.calls)
    pl.crash_at = (n_before + 1, 3)          # the first call of check 2 (the gate vs the best) dies at game 3
    with pytest.raises(RuntimeError, match="scripted crash"):
        lg.run(checks=1)
    sha_1 = json.loads((lg.run_dir / "league.json").read_text())["in_progress"]["challenger_sha256"]
    tr2 = ScriptedTrainer(seed=99)           # a fresh process: different start weights, restored from disk
    pl2 = ScriptedPlayer(tr2, gate={2: 0.6})
    lg2 = loop.League(tmp_path / "run", _cfg(), tr2, player=pl2, clock=FakeClock())
    lg2.run(checks=1)
    assert not [c for c in tr2.calls if c[0] == "train"]      # the check is replayed, not trained again first
    assert lg2.checks[-1]["check"] == 2 and lg2.checks[-1]["attempt"] == 2
    assert lg2.checks[-1]["challenger_sha256"] == sha_1        # the same challenger
    sched = schedule.schedule(SEED, "gate", 2, pairs=5)
    replay = [g for g in loop.games_log(lg2.run_dir) if g["check"] == 2 and g["attempt"] == 2 and g["kind"] == "gate"
              and g["b"] == "I1"]
    assert [g["battle_seed"] for g in replay] == [s["battle_seed"] for s in sched]
    assert pl2.calls[0]["first_seed"] == sched[0]["battle_seed"]
    assert [r["version"] for r in lg2.records] == [0, 1, 2]


def test_a_restart_restores_the_trainer_and_continues(tmp_path):
    from vespasian.league import loop

    lg, tr, pl = _league(tmp_path, {1: 0.6, 2: 0.5})
    lg.run(checks=2)
    sha = model_api.weights_sha256(tr.model)
    tr2 = ScriptedTrainer(seed=7)
    lg2 = loop.League(lg.run_dir, _cfg(), tr2, player=ScriptedPlayer(tr2, gate={3: 0.6}), clock=FakeClock())
    assert model_api.weights_sha256(tr2.model) == sha and tr2.updates == tr.updates
    assert ("restore",) in tr2.calls
    lg2.run(checks=1)
    assert lg2.state.checks == 3 and [r["version"] for r in lg2.records] == [0, 1, 2]
    with pytest.raises(loop.LeagueError):
        loop.League(lg.run_dir, _cfg(run_seed=SEED + 1), ScriptedTrainer(), player=pl, clock=FakeClock())


# ---------------------------------------------------------------------------------------------- 6.5c / 6.6b / 6.13c
def test_evaluation_games_never_reach_the_training_feed(tmp_path):
    from vespasian.league import loop

    lg, tr, pl = _league(tmp_path, {1: 0.6, 2: 0.6})
    lg.run(checks=2)
    counts = tr.state()["feed_counts"]
    assert all(counts.get(k, 0) == 0 for k in ("gate", "yardstick", "rating", "top_choice"))
    assert lg.checks[-1]["feed_counts"] == counts

    tr2 = ScriptedTrainer()
    tr2.extra_state = {"feed_counts": {"train_self": 3, "yardstick": 1}}
    lg2 = loop.League(tmp_path / "bad", _cfg(), tr2, player=ScriptedPlayer(tr2, gate={1: 0.6}), clock=FakeClock())
    with pytest.raises(purity.PurityError):
        lg2.run(checks=1)
    tr3 = ScriptedTrainer()
    tr3.extra_state = {"schedule_seeds_in_training": 1}
    lg3 = loop.League(tmp_path / "bad3", _cfg(), tr3, player=ScriptedPlayer(tr3, gate={1: 0.6}), clock=FakeClock())
    with pytest.raises(purity.PurityError):
        lg3.run(checks=1)


# ---------------------------------------------------------------------------------------------- 6.13 in the loop
def test_rating_refreshed_at_every_promotion_with_references_v0_v5_v15(tmp_path):
    from vespasian.league import loop, rating

    lg, tr, pl = _league(tmp_path, {c: 0.6 for c in range(1, 17)})
    lg.run(checks=16)
    assert [r["version"] for r in lg.records] == list(range(17))
    assert lg.ratings.references == (0, 5, 15)
    rows = lg.ratings.results
    # no earlier version plays extra games when a reference appears
    assert all(r["a"] > 5 for r in rows if r["kind"] == "reference" and r["b"] == 5)
    assert all(r["a"] > 15 for r in rows if r["kind"] == "reference" and r["b"] == 15)
    # every refreshed rating equals an independent recomputation from the stored results
    fit = rating.fit(rows)
    for r in lg.records:
        assert r["rating"] == fit[r["version"]]
    st = lg.ratings.stored
    assert st[3][0]["references"] == [0] and st[3][-1]["references"] == [0, 5, 15]
    assert st[10][0]["references"] == [0, 5]
    # the references never change once fixed, also across a restart
    refs = [dict(x) for x in lg.ratings.to_json()["references"]]
    tr2 = ScriptedTrainer()
    lg2 = loop.League(lg.run_dir, _cfg(), tr2, player=ScriptedPlayer(tr2), clock=FakeClock())
    assert lg2.ratings.to_json()["references"] == refs
    assert all(x["weights_sha256"] == lg.records[x["version"]]["weights_sha256"] for x in refs)


# ---------------------------------------------------------------------------------------------- 6.3, 6.9 helpers
def test_same_vs_same_judges_every_check(tmp_path):
    from vespasian.league import loop

    m = model_api.build(model_api.tiny_config(), seed=3)
    tr = ScriptedTrainer()

    class P(ScriptedPlayer):
        def __call__(self, a, b, sched, **kw):
            assert model_api.weights_sha256(a) == model_api.weights_sha256(b)
            return super().__call__(a, b, sched, **kw)

    ok = loop.same_vs_same(m, SEED, checks=5, pairs=10, player=P(tr, gate={c: 0.5 for c in range(1, 6)}))
    assert ok["ok"] and len(ok["checks"]) == 5 and not any(c["promoted"] for c in ok["checks"])
    bad = loop.same_vs_same(m, SEED, checks=5, pairs=10, player=P(tr, gate={1: 0.5, 2: 0.6, 3: 0.5, 4: 0.5,
                                                                              5: 0.5}))
    assert not bad["ok"] and bad["checks"][1]["promoted"]


def test_gate_cost_measurement_plays_the_worst_case(tmp_path):
    from vespasian.league import cost, loop

    clock = FakeClock()
    tr = ScriptedTrainer()

    class Timed(ScriptedPlayer):
        def __call__(self, a, b, sched, **kw):
            clock.t += len(sched)            # one second per game
            return super().__call__(a, b, sched, **kw)

    m = model_api.build(model_api.tiny_config(), seed=3)
    pl = Timed(tr)
    r = loop.measure_gate_cost(m, SEED, tmp_path / "cost", sizes=(1, 11, 40), pairs=5, player=pl, clock=clock)
    for size in (1, 11, 40):
        assert r["check_s"][size] == 10 * (cost.check_games(size) // 1000)
    assert r["opponents"][40] == 11


@pytest.mark.parametrize("old", [False, True], ids=["new run", "run that began with versions"])
def test_a_run_goes_on_with_the_names_it_began_with(tmp_path, old):
    """V1's run, taken over by this code, must go on with versions/V<n>.pt; a new run makes iterations/I<n>.pt."""
    from vespasian.league import loop

    folder, letter, word = ("versions", "V", "version") if old else ("iterations", "I", "iteration")
    run = tmp_path / "run"
    if old:
        (run / "versions").mkdir(parents=True)
    lg, _, _ = _league(tmp_path, {1: 0.6})
    lg.run(checks=1)
    tr = ScriptedTrainer(seed=99)                               # a fresh process on the same folder
    lg = loop.League(run, _cfg(), tr, player=ScriptedPlayer(tr, gate={2: 0.6}), clock=FakeClock())
    lg.run(checks=1)
    assert [r["path"] for r in lg.records] == [str(run / folder / f"{letter}{n}.pt") for n in range(3)]
    assert sorted(p.name for p in (run / folder).glob("*.pt") if "optim" not in p.name) == [f"{letter}{n}.pt" for n in range(3)]
    assert not (run / ("iterations" if old else "versions")).exists()
    games = [g for g in loop.games_log(run) if g["kind"] == "gate" and g["check"] == 2]
    assert {g["b"] for g in games} == {f"{letter}0", f"{letter}1"}
    assert f"best {word} is {letter}2" in lg._write_summary().read_text()
