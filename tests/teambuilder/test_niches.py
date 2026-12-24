"""Niches: a place in the search for every form (docs/v2-plan.md 1.2 and W3), on the made-up judge."""
from __future__ import annotations

import gzip
import hashlib
import json
import platform
from collections import Counter

import pytest

from tests.teambuilder.test_generate import universe
from vespasian.teambuilder import __main__ as cli
from vespasian.teambuilder import evolve as se
from vespasian.teambuilder import generate
from vespasian.teambuilder.generate import accept_all, random_team
from vespasian.teambuilder.judge import SyntheticJudge
from vespasian.teambuilder.matchups import SyntheticMatchups
from vespasian.teambuilder.mutate import SHARES, mutate, violations
from vespasian.teambuilder.team import canonical, merge_key, team_id
from vespasian.teambuilder.universe import SyntheticUniverse, rng_for

U = SyntheticUniverse(1, n_species=24, n_moves=12, learn=8, n_items=8)
RARE = SyntheticUniverse(1, n_species=60, n_moves=12, learn=8, n_items=8)    # too many forms for 20 survivors to hold
SIZES = dict(survivors=20, children=40, immigrants=5, opponents=8, refresh=4, panel=16, generations=5)

# The files of check C7's small run (seed 1), recorded on the code as it was before niches existed (commit 7735df5):
# the first 16 digits of the sha256 of each file, the matchups unpacked first.
BEFORE = {
    "gen-0000/matchups.jsonl.gz": "f20b89be350d5c2c",
    "gen-0000/population.jsonl": "66e48da24114d42f",
    "gen-0001/matchups.jsonl.gz": "d3dedf8b7482b0d3",
    "gen-0001/population.jsonl": "196f6a0bc2effa4c",
    "gen-0002/matchups.jsonl.gz": "9ef85977da4f6927",
    "gen-0002/population.jsonl": "f4e21e40b0767281",
    "gen-0003/matchups.jsonl.gz": "890058dc3db109d4",
    "gen-0003/population.jsonl": "27b308274e196726",
    "gen-0004/matchups.jsonl.gz": "94c50caf2187f198",
    "gen-0004/population.jsonl": "59c684aaf4ac7668",
    "gen-0005/matchups.jsonl.gz": "4d96b4254890c9be",
    "gen-0005/population.jsonl": "b4696d37dab0d027",
}
# the same files with every Elo cut to 3 decimals: holds on a machine whose last digit differs
BEFORE_ROUNDED = "a0e106dd736952839e893228759dd77a4039305d41c1d1ba9d077b23c6dcf3cb"


def go(folder, u, settings, seed=5, **kw):
    se.search(folder, u, SyntheticMatchups(SyntheticJudge(u, 1)), settings, seed, accept_all, log=lambda _: None, **kw)
    return folder


def population(run, g):
    return se.read_rows(se.folder(run, g) / "population.jsonl")


def survivors(run, g):
    return [d for d in population(run, g) if d["survivor"]]


def holders(rows):
    return Counter(m["species"] for d in rows for m in d["team"]["mons"])


def contents(run):
    """{file: its bytes} of every generation, the matchups unpacked."""
    files = sorted([*run.glob("gen-*/population.jsonl"), *run.glob("gen-*/matchups.jsonl.gz")])
    return {str(f.relative_to(run)): gzip.decompress(f.read_bytes()) if f.suffix == ".gz" else f.read_bytes() for f in files}


@pytest.fixture(scope="module")
def niched(tmp_path_factory):
    return go(tmp_path_factory.mktemp("niches") / "run", RARE, se.Settings(**SIZES, niche_keep=2, niche_children=1))


# ---- off: nothing changes ------------------------------------------------------------------------------------------

def test_with_niches_off_the_files_are_what_they_were():
    from vespasian.teambuilder.verify import c7_run
    got = contents(c7_run(1, True)[2])
    assert list(got) == list(BEFORE)
    rounded = hashlib.sha256()
    for name in sorted(got, key=lambda n: ("matchups" in n, n)):
        if "matchups" in name:
            rounded.update(got[name])
        else:
            for row in map(json.loads, got[name].decode().splitlines()):
                rounded.update(json.dumps({**row, "elo": round(row["elo"], 3)}).encode())
    assert rounded.hexdigest() == BEFORE_ROUNDED
    if (platform.system(), platform.machine()) == ("Linux", "x86_64"):       # where they were recorded
        assert {n: hashlib.sha256(b).hexdigest()[:16] for n, b in got.items()} == BEFORE


def test_a_run_from_before_niches_can_still_be_resumed(tmp_path):
    short = go(tmp_path / "r", U, se.Settings(**{**SIZES, "generations": 1}))
    config = json.loads((short / "config.json").read_text())
    for name in ("niche_keep", "niche_children"):
        assert config["settings"].pop(name) == 0
    (short / "config.json").write_text(json.dumps(config))
    with pytest.raises(ValueError, match="settings.niche_keep"):
        go(short, U, se.Settings(**SIZES, niche_keep=1), resume=True)
    go(short, U, se.Settings(**SIZES), resume=True)
    assert contents(short) == contents(go(tmp_path / "whole", U, se.Settings(**SIZES)))


# ---- on -----------------------------------------------------------------------------------------------------------

def test_every_species_keeps_its_teams_in_every_generation(niched):
    for g in range(6):
        held = holders(survivors(niched, g))
        assert all(held[s] >= 2 for s in RARE.ids()), g
    assert len(survivors(niched, 5)) > SIZES["survivors"]


def test_without_niches_some_species_are_lost(tmp_path):
    run = go(tmp_path / "r", RARE, se.Settings(**SIZES))
    assert set(holders(survivors(run, 5))) < set(RARE.ids()), "or the test above proves nothing"


def test_the_global_top_is_the_same_set_with_and_without_niches(niched):
    for g in range(6):
        rows = [generate.Row(d["team"], d["origin"], None, d["id"]) for d in population(niched, g)]
        elo = [d["elo"] for d in population(niched, g)]
        plain = se.select(rows, elo, "stats", SIZES["survivors"])
        both = se.select(rows, elo, "stats", SIZES["survivors"], RARE.ids(), 2)
        assert both[:len(plain)] == plain
        assert [r.id for r in both] == [d["id"] for d in survivors(niched, g)]


def test_selection_keeps_exactly_the_best_of_every_form():
    teams = [random_team(U, rng_for(1, "select", i)) for i in range(300)]
    rows = [generate.Row(t, {}, None, team_id(t)) for t in teams]
    elo = [rng_for(1, "elo", i).gauss(1500, 100) for i in range(300)]
    kept = {r.id for r in se.select(rows, elo, "stats", 10, U.ids(), 3)}
    ranked = se.select(rows, elo, "stats", len(rows))
    want = {r.id for r in ranked[:10]}
    for form in U.ids():
        want |= {r.id for r in [r for r in ranked if any(m["species"] == form for m in r.team["mons"])][:3]}
    assert kept == want


def test_niche_children_come_from_their_niche(niched):
    for g in range(1, 6):
        new = [d for d in population(niched, g) if d["origin"]["generation"] == g and "niche" in d["origin"]]
        assert Counter(d["origin"]["niche"] for d in new) == {s: 1 for s in RARE.ids()}
        before = {d["id"]: d for d in survivors(niched, g - 1)}
        for d in new:
            form = d["origin"]["niche"]
            assert form in {m["species"] for m in d["team"]["mons"]}
            best = [x for x in before.values() if form in {m["species"] for m in x["team"]["mons"]}][:2]
            assert d["origin"]["parent"] in {x["id"] for x in best}


def test_a_niched_run_repeats_and_resumes(niched, tmp_path):
    settings = se.Settings(**SIZES, niche_keep=2, niche_children=1)
    cut = go(tmp_path / "cut", RARE, se.replace(settings, generations=2))
    assert contents(go(cut, RARE, settings, resume=True)) == contents(niched)


def test_the_first_generation_draws_teams_for_forms_with_too_few(niched):
    first = population(niched, 0)
    extra = [d for d in first if "niche" in d["origin"]]
    assert extra and all(d["origin"]["op"] == "random" for d in extra)
    drawn = holders(d for d in first if "niche" not in d["origin"])
    assert Counter(d["origin"]["niche"] for d in extra) == {s: 2 - drawn[s] for s in RARE.ids() if drawn[s] < 2}


def test_only_the_pool_has_niches(tmp_path):
    data = {**RARE.data, "species": [{**s, "in_default_judge_pool": i < 30} for i, s in enumerate(RARE.data["species"])]}
    u = type(U).__mro__[1](data)
    run = go(tmp_path / "r", u, se.Settings(**{**SIZES, "generations": 2}, pool="judge", niche_keep=2, niche_children=1))
    held = holders(survivors(run, 2))
    assert set(held) == set(u.ids("judge")) and min(held.values()) >= 2


def test_settings_that_mean_nothing_are_refused():
    with pytest.raises(ValueError, match="niche_children"):
        se.Settings(niche_children=1)
    with pytest.raises(ValueError, match="niche_keep"):
        se.Settings(niche_keep=-1)


def test_the_command_line(tmp_path, capsys):
    run = tmp_path / "r"
    argv = ["search", "--judge", "synthetic:1", "--run", str(run), "--survivors", "6", "--children", "6",
            "--immigrants", "2", "--generations", "1"]
    assert cli.main([*argv, "--niche-children", "1"]) == 2 and "niche_children" in capsys.readouterr().err
    assert cli.main([*argv, "--niche-keep", "2", "--niche-children", "1"]) == 0
    s = json.loads((run / "config.json").read_text())["settings"]
    assert (s["niche_keep"], s["niche_children"]) == (2, 1)
    held = holders(survivors(run, 1))
    assert len(held) == 295 and min(held.values()) >= 2


# ---- the lock and the must-have species ---------------------------------------------------------------------------

V = universe(20)            # Mega Stones, and two forms of one base species (s002 and s003)
DONORS = [random_team(V, rng_for(9, "donor", i)) for i in range(50)]


def test_a_locked_child_always_holds_the_locked_species():
    ops = Counter()
    for i in range(1000):
        rng = rng_for(3, "lock", i)
        lock = rng.choice(V.ids())
        parent = random_team(V, rng, must_include=lock)
        child, how = mutate(parent, V, rng, DONORS, lock=lock)
        ops[how["op"]] += 1
        assert lock in {m["species"] for m in child["mons"]}
        assert violations(parent, child, how, DONORS) == []
        assert len({V.species[m["species"]]["base"] for m in child["mons"]}) == 6
        assert len({m["item"] for m in child["mons"]}) == 6
    assert set(ops) == set(SHARES)


@pytest.mark.parametrize("op", ["species", "import"])
def test_the_operators_that_swap_a_pokemon_never_swap_the_locked_one(op):
    """s003 is locked and s002, of the same base, is on every donor: the import may not take its place."""
    donors = [random_team(V, rng_for(9, "clash", i), must_include="s002") for i in range(20)]
    for i in range(1000):
        parent = random_team(V, rng_for(4, "p", i), must_include="s003")
        child, _ = mutate(parent, V, rng_for(4, op, i), donors, op=op, lock="s003")
        assert "s003" in {m["species"] for m in child["mons"]}


def test_without_a_lock_the_draws_are_the_same():
    for i in range(300):
        parent = random_team(V, rng_for(7, "parent", i))
        assert mutate(parent, V, rng_for(8, "x", i), DONORS) == mutate(parent, V, rng_for(8, "x", i), DONORS, lock=None)


def test_a_lock_on_a_species_the_team_does_not_hold_is_refused():
    team = random_team(V, rng_for(7, "parent", 0))
    absent = next(s for s in V.ids() if s not in {m["species"] for m in team["mons"]})
    with pytest.raises(ValueError, match=absent):
        mutate(team, V, rng_for(8, "x", 0), DONORS, lock=absent)


def test_must_include():
    seen = Counter()
    for i in range(300):
        team = random_team(V, rng_for(5, "m", i), must_include="s002")
        species = [m["species"] for m in team["mons"]]
        assert "s002" in species and "s003" not in species and len(set(species)) == 6 and team == canonical(team)
        seen.update(species)
    assert len(seen) == 19, "every other species can stand beside it"
    assert random_team(V, rng_for(5, "m", 1)) == random_team(V, rng_for(5, "m", 1), must_include=None)
    with pytest.raises(ValueError, match="nosuch"):
        random_team(V, rng_for(5, "m", 1), must_include="nosuch")


def test_fill_each_redraws_for_the_same_want():
    bad = set()

    def validate(teams):
        return [{"ok": merge_key(t, "six") not in bad, "problems": [], "packed": None} for t in teams]

    def draw(want, attempt):
        return random_team(V, rng_for(6, want, attempt), must_include=want), {"want": want}

    wants = ["s001", "s001", "s005", "s002"]
    calls = Counter()

    def counting(want, attempt):
        calls[want, attempt] += 1
        return draw(want, attempt)

    bad.add(merge_key(draw("s005", 0)[0], "six"))
    rows, redrawn = generate.fill_each(wants, counting, validate, set())
    assert [r.origin["want"] for r in rows] == wants
    assert redrawn == {"invalid": 1, "repeated": 0} and max(calls.values()) == 1, "each want has its own attempts"
    assert len({r.id for r in rows}) == 4
    fixed = random_team(V, rng_for(1, "t", 0))
    with pytest.raises(RuntimeError, match="s001"):
        generate.fill_each(["s001", "s001"], lambda w, k: (fixed, {}), accept_all, set())
