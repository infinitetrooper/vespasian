"""The team pack (docs/v2-plan.md 2.2 and W3): the rules on a made-up universe, and the committed tiny pack on the real
one (that part needs Node and the pinned Showdown, no add-on)."""
from __future__ import annotations

import copy
import gzip
import hashlib
import importlib.util
import json
from collections import Counter
from pathlib import Path

import pytest

from vespasian.teambuilder import __main__ as cli
from vespasian.teambuilder import evolve as se
from vespasian.teambuilder import pack as pk
from vespasian.teambuilder.generate import accept_all, random_team
from vespasian.teambuilder.judge import SyntheticJudge
from vespasian.teambuilder.matchups import SyntheticMatchups
from vespasian.teambuilder.nodeproc import NodePool
from vespasian.teambuilder.team import canonical, merge_key, team_id
from vespasian.teambuilder.thresholds import PACK
from vespasian.teambuilder.universe import SyntheticUniverse, load, rng_for

TINY = Path(__file__).parent / "fixtures" / "tiny-pack"
U = SyntheticUniverse(1, n_species=40, n_moves=12, learn=8, n_items=8)
SIZES = dict(top=40, coverage=4, mutants=80, legal=60, heldout_share=0.1, seed=1, test=True)
SEARCH = se.Settings(survivors=40, children=60, immigrants=10, opponents=8, panel=16, generations=3, niche_keep=4,
                     niche_children=6, niche_screen=2, niche_pass=2, six_keep=2)


# ---- a made-up validator: a team is packed as its own JSON ---------------------------------------------------------

def validate(teams):
    return [{"ok": True, "packed": json.dumps(canonical(t)), "problems": []} for t in teams]


def read(packed):
    out = []
    for text in packed:
        team = json.loads(text)
        ok = len({m["item"] for m in team["mons"]}) == 6
        out.append({"ok": ok, "packed": text if ok else None, "problems": [] if ok else ["Item Clause"], "team": team})
    return out


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    folder = tmp_path_factory.mktemp("pack") / "run"
    se.search(folder, U, SyntheticMatchups(SyntheticJudge(U, 1)), SEARCH, 1, accept_all, log=lambda _: None)
    return folder


@pytest.fixture(scope="module")
def made(run):
    return pk.build(run, U, validate, **SIZES, name="made-up")


@pytest.fixture
def broken(made):
    return copy.deepcopy(made)


def of(pack, section, split=None):
    return [t for t in pack["teams"] if t["section"] == section and split in (None, t["split"])]


def six(t):
    return merge_key({"mons": json.loads(t["packed"])["mons"]}, "six")


def set_team(t, team):
    """Another team in the place of t, with its id, packed form and forms in step."""
    t |= {"id": team_id(team), "packed": json.dumps(canonical(team)), "forms": [m["species"] for m in canonical(team)["mons"]]}


def problems(pack):
    return pk.check(pack, U, read)


# ---- what build makes ----------------------------------------------------------------------------------------------

def test_a_built_pack_has_no_problems(made):
    assert problems(made) == []
    assert made["format"] == "vespasian-team-pack/1" and made["name"] == "made-up"
    assert set(made) == {"format", "name", "format_id", "showdown_commit", "universe_sha256", "judge", "builder", "counts", "teams"}
    assert all(set(t) == pk.KEYS for t in made["teams"])
    assert made["counts"]["mutant"] == {"train": 80} and sum(made["counts"]["legal"].values()) >= 60
    assert made["judge"] == {"name": None, "spec": "synthetic:1", "weights_sha256": None, "inputs": None, "stand_in": True}


def test_the_split_follows_the_six_and_every_form_is_on_both_sides(made):
    train = Counter(f for t in of(made, "top", "train") for f in t["forms"])
    held = Counter(f for t in of(made, "top", "heldout") for f in t["forms"])
    assert all(train[f] >= 2 for f in U.ids())
    assert len(held) >= 0.9 * len(U.ids()), "a form goes without only when its teams are too few to give one up"
    sixes = {split: {six(t) for t in made["teams"] if t["split"] == split} for split in ("train", "heldout")}
    assert not sixes["train"] & sixes["heldout"]
    tops = {six(t) for t in of(made, "top")}
    assert all((int(s, 16) % 10 == 0) == (s in sixes["heldout"]) for s in sixes["train"] | sixes["heldout"] if s not in tops)
    best = {six(t) for t in of(made, "top") if t["niche"] is None}
    assert len(best) >= 20 and len(best & sixes["heldout"]) >= len(best) // 10, "strong teams are held out too"


def tops_of(teams):
    """[(forms, elo)] as teams of section top"""
    return [{"id": f"{k:016x}", "section": "top", "forms": f, "elo": e} for k, (f, e) in enumerate(teams)]


def test_held_out_sixes_leave_every_form_its_train_teams():
    forms = U.ids()
    a, b, c = forms[:6], forms[5:11], forms[11:17]
    # one team each: nothing can go. Three teams each: one six of the three
    assert pk.held_sixes(tops_of([(a, 1500), (b, 1400), (c, 1300)]), forms, 10, 1, 0, 8) == set()
    many = tops_of([(forms[k:k + 6], 1500 - k) for k in range(12)] * 3)
    held = pk.held_sixes(many, forms, 10, 0, 0, 8)
    left = Counter(f for t in many if pk.six_of(t["forms"]) not in held for f in t["forms"])
    assert held and all(left[f] >= 2 for f in {f for t in many for f in t["forms"]})


def test_of_the_best_sixes_one_in_ten_is_held_out_at_every_strength():
    forms = U.ids()
    teams = tops_of([([m["species"] for m in random_team(U, rng_for(2, "six", i))["mons"]], 2000 - i) for i in range(400)])
    held = pk.held_sixes(teams, (), 10, 200, 0, 8)
    order = [pk.six_of(t["forms"]) for t in teams[:200]]
    assert [sum(s in held for s in order[k:k + 10]) for k in range(0, 200, 10)] == [1] * 20
    more = pk.held_sixes(teams, forms, 10, 200, 0, 8)
    assert held <= more and pk.held_sixes(teams[::-1], forms, 10, 200, 0, 8) == more, "the order of the file does not matter"
    kept = pk.kept_teams(teams, 8)
    assert all(any(pk.six_of(t["forms"]) in more for t in kept[f]) for f in forms), "each form has one of its own teams there"
    # and they are as strong as the teams they are taken from
    side = {x: [t["elo"] for t in teams if any(t in mine for mine in kept.values()) and (pk.six_of(t["forms"]) in more) == x] for x in (True, False)}
    assert abs(sum(side[True]) / len(side[True]) - sum(side[False]) / len(side[False])) < 40


def test_the_held_out_six_is_the_one_least_like_the_train_teams():
    """Ten sixes of about one strength: nine share five forms with each other, one is on its own."""
    forms = U.ids()
    alike = [([*forms[:5], forms[10 + k]], 2000 - k) for k in range(9)]
    alone = (forms[30:36], 1995.5)
    # below the best: enough train teams for every form that may be held out, none of them near
    rest = [([f, *forms[20:25]], 1000 - k) for k, f in enumerate((*forms[10:19], *forms[30:36])) for _ in range(2)]
    teams = tops_of([x for t in (*alike, alone) for x in (t, t, t)] + rest)
    held = pk.held_sixes(teams, (), 10, 30, 0, 8)
    assert held == {pk.six_of(alone[0])}
    # forms alike, and the sets decide: one team plays its five common Pokemon with sets of its own
    teams = tops_of([x for t in alike for x in (t, t, t)] + rest)
    sets = {t["id"]: [f"{f} {'its own' if k // 3 == 4 else 'as all'}" for f in t["forms"]] for k, t in enumerate(teams)}
    assert pk.held_sixes(teams, (), 9, 27, 0, 8, sets) == {pk.six_of(teams[12]["forms"])}


def test_a_mutant_does_not_come_nearer_to_a_held_out_team_than_its_parent(made):
    def sets(t):
        return {pk.set_key(m) for m in json.loads(t["packed"])["mons"]}
    held = [sets(t) for t in of(made, "top", "heldout")]
    near = {t["id"]: max(len(sets(t) & h) for h in held) for t in made["teams"] if t["split"] == "train"}
    assert all(near[t["id"]] <= max(4, near[t["parent"]]) for t in of(made, "mutant"))


def test_the_nearest_train_team_is_counted(made):
    got = pk.nearest(made)
    train = [t for t in made["teams"] if t["split"] == "train"]
    want = {"sets": Counter(), "forms": Counter()}
    for t in of(made, "top", "heldout"):
        want["forms"][str(max(len(set(t["forms"]) & set(x["forms"])) for x in train))] += t["weight"]
        want["sets"][str(max(len(set(t["packed"].split("]")) & set(x["packed"].split("]"))) for x in train))] += t["weight"]
    assert got == {k: pytest.approx(dict(v), abs=1e-4) for k, v in want.items()}
    assert sum(got["forms"].values()) == pytest.approx(1, abs=1e-3) and "6" not in got["forms"], "no six is on both sides"


def test_a_real_pack_whose_held_out_teams_are_copies_is_refused(made):
    """The review's pack: 37% of the held-out teams were a train team with one Pokemon changed."""
    near = copy.deepcopy(made)
    near["builder"]["pack"]["test"] = False
    source = of(near, "top", "train")[0]["packed"].split("]")
    for t in of(near, "top", "heldout"):
        t["packed"] = "]".join([*source[:-1], t["packed"].split("]")[-1] + t["id"]])
    got = [p for p in pk.floors(near, len(U.ids())) if "five of their six sets" in p]
    # packed as JSON here, so the text falls apart at every "]": what matters is that all but one part is the same
    assert got and got[0].startswith("top heldout: ")


def test_one_form_does_not_fill_the_pack(run):
    """The cap is a setting; the pack says it, and check holds the weights against it."""
    share = {}
    for cap in (0.5, 0.2, 1.0):
        pack = pk.build(run, U, validate, **SIZES, form_cap=cap)
        assert pack["builder"]["pack"]["form_cap"] == cap and problems(pack) == []
        share[cap] = {(x["section"], x["split"]): x["top_form"] for x in pk.summary(pack)}["top", "train"]
        top = {t["id"]: t["elo"] for t in of(pack, "top")}
        assert top == {t["id"]: t["elo"] for t in of(pk.build(run, U, validate, **SIZES), "top")}, "the ranking is not touched"
    assert share[0.2] == pytest.approx(0.2, abs=1e-4) and 0.2 < share[0.5] <= share[1.0] and share[0.5] <= 0.5
    pack["builder"]["pack"]["form_cap"] = 0.2
    assert any("weight" in p and "the rule says" in p for p in problems(pack))
    for bad in (0, 1.1, -1):
        with pytest.raises(ValueError, match="form_cap"):
            pk.build(run, U, validate, **SIZES, form_cap=bad)


def test_what_two_teams_of_a_game_share():
    """By hand: teams a and b share five forms, c none. Drawn as 0.7 x (0.5, 0.3, 0.2) and 0.3 x c again as a mutant."""
    def t(i, w, forms, section="top", split="train"):
        return {"id": i, "section": section, "split": split, "weight": w, "forms": forms}
    a, b, c = list("abcdef"), list("abcdeg"), list("uvwxyz")
    pack = {"teams": [t("a", 0.5, a), t("b", 0.3, b), t("c", 0.2, c), t("m", 1.0, c, "mutant"), t("h", 1.0, a, split="heldout")]}
    got = pk.games(pack, {"top": 0.7, "mutant": 0.3, "legal": 0.0})
    ab, c = 0.7 * 0.8, 0.7 * 0.2 + 0.3
    assert got["same_4"] == pytest.approx(ab ** 2 + c ** 2, abs=1e-4)
    assert got["top_form"] == pytest.approx(ab, abs=1e-4) and got["over_30"] == 5 + 1 + 6 and got["under_1"] == 0
    assert got["slots"] == pytest.approx((5 * ab + c) / 6, abs=1e-4)


def test_a_real_pack_with_one_core_everywhere_is_refused(made):
    """Six Pokemon in most teams (the review: 53% to 89% of all draws) pass every older floor on teams, sixes and forms."""
    real = copy.deepcopy(made)
    real["builder"]["pack"]["test"] = False
    core = U.ids()[:5]
    for t in real["teams"]:
        if t["split"] == "train" and t["section"] != "legal" and int(t["id"], 16) % 10:
            t["forms"] = [*core, next(f for f in t["forms"] if f not in core)]
    got = pk.floors(real, len(U.ids()))
    assert any(p.startswith("top train: one form is in ") for p in got) and any("four or more forms in common" in p for p in got)
    got = pk.floors({**real, "builder": made["builder"]}, len(U.ids()))
    assert not any("is allowed" in p for p in got), "a test pack is only a stand-in"


def test_the_top_section_holds_only_what_the_search_kept(run, made):
    rows = se.read_rows(se.folder(run, 3) / "population.jsonl")
    kept = {d["id"]: d for d in rows if d["survivor"]}
    top = of(made, "top")
    assert {t["id"] for t in top} == set(kept) and len(kept) < len(rows)
    assert {t["id"]: t["elo"] for t in top} == {i: d["elo"] for i, d in kept.items()}
    best = [t for t in top if t["niche"] is None]
    assert len(best) == 40 and max(Counter(map(six, best)).values()) <= 2
    assert all(t["niche"] in t["forms"] for t in top if t["niche"])
    fewer = pk.build(run, U, validate, **{**SIZES, "coverage": 2})
    assert {t["id"] for t in of(fewer, "top")} < set(kept) and problems(fewer) == []


def test_mutants_change_one_pokemon_of_a_train_team(made):
    parents = {t["id"]: json.loads(t["packed"])["mons"] for t in of(made, "top", "train")}
    for t in of(made, "mutant"):
        assert sum(m not in parents[t["parent"]] for m in json.loads(t["packed"])["mons"]) == 1


def test_a_team_has_mutants_as_often_as_it_is_drawn(run):
    many = pk.build(run, U, validate, **{**SIZES, "mutants": 6000})
    used = Counter(t["parent"] for t in of(many, "mutant"))
    for t in of(many, "top", "train"):
        p = t["weight"]
        # a mutant that lands on a held-out six is drawn again, so not exactly
        assert abs(used[t["id"]] / 6000 - p) < 5 * (p * (1 - p) / 6000) ** 0.5 + 0.15 * p, t["id"]


def test_weights_by_hand(monkeypatch):
    monkeypatch.setattr(pk, "PACK", {**pk.PACK, "six_cap": {"train": 1.0, "heldout": 1.0}})
    def t(i, elo, forms, split="train", section="top", niche=None):
        return {"id": i, "section": section, "split": split, "elo": elo, "forms": forms, "niche": niche}
    teams = [t("a", 1600, ["x", "y"]), t("b", 1500, ["x", "z"]), t("c", 1300, ["w", "z"], niche="w"),
             t("h", 1200, ["x", "w"], "heldout", niche="w"), t("m", None, ["x"], section="mutant"),
             t("n", None, ["x"], section="mutant")]
    w = pk.weights(teams, 1, 1.0)
    # half by Elo: a 2/3, b 1/3 of it. Half over the four forms: x and y to a, z to b, w to c
    assert w["a"] == pytest.approx(0.5 * 2 / 3 + 0.25) and w["b"] == pytest.approx(0.5 / 3 + 0.125)
    assert w["c"] == pytest.approx(0.125)
    assert w["h"] == 1, "a split with no global best team goes by form alone"
    assert w["m"] == w["n"] == 0.5
    both = pk.weights(teams, 2, 1.0)
    assert both["a"] == pytest.approx(1 / 3 + 0.5 * (0.5 + 1) / 4) and both["c"] == pytest.approx(0.5 * (1 + 0.5) / 4)


def test_no_six_has_more_than_its_cap():
    six = {i: i[0] for i in ("a1", "a2", "b1", "c1", "d1")}
    mass = {"a1": 0.4, "a2": 0.2, "b1": 0.2, "c1": 0.1, "d1": 0.1}
    got = pk.capped(mass, six, 0.5)
    assert got["a1"] == pytest.approx(0.5 * 2 / 3) and got["a2"] == pytest.approx(0.5 / 3)       # as before inside the six
    assert (got["b1"], got["c1"]) == (pytest.approx(0.25), pytest.approx(0.125)) and sum(got.values()) == pytest.approx(1)
    # with four sixes a cap of 0.3 cannot hold less than twice an even share, 0.5
    assert pk.capped(mass, six, 0.3) == got
    wide = {f"{k}": 0.5 if k == 0 else 0.3 if k == 1 else 0.2 / 98 for k in range(100)}
    got = pk.capped(wide, {i: i for i in wide}, 0.02)
    assert max(got.values()) == pytest.approx(0.02) and sum(got.values()) == pytest.approx(1)
    assert pk.capped({}, {}, 0.02) == {}
    # one six has everything: the others get what is cut in even parts (this was a division by zero)
    assert pk.capped({"a": 1.0, "b": 0.0, "c": 0.0}, {i: i for i in "abc"}, 0.1) == pytest.approx({"a": 2 / 3, "b": 1 / 6, "c": 1 / 6})
    assert pk.capped({"a": 1.0}, {"a": "a"}, 0.1) == {"a": 1.0}


def test_no_form_has_more_than_its_cap():
    six = {i: i for i in "abcd"}
    forms = {"a": ["x", "y"], "b": ["x"], "c": ["y"], "d": ["z"]}
    mass = {"a": 0.4, "b": 0.4, "c": 0.1, "d": 0.1}
    got = pk.capped(mass, six, 1.0, forms, 0.5)
    assert got == pytest.approx({"a": 0.25, "b": 0.25, "c": 0.25, "d": 0.25}), "x is cut from 0.8 to 0.5, inside in proportion"
    got = pk.capped(mass, six, 1.0, forms, 0.4)
    held = Counter()
    for i, m in got.items():
        for f in forms[i]:
            held[f] += m
    assert max(held.values()) <= 0.4 + 1e-6 and sum(got.values()) == pytest.approx(1)
    every = {i: ["x"] for i in "abcd"}
    assert pk.capped(mass, six, 1.0, every, 0.5) == pytest.approx(mass), "nothing can take what is cut"


def test_the_summary_counts_what_the_weights_are_worth(made):
    lines = {(x["section"], x["split"]): x for x in pk.summary(made)}
    assert list(lines) == list(pk.GROUPS)
    top = of(made, "top", "train")
    got = lines["top", "train"]
    assert got["teams"] == len(top) and got["forms"] == len(U.ids())
    assert got["effective"] == pytest.approx(1 / sum(t["weight"] ** 2 for t in top), abs=0.06)
    assert got["elo"] == pytest.approx(sum(t["weight"] * t["elo"] for t in top), abs=0.06)
    assert lines["mutant", "train"]["effective"] == 80 and lines["mutant", "train"]["elo"] is None


def test_a_narrow_pack_is_refused(made, monkeypatch):
    """The same pack without the test mark is far too small for training, and check names every reason."""
    real = copy.deepcopy(made)
    real["builder"]["pack"]["test"] = False
    got = problems(real)
    for group in ("top train", "top heldout", "mutant train", "legal train", "legal heldout"):
        assert any(p.startswith(f"{group}: ") and "effective" in p for p in got), group
    assert all("effective" in p or "forms, at least" in p or "mean Elo" in p or "is allowed" in p for p in got), "nothing else is wrong with it"
    far = copy.deepcopy(made)
    for t in of(far, "top", "heldout"):
        t["elo"] -= 500
    far["builder"]["pack"]["test"] = False
    assert any("mean Elo" in p for p in pk.floors(far, len(U.ids())))
    # many teams of one six: the count of effective teams alone would not see it (the review's pack: 1,669 teams, 7.8 sixes)
    same = copy.deepcopy(made)
    top = of(same, "top", "train")
    for t in top:
        t["forms"] = top[0]["forms"]
    got = pk.floors(same, len(U.ids()))
    assert any("top train" in p and "effective sixes" in p for p in got) and not any("effective teams" in p for p in got)
    # a test pack has floors too
    one = copy.deepcopy(made)
    for t in of(one, "top", "train"):
        t["weight"] = float(t is of(one, "top", "train")[0])
    assert any("top train" in p and "effective" in p for p in pk.floors(one, len(U.ids())))


def test_tiers(made):
    share = Counter()
    for t in of(made, "top", "train"):
        for f in t["forms"]:
            share[f] += t["weight"]
    ordered = sorted(share.values())
    middle = (ordered[19] + ordered[20]) / 2
    assert all((t["tier"] == "rare") == any(share[f] <= middle + 1e-9 for f in t["forms"]) for t in made["teams"])


def test_forms_that_tie_at_the_lowest_share_are_rare():
    """In a full-size pack more than half of the forms are held by their own niche alone and tie at the lowest share."""
    teams = [{"id": "best", "section": "top", "split": "train", "weight": 0.6, "forms": ["a", "b"]},
             *({"id": f"niche-{f}", "section": "top", "split": "train", "weight": 0.1, "forms": ["a", f]} for f in "cdef"),
             {"id": "random", "section": "legal", "split": "train", "weight": 1.0, "forms": ["b", "f"]}]
    assert pk.tiers(teams, "abcdef") == {"best": "common", "random": "rare", **{f"niche-{f}": "rare" for f in "cdef"}}


def test_the_pack_is_byte_identical_on_a_second_build(run, made, tmp_path):
    again = pk.build(run, U, validate, **SIZES, name="made-up")
    a, b = pk.write(made, tmp_path / "a"), pk.write(again, tmp_path / "b")
    assert a.read_bytes() == b.read_bytes()
    assert a.read_bytes()[4:8] == bytes(4), "no time in the gzip header"
    other = pk.build(run, U, validate, **{**SIZES, "seed": 2}, name="made-up")
    assert problems(other) == [] and pk.to_bytes(other) != a.read_bytes()


def test_the_software_and_the_commit_of_the_run_do_not_change_the_pack(run, made, tmp_path):
    import shutil
    moved = tmp_path / "moved"
    shutil.copytree(run, moved)
    config = json.loads((moved / "config.json").read_text())
    config |= {"git_commit": "f" * 40, "software": {"python": "9.9", "torch": "9.9"}}
    (moved / "config.json").write_text(json.dumps(config))
    assert pk.build(moved, U, validate, **SIZES, name="made-up") == made


def test_write_and_load(run, made, tmp_path):
    file = pk.write(made, tmp_path / "p", run / "universe.json")
    assert file.name == "pack.json.gz" and pk.load(file) == json.loads(json.dumps(made))
    digest, name = (tmp_path / "p" / "pack.json.gz.sha256").read_text().split()
    assert digest == hashlib.sha256(file.read_bytes()).hexdigest() and name == "pack.json.gz"
    assert (tmp_path / "p" / "universe.json").read_bytes() == (run / "universe.json").read_bytes()
    file.write_bytes(pk.to_bytes({**made, "name": "other"}))
    with pytest.raises(ValueError, match="sha256"):
        pk.load(file)
    (tmp_path / "p" / "pack.json.gz.sha256").unlink()
    with pytest.raises(ValueError, match="missing"):
        pk.load(file)


def test_a_judge_file_does_not_bring_a_home_folder_into_the_pack():
    assert pk.short_spec("runs/final/versions/V37.pt") == "runs/final/versions/V37.pt"
    assert pk.short_spec(str(pk.ROOT / "runs/x/V1.pt")) == "runs/x/V1.pt"
    assert pk.short_spec("/somewhere/else/V1.pt") == "V1.pt"


# ---- what build refuses --------------------------------------------------------------------------------------------

def test_build_refuses_what_it_cannot_do_right(run, tmp_path):
    with pytest.raises(ValueError, match="no finished generation"):
        pk.build(tmp_path, U, validate, **SIZES)
    with pytest.raises(ValueError, match="another legal list"):
        pk.build(run, SyntheticUniverse(2, 40, 12, 8, 8), validate, **SIZES)
    for share in (0, 0.3, 1, -0.1):
        with pytest.raises(ValueError, match="heldout_share"):
            pk.build(run, U, validate, **{**SIZES, "heldout_share": share})
    with pytest.raises(ValueError, match="coverage 5 is above the search's niche_keep 4"):
        pk.build(run, U, validate, **{**SIZES, "coverage": 5})
    with pytest.raises(ValueError, match="top 41 is above the search's survivors 40"):
        pk.build(run, U, validate, **{**SIZES, "top": 41})
    with pytest.raises(ValueError, match="not legal"):
        pk.build(run, U, lambda ts: [{"ok": False, "packed": None, "problems": ["no"]} for _ in ts], **SIZES)


def test_a_search_that_kept_too_few_teams_of_a_form_makes_no_pack(tmp_path):
    settings = se.Settings(survivors=6, children=6, immigrants=0, opponents=4, panel=4, generations=3, niche_keep=1)
    se.search(tmp_path / "r", U, SyntheticMatchups(SyntheticJudge(U, 1)), settings, 1, accept_all, log=lambda _: None)
    with pytest.raises(ValueError, match="--niche-keep"):
        pk.build(tmp_path / "r", U, validate, **{**SIZES, "top": 6, "coverage": 1})


# ---- check finds each planted fault --------------------------------------------------------------------------------

def test_check_an_invalid_team(broken):
    t = of(broken, "legal", "train")[0]
    team = json.loads(t["packed"])
    team["mons"][0]["item"] = team["mons"][1]["item"]
    set_team(t, team)
    assert any("the validator refuses it: Item Clause" in p for p in problems(broken))


def test_check_a_held_out_six_in_train(broken):
    t, held = of(broken, "legal", "train")[0], of(broken, "legal", "heldout")[0]
    team = json.loads(held["packed"])
    team["mons"][0]["nature"] = next(n for n in U.natures if n != team["mons"][0]["nature"])
    set_team(t, team)
    got = problems(broken)
    assert any("both held out and in train" in p for p in got) and any("the rule says heldout" in p for p in got)


def test_check_a_team_in_the_wrong_split(broken):
    of(broken, "top", "train")[0]["split"] = "heldout"
    assert any("the rule says train" in p for p in problems(broken))


def test_check_weights_that_do_not_sum_to_1(broken):
    of(broken, "mutant")[0]["weight"] *= 1.5
    assert any("the weights of mutant train sum to" in p for p in problems(broken))


def test_check_weights_that_sum_to_1_but_are_not_the_rule(broken):
    a, b = of(broken, "top", "train")[:2]
    a["weight"], b["weight"] = a["weight"] + b["weight"] / 2, b["weight"] / 2
    assert [p for p in problems(broken) if "weight" in p and "the rule says" in p]


def test_check_a_form_with_no_train_team(broken):
    form = min(U.ids(), key=lambda f: sum(f in t["forms"] for t in of(broken, "top", "train")))
    gone = {t["id"] for t in of(broken, "top", "train") if form in t["forms"]}
    broken["teams"] = [t for t in broken["teams"] if t["id"] not in gone and t["parent"] not in gone]
    assert f"{form} is in 0 train teams of section top, not 2" in problems(broken)


def test_check_a_form_with_no_held_out_team(broken):
    form = min(U.ids(), key=lambda f: sum(f in t["forms"] for t in of(broken, "top", "heldout")) or 99)
    broken["teams"] = [t for t in broken["teams"] if t["split"] == "train" or form not in t["forms"]]
    assert f"{form} is in no held-out team" in problems(broken)


def test_check_a_mutant_of_a_held_out_team(broken):
    t, parent = of(broken, "mutant")[0], of(broken, "top", "heldout")[0]
    t["parent"] = parent["id"]
    assert any(f"its parent {parent['id']} is not a train team of section top" in p for p in problems(broken))


def test_check_a_mutant_with_two_changes(broken):
    t = of(broken, "mutant")[0]
    t["parent"] = next(x["id"] for x in of(broken, "top", "train") if not set(x["forms"]) & set(t["forms"]))
    assert any("is not one mutation of its parent" in p for p in problems(broken))


@pytest.mark.parametrize("change, text", [
    (lambda p: p["counts"]["top"].update(train=1), "counts are"),
    (lambda p: p.update(universe_sha256="0"), "universe_sha256"),
    (lambda p: p.update(showdown_commit="0"), "showdown_commit"),
    (lambda p: p.update(format="x/1"), "format is"),
    (lambda p: p["teams"].append(p["teams"][0]), "in the pack twice"),
    (lambda p: p["teams"][0].update(id="0" * 16), "its id should be"),
    (lambda p: p["teams"][0].update(forms=p["teams"][0]["forms"][::-1]), "forms are not"),
    (lambda p: p["teams"][0].pop("tier"), "its fields are"),
    (lambda p: p["teams"][0].update(section="other"), "has no split"),
    (lambda p: p["teams"][0].update(forms=["nosuch"] * 6), "six forms of the legal list"),
    (lambda p: p["teams"][0].update(elo=None), "elo is for section top"),
    (lambda p: p["teams"][-1].update(elo=1500.0), "elo is for section top"),
    (lambda p: p["teams"][-1].update(parent=p["teams"][0]["id"]), "only a mutant has a parent"),
    (lambda p: p["teams"][0].update(tier={"rare": "common", "common": "rare"}[p["teams"][0]["tier"]]), "tier"),
    (lambda p: p["teams"][0].update(niche=p["teams"][0]["forms"][0]), "niche"),
    (lambda p: p.update(teams=[t for t in p["teams"] if t["section"] != "mutant"]), "no train team in section mutant"),
    (lambda p: p["builder"]["pack"].update(heldout_share=0.3), "heldout_share"),
])
def test_check_everything_else(broken, change, text):
    change(broken)
    assert any(text in p for p in problems(broken))


# ---- the committed tiny pack, on the real legal list ---------------------------------------------------------------

@pytest.fixture(scope="module")
def nodes():
    with NodePool(2) as pool:
        yield pool


@pytest.fixture(scope="module")
def tiny():
    return pk.load(TINY / "pack.json.gz")


def test_the_tiny_pack_is_a_real_pack(tiny, nodes):
    u = load(TINY / "universe.json")
    assert len(u.ids()) == 289 and u.sha256 == tiny["universe_sha256"]
    assert pk.check(tiny, u, nodes.import_texts) == []
    assert {f for t in tiny["teams"] for f in t["forms"]} == set(u.ids())
    n = tiny["counts"]
    assert n["mutant"]["train"] == 60 and sum(n["top"].values()) >= 60 and sum(n["legal"].values()) >= 40
    assert tiny["judge"]["stand_in"] is True and tiny["builder"]["pack"]["test"] is True, "no real run may take it"
    assert sum(t["niche"] is None for t in tiny["teams"] if t["section"] == "top") == 60
    assert sum(f.stat().st_size for f in TINY.iterdir() if f.is_file()) < 500_000


def test_showdowns_own_validator_catches_a_planted_team(tiny, nodes):
    bad = copy.deepcopy(tiny)
    t = next(t for t in bad["teams"] if t["section"] == "legal" and t["split"] == "train")
    item = [mon.split("|")[2] for mon in t["packed"].split("]")]
    t["packed"] = t["packed"].replace(f"|{item[0]}|", f"|{item[1]}|", 1)
    got = pk.check(bad, load(TINY / "universe.json"), nodes.import_texts)
    assert any(f"legal team {t['id']}: the validator refuses it" in p for p in got)


def test_the_script_makes_the_committed_tiny_pack(tiny, tmp_path):
    spec = importlib.util.spec_from_file_location("make_tiny_pack", TINY / "make.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    file = script.make(tmp_path / "tiny-pack")
    assert (tmp_path / "tiny-pack" / "universe.json").read_bytes() == (TINY / "universe.json").read_bytes()
    # the content, not the gzip bytes: another zlib may pack the same text differently
    assert gzip.decompress(file.read_bytes()) == gzip.decompress((TINY / "pack.json.gz").read_bytes())


def test_the_command(tmp_path, capsys):
    """A made-up run is refused: its teams are not Showdown teams. (The search of a real run needs a model.)"""
    run = tmp_path / "r"
    assert cli.main(["search", "--judge", "synthetic:1", "--run", str(run), "--survivors", "6", "--children", "6",
                     "--immigrants", "2", "--generations", "1", "--niche-keep", "2"]) == 0
    assert cli.main(["pack", "--run", str(run), "--out", str(tmp_path / "p")]) == 2
    assert "not today's legal list" in capsys.readouterr().err and not (tmp_path / "p").exists()


def test_the_command_writes_a_checked_pack(tmp_path, capsys, nodes):
    u = load(TINY / "universe.json")
    run, out = tmp_path / "r", tmp_path / "small"
    settings = se.Settings(survivors=20, children=20, immigrants=5, opponents=4, panel=8, generations=1, niche_keep=3,
                           niche_children=1)
    se.search(run, u, SyntheticMatchups(SyntheticJudge(u, 1)), settings, 1, nodes.validate, log=lambda _: None)
    argv = ["pack", "--run", str(run), "--out", str(out), "--mutants", "30", "--legal", "50"]
    assert cli.main(argv) == 1 and "effective" in capsys.readouterr().err and not out.exists(), "too narrow for a real pack"
    assert cli.main([*argv, "--test"]) == 0
    *groups, drawn, near, said = map(json.loads, capsys.readouterr().out.splitlines())
    pack = pk.load(out / "pack.json.gz")
    assert drawn == {"training_games": pk.games(pack)} and near == {"heldout_top_nearest_train_team": pk.nearest(pack)}
    assert groups == pk.summary(pack) and len(groups) == 5
    asked = pack["builder"]["pack"]
    assert (asked["top"], asked["coverage"], asked["heldout_share"], asked["seed"]) == (20, 3, 0.1, 1), "what the search kept"
    assert asked["form_cap"] == pk.FORM_CAP == 0.5
    assert pack["name"] == "small" and said["counts"] == pack["counts"]
    assert said["sha256"] == (out / "pack.json.gz.sha256").read_text().split()[0]
    assert (out / "universe.json").read_bytes() == (run / "universe.json").read_bytes()
    assert PACK["min_train_top"] == 2 and pk.check(pack, u) == [], "check starts its own Node processes when given none"
