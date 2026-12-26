"""Teams added to a run while it trains (vespasian/league/teampool.py). Written before the code.

What must hold: without additions every seed gives the team it gave before; a pack that breaks a rule is refused and leaves
nothing behind; a reader never sees half a pack, also when the command is killed; a pack joins at a batch of games, that is
written down, and a run that goes back plays the same teams again; packs are drawn by their size, and every form is drawn.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import signal
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import pytest

from vespasian import models
from vespasian.league import play, schedule, teampool
from vespasian.league.teamsupply import TeamSupply
from vespasian.teambuilder import pack as packs
from vespasian.teambuilder import universe as universes
from vespasian.teambuilder.generate import random_team
from vespasian.teambuilder.nodeproc import NodePool
from vespasian.teambuilder.team import team_id

ROOT = Path(__file__).resolve().parents[2]
TINY = "tests/v2/fixtures/tiny-pack"
PACK = f"pack:{TINY}/pack.json.gz"
SEEDS = [schedule.training_seed(7, i, w) for i in range(150) for w in ("team_a", "team_b")]


@pytest.fixture(scope="module")
def universe():
    return universes.load(ROOT / TINY / "universe.json", "all")


@pytest.fixture(scope="module")
def node():
    with NodePool(2) as pool:
        yield pool


@pytest.fixture(scope="module")
def made(universe, node):
    """made(k, n) -> n legal teams that no other k gives, every form in at least one of them, as the lines of a file."""
    def make(k: int, n: int = 320) -> list:
        rng = random.Random(k)
        forms = universe.ids()
        teams = [random_team(universe, rng, must_include=forms[i % len(forms)]) for i in range(n)]
        packed = [r["packed"].split("]") for r in node.validate(teams)]
        for mons in packed:
            rng.shuffle(mons)                                               # real teams come in any order
        return [{"packed": "]".join(mons), "weight": 2.5, "source": "random"} for mons in packed]
    return make


def save(teams: list, file: Path) -> Path:
    file.write_text("".join(json.dumps(t) + "\n" for t in teams))
    return file


def forms_of(teams: list, node) -> dict:
    """{id: forms}"""
    return {team_id(r["team"]): [m["species"] for m in r["team"]["mons"]] for r in node.import_texts([t["packed"] for t in teams])}


@pytest.fixture
def run(tmp_path) -> Path:
    s = models.load(ROOT / "models" / "md-v2.json")
    s["pool"]["universe"], s["teams"]["pack"] = f"{TINY}/universe.json", f"{TINY}/pack.json.gz"
    s["odds"].update(buckets=f"{TINY}/buckets.json.gz", sets=f"{TINY}/sets.json.gz")
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "run-config.json").write_text(json.dumps(models.render(s, run_seed=7, k_updates=2, dev=True)))
    return tmp_path / "run"


def left(run: Path) -> list:
    return sorted(p.name for p in (run / "teams").iterdir()) if (run / "teams").is_dir() else []


# ---- drawing ---------------------------------------------------------------------------------------------------------

def test_without_additions_every_seed_gives_the_team_it_gave_before(run):
    pool = teampool.TeamPool(run)
    assert pool.packs_for(0, 512) == []
    old = json.loads((ROOT / "tests/v2/fixtures/teampool-before.json").read_text())      # made by the code before the pool
    got = play.teams_for_seeds([int(s) for s in old], pool=PACK, added=pool.packs_for(512, 512))
    assert {str(s): hashlib.sha256(t.encode()).hexdigest()[:16] for s, t in got.items()} == old


def test_added_teams_are_drawn_by_the_size_of_their_pack_and_reach_every_form(run, made, node, universe, tmp_path):
    base = packs.load(ROOT / TINY / "pack.json.gz")
    here = sum(t["section"] == "top" and t["split"] == "train" for t in base["teams"])
    sizes = {}
    for k, n in ((1, 320), (2, 960)):
        teampool.add(run, save(made(k, n), tmp_path / f"p{k}"))
        sizes[k] = n
    added = teampool.TeamPool(run).packs_for(0, 512)
    assert [p.name for p in added] == ["0001", "0002"]
    seeds = [schedule.training_seed(1, i, "team_a") for i in range(6000)]
    teams, meta = play.drawn_teams(seeds, PACK, added=added)
    of = {k: forms_of(made(k, n), node) for k, n in sizes.items()}
    where = {i: k for k in of for i in of[k]}
    tops = [m for m in meta.values() if m["section"] == "top"]
    assert abs(len(tops) / len(seeds) - models.SHARES["mix"]["top"]) < 0.03                  # the mix is what it was
    found = Counter(where.get(m["packId"], 0) for m in tops)
    for k, n in {0: here, **sizes}.items():
        assert abs(found[k] / len(tops) - n / (here + sum(sizes.values()))) < 0.03, (k, found)
    assert {f for m in tops if m["packId"] in where for f in of[where[m["packId"]]][m["packId"]]} == set(universe.species)
    # a self-test's seeds have bit 31 set: they stay on the starting pack
    held = [s | 1 << 31 for s in seeds[:200]]
    assert play.drawn_teams(held, PACK, added=added) == play.drawn_teams(held, PACK)


def test_the_weight_in_the_file_decides_within_a_pack(run, made, node, tmp_path):
    teams = made(1)
    teams[5]["weight"] = 2.5 * (len(teams) - 1)                              # half of all
    teampool.add(run, save(teams, tmp_path / "p"))
    _, meta = play.drawn_teams([schedule.training_seed(1, i, "team_a") for i in range(4000)], PACK, added=teampool.TeamPool(run).packs_for(0, 512))
    drawn = Counter(m["packId"] for m in meta.values())
    new = list(forms_of(teams, node))
    mine = sum(drawn[i] for i in new)
    assert mine > 1000 and abs(drawn[new[5]] / mine - 0.5) < 0.05


def test_each_pokemon_keeps_its_own_form_whatever_the_order_of_the_team(run, made, tmp_path):
    """The spread of a Pokemon is drawn from the row of the form at its place."""
    teampool.add(run, save(made(1), tmp_path / "p"))
    rows = [json.loads(x) for x in (run / "teams" / "0001" / teampool.TEAMS).read_text().splitlines()]
    assert any(t["forms"] != sorted(t["forms"]) for t in rows)
    for t in rows:
        assert t["forms"] == [play._to_id(m.split("|")[1] or m.split("|")[0]) for m in t["packed"].split("]")]


# ---- what is refused -------------------------------------------------------------------------------------------------

def without_a_form(teams):
    gone = teams[0]["packed"].split("|")[0]
    teams[:] = [t for t in teams if gone not in t["packed"]]


def two_items(teams):
    fields = [m.split("|") for m in teams[3]["packed"].split("]")]
    fields[0][2] = fields[1][2] = "leftovers"                       # the item clause
    teams[3]["packed"] = "]".join("|".join(f) for f in fields)


def no_points(teams):
    mons = teams[3]["packed"].split("]")
    fields = mons[2].split("|")
    fields[6] = ""
    mons[2] = "|".join(fields)
    teams[3]["packed"] = "]".join(mons)


@pytest.mark.parametrize("change, says", [
    (no_points, "line 4: .* no Stat Points"),
    (without_a_form, "in no team"),
    (two_items, "line 4: the validator refuses"),
    (lambda ts: ts[2].update(weight=0.0), "line 3"),
    (lambda ts: ts[2].update(weight=float("nan")), "line 3"),
    (lambda ts: ts[2].pop("packed"), "line 3"),
    (lambda ts: ts[2].update(packed=ts[2]["packed"].rsplit("]", 1)[0]), "line 3"),
    (lambda ts: ts.append(dict(ts[0])), "line 321: .*twice"),
    (lambda ts: ts.clear(), "no teams"),
])
def test_a_file_that_breaks_a_rule_is_refused_and_leaves_nothing(run, made, tmp_path, change, says):
    teams = made(1)
    change(teams)
    with pytest.raises(teampool.Refused, match=says):
        teampool.add(run, save(teams, tmp_path / "p"))
    assert [x for x in left(run) if x != ".lock"] == []


def test_teams_that_are_already_there_are_refused(run, made, tmp_path):
    f = save(made(1), tmp_path / "p")
    teampool.add(run, f)
    with pytest.raises(teampool.Refused, match="already"):
        teampool.add(run, f)
    teams = made(2)
    teams[0]["packed"] = next(t["packed"] for t in packs.load(ROOT / TINY / "pack.json.gz")["teams"] if t["section"] == "top")
    with pytest.raises(teampool.Refused, match="line 1: .*already"):
        teampool.add(run, save(teams, tmp_path / "q"))


def test_a_file_cut_short_and_a_run_without_a_pack_are_refused(run, made, tmp_path):
    f = save(made(1), tmp_path / "p")
    f.write_bytes(f.read_bytes()[:-40])
    with pytest.raises(teampool.Refused, match="line 320"):
        teampool.add(run, f)
    (run / "run-config.json").write_text((ROOT / "config" / "final-run-config.json").read_text())
    with pytest.raises(teampool.Refused, match="no team pack"):
        teampool.add(run, save(made(1), tmp_path / "q"))


# ---- joining, going back, being killed -------------------------------------------------------------------------------

def test_a_pack_joins_at_a_batch_and_a_run_that_goes_back_plays_the_same_teams(run, made, tmp_path):
    def supply():
        pool = teampool.TeamPool(run)
        return TeamSupply(lambda i, w: schedule.training_seed(7, i, w),
                          lambda seeds, first: play.teams_for_seeds(seeds, pool=PACK, added=pool.packs_for(first, 16)), batch=16)

    s = supply()
    first = {i: s.get(i, "team_a") for i in range(33)}                      # batch 3 (games 48 to 63) is being made
    s._ahead[3].result()
    teampool.add(run, save(made(1), tmp_path / "p"))
    first |= {i: s.get(i, "team_a") for i in range(33, 160)}
    s.close()
    used = json.loads((run / "teams" / "used.json").read_text())
    assert [(p["pack"], p["from_game"], p["teams"]) for p in used["packs"]] == [("0001", 64, 320)]
    assert used["games_to"] >= 160 and used["packs"][0]["file_sha256"] == packs.sha256_of(tmp_path / "p")

    teampool.add(run, save(made(2), tmp_path / "q"))                         # while the run is down
    s = supply()                                                            # a crash: it goes on from an earlier game
    again = {i: s.get(i, "team_a") for i in range(20, 160)}
    s.close()
    assert again == {i: first[i] for i in range(20, 160)}
    used = json.loads((run / "teams" / "used.json").read_text())
    assert [p["pack"] for p in used["packs"]] == ["0001", "0002"]
    assert used["packs"][1]["from_game"] == max(p["from_game"] for p in used["packs"]) >= 160


def test_a_damaged_pack_is_left_out_and_reported_and_training_goes_on(run, made, tmp_path):
    teampool.add(run, save(made(1), tmp_path / "p"))
    teampool.add(run, save(made(2), tmp_path / "q"))
    f = run / "teams" / "0001" / teampool.TEAMS
    f.write_bytes(f.read_bytes()[:-9])
    assert [p.name for p in teampool.TeamPool(run).packs_for(0, 512)] == ["0002"]
    assert [p.name for p in teampool.TeamPool(run).packs_for(512, 512)] == ["0002"]
    d = teampool.summary(run)
    assert d["teams"] == 320 and d["left_out"] == ["0001"]


def test_a_pack_that_was_in_use_and_is_gone_stops_the_run(run, made, tmp_path):
    teampool.add(run, save(made(1), tmp_path / "p"))
    pool = teampool.TeamPool(run)
    pool.packs_for(0, 512)
    (run / "teams" / "0001").rename(tmp_path / "elsewhere")
    with pytest.raises(RuntimeError, match="0001"):
        teampool.TeamPool(run).packs_for(512, 512)


def test_a_reader_never_sees_half_a_pack_also_when_the_command_is_killed(run, made, tmp_path):
    """The command is killed at moments spread over its whole time; after each, whatever a reader finds is whole."""
    f = save(made(1), tmp_path / "p")
    argv = [sys.executable, "-m", "vespasian.league.teampool", "add", str(run), str(f)]
    t0 = time.monotonic()
    subprocess.run(argv, cwd=ROOT, check=True, capture_output=True)
    whole = time.monotonic() - t0
    (run / "teams" / "0001").rename(tmp_path / "first")
    for k in range(8):
        p = subprocess.Popen(argv, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(whole * (0.5 + k / 14))
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
        for d in teampool.packs_in(run):
            assert teampool.fault(d) is None
        if teampool.packs_in(run):                                          # it was done before the kill
            break
    if not teampool.packs_in(run):
        teampool.add(run, f)
    assert [x for x in left(run) if x != ".lock"] == ["0001"]                 # what a killed one left is cleared away


def test_the_command_and_the_status_screen(run, made, tmp_path, capsys):
    from vespasian.ops import status

    assert "Added teams" not in status.render(status.status(run))
    f = save(made(1), tmp_path / "p")
    assert teampool.main(["add", str(run), str(f)]) == 0
    said = capsys.readouterr().out
    assert "320 teams" in said and "0001" in said
    line = next(x for x in status.render(status.status(run)).splitlines() if x.startswith("Added teams"))
    assert "0 in use" in line and "320 waiting" in line
    teampool.TeamPool(run).packs_for(1024, 512)
    line = next(x for x in status.render(status.status(run)).splitlines() if x.startswith("Added teams"))
    assert "320 in use" in line and "game 1,024" in line
    assert teampool.main(["add", str(run), str(f)]) == 2 and "already" in capsys.readouterr().err


# ---- the trainer -----------------------------------------------------------------------------------------------------

def test_the_trainer_takes_added_teams_without_a_restart(run, made, node, tmp_path, monkeypatch):
    from vespasian.league import model_api
    from vespasian.league.trainer5 import Trainer5
    from vespasian.train.ppo import PPOConfig

    monkeypatch.setenv("VESPASIAN_CALC_VERIFY", "1")
    tr = Trainer5(run, 7, model_config=model_api.tiny_config(), ppo=PPOConfig(lr=3e-4, entropy_coef=0.01, batch_size=128, gae_lambda=0.95),
                  pool=PACK, max_in_flight=2, device="cpu", teams_batch=4)
    try:
        tr.resume()
        tr.train_updates(1)
        assert teampool.summary(run) is None
        teampool.add(run, save(made(1), tmp_path / "p"))
        tr.train_updates(3)
        tr.pause()
        d = teampool.summary(run)
        assert (d["teams"], d["waiting"]) == (320, 0) and d["last_from"] < tr.state()["game_no"]
        new = set(forms_of(made(1), node))
        _, meta = play.drawn_teams(tr.teams.seeds(), PACK, added=teampool.TeamPool(run).packs_for(tr.game_no, 4))
        assert new & {m["packId"] for m in meta.values()}                    # the games it holds now are on added teams too
    finally:
        tr.close()
