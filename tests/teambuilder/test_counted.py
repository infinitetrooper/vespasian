"""No team the builder makes holds something the judge's calculator can't work out, or something that can't help it
(universe.LEFT_OUT, HOLDERS, MAX_STONES). The checks
against the calculator itself need the engine: VESPASIAN_TB_ENGINE=1."""
import json
import os

import pytest

from vespasian.teambuilder import universe as un
from vespasian.teambuilder.evolve import Settings, search
from vespasian.teambuilder.generate import accept_all, gather, random_team
from vespasian.teambuilder.judge import load_judge
from vespasian.teambuilder.matchups import SyntheticMatchups
from vespasian.teambuilder.mutate import SHARES, graft, mutate
from vespasian.teambuilder.screen import Sizes, screen
from vespasian.teambuilder.universe import SyntheticUniverse, Universe, rng_for

engine = pytest.mark.skipif(os.environ.get("VESPASIAN_TB_ENGINE") != "1", reason="VESPASIAN_TB_ENGINE is not 1")


def made_up(counted: bool = True) -> Universe:
    """30 Pokemon: the last 6 have no usage statistics, one has only Illusion, and the rest can learn or have
    everything on the list."""
    data = SyntheticUniverse(1, 30, 12, 8, 14).data
    for s in data["species"]:
        s["abilities"] = ["a0", "illusion"]
        s["moves"] = sorted([*s["moves"], *un.LEFT_OUT["moves"]])
        s["stones"] = [f"stone-{s['id']}"]
    data["species"][0]["abilities"] = ["illusion"]
    data["items"] = sorted([*data["items"], *un.LEFT_OUT["items"], *un.HOLDERS])
    for s in data["species"][24:]:
        s["in_default_judge_pool"] = False
    return Universe(data, counted=counted)


def test_random_teams_and_every_change_stay_clean():
    u = made_up()
    assert len(u.ids()) == 23 and len(u.ids("judge")) == 23
    teams = [random_team(u, rng_for(1, "t", i)) for i in range(150)]
    assert [u.unwanted(t) for t in teams] == [[]] * 150
    for op in SHARES:
        for i, t in enumerate(teams):
            child, _ = mutate(t, u, rng_for(2, op, i), teams, op=op)
            assert u.unwanted(child) == [], op


def test_the_teams_a_niche_makes_stay_clean_too():
    u, sets = made_up(), {}
    for i in range(300):
        for m in random_team(u, rng_for(3, "sets", i))["mons"]:
            sets.setdefault(m["species"], []).append(m)
    for i in range(300):
        rng = rng_for(3, "niche", i)
        mon = rng.choice(sets[rng.choice(sorted(sets))])
        assert not u.unwanted(gather(mon, sets, u, rng))
        assert not u.unwanted(graft(random_team(u, rng), mon, u, rng)[0])


def test_v2_searches_every_legal_pokemon():
    """The user's decision of 2026-12-26: V2 trains on all of them, also those V1's calculator can't work out."""
    from vespasian import models
    builder = models.load(models.ROOT / "models" / "md-v2.json")["builder"]
    assert models.search_settings(builder).uncounted is True


def test_at_most_two_mega_stones():
    u = made_up()
    teams = [random_team(u, rng_for(1, "t", i)) for i in range(150)]
    seen = set()
    for i in range(3000):
        t, _ = mutate(teams[i % 150], u, rng_for(2, "m", i), teams, op=("item", "import", "species")[i % 3])
        teams[i % 150] = t
        seen.add(u.stones(m["item"] for m in t["mons"]))
    assert seen == {0, 1, 2}


def test_the_old_behaviour_is_still_there():
    u = made_up(counted=False)
    assert len(u.ids()) == 30
    assert sum(bool(u.unwanted(random_team(u, rng_for(1, "t", i)))) for i in range(50)) > 40


def test_what_is_wrong_with_a_team_is_named():
    u = made_up(counted=False)
    assert u.unwanted({"mons": [{"species": f"s00{i}", "item": f"stone-s00{i}", "ability": "a0", "moves": []} for i in (1, 2, 3)]}) \
        == ["3 Mega Stones"]
    assert u.unwanted({"mons": [{"species": "s001", "item": "leek", "ability": "a0", "moves": ["reflecttype"]}]}) == \
        ["reflecttype", "leek on S001"]
    good = {"species": "s001", "item": "i000", "ability": "a0", "moves": ["m000"]}
    bad = {"species": "s029", "item": "focusband", "ability": "illusion", "moves": ["m000", "speedswap"]}
    assert u.unwanted({"mons": [good, bad]}) == ["S029", "focusband", "illusion", "speedswap"]


def test_a_search_drops_start_teams_that_do_not_count(tmp_path):
    u, old = made_up(), made_up(counted=False)
    judge = load_judge("synthetic:1", u)
    start = [random_team(old, rng_for(3, "t", i)) for i in range(10)] + [random_team(u, rng_for(3, "u", i)) for i in range(5)]
    said = []
    search(tmp_path, u, SyntheticMatchups(judge), Settings(survivors=10, children=20, immigrants=5, opponents=4, panel=8,
           generations=2), 1, accept_all, start=start, log=said.append)
    assert any("start teams left out" in x for x in said)
    for f in tmp_path.glob("gen-*/population.jsonl"):
        for line in f.read_text().splitlines():
            assert u.unwanted(json.loads(line)["team"]) == []


def test_a_screen_is_clean(tmp_path):
    u = made_up()
    judge = load_judge("synthetic:1", u)
    sizes = Sizes(teams=200, guessed=2000, guess_ratio=10, batch=100, stages=((2, 40), (4, 10)), bank=120, panel_from=40, panel=8, last=4)
    top = screen(tmp_path, u, SyntheticMatchups(judge), accept_all, sizes, 1, log=lambda x: None)
    for name in ("panel.jsonl", top.name):
        for line in (tmp_path / name).read_text().splitlines():
            assert u.unwanted(json.loads(line)["team"]) == []
    for line in (tmp_path / "bank.jsonl").read_text().splitlines():
        assert u.unwanted({"mons": [json.loads(line)["set"]]}) == []


PLAIN = ("Garchomp||LifeOrb|RoughSkin|Earthquake,DragonClaw,Protect,RockSlide|Jolly|11,11,11,11,11,11||||50|",
         "Incineroar||SitrusBerry|Intimidate|FakeOut,FlareBlitz,PartingShot,DarkestLariat|Careful|11,11,11,11,11,11||||50|",
         "Milotic||Leftovers|Competitive|Scald,IceBeam,Protect,Recover|Calm|11,11,11,11,11,11||||50|",
         "Dragonite||LumBerry|InnerFocus|ExtremeSpeed,DragonDance,Protect,Outrage|Jolly|11,11,11,11,11,11||||50|")


def plain_team_with(cells: dict, on: int = 2) -> str:
    """PLAIN with some cells changed on its first `on` Pokemon: 0 species, 2 item, 3 ability, 4 the first move."""
    team = [m.split("|") for m in PLAIN]
    for m in team[:on]:
        for cell, value in cells.items():
            m[cell] = ",".join([value, *m[4].split(",")[1:]]) if cell == 4 else value
    return "]".join("|".join(m) for m in team)


@engine
def test_the_list_is_exactly_what_the_calculator_cannot_count(tmp_path):
    """Every legal item, ability, move and Pokemon in turn, on both teams: at team preview the calculator leaves
    values out for what is on the list, or has no usage statistics, and for nothing else."""
    from vespasian.teambuilder.nodeproc import NodePool
    u = un.load(un.build(tmp_path / "universe.json"))
    species = u.species.values()
    tries = [("none", "", {}, 0)]
    tries += [("items", x, {2: x}, 2) for x in u.items + u.data["stones"]]
    tries += [("moves", x, {4: x}, 2) for x in sorted({x for s in species for x in s["moves"]})]
    tries += [("abilities", x, {0: s["name"], 3: x}, 1) for s in species for x in s["abilities"] if s["in_default_judge_pool"]]
    tries += [("species", s["name"], {0: s["name"]}, 1) for s in species]
    teams = [plain_team_with(cells, on) for _, _, cells, on in tries]
    with NodePool() as pool:
        left_out = pool.not_computed(list(zip(teams, teams)))
    found = {(kind, x) for (kind, x, _, _), n in zip(tries, left_out, strict=True) if n}
    assert found == {(kind, x) for kind, v in un.UNCOUNTED.items() for x in v} | \
        {("species", s["name"]) for s in species if not s["in_default_judge_pool"]}


@engine
def test_real_teams_are_clean(tmp_path):
    from vespasian.teambuilder.nodeproc import NodePool
    un.build(tmp_path / "universe.json")
    u = un.load(tmp_path / "universe.json", counted=True)
    assert "pidgeot" not in u.ids() and "zoroarkhisui" not in u.ids() and "garchomp" in u.ids()
    assert "alakazam" in u.ids() and u.species["alakazam"]["stones"] == []
    assert "leek" in u.items_for("sirfetchd") and "leek" not in u.items_for("garchomp")
    teams = [random_team(u, rng_for(5, "real", i)) for i in range(400)]
    with NodePool() as pool:
        packed = [x["packed"] for x in pool.validate(teams)]
        assert all(packed)
        left_out = pool.not_computed(list(zip(packed[::2], packed[1::2])))
    assert [u.unwanted(t) for t in teams] == [[]] * 400
    assert sum(left_out) == 0
