"""A pack from a file of teams that nobody rated (docs/decisions.md, 2026-12-27): `teambuilder pack --teams`, and the settings,
the stamp, the odds and the real render that take it. The rules on a made-up universe, then the commands on the real one."""
from __future__ import annotations

import copy
import json
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from tests.v2 import packs
from tests.v2.test_pack import U, of, read, six, validate
from vespasian import models
from vespasian.models.__main__ import main as models_main
from vespasian.odds.__main__ import main as odds_main
from vespasian.teambuilder import __main__ as cli
from vespasian.teambuilder import pack as pk
from vespasian.teambuilder import universe as un
from vespasian.teambuilder.generate import random_team
from vespasian.teambuilder.nodeproc import NodePool
from vespasian.teambuilder.team import canonical
from vespasian.teambuilder.universe import rng_for

SIZES = dict(mutants=80, legal=60, heldout_share=0.1, seed=1, test=True)
REAL = {"mutants": 300, "legal": 300, "heldout_share": 0.1, "form_cap": 0.5}


def lines(packed, weights=None) -> str:
    return "".join(json.dumps({"packed": p, "weight": (weights or {}).get(k, 1 + k % 7), "source": "made up"}) + "\n"
                   for k, p in enumerate(packed))


def some(universe, n: int) -> list[dict]:
    forms = universe.ids()
    return [random_team(universe, rng_for(3, "import", k), must_include=forms[k % len(forms)]) for k in range(n)]


@pytest.fixture(scope="module")
def file(tmp_path_factory):
    f = tmp_path_factory.mktemp("import") / "teams.jsonl"
    f.write_text(lines([json.dumps(canonical(t)) for t in some(U, 200)], {0: 1000}))
    return f


def build(file, **more):
    return pk.build_import(file, U, read, validate, **{**SIZES, **more})


@pytest.fixture(scope="module")
def made(file):
    return build(file)


# ---- the rules -----------------------------------------------------------------------------------------------------

def test_an_imported_pack_keeps_every_rule(made, file):
    assert pk.check(made, U, read) == []
    assert pk.build_import(file, U, read, validate, **SIZES) == made, "the same file gives the same pack"
    assert made["judge"] == {"name": None, "spec": "import", "weights_sha256": None, "inputs": None, "stand_in": False}
    b = made["builder"]
    assert (b["origin"], b["teams_sha256"], b["teams"], b["skipped"]) == ("import", pk.sha256_of(file), 200, 0)
    assert all(set(t) == pk.KEYS and t["elo"] is None and t["niche"] is None for t in made["teams"])
    for section, split in pk.GROUPS:
        assert sum(t["weight"] for t in of(made, section, split)) == pytest.approx(1)
    assert not {six(t) for t in made["teams"] if t["split"] == "train"} & {six(t) for t in made["teams"] if t["split"] == "heldout"}
    train, held = (Counter(f for t in of(made, "top", x) for f in t["forms"]) for x in ("train", "heldout"))
    assert all(train[f] >= 2 and held[f] >= 1 for f in U.ids())
    assert all(g["elo"] is None for g in pk.summary(made)) and pk.games(made)["top_form"] and pk.nearest(made)["sets"]


def test_a_team_is_drawn_as_often_as_the_file_says_up_to_the_caps(made):
    given, train = made["builder"]["given"], of(made, "top", "train")
    heavy = max(given, key=given.get)
    top = next(t for t in of(made, "top") if t["id"] == heavy)
    limit = {"train": 0.02, "heldout": 0.04}[top["split"]]
    limit = max(limit, 2 / len({six(t) for t in of(made, "top", top["split"])}))
    assert top["weight"] == pytest.approx(limit), "the file gives it more than half; the cap of one six holds it"
    rest = [t for t in train if t["id"] != heavy]
    assert len({round(t["weight"] / given[t["id"]], 9) for t in rest}) == 1, "the others keep their proportions"
    changed = copy.deepcopy(made)
    changed["builder"]["given"][rest[0]["id"]] *= 2
    assert any("weight" in p for p in pk.check(changed, U, read))


def test_check_names_what_is_wrong_with_an_imported_pack(made):
    for change, words in ((lambda p: of(p, "top")[0].update(elo=1500.0), "nobody rated"),
                          (lambda p: p["builder"].pop("given"), "how the pack was made"),
                          (lambda p: p["builder"]["given"].popitem(), "builder.given"),
                          (lambda p: of(p, "top", "heldout")[0].update(split="train"), "the rule says heldout")):
        bad = copy.deepcopy(made)
        change(bad)
        assert any(words in p for p in pk.check(bad, U, read)), words


def test_bad_lines_are_refused_by_number_or_left_out(tmp_path, file, made):
    good = file.read_text().splitlines()
    clash = json.loads(json.loads(good[1])["packed"])
    clash["mons"][0]["item"] = clash["mons"][1]["item"]
    bad = [good[0], json.dumps({"packed": json.dumps(clash), "weight": 1}), "{", json.dumps({"packed": "x"}),
           json.dumps({**json.loads(good[2]), "weight": 0}), json.dumps({"weight": 1}), json.dumps({**json.loads(good[2]), "weight": True})]
    f = tmp_path / "bad.jsonl"
    f.write_text("\n".join([*good, *bad]) + "\n\n")
    with pytest.raises(ValueError) as e:
        build(f)
    text = str(e.value)
    assert "7 of the 207 teams" in text and "line 201: the same team as line 1" in text and "line 202: Item Clause" in text
    assert "line 203: it is not JSON" in text and "and 2 more" in text and "line 206" not in text
    got = build(f, skip_invalid=True)
    assert got["builder"]["skipped"] == 7 and got["teams"] == made["teams"]
    f.write_text("\n".join(good[:3]))
    with pytest.raises(ValueError, match="forms are in fewer than 2 teams"):
        build(f)


def test_a_form_whose_teams_all_have_one_six_is_named(tmp_path, file):
    """Such a six cannot be held out: its form would have no train team left."""
    form, others = U.ids()[0], [json.loads(x) for x in file.read_text().splitlines()]
    others = [x for x in others if form not in {m["species"] for m in json.loads(x["packed"])["mons"]}]
    one = random_team(U, rng_for(4, "one"), must_include=form)
    same = []
    for item in [i for i in U.items if i not in {m["item"] for m in one["mons"]}] + [one["mons"][0]["item"]]:
        t = copy.deepcopy(one)
        t["mons"][0]["item"] = item
        same.append({"packed": json.dumps(canonical(t)), "weight": 1})
    f = tmp_path / "one.jsonl"
    f.write_text("".join(json.dumps(x) + "\n" for x in others + same))
    with pytest.raises(ValueError, match=f"1 forms have no team to hold out for the self-test: {form}[.]"):
        build(f, test=False)


def test_text_that_is_no_packed_team_never_reaches_showdown():
    one = "||choicescarf|intimidate|fakeout,flareblitz|Jolly|2,32,0,0,0,32||||50|"
    asked = []

    def showdown(texts):
        asked.extend(texts)
        return [{"ok": True}] * len(texts)
    got = pk.packed_reader(showdown)([one, "hello", "", f"{one}]{one}", "||a|b|c|d||||||", f"{one}]"])
    assert [g["ok"] for g in got] == [True, False, False, True, False, False] and asked == [one, f"{one}]{one}"]


# ---- the settings --------------------------------------------------------------------------------------------------

def test_the_two_forms_of_the_builder_block():
    s = models.load(packs.V2)
    assert models.is_import(s["builder"]) and s["benchmark"]["opponent_weights_sha256"], "V1 stays the opponent"
    for key, value in (("origin", "search"), ("teams_sha256", "x"), ("seed", -1), ("judge", "md-v1")):
        with pytest.raises(models.SettingsError, match=f"^builder.{key}: "):
            models.check({**s, "builder": {**s["builder"], key: value}})
    with pytest.raises(models.SettingsError, match="^builder.pack.top: unknown"):
        models.check({**s, "builder": {**s["builder"], "pack": {**s["builder"]["pack"], "top": 5}}})
    models.check(packs.judged_v2())


# ---- the commands, on the real legal list --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def real(tmp_path_factory):
    """teams.jsonl of 578 random legal teams, the settings beside it, and the pack and odds the commands made of them. The pack
    is a test pack, because 578 teams are too few for a real one; its mark is taken off, for what comes after it."""
    d = tmp_path_factory.mktemp("real")
    universe = un.load(un.build(d / "u.json"))
    teams = some(universe, 2 * len(universe.ids()))
    with NodePool() as pool:
        packed = [x["packed"] for x in pool.validate(teams) if x["ok"]]
    (d / "teams.jsonl").write_text(lines(packed))
    out = d / "pack"
    s = models.load(packs.V2)
    s["pool"]["universe"], s["teams"]["pack"] = str(out / "universe.json"), str(out / "pack.json.gz")
    s["odds"].update(buckets=str(out / "buckets.json.gz"), sets=str(out / "sets.json.gz"))
    s["builder"]["pack"] = REAL
    s["builder"]["teams_sha256"] = None            # the repository's settings are stamped; this pack is another one
    (d / "s.json").write_text(models.dumps(s))
    argv = ["pack", "--settings", str(d / "s.json"), "--teams", str(d / "teams.jsonl"), "--out", str(out)]
    assert cli.main(argv) == 1 and not out.exists(), "too few teams for a real pack"
    assert cli.main([*argv, "--test"]) == 0
    pack = pk.load(out / "pack.json.gz")
    pack["builder"]["pack"]["test"] = False
    pk.write(pack, out)
    assert odds_main(["build", "--pack", str(out / "pack.json.gz"), "--out", str(out), "--settings", str(d / "s.json")]) == 0
    return d


def test_the_odds_of_an_imported_pack_have_no_problems(real, capsys):
    p = real / "pack"
    assert odds_main(["check", "--pack", str(p / "pack.json.gz"), "--dir", str(p)]) == 0
    assert "no problems" in capsys.readouterr().out
    assert odds_main(["report", "--dir", str(p), "--stats", str(models.ROOT / "data/stats-table.json.gz"), "--out", str(p / "r.md")]) == 0


def test_stamp_fills_the_files_hash_and_a_real_render_takes_it(real, tmp_path, capsys):
    f = tmp_path / "md-v2.json"
    f.write_text((real / "s.json").read_text())
    before = models.load(f)
    assert models_main(["stamp", str(f)]) == 0, capsys.readouterr().err
    s = models.load(f)
    assert s["builder"] == {**before["builder"], "teams_sha256": pk.sha256_of(real / "teams.jsonl")}
    assert all(models._get(s, f"{k}_sha256") for k in models._files(s)) and s["benchmark"] == before["benchmark"]
    assert models_main(["check", str(f)]) == 0 and "ready to launch" in capsys.readouterr().out
    cfg = models.render(s, run_seed=1, k_updates=1)
    assert cfg["pool"]["species"] == 289 and cfg["dev"] is False
    for key, value in (("teams_sha256", "0" * 64), ("seed", 2), ("pack.legal", 1), ("pack.mutants", 1), ("pack.form_cap", 0.4)):
        t = copy.deepcopy(s)
        models._put(t["builder"], key, value)
        with pytest.raises(models.SettingsError, match=f"^builder.{key}: "):
            models.check_files(t)
    with pytest.raises(models.SettingsError, match="^builder.origin: "):        # a search was asked for
        models.check_files({**s, "builder": copy.deepcopy(packs.SEARCH)})
    assert models_main(["stamp", str(f), "--judge", "none.pt"]) == 2 and "imported" in capsys.readouterr().err


def test_a_test_pack_or_a_judged_one_is_refused(real):
    s = models.load(real / "s.json")
    pack = pk.load(real / "pack" / "pack.json.gz")
    block = {**s["builder"], "teams_sha256": pack["builder"]["teams_sha256"]}
    assert models.pack_differences(block, pack) == []
    pack["builder"]["pack"]["test"] = True
    assert "test pack" in models.pack_differences(block, pack)[0][1]
    assert models.pack_differences(block, packs.made_for(packs.SEARCH))[0][0] == "builder.origin"


def test_training_draws_teams_from_it(real):
    """The engine's own reader, for training seeds (bit 31 clear) and self-test seeds (set)."""
    s = models.stamped(models.load(real / "s.json"))
    s["teams"]["mix"] = {"top": 0.5, "mutant": 0.3, "legal": 0.2}      # some of each, whatever md-v2 draws
    f = real / "stamped.json"
    f.write_text(models.dumps(s))
    code = ("const p = require('./engine/src/teamgen/pack.js'); const s = p.sourceFrom(process.argv[1], process.argv[2]);"
            "const out = []; for (let i = 0; i < 200; i++) out.push(p.metaOf(p.teamFromPack(i % 2 ? i + 2 ** 31 : i, s)));"
            "console.log(JSON.stringify(out));")
    p = subprocess.run(["node", "-e", code, models.team_source(s), str(f)], cwd=models.ROOT, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    got = json.loads(p.stdout)
    assert {m["split"] for m in got[::2]} == {"train"} and {m["split"] for m in got[1::2]} == {"heldout"}
    assert {m["section"] for m in got[::2]} == {"top", "mutant", "legal"} and all(m["tier"] in ("rare", "common") for m in got)


def test_the_pack_command_refuses_what_does_not_go_together(real, tmp_path, capsys):
    judged = tmp_path / "judged.json"
    judged.write_text(models.dumps(packs.judged_v2()))
    teams, out = str(real / "teams.jsonl"), str(tmp_path / "out")
    for argv, words in ((["--teams", teams, "--settings", str(judged)], "not a file of teams"),
                        (["--run", str(tmp_path), "--settings", str(real / "s.json")], "no search"),
                        (["--teams", teams, "--top", "5"], "--top and --coverage"),
                        (["--run", str(tmp_path), "--skip-invalid"], "--skip-invalid is for --teams")):
        if "--run" in argv and "--settings" in argv:
            (tmp_path / "universe.json").write_bytes(Path(real / "u.json").read_bytes())
        assert cli.main(["pack", *argv, "--out", out]) == 2
        assert words in capsys.readouterr().err
    f = tmp_path / "bad.jsonl"
    text = (real / "teams.jsonl").read_text()
    f.write_text(text + text.splitlines()[0] + "\n" + json.dumps({"packed": "nonsense", "weight": 1}) + "\n")
    argv = ["pack", "--teams", str(f), "--out", out, "--test", "--mutants", "300", "--legal", "300"]
    assert cli.main(argv) == 2
    err = capsys.readouterr().err
    assert "2 of the" in err and "the same team as line 1" in err and "not a packed team" in err
    assert cli.main([*argv, "--skip-invalid"]) == 0
    assert '"skipped": 2' in capsys.readouterr().out
