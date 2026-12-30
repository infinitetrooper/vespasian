"""Two settings of the training games in Rust that a learning test decides on (docs/battles.md, "In a training run"): a smoothing of its own for
the judge's targets (ppo.value_lambda), and games that start in the middle of an earlier one (mid_battle_share). Written before the code."""
from __future__ import annotations

import gzip
import json
from collections import Counter

import numpy as np
import pytest

from tests.v2.test_rust_games import PACK, built, played, plain, scripted, with_speed  # noqa: F401 (a fixture)
from vespasian import models
from vespasian.ops import run
from vespasian.rsenc import wire
from vespasian.rsenc.build import ROOT
from vespasian.selfplay.learner import raw_samples5
from vespasian.train.ppo import gae


def settings(threads: int | None = 1, **more) -> dict:
    s = with_speed(**({"rust_game_threads": threads} if threads else {"games_in_flight": 32}))
    s["ppo"].update(more.pop("ppo", {}))
    return {**s, **more}


def rendered(s: dict) -> dict:
    return models.render(s, run_seed=1, k_updates=2, dev=True)


# ------------------------------------------------------------------------------------------------ the settings
def test_both_reach_the_trainer_and_are_absent_without_them():
    o = run.trainer_options(rendered(settings(mid_battle_share=0.15, ppo={"value_lambda": 0.8, "gae_lambda": 0.5})))
    assert o["mid_battle_share"] == 0.15 and (o["ppo"].gae_lambda, o["ppo"].value_lambda) == (0.5, 0.8)
    plain_cfg = rendered(settings())
    o = run.trainer_options(plain_cfg)
    assert "mid_battle_share" not in o and o["ppo"].value_lambda is None
    assert "mid_battle" not in json.dumps(plain_cfg) and "value_lambda" not in json.dumps(plain_cfg)


@pytest.mark.parametrize("more, key", [({"mid_battle_share": x}, "mid_battle_share") for x in (0, 0.6, True, "0.1")]
                         + [({"ppo": {"value_lambda": x}}, "ppo.value_lambda") for x in (-0.1, 1.1, True)])
def test_bad_values_are_refused(more, key):
    with pytest.raises(models.SettingsError, match=key):
        models.check(settings(**more))


@pytest.mark.parametrize("more, key", [({"mid_battle_share": 0.15}, "mid_battle_share"), ({"ppo": {"value_lambda": 0.8}}, "ppo.value_lambda")])
def test_they_need_the_games_in_rust_and_a_development_run(more, key):
    with pytest.raises(models.SettingsError, match=key):
        models.check(settings(None, **more))
    cfg = rendered(settings(**more))
    run.check_game_settings(cfg)
    del cfg["trainer"]["rust_game_threads"]
    with pytest.raises(run.Refused, match=key.split(".")[-1]):
        run.check_game_settings({**cfg, "dev": False})


# ------------------------------------------------------------------------------------------------ playing
def play(n: int = 40, *, threads: int = 2, forks: int = 0, value=None, **more) -> tuple[dict, dict]:
    """n games with scripted answers, both sides learning, then `forks` games from their saved turns.
    -> ({game: end frame with its samples by side}, {game: [(side, round, kind, block)] in order})."""
    from tests.battles.test_battles import specs
    from vespasian.rsbattles.pool import ANSWER, Pool

    teams = [t["packed"] for t in json.loads(gzip.decompress((ROOT / PACK.removeprefix("pack:")).read_bytes()))["teams"][:40]]
    new = specs(teams, n, **{"record": False, "learn": (True, True), "lam": 0.95, "keep_turn": forks > 0, **more})
    pool, ends, asked, answers, numbers, queue, made = Pool(threads), {}, {}, np.empty(0, ANSWER), None, [], 0
    while new or len(answers):
        batch, new = pool.step(answers, new, numbers), []
        for e in batch.ends:
            assert e["reason"] in ("win", "tie", "turncap", "decided"), e
            ends[int(e["g"])] = {**e, "samples": {side: raw_samples5(bytes(r)) for side, _, r in e["records"]}}
            if e.get("saved"):
                queue.append(int(e["g"]))
        if len(ends) == n and not made:
            made = 1
            new = [{"id": 1000 + i, "seed": 500 + i, "from_turn_of": g, "learn": (True, True), "lam": 0.95} for i, g in enumerate(queue[:forks])]
        answers, numbers = np.empty(len(batch), ANSWER), np.empty((len(batch), 3))
        for i, (g, _, _, rq, q, k, side, kind, _) in enumerate(batch.rows.tolist()):
            asked.setdefault(g, []).append((side, rq, kind, bytes(batch.block(i))))
            v = value(g, side, rq) if value else ((g * 7 + rq * 3 + side) % 10) / 10
            answers[i], numbers[i] = (g, q, (g * 31 + rq * 17 + side * 5) % k), (-1.0, v, 0.1)
    pool.close()
    return ends, asked


# ------------------------------------------------------------------------------------------------ the judge's own smoothing
@built
def test_the_judges_targets_have_their_own_smoothing():
    one, _ = play(12)
    two, _ = play(12, lam=0.5, lam_value=0.8)
    for g, e in two.items():
        for side, got in e["samples"].items():
            reward = 0.5 if e["result"]["draw"] else float(e["result"]["winner"] == side)
            values = [x[5] for x in got]
            advantages, returns = gae(values, reward, 0.5)[0], gae(values, reward, 0.8)[1]
            np.testing.assert_allclose([x[6] for x in got], advantages, atol=1e-6)
            np.testing.assert_allclose([x[7] for x in got], returns, atol=1e-6)
            assert [bytes(x[0]) for x in got] == [bytes(x[0]) for x in one[g]["samples"][side]]    # the same game
    same, _ = play(12, lam_value=0.95)
    assert all([x[4:8] for x in same[g]["samples"][s]] == [x[4:8] for x in one[g]["samples"][s]] for g in one for s in one[g]["samples"])


# ------------------------------------------------------------------------------------------------ mid-battle starts
COLUMNS = {f["name"]: (f["tensor"], f["column"]) for f in json.loads((ROOT / "vespasian/encoder/schema.json").read_text())["fields"]}


def read(x, name: str):
    tensor, column = COLUMNS[name]
    return x[tensor][..., column]


def started(donors: list, asked: dict) -> dict:
    """{game: (side, its first rows, that player's rows of the same turn in the game it starts from)} of every game that starts from a turn."""
    turns = {(g, side, rq): block for g, rows in asked.items() for side, rq, _, block in rows}
    out = {}
    for g, rows in asked.items():
        if g >= 1000:
            side, rq, kind, block = rows[0]
            assert kind == 0
            out[g] = side, block, turns[donors[g - 1000], side, rq - 1]      # (the start counts as one more of what the players are asked)
    return out


@built
def test_a_game_starts_from_a_turn_of_an_earlier_one():
    ends, asked = play(80, forks=60)
    donors = [g for g, e in ends.items() if e.get("saved")]
    assert len(ends) == 140 and len(donors) > 70 and max(donors) < 1000
    starts, late = started(donors, asked), Counter()
    same = [g for g, (_, block, was) in starts.items() if block == was]
    assert len(starts) == 60 and 18 <= len(same) <= 42                            # half of them as they were
    for g in starts:
        rounds, donor = [r[1] for r in asked[g]], [r[1] for r in asked[donors[g - 1000]]]
        late[rounds[0] > max(donor) / 2] += 1
        for side, got in ends[g]["samples"].items():
            assert {bytes(x[0]) for x in got} <= {b for s, _, _, b in asked[g] if s == (side == "p2")} and got
    assert min(late.values()) > 5                                                 # early turns and late ones
    # new luck: the same turn, and the scripted choices of another game
    assert not any([b for *_, b in asked[g]][1:4] == [b for _, rq, _, b in asked[donors[g - 1000]] if rq >= asked[g][0][1]][:3] for g in same)


@built
def test_the_changes_are_what_both_players_are_told_and_run_out_on_time():
    ends, asked = play(240, forks=200)
    seen = Counter()
    for g, (side, block, was) in started([g for g, e in ends.items() if e.get("saved")], asked).items():
        x, y = wire.decode(block), wire.decode(was)
        if block == was:
            seen["none"] += 1
        elif read(x, "trick_room") > read(y, "trick_room"):
            seen["room"] += 1
            assert read(x, "trick_room_turns_left") == 5
            np.testing.assert_array_equal(read(x, "accuracy"), read(y, "accuracy"))       # the turn has not begun
        elif (wind := [s for s in ("own", "opp") if read(x, f"tailwind_{s}") > read(y, f"tailwind_{s}")]):
            seen["wind"] += 1
            assert len(wind) == 1 and read(x, f"{wind[0]}_tailwind_turns_left") == 4
        else:
            seen["hp"] += 1
            hp, before = read(x, "hp_frac"), read(y, "hp_frac")
            fell = hp != before
            assert 2 <= fell.sum() <= 4 and np.allclose(hp[fell], before[fell] / 2, atol=0.011)
        for rows in ([b for s, _, k, b in asked[g] if s == i and k == 0] for i in (0, 1)):
            for z in map(wire.decode, rows):                                      # counted from the lines, and ended by the engine
                assert (read(z, "trick_room_turns_left") > 0) == (read(z, "trick_room") > 0)
                for s in ("own", "opp"):
                    assert (read(z, f"{s}_tailwind_turns_left") > 0) == (read(z, f"tailwind_{s}") > 0)
    assert 80 <= seen["none"] <= 125 and min(seen[k] for k in ("room", "wind", "hp")) >= 15, seen


@built
def test_a_saved_turn_serves_once_and_a_record_is_refused():
    from tests.battles.test_battles import specs
    from vespasian.rsbattles.pool import Pool

    pool = Pool(1)
    with pytest.raises(ValueError, match="no turn"):
        pool.step((), [{"id": 7, "seed": 1, "from_turn_of": 3}])
    teams = [t["packed"] for t in json.loads(gzip.decompress((ROOT / PACK.removeprefix("pack:")).read_bytes()))["teams"][:40]]
    batch, saved = pool.step((), specs(teams, 8, record=False, keep_turn=True)), []
    while len(batch):
        batch = pool.step([(r["game"], r["q"], (int(r["game"]) * 31 + int(r["round"]) * 17) % r["n"]) for r in batch.rows])
        saved += [int(e["g"]) for e in batch.ends if e.get("saved")]
    fork = {"seed": 1, "from_turn_of": saved[0]}
    for bad in ([{"id": 7, **fork}, {"id": 8, **fork}], [{"id": 7, **fork, "record": True}]):
        with pytest.raises(ValueError):
            pool.step((), bad)
    assert len(pool.step((), [{"id": 7, **fork}]).rows) and len(pool) == 1
    with pytest.raises(ValueError, match="no turn"):
        pool.step((), [{"id": 8, **fork}])
    pool.close()


@built
def test_threads_change_nothing_in_forked_games():
    a, b = play(30, forks=20, threads=1), play(30, forks=20, threads=3)
    assert a[1] == b[1] and {g: e["result"] for g, e in a[0].items()} == {g: e["result"] for g, e in b[0].items()}


@built
def test_a_decided_turn_is_not_saved():
    ends, _ = play(30, forks=1, value=lambda g, side, rq: 0.02 if side else 0.97)
    assert sum(bool(e.get("saved")) for e in ends.values()) <= 2                    # (a turn on which neither player is asked)
    ends, _ = play(30, forks=1, decided=0.9, value=lambda g, side, rq: 0.08 if side else 0.92)     # games that end at 90% keep no turn past it
    assert sum(bool(e.get("saved")) for e in ends.values()) <= 2 and "decided" in {e["reason"] for e in ends.values()}


@built
def test_decided_turns_take_no_chance_from_the_others():
    ends, asked = play(200, forks=200, value=lambda g, side, rq: 0.5 if rq > 6 else 0.02 if side else 0.97)
    late = {g for g, rows in asked.items() if g < 1000 and sum(k == 0 and rq > 8 for _, rq, k, _ in rows) > 6}
    assert len(late) > 100 and all(ends[g].get("saved") for g in late)


# ------------------------------------------------------------------------------------------------ the trainer
@built
def test_the_trainer_starts_a_share_of_its_games_in_the_middle(tmp_path, scripted):
    a = played(tmp_path / "a", 200, 2, mid_battle_share=0.25)
    b = played(tmp_path / "b", 200, 1, mid_battle_share=0.25)
    assert a["records"] == b["records"] and a["counts"] == b["counts"]
    assert a["counts"]["games"] == 200 and a["counts"]["discarded"] == 0
    assert 25 <= a["counts"]["mid_battle_games"] <= 50                            # (none can start before the first games have ended)
    whole = played(tmp_path / "c", 200, 2)
    assert "mid_battle_games" not in whole["counts"]
    lengths = {n: np.mean([len(plain(r)) for r in x["records"].values()]) for n, x in (("a", a), ("whole", whole))}
    assert lengths["a"] < lengths["whole"]
    past = a["counts"]["feed_counts"]["train_past"]
    assert sum(games for _, _, games in a["past"]) < past                         # a win from a given lead says little of who is stronger
