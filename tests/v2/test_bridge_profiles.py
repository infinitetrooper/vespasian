"""Input profiles over the bridge (docs/v2-plan.md 2.7, package W8): BridgeServer(..., profiles=, default_profile=), a game
spec's rules and inputs, and real workers playing open and closed games with them. The worker's own tests are in
engine/test/v2_worker_profiles.test.js."""
from __future__ import annotations

import gzip
import json
import random

import pytest

from vespasian import models
from vespasian.bridge.server import BridgeServer, _Slot
from vespasian.calc.mode import facts_option
from vespasian.config import run_config

TINY = "tests/v2/fixtures/tiny-pack"
PACK = {"buckets": f"{TINY}/buckets.json.gz", "sets": f"{TINY}/sets.json.gz", "closed": "believed"}
V1 = {"buckets": "data/bucket-table.json.gz", "sets": None, "closed": "neutral"}
SEED = 88101
ENDS = {"win", "tie", "turncap"}


class Player:
    """Plays its games with a random legal choice for every decision, and keeps the frames."""

    def __init__(self, games):
        self.rng = random.Random(SEED)
        self.games, self.frames, self.ends = list(games), [], []

    def next_game(self, worker):
        return self.games.pop(0) if self.games else None

    def on_begin(self, m):
        pass

    def on_end(self, m):
        self.ends.append(m)

    def __call__(self, msgs):
        self.frames += msgs
        return [self.rng.randrange(m["n"]) for m in msgs]


def server(player, *, workers=1, **options):
    options = {"facts": facts_option(), "encoder": {"rules": "open", "purpose": "evaluation", "echo": True},
               "profiles": {"md-v1": V1, "md-v2": PACK}, "default_profile": "md-v2", **options}
    srv = BridgeServer(run_config(seed=SEED), mode=options.pop("mode", "match"), batch_policy=player, scheduler=player,
                       games_per_worker=4, **options)
    srv.n_workers, srv.slots = workers, [_Slot(i) for i in range(workers)]  # (this machine is shared)
    return srv


@pytest.fixture(scope="module")
def teams():
    pack = json.loads(gzip.decompress((models.ROOT / TINY / "pack.json.gz").read_bytes()))
    return [t["packed"] for t in pack["teams"] if t["section"] == "top"][:8]


def specs(teams, rules, inputs=None):
    for i, r in enumerate(rules):
        s = {"g": f"b{i}", "seed": SEED + i, "teams": {"p1": teams[2 * i], "p2": teams[2 * i + 1]},
             "players": {"p1": "py", "p2": "py"}, "botSeeds": {"p1": 0, "p2": 0}, "shuffle": True, "rules": r}
        yield {**s, "inputs": inputs} if inputs else s


def play(player, tmp_path, **options):
    n = len(player.games)
    with server(player, log_dir=tmp_path, stats_every_ms=100, **options) as srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(lambda: len(player.ends) >= n, 1200)
        srv.run_for(0.5)
        stats = srv.slots[0].last_stats
    said = "".join(f.read_text() for f in tmp_path.iterdir())
    assert {e["reason"] for e in player.ends} <= ENDS, said[:2000]
    return stats


def test_open_and_closed_games_with_two_profiles(teams, tmp_path):
    from vespasian.encoder import Encoder4
    from vespasian.encoder import schema
    from vespasian.rsenc import client, wire

    player = Player(specs(teams, ["open", "closed", "closed", "open"], {"p1": "md-v1", "p2": "md-v2"}))
    stats = play(player, tmp_path)
    rules = {"b0": "open", "b1": "closed", "b2": "closed", "b3": "open"}
    enc, sch = Encoder4(), schema.build()
    believed = 0
    for m in player.frames:
        with_beliefs = rules[m["g"]] == "closed" and m["s"] == "p2"
        assert all(("belief" in o) == with_beliefs for o in m["obs4"]["opp"])
        believed += with_beliefs
        # the answer key encodes what the frame says to the same bytes
        want = enc.encode({**m["obs4"], "facts": m["facts"]}, m["opts4"], hide_names=m["hidden"])
        assert client.compare_block(want, wire.decode(bytes(m["enc"])), sch, m["hidden"])[:2] == (0, 0)
    assert believed > 20 and stats["closed"]["decisions"] == believed and stats["closed"]["narrowingErrors"] == 0
    assert stats["c"]["factErrors"] == stats["c"]["encodeErrors"] == stats["c"]["crashes"] == 0


def test_the_default_profile_and_the_profile_of_a_model_settings_file(teams, tmp_path):
    v1 = models.profile(models.load("models/md-v1.json"))
    assert v1["name"] == "md-v1" and v1["closed"] == "neutral"
    player = Player(specs(teams, ["closed", "open"]))
    stats = play(player, tmp_path, profiles={"md-v1": v1, "md-v2": {**PACK, "name": "md-v2"}}, default_profile="md-v2")
    assert all("belief" in o for m in player.frames if m["g"] == "b0" for o in m["obs4"]["opp"])
    assert stats["closed"]["decisions"] == sum(m["g"] == "b0" for m in player.frames)


def test_wrong_options_are_refused():
    p = Player([])
    for options, why in [
        ({"profiles": None}, "without profiles"),
        ({"default_profile": "md-v3"}, "md-v3"),
        ({"profiles": {"md-v2": {**PACK, "closed": "open"}}}, "neutral"),
        ({"profiles": {"md-v2": {**PACK, "sets": None}}}, "no sets file"),
        ({"profiles": {"md-v2": {**PACK, "buckets": "data/none.json.gz"}}}, "no such buckets file"),
        ({"profiles": {"md-v2": {**PACK, "closed_facts": "believed"}}}, "unknown"),
        ({"profiles": {"md/v2": PACK}, "default_profile": None}, "bad profile name"),
        ({"facts": None}, "facts"),
        ({"encoder": None}, "encoder"),
        ({"mode": "play"}, "match"),
    ]:
        with pytest.raises(ValueError, match=why):
            server(p, **options)


def test_a_game_that_names_a_wrong_profile_is_refused_before_it_is_sent(teams):
    for options, inputs, why in [
        ({}, {"p1": "md-v3", "p2": "md-v2"}, "no profile 'md-v3' for p1"),
        ({"default_profile": None}, {"p1": "md-v1"}, "names no profile for p2"),
        ({"profiles": None, "default_profile": None}, {"p1": "md-v1", "p2": "md-v1"}, "no profiles"),
    ]:
        srv = server(Player([]), **options)
        [spec] = specs(teams, ["open"], inputs)
        with pytest.raises(ValueError, match=why):
            srv._check_inputs(spec)


def test_without_profiles_the_workers_configuration_is_the_old_one(monkeypatch):
    from vespasian.bridge import server as module

    sent = []

    class Process:
        pid = 1

        def __init__(self, args, **_):
            sent.append(json.loads(args[2]))

    monkeypatch.setattr(module.subprocess, "Popen", Process)
    for options in ({"profiles": None, "default_profile": None}, {}):
        srv = server(Player([]), **options)
        srv.port = 1
        srv._spawn(srv.slots[0])
    assert "profiles" not in sent[0] and "defaultProfile" not in sent[0]
    assert sent[1].pop("profiles") == {"md-v1": V1, "md-v2": PACK} and sent[1].pop("defaultProfile") == "md-v2"
    assert sent[0] == sent[1]
