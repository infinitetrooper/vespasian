"""MD V2 package W4, Python side: V2's team pack as a source of teams (docs/v2-plan.md 2.4). Written before the code.

The draw itself is tested in engine/test/v2_teamgen.test.js. Here: the settings of vespasian/models reach it, and what
Python does with a team (the background supply, the stream, the shuffle check of a game's record, a league game) works
with the pack's teams.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from vespasian import models
from vespasian.league import play, schedule
from vespasian.league.teamsupply import TeamSupply
from vespasian.teambuilder import pack as packs
from vespasian.teams5 import TeamStream, TeamStreamError

ROOT = Path(__file__).resolve().parents[2]
TINY = "tests/v2/fixtures/tiny-pack"
PACK = f"{TINY}/pack.json.gz"
BUCKETS = "tests/v2/fixtures/w4-odds/buckets.json.gz"
SOURCE = f"pack:{PACK}"
RUN_SEED = 4204


@pytest.fixture(scope="module")
def by_id():
    return {t["id"]: t for t in packs.load(ROOT / PACK)["teams"]}


@pytest.fixture(scope="module")
def settings(tmp_path_factory):
    """models/md-v2.json on the tiny pack, with the sha256 of its files filled in."""
    s = models.load(ROOT / "models" / "md-v2.json")
    s["pool"]["universe"] = f"{TINY}/universe.json"
    s["teams"]["pack"] = PACK
    s["teams"]["pack_sha256"] = hashlib.sha256((ROOT / PACK).read_bytes()).hexdigest()
    s["odds"]["buckets"] = BUCKETS
    s["odds"]["buckets_sha256"] = hashlib.sha256((ROOT / BUCKETS).read_bytes()).hexdigest()
    assert models.team_source(models.check(s)) == SOURCE
    f = tmp_path_factory.mktemp("settings") / "settings.json"
    f.write_text(models.dumps(s))
    return f


def ask(settings, seeds, source=SOURCE) -> dict:
    p = subprocess.run(["node", str(play.TEAMSEEDS_JS), "--seeds", ",".join(map(str, seeds)), "--source", source,
                        "--settings", str(settings)], cwd=ROOT, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def teams_of(settings):
    """play.teams_for_seeds as W9 will have it: the same answer, from the source."""
    return lambda seeds, pool=None, added=(): {int(k): v for k, v in ask(settings, seeds)["teams"].items()}


def test_the_supply_gives_train_teams_and_a_schedule_held_out_ones(settings, by_id):
    """Every training seed has bit 31 clear and every schedule seed has it set, so the seed alone keeps them apart."""
    supply = TeamSupply(lambda i, w: schedule.training_seed(RUN_SEED, i, w), lambda seeds, first: teams_of(settings)(seeds), batch=32)
    try:
        got = [supply.get(i, w) for i in range(40) for w in ("team_a", "team_b")]
        assert all(t.count("]") == 5 for t in got)
        train = ask(settings, sorted(set(supply.seeds())))
        assert set(got) <= set(train["teams"].values())
    finally:
        supply.close()
    games = schedule.schedule(RUN_SEED, "gate", 1, 20)
    held = ask(settings, sorted({g["team_seed"][s] for g in games for s in "AB"}))
    for answer, split in ((train, "train"), (held, "heldout")):
        assert {m["split"] for m in answer["meta"].values()} == {split}
        for seed, m in answer["meta"].items():
            t = by_id[m["packId"]]
            assert (t["section"], t["split"], t["tier"]) == (m["section"], m["split"], m["tier"])
            assert answer["sources"][seed] == m["section"]
        assert answer["draws"]["teamRedraws"] == answer["draws"]["spreadRedraws"] == 0


def test_an_absolute_path_is_the_same_source(settings):
    assert ask(settings, [5, 2 ** 31 + 5]) == {**ask(settings, [5, 2 ** 31 + 5], f"pack:{ROOT / PACK}"), "pool": SOURCE}


def test_a_changed_pack_file_is_refused(settings, tmp_path):
    s = json.loads(settings.read_text())
    s["teams"]["pack_sha256"] = "0" * 64
    f = tmp_path / "settings.json"
    f.write_text(json.dumps(s))
    p = subprocess.run(["node", str(play.TEAMSEEDS_JS), "--seeds", "1", "--source", SOURCE, "--settings", str(f)], cwd=ROOT,
                       capture_output=True, text=True)
    assert p.returncode == 1 and "pack_sha256" in p.stderr


def test_the_stream(settings, by_id):
    with TeamStream(7, source=SOURCE, settings=settings) as ts:
        a = ts.take(30)
        assert ts.counts["pool"] == SOURCE and sum(ts.counts["species"].values()) == 180
    with TeamStream(7, source=SOURCE, settings=settings, split="heldout") as ts:
        b = ts.take(30)
    for rows, split in ((a, "train"), (b, "heldout")):
        assert [t["i"] for t in rows] == list(range(30))
        assert {t["meta"]["split"] for t in rows} == {split}
        assert {t["seed"] >> 31 for t in rows} == {int(split == "heldout")}
        made = ask(settings, [t["seed"] for t in rows])["teams"]
        for t in rows:
            assert made[str(t["seed"])] == t["packed"]
            assert [play._to_id(s) for s in t["species"]] == by_id[t["meta"]["packId"]]["forms"]
    with pytest.raises(ValueError):
        TeamStream(7, source=SOURCE, pool=["Absol"])
    with pytest.raises(ValueError):
        TeamStream(7, split="train")
    with TeamStream(7, source="pack:no/such.json.gz") as ts, pytest.raises((TeamStreamError, BrokenPipeError)):
        ts.next()


def test_league_games_play_the_packs_teams(settings, monkeypatch):
    """Real games of a tiny model against the random bot: each game's record holds the scheduled teams once its shuffle
    is undone. Development mode of the calculator, so that it runs on a build that is not approved."""
    from vespasian.league import model_api

    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")
    monkeypatch.setattr(play, "teams_for_seeds", teams_of(settings))
    games = schedule.schedule(RUN_SEED, "gate", 2, 3)
    r = play.play_games(model_api.build(model_api.tiny_config(), seed=9), "random", games, sampling_a="trimmed", max_in_flight=2,
                        record=True)
    assert len(r["games"]) == 6 and all(g["teams_ok"] for g in r["games"])
    assert r["one_pass_share"] == 1.0
