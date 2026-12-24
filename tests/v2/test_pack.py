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
SIZES = dict(top=40, coverage=3, mutants=80, legal=60, heldout_share=0.1, seed=1)
SEARCH = se.Settings(survivors=40, children=60, immigrants=10, opponents=8, panel=16, generations=3, niche_keep=3,
                     niche_children=1)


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
    assert made["judge"] == {"spec": "synthetic:1", "weights_sha256": None}


def test_the_split_follows_the_six_and_every_form_is_on_both_sides(made):
    train = Counter(f for t in of(made, "top", "train") for f in t["forms"])
    held = Counter(f for t in made["teams"] if t["split"] == "heldout" for f in t["forms"])
    assert all(train[f] >= 2 and held[f] >= 1 for f in U.ids())
    sixes = {split: {six(t) for t in made["teams"] if t["split"] == split} for split in ("train", "heldout")}
    assert not sixes["train"] & sixes["heldout"]
    assert all(int(s, 16) % 10 == 0 for s in sixes["heldout"])
    back = {s for s in sixes["train"] if int(s, 16) % 10 == 0}
    assert back <= {six(t) for t in of(made, "top")}, "only a top team is moved back"


def test_taking_back_starts_at_the_lowest_hash_and_stops_when_enough():
    forms = U.ids()
    teams = [[m["species"] for m in random_team(U, rng_for(2, "back", i), must_include="s000")["mons"]] for i in range(200)]
    held = sorted((pk.six_of(t) for t in teams if pk.marked(pk.six_of(t), 10)), key=lambda s: int(s, 16))
    marked = [t for t in teams if pk.marked(pk.six_of(t), 10)]
    assert len(held) > 4
    assert pk.taken_back(marked, ["s000"], 10) == set(held[:2])
    one = next(t for t in teams if not pk.marked(pk.six_of(t), 10))
    assert pk.taken_back([*marked, one], ["s000"], 10) == set(held[:1])
    assert pk.taken_back([*marked, one, one], ["s000"], 10) == set()
    assert pk.six_of(teams[0]) == merge_key(random_team(U, rng_for(2, "back", 0), must_include="s000"), "six")
    assert forms[0] == "s000"


def test_the_top_section_holds_the_global_best_and_each_forms_best(run, made):
    rows = se.read_rows(se.folder(run, 3) / "population.jsonl")
    ranked = []
    for d in rows:
        if d["keys"]["stats"] not in {x["keys"]["stats"] for x in ranked}:
            ranked.append(d)
    want = {d["id"] for d in ranked[:40]}
    for f in U.ids():
        want |= {d["id"] for d in [d for d in ranked if f in {m["species"] for m in d["team"]["mons"]}][:3]}
    top = of(made, "top")
    assert {t["id"] for t in top} == want
    assert {t["id"] for t in top if t["niche"] is None} == {d["id"] for d in ranked[:40]}
    assert all(t["niche"] in t["forms"] for t in top if t["niche"])
    assert {t["id"]: t["elo"] for t in top} == {d["id"]: d["elo"] for d in rows if d["id"] in want}


def test_mutants_change_one_pokemon_of_a_train_team(made):
    parents = {t["id"]: json.loads(t["packed"])["mons"] for t in of(made, "top", "train")}
    used = Counter()
    for t in of(made, "mutant"):
        assert sum(m not in parents[t["parent"]] for m in json.loads(t["packed"])["mons"]) == 1
        used[t["parent"]] += 1
    assert max(used.values()) - (min(used.values()) if len(used) == len(parents) else 0) <= 2, "shared out evenly"


def test_weights_by_hand():
    def t(i, elo, forms, split="train", section="top", niche=None):
        return {"id": i, "section": section, "split": split, "elo": elo, "forms": forms, "niche": niche}
    teams = [t("a", 1600, ["x", "y"]), t("b", 1500, ["x", "z"]), t("c", 1300, ["w", "z"], niche="w"),
             t("h", 1200, ["x", "w"], "heldout", niche="w"), t("m", None, ["x"], section="mutant"),
             t("n", None, ["x"], section="mutant")]
    w = pk.weights(teams, 1)
    # half by Elo: a 2/3, b 1/3 of it. Half over the four forms: x and y to a, z to b, w to c
    assert w["a"] == pytest.approx(0.5 * 2 / 3 + 0.25) and w["b"] == pytest.approx(0.5 / 3 + 0.125)
    assert w["c"] == pytest.approx(0.125)
    assert w["h"] == 1, "a split with no global best team goes by form alone"
    assert w["m"] == w["n"] == 0.5
    both = pk.weights(teams, 2)
    assert both["a"] == pytest.approx(1 / 3 + 0.5 * (0.5 + 1) / 4) and both["c"] == pytest.approx(0.5 * (1 + 0.5) / 4)


def test_tiers(made):
    share = Counter()
    for t in of(made, "top", "train"):
        for f in t["forms"]:
            share[f] += t["weight"]
    ordered = sorted(share.values())
    middle = (ordered[19] + ordered[20]) / 2
    assert all((t["tier"] == "rare") == any(share[f] < middle - 1e-9 for f in t["forms"]) for t in made["teams"])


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
    with pytest.raises(ValueError, match="not legal"):
        pk.build(run, U, lambda ts: [{"ok": False, "packed": None, "problems": ["no"]} for _ in ts], **SIZES)


def test_a_search_that_lost_forms_makes_no_pack(tmp_path):
    settings = se.Settings(survivors=6, children=6, immigrants=0, opponents=4, panel=4, generations=3)
    se.search(tmp_path / "r", U, SyntheticMatchups(SyntheticJudge(U, 1)), settings, 1, accept_all, log=lambda _: None)
    with pytest.raises(ValueError, match="--niche-keep"):
        pk.build(tmp_path / "r", U, validate, **SIZES)


def test_the_smallest_niches_are_enough(tmp_path):
    """One kept team and one child for each form: the next best team counts even when it is merged with the first."""
    settings = se.Settings(survivors=6, children=6, immigrants=1, opponents=4, panel=4, generations=3, niche_keep=1,
                           niche_children=1)
    merged = 0
    for seed in range(5):
        run = tmp_path / str(seed)
        se.search(run, U, SyntheticMatchups(SyntheticJudge(U, 1)), settings, seed, accept_all, log=lambda _: None)
        made = pk.build(run, U, validate, top=6, coverage=1, mutants=20, legal=20, heldout_share=0.1, seed=1)
        # so small a pack may have every top team in train, which check refuses; the forms are what counts here
        assert set(problems(made)) <= {"no heldout team in section top"}
        merged += len(of(made, "top")) - len({merge_key(json.loads(t["packed"]), "stats") for t in of(made, "top")})
    assert merged, "or the merged teams were never needed"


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
    form = min(U.ids(), key=lambda f: sum(f in t["forms"] for t in broken["teams"] if t["split"] == "heldout"))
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
    settings = se.Settings(survivors=20, children=20, immigrants=5, opponents=4, panel=8, generations=1, niche_keep=1,
                           niche_children=1)
    se.search(run, u, SyntheticMatchups(SyntheticJudge(u, 1)), settings, 1, nodes.validate, log=lambda _: None)
    argv = ["pack", "--run", str(run), "--out", str(out), "--top", "20", "--coverage", "1", "--mutants", "30", "--legal", "20"]
    assert cli.main(argv) == 0
    said = json.loads(capsys.readouterr().out)
    pack = pk.load(out / "pack.json.gz")
    assert pack["name"] == "small" and said["counts"] == pack["counts"]
    assert said["sha256"] == (out / "pack.json.gz.sha256").read_text().split()[0]
    assert (out / "universe.json").read_bytes() == (run / "universe.json").read_bytes()
    assert PACK["min_train_top"] == 2 and pk.check(pack, u) == [], "check starts its own Node processes when given none"
