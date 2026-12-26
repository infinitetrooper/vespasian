"""Realistic teams from public data (vespasian/realteams): names, replay logs, the knowledge, and a batch end to end
through Showdown's validator."""
import json

import pytest

from vespasian.realteams import build, knowledge, sources

LOG = """|j|☆a
|player|p1|Ann A|red|1500
|player|p2|Bob|blue|1400
|tier|[Gen 9 Champions] VGC 2026 Reg M-D (Bo3)
|poke|p1|Salamence, L50, M|
|poke|p1|Whimsicott, L50, F|
|poke|p1|Sneasler, L50, M|
|poke|p1|Basculegion, L50, M|
|poke|p1|Heatran, L50, M|
|poke|p1|Ninetales-Alola, L50, F|
|poke|p2|Kingambit, L50, M|
|poke|p2|Garchomp, L50, M|
|poke|p2|Farigiraf, L50, F|
|poke|p2|Torkoal, L50, F|
|poke|p2|Delphox, L50, F|
|poke|p2|Venusaur, L50, F|
|showteam|p1|Salamence||Salamencite|Intimidate|DracoMeteor,DoubleEdge,HyperVoice,Protect|Mild||M|||50|]Whimsicott||FocusSash|Prankster|Moonblast,Tailwind,Encore,Protect|Timid||F|||50|]Sneasler||WhiteHerb|Unburden|DireClaw,CloseCombat,RockTomb,Protect|Adamant||M|||50|]Basculegion||LifeOrb|Adaptability|LastRespects,WaveCrash,AquaJet,Protect|Jolly||M|||50|]Heatran||ShucaBerry|FlashFire|HeatWave,EarthPower,PowerGem,Protect|Modest||M|||50|]Ninetales-Alola||ChoiceScarf|SnowWarning|Blizzard,Moonblast,FreezeDry,WeatherBall|Timid||F|||50|
|turn|1
|win|Ann A
"""


@pytest.fixture(scope="module")
def universe(tmp_path_factory):
    from vespasian.teambuilder import universe as un
    return un.load(un.build(tmp_path_factory.mktemp("u") / "universe.json"))


@pytest.fixture(scope="module")
def pool():
    from vespasian.teambuilder.nodeproc import NodePool
    with NodePool(2) as p:
        yield p


def usage_row(abilities, items, moves, spreads, mates):
    return {"Abilities": abilities, "Items": items, "Moves": moves, "Spreads": spreads, "Teammates": mates}


@pytest.fixture(scope="module")
def known(universe, tmp_path_factory):
    """A small knowledge: one usage file with a Mega entry, an EV spread and an illegal move, and the sides of LOG."""
    folder = tmp_path_factory.mktemp("usage")
    data = {
        "Charizard-Mega-Y": usage_row({"drought": 10}, {"charizarditey": 10}, {"heatwave": 10, "protect": 9, "solarbeam": 8, "airslash": 7, "notamove": 5},
                                      {"Modest:2/0/0/32/0/32": 6, "Timid:4/0/0/252/0/252": 4}, {"Venusaur": 5, "Floette-Mega": 2}),
        "Charizard": usage_row({"blaze": 3}, {"sitrusberry": 2, "charizarditey": 1}, {"heatwave": 3, "protect": 3, "airslash": 2, "overheat": 2},
                               {"Timid:2/0/0/32/0/32": 3}, {"Venusaur": 2}),
        "Venusaur": usage_row({"chlorophyll": 7}, {"focussash": 7}, {"sleeppowder": 7, "sludgebomb": 7, "leafstorm": 6, "protect": 7},
                              {"Modest:2/0/0/32/0/32": 7}, {"Charizard-Mega-Y": 5, "Charizard": 2}),
    }
    (folder / "2026-11-gen9championsvgc2026regmc-1760.json").write_text(json.dumps({"data": data}))
    return knowledge.build(universe, folder, [{"id": "r1", **s} for s in sources.parse_log(LOG)])


def test_names_of_megas_and_forms(universe):
    names = knowledge.Names(universe)
    assert names.split("Charizard-Mega-Y") == ("charizard", "charizarditey")
    assert names.split("Garchomp-Mega-Z") == ("garchomp", "garchompitez")
    assert names.split("Floette-Mega") == ("floetteeternal", "floettite")
    assert names.split("Ninetales-Alola") == ("ninetalesalola", "")
    assert names.split("Pikachu-Mega") == (None, "") and names.split("Mewtwo") == (None, "")


def test_a_log_gives_both_sides_and_the_open_sheet():
    a, b = sources.parse_log(LOG)
    assert (a["player"], a["rating"], a["won"], len(a["poke"])) == ("anna", 1500, True, 6)
    assert a["sets"][0] == {"species": "Salamence", "item": "salamencite", "ability": "intimidate",
                            "moves": ["dracometeor", "doubleedge", "hypervoice", "protect"], "nature": "mild"}
    assert (b["player"], b["rating"], b["won"], b["sets"]) == ("bob", 1400, False, None)


def test_tournament_entries_are_sides_with_their_result(universe, tmp_path):
    team = [{"name": n, "item": "Focus Sash", "ability": "Prankster", "attacks": ["Moonblast", "Protect"], "nature": "Timid"}
            for n in ("Whimsicott", "Sneasler", "Heatran", "Garchomp", "Torkoal", "Venusaur")]
    (tmp_path / "index.json").write_text(json.dumps([{"id": "t1", "players": 70, "date": "2026-12-20", "format": "M-D", "name": "Cup"}]))
    (tmp_path / "t1.json").write_text(json.dumps([
        {"player": "ann", "placing": 2, "record": {"wins": 7, "losses": 1}, "decklist": team},
        {"player": "bob", "placing": 40, "record": {"wins": 2, "losses": 4}, "decklist": team[:5]},
        {"player": "cy", "placing": 41, "record": {"wins": 1, "losses": 4}, "decklist": None}]))
    (side,) = sources.read_entries(tmp_path)
    assert side["player"] == "ann" and side["poke"][0] == "Whimsicott" and side["event"] == {"placing": 2, "players": 70, "wins": 7, "losses": 1}
    assert side["sets"][0] == {"species": "Whimsicott", "item": "focussash", "ability": "prankster", "moves": ["moonblast", "protect"], "nature": "timid"}
    assert knowledge.side_weight(side) == 4.0
    weights = [knowledge.event_weight({"placing": p, "players": n, "wins": w, "losses": l})
               for p, n, w, l in ((1, 16, 5, 0), (9, 40, 5, 3), (20, 40, 3, 4), (30, 40, 1, 5), (5, 40, 1, 1))]
    assert weights == [2.5, 1.5, 1.0, 0.7, 3.0]
    assert knowledge.side_weight({"rating": 1700}) == 2.0 and knowledge.side_weight({"rating": None}) == 0.7


def test_only_champions_stat_points_count_as_a_spread(universe):
    assert knowledge.spread_key("Adamant:2/32/0/0/0/32", universe) == "adamant:2/32/0/0/0/32"
    for bad in ("Adamant:4/252/0/0/0/252", "Adamant:2/33/0/0/0/31", "Nice:2/32/0/0/0/32", "Adamant:2/32", "Adamant:0/0/0/0/0/0",
                "Adamant:2/32/0/0/0/20"):
        assert knowledge.spread_key(bad, universe) is None


def test_knowledge_folds_megas_and_keeps_only_what_is_legal(known):
    zard = known["forms"]["charizard"]
    assert set(zard["variants"]) == {"", "charizarditey"}
    mega = zard["variants"]["charizarditey"]
    assert "notamove" not in mega["moves"] and mega["abilities"] == {} and mega["items"] == {}
    assert list(mega["spreads"]) == ["modest:2/0/0/32/0/32"]
    assert zard["variants"][""]["items"] == {"sitrusberry": 2}             # its own stone, unevolved, is not an item choice
    assert zard["mates_usage"] == {"venusaur": 7, "floetteeternal": 2}
    assert len(known["teams"]) == 1 and len(known["sixes"]) == 2
    assert json.loads(next(iter(known["forms"]["heatran"]["library"]))) == ["shucaberry", "flashfire", ["earthpower", "heatwave", "powergem", "protect"], "modest"]
    assert known["forms"]["kingambit"]["mates_replay"]["garchomp"] > 0 and not known["forms"]["kingambit"]["library"]


def test_a_choice_item_takes_no_status_move(universe, known):
    b = build.Builder(universe, known, 1)
    moves = b.unlock("heatran", "choicespecs", ["earthpower", "heatwave", "protect", "willowisp"], {"flashcannon": 2, "protect": 9})
    assert len(moves) == 4 and "flashcannon" in moves and all(b.category(m) != "Status" for m in moves)
    assert b.unlock("heatran", "leftovers", ["protect"], {}) == ["protect"]


def test_every_form_gets_a_legal_team_without_any_data(universe, pool):
    """The rule-made sets: with empty knowledge each of the 289 forms still heads a team the validator accepts."""
    empty = {"forms": {f: {"popularity": 1 / len(universe.species), "usage_n": 0, "replay_n": 0, "variants": {}, "library": {},
                           "mates_usage": {}, "mates_replay": {}} for f in universe.species}, "teams": [], "sixes": []}
    b = build.Builder(universe, empty, 1)
    teams = [b.dress(b.grow(f))[0] for f in sorted(universe.species)]
    replies = pool.validate(teams)
    assert [r["problems"] for r in replies if not r["ok"]] == []
    for team in teams:
        assert all(len(m["moves"]) == min(4, len(universe.species[m["species"]]["moves"])) and sum(m["sp"]) <= universe.sp_total and max(m["sp"]) <= universe.sp_max for m in team["mons"])


def test_a_batch_holds_the_real_team_keeps_the_floor_and_a_second_one_is_all_new(universe, known, pool):
    b = build.Builder(universe, known, 1)
    rows = build.batch(b, pool.validate, 700, 2)
    found = build.marks(rows, universe, 2, pairs=2000)
    assert found["teams"] == 700 and found["forms"] == len(universe.species) and found["min_teams"] >= 2
    assert found["sources"]["replay-sheet"] == 1 and found["sources"]["replay-six"] == 1
    real = next(r for r in rows if r["source"] == "replay-sheet")
    assert {m["species"]: m["item"] for m in real["team"]["mons"]}["salamence"] == "salamencite"
    assert all(r["packed"] and r["weight"] > 0 for r in rows)
    from vespasian.teambuilder.team import merge_key
    sets = {merge_key(r["team"], "stats") for r in rows}
    again = build.batch(build.Builder(universe, known, 2), pool.validate, 650, 2, {r["id"] for r in rows}, {r["six"] for r in rows}, sets)
    assert not {r["id"] for r in again} & {r["id"] for r in rows}
    assert not {r["six"] for r in again} & {r["six"] for r in rows}             # the real team is not made again with new stat points
    assert not [r for r in again if r["source"] == "replay-sheet"]
    assert build.batch(build.Builder(universe, known, 1), pool.validate, 700, 2) == rows       # the same seed, the same batch


def test_marks_name_what_is_wrong(universe, known, pool):
    rows = build.batch(build.Builder(universe, known, 1), pool.validate, 1300, 4)
    good = build.marks(rows, universe, 4, pairs=2000)
    assert good["min_teams"] >= 4 and good["min_sixes"] >= 4
    assert not [p for p in good["problems"] if "floor" in p or "sixes" in p or "twice" in p]
    assert any("floor" in p for p in build.marks(rows, universe, 500, pairs=2000)["problems"])
    assert any("twice" in p for p in build.marks(rows + rows[:1], universe, 4, pairs=2000)["problems"])
    for field, value in (("sp", [0] * 6), ("item", ""), ("ability", ""), ("moves", ["protect"]), ("nature", "")):
        bad = json.loads(json.dumps(rows))
        bad[0]["team"]["mons"][0][field] = value
        assert build.incomplete(bad[0]["team"], universe), field
        assert any("not complete" in p for p in build.marks(bad, universe, 4, pairs=2000)["problems"])
    assert not any(build.incomplete(r["team"], universe) for r in rows)
