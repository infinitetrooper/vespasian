"""Spread odds and set odds from a team pack (docs/v2-plan.md 2.3 and W5). Needs Node, the pinned Showdown and, for the
two calculator tests, the calculator add-on in verify mode."""
from __future__ import annotations

import bisect
import copy
import gzip
import hashlib
import itertools
import json
import math
import random
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from vespasian import odds
from vespasian.calc import buckets as bk
from vespasian.odds import __main__ as cli
from vespasian.odds import report, sets, spreads
from vespasian.teambuilder import pack as pk
from vespasian.teambuilder import universe as uni

ROOT = Path(__file__).resolve().parents[2]
TINY = Path(__file__).parent / "fixtures" / "tiny-pack"
# The plan asks for 50,000 draws. The 30th form is then drawn about 1,900 times, and its share of a bucket is off by 0.02
# by chance alone now and then (seen: 0.025, with no bias: chi squared per bucket 1.000). More draws, the same 0.02.
DRAWS = 200_000
PACK = TINY / "pack.json.gz"
MIX = {"top": 0.7, "mutant": 0.2, "legal": 0.1}
SHARES = {"own": 0.7, "species": 0.2, "unusual": 0.1}
STATS = ("hp", "atk", "def", "spa", "spd", "spe")


def node(source: str, data=None):
    env = {**__import__("os").environ, "OMP_NUM_THREADS": "1"}
    p = subprocess.run(["node", "-e", source], cwd=ROOT, input=json.dumps(data), capture_output=True, text=True, env=env)
    assert p.returncode == 0, p.stderr[-3000:]
    return json.loads(p.stdout.splitlines()[-1])


def own_spreads(pack, sections=("top", "mutant"), mix=MIX):
    """{form: Counter(spread: mass)} of the train teams, read here on its own, not by the code under test."""
    out = defaultdict(Counter)
    for t in pack["teams"]:
        if t["split"] == "train" and t["section"] in sections:
            for form, text in zip(t["forms"], t["packed"].split("]"), strict=True):
                f = text.split("|")
                sp = "/".join(x or "0" for x in f[6].split(","))
                out[form][f"{f[5]}:{sp}"] += mix[t["section"]] * t["weight"]
    return out


@pytest.fixture(scope="module")
def universe():
    return uni.load(TINY / "universe.json", "all")


@pytest.fixture(scope="module")
def pack():
    return pk.load(PACK)


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    out = tmp_path_factory.mktemp("odds")
    odds.build(PACK, out)
    return out


@pytest.fixture(scope="module")
def table(made):
    return json.loads(gzip.decompress((made / "buckets.json.gz").read_bytes()))


@pytest.fixture(scope="module")
def known(made):
    return json.loads(gzip.decompress((made / "sets.json.gz").read_bytes()))


def write_pack(pack, out):
    """A made-up pack with its hash file and the legal list beside it."""
    return pk.write(pack, out, TINY / "universe.json")


# ---- the spread odds -----------------------------------------------------------------------------------------------

def test_every_form_has_a_row_of_its_own_spreads(table, pack, universe):
    sha = hashlib.sha256(PACK.read_bytes()).hexdigest()
    assert table["stats_table_sha256"] == f"pack:{sha}"
    names = {s["name"]: i for i, s in universe.species.items()}
    assert table["pool"] == sorted(names) and sorted(table["rows"]) == sorted(names) and len(names) == 289
    own = own_spreads(pack)
    for name, row in table["rows"].items():
        members = [m for b in row for m in b["members"]]
        assert len(members) == len(set(members)), name
        assert len(row) <= 20 and len(row) >= min(10, len(members)), name
        assert abs(math.fsum(b["weight"] for b in row) - 1) < 1e-6, name
        assert all(b["rep"] in b["members"] and b["members"] == sorted(b["members"]) for b in row), name
        added = table["method"]["topped_up"].get(name, [])
        mine = own[names[name]]
        assert set(members) == set(mine) | set(added) and not set(mine) & set(added), name
        assert bool(added) == (len(mine) < 10), name
        share = spreads.GENERIC_SHARE if added else 0.0
        total = math.fsum(mine.values())
        for b in row:
            want = math.fsum((1 - share) * mine[m] / total if m in mine else share / len(added) for m in b["members"])
            assert abs(b["weight"] - want) < 1e-12, name


def test_generic_spreads_are_full_legal_and_fit_the_attacker(table):
    for name, added in table["method"]["topped_up"].items():
        assert 1 <= len(added) <= 8, name
        for text in added:
            nature, sp = bk.parse(text)
            assert sum(sp) == 66 and max(sp) == 32 and sorted(sp)[-2:] == [32, 32], (name, text)
            up, down = bk.NATURES[nature]
            assert up and sp[STATS.index(up)] == 32 and sp[STATS.index(down)] == 0, (name, text)


def test_generic_spreads_use_the_stat_that_the_mega_or_battle_form_attacks_with():
    d = spreads.dex(TINY / "universe.json")
    best = {k: v["attack"] for k, v in d["species"].items()}
    assert best["tyranitar"] == ["atk"] and best["gengar"] == ["spa"]
    assert best["charizard"] == ["atk", "spa"], "Mega X attacks (130/130), the base and Mega Y are special"
    assert best["azumarill"] == ["atk"], "Huge Power: 50 Attack counts as 100, over 60 Special Attack"
    assert best["medicham"] == ["atk"], "Pure Power, base and Mega"
    assert best["palafin"] == ["atk"] and best["aegislash"] == ["atk", "spa"], "the form it takes in battle"
    assert best["mawile"] == ["atk"] and best["absol"] == ["atk"]
    both = spreads.generic(["atk", "spa"])
    assert both == ["Adamant:2/32/0/0/0/32", "Jolly:2/32/0/0/0/32", "Adamant:32/32/0/0/2/0",
                    "Modest:2/0/0/32/0/32", "Timid:2/0/0/32/0/32", "Modest:32/0/0/32/2/0",
                    "Bold:32/0/32/0/2/0", "Calm:32/0/2/0/32/0"]
    assert spreads.generic(["atk"]) == [*both[:3], "Impish:32/0/32/0/2/0", "Careful:32/0/2/0/32/0"]
    assert spreads.generic(["spa"]) == [*both[3:6], *both[6:]]


def test_a_form_with_enough_spreads_is_not_topped_up_and_one_below_is():
    def row(n):
        return spreads.with_generic({f"Hardy:{i}/0/0/0/0/0": 1.0 for i in range(n)}, ["atk"])
    full, added = row(10)
    assert added == [] and len(full) == 10
    nine, added = row(9)
    assert len(added) == 5 and math.isclose(sum(nine[t] for t in added) / sum(nine.values()), spreads.GENERIC_SHARE)
    # a generic spread that the teams already use keeps its own weight and is not added again
    got, added = spreads.with_generic({"Adamant:2/32/0/0/0/32": 3.0}, ["atk"])
    assert got["Adamant:2/32/0/0/0/32"] == 3.0 and len(added) == 4


FORMS = r"""
const {Dex} = require('pokemon-showdown');
const D = Dex.mod('champions'), odds = require('./engine/src/calc/odds');
const input = JSON.parse(require('fs').readFileSync(0));
const t = odds.loadTable(input.table);
const calc = odds.attach(require('./engine/src/calc/binding').load({mode: 'verify'}), t);
require('./engine/src/calc/factdata').attach(calc, t);
const rows = {}, megas = [], cosmetic = {}, bad = [];
for (const n of input.names) rows[n] = odds.rowOf(D.species.get(n).id, t);
const all = [];
for (const sp of D.species.all()) all.push(sp, ...(sp.cosmeticFormes || []).map(c => D.species.get(c)));
for (const sp of all) {
	if (!sp.exists || sp.isNonstandard) continue;
	if (sp.isMega) megas.push([sp.name, [sp.battleOnly].flat(), odds.rowOf(sp.id, t)]);
	if (sp.isCosmeticForme) cosmetic[sp.name] = [sp.baseSpecies, odds.rowOf(sp.id, t)];
}
// the stats of every bucket member for the row's own form, its Megas and its forms in battle, against Showdown's
const {Battle} = require('pokemon-showdown');
const b = new Battle({formatid: require('./engine/src/config').FORMAT_ID});
const STATS = ['hp', 'atk', 'def', 'spa', 'spd', 'spe'], ivs = {hp: 31, atk: 31, def: 31, spa: 31, spd: 31, spe: 31};
let compared = 0;
// a cosmetic form that the calculator's data (calc/data/dex.json) lacks: it has a row, but the calculator refuses the name
const pinned = require('./calc/data/dex.json').species, unknown = [];
for (const sp of all) {
	if (!sp.exists || sp.isNonstandard) continue;
	const row = odds.rowOf(sp.id, t) || (typeof sp.battleOnly === 'string' ? odds.rowOf(sp.battleOnly, t) : null);
	if (!row) continue;
	if (!pinned[sp.id]) { unknown.push(sp.name); continue; }
	const got = odds.memberStats(calc, row, sp.id);
	t.rows[row].forEach((bucket, i) => {
		bucket.members.forEach((text, j) => {
			const [nature, v] = text.split(':');
			const evs = Object.fromEntries(v.split('/').map((x, k) => [STATS[k], Number(x)]));
			const st = b.spreadModify(sp.baseStats, {nature, evs, ivs, level: 50});
			if (sp.maxHP) st.hp = sp.maxHP;
			const want = STATS.map(s => st[s]);
			compared++;
			if (JSON.stringify(got[i].members[j]) !== JSON.stringify(want) && bad.length < 5) bad.push([sp.name, text, got[i].members[j], want]);
			if (text === bucket.rep && JSON.stringify(got[i].rep) !== JSON.stringify(want) && bad.length < 5) bad.push([sp.name, 'rep', text]);
		});
	});
}
console.log(JSON.stringify({rows, megas, cosmetic, bad, compared, unknown}));
"""


def test_the_calculator_reads_the_table_and_every_form_finds_its_row(made, table, universe):
    aliases = universe.data["aliases"]
    names = [s["name"] for s in universe.species.values()] + list(aliases)
    got = node(FORMS, {"table": str(made / "buckets.json.gz"), "names": names})
    for s in universe.species.values():
        assert got["rows"][s["name"]] == s["name"]
    for a, listed in aliases.items():
        # Showdown's White form goes to the row of its base species, which has the same types and base stats
        want = "Squawkabilly" if a == "squawkabillywhite" else universe.species[listed]["name"]
        assert got["rows"][a] == want
    # every Mega of the pinned dex: listed base form, and that is the form that evolves into it
    assert len(got["megas"]) == 88      # 85 stones; Tatsugiri has three Megas for one, Meowstic two
    for mega, base, row in got["megas"]:
        assert table["megas"][mega] == row and row in base, mega
    assert sorted(table["megas"]) == sorted(m for m, _, _ in got["megas"])
    assert table["megas"]["Tatsugiri-Curly-Mega"] == "Tatsugiri"
    assert table["megas"]["Tatsugiri-Droopy-Mega"] == "Tatsugiri-Droopy"
    assert table["megas"]["Tatsugiri-Stretchy-Mega"] == "Tatsugiri-Stretchy"
    assert table["megas"]["Meowstic-F-Mega"] == "Meowstic-F" and table["megas"]["Meowstic-M-Mega"] == "Meowstic"
    assert table["megas"]["Greninja-Mega"] == "Greninja", "Greninja-Bond holds the same stone"
    assert table["megas"]["Floette-Mega"] == "Floette-Eternal"
    listed = {s["name"] for s in universe.species.values()}
    cosmetic = {n: r for n, (base, r) in got["cosmetic"].items() if base in listed}
    assert cosmetic and all(cosmetic.values()), [n for n, r in cosmetic.items() if not r]
    assert got["bad"] == [] and got["compared"] > 3000
    # Known and not the table's doing: these names must be turned into their listed form (`aliases` of the set odds)
    # before the calculator sees them. No pack team has one; only a person's team on Showdown can.
    assert sorted(got["unknown"]) == sorted(
        ["Alcremie-Salted-Cream", *(f"Florges-{c}" for c in ("Blue", "Orange", "White", "Yellow")),
         *(f"Furfrou-{c}" for c in ("Dandy", "Debutante", "Diamond", "Heart", "Kabuki", "La Reine", "Matron", "Pharaoh", "Star"))])
    known = odds.load(made / "sets.json.gz")["aliases"]
    assert all(odds.ident(n) in known for n in got["unknown"])


# ---- the set odds --------------------------------------------------------------------------------------------------

def by_weight(xs):
    return sorted(xs, key=lambda x: (-x[1], x[0]))


def test_set_odds_are_probabilities_of_legal_options(known, universe):
    assert known["format"] == "vespasian-set-odds/2" and known["smoothing"] == 10.0
    assert known["pack_sha256"] == hashlib.sha256(PACK.read_bytes()).hexdigest()
    assert sorted(known["species"]) == universe.ids()
    for i, s in known["species"].items():
        legal = universe.species[i]
        assert s["total"] > 0
        for key, options in (("items", set(universe.items) | set(legal["stones"])), ("abilities", set(legal["abilities"])),
                             ("moves", set(legal["moves"]))):
            assert s[key] and s[key] == by_weight(s[key]) and {x for x, _ in s[key]} <= options, (i, key)
            assert all(0 < p <= 1 for _, p in s[key]), (i, key)
            if len(options) <= (4 if key == "moves" else 1):       # one ability, or Ditto's one move
                assert {x: 1 for x in options} == dict(s[key]), (i, key)
            else:
                assert all(p < 1 for _, p in s[key]), (i, key)
        assert (len(legal["abilities"]) == 1) == (s["abilities"][0][1] == 1)
        assert 1 <= len(s["sets"]) <= 64 and 0 < s["outside"] < 1 and s["random"] >= 0
        assert math.isclose(math.fsum(x["w"] for x in s["sets"]) + s["outside"], 1, rel_tol=1e-12)
        assert math.fsum(p for _, p in s["moves"]) <= 4 + 1e-9 and math.fsum(p for _, p in s["items"]) <= 1 + 1e-9
        assert s["sets"] == sorted(s["sets"], key=lambda x: (-x["w"], x["item"], x["ability"], x["moves"]))
        for x in s["sets"]:
            assert set(x) == {"item", "ability", "moves", "w"} and x["moves"] == sorted(x["moves"]) and x["w"] > 0
            assert x["item"] in dict(s["items"]) and x["ability"] in dict(s["abilities"]) and set(x["moves"]) <= {m for m, _ in s["moves"]}


def test_set_odds_follow_the_formula(known, pack, universe):
    """Recomputed here from the packed text: the mass of a set is its team's draw chance, one team counting 1 on average.
    10 made-up teams and the random legal teams hold unknown sets, which may be of any legal option."""
    teams = [t for t in pack["teams"] if t["split"] == "train" and t["section"] in ("top", "mutant")]
    scale = len(teams) / math.fsum(MIX[t["section"]] * t["weight"] for t in teams)
    ident = lambda s: "".join(c for c in s.lower() if c.isascii() and c.isalnum())     # noqa: E731
    total, whole, rand = Counter(), defaultdict(Counter), Counter()
    seen = {k: defaultdict(Counter) for k in ("items", "abilities", "moves")}
    for t in pack["teams"]:
        if t["split"] == "train" and t["section"] == "legal":
            rand.update({form: scale * MIX["legal"] * t["weight"] for form in t["forms"]})
    for t in teams:
        w = scale * MIX[t["section"]] * t["weight"]
        for form, text in zip(t["forms"], t["packed"].split("]"), strict=True):
            f = text.split("|")
            moves = sorted(map(ident, f[4].split(",")))
            total[form] += w
            seen["items"][form][ident(f[2])] += w
            seen["abilities"][form][ident(f[3])] += w
            for m in moves:
                seen["moves"][form][m] += w
            whole[form][ident(f[2]), ident(f[3]), tuple(moves)] += w
    assert math.isclose(sum(total.values()), 6 * len(teams)) and sum(rand.values()) > 0
    for i, s in known["species"].items():
        legal = universe.species[i]
        n = {"items": len(universe.items) + len(legal["stones"]), "abilities": len(legal["abilities"]), "moves": len(legal["moves"])}
        assert math.isclose(s["total"], total[i], rel_tol=1e-9) and math.isclose(s["random"], rand[i], rel_tol=1e-9, abs_tol=1e-12)
        unknown = 10 + rand[i]
        for kind, share in (("items", 1), ("abilities", 1), ("moves", 4)):
            if n[kind] <= share:
                assert dict(s[kind]) == dict.fromkeys(legal[kind], 1.0)
                continue
            assert {k: pytest.approx((v + unknown * share / n[kind]) / (total[i] + unknown), rel=1e-9)
                    for k, v in seen[kind][i].items()} == dict(s[kind]), (i, kind)
        want = sorted(whole[i].values(), reverse=True)[:64]
        assert [x["w"] for x in s["sets"]] == [pytest.approx(v / (total[i] + unknown), rel=1e-9) for v in want]


def test_only_the_heaviest_sets_are_kept_and_the_others_count_as_not_listed(universe):
    legal = universe.species["garchomp"]
    items = sorted(universe.items)[:70]
    found = [odds.Set("garchomp", item, legal["abilities"][0], tuple(legal["moves"][:4]), "", 1.0 + k / 100)
             for k, item in enumerate(items)]
    s = sets.build(found, universe, {"aliases": {}}, "0", MIX, 5.0, {"garchomp": 3.0})["species"]["garchomp"]
    mean = 1.0 + 69 / 200
    assert len(s["sets"]) == 64 and s["sets"][0]["item"] == items[-1] and len(s["items"]) == 70
    assert math.isclose(s["random"], 3 / mean) and math.isclose(s["total"], 70)
    lost = sum(x.mass for x in found[:6]) / mean
    assert math.isclose(s["outside"], (lost + 5 + 3 / mean) / (75 + 3 / mean))


def test_two_masses_that_give_one_number_are_written_in_the_order_the_check_wants(universe):
    """Masses that differ in their last digit alone can come out equal after the division (found with the capped weights)."""
    legal = universe.species["garchomp"]
    items = sorted(universe.items)[:12]
    for step in range(1, 60):
        mass, found = step / 7, []
        for item in items:                               # by name, each a hair heavier than the one before
            found.append(odds.Set("garchomp", item, legal["abilities"][0], tuple(legal["moves"][:4]), "", mass))
            mass = math.nextafter(mass, 9)
        s = sets.build(found, universe, {"aliases": {}}, "0", MIX, 5.0, {})["species"]["garchomp"]
        assert s["items"] == sorted(s["items"], key=lambda x: (-x[1], x[0]))
        assert s["sets"] == sorted(s["sets"], key=sets.in_order)


def test_other_forms_lead_to_a_listed_one(known, universe):
    a = known["aliases"]
    assert set(a.values()) <= set(universe.species) and not set(a) & set(universe.species)
    assert universe.data["aliases"].items() <= a.items()
    assert a["vivillonmarine"] == "vivillon" and a["tatsugiridroopymega"] == "tatsugiridroopy"
    assert a["meowsticfmega"] == "meowsticf" and a["aegislashblade"] == "aegislash" and a["palafinhero"] == "palafin"
    assert "raichualola" not in a and "floette" not in a, "a listed form, and one that is not in the format"


def test_an_item_that_every_team_gives_is_still_below_one(pack, tmp_path):
    p = copy.deepcopy(pack)
    for t in p["teams"]:
        mons = t["packed"].split("]")
        for k, form in enumerate(t["forms"]):
            if form == "oranguru":
                f = mons[k].split("|")
                f[2] = "Sitrus Berry".replace(" ", "")
                mons[k] = "|".join(f)
        t["packed"] = "]".join(mons)
    odds.build(write_pack(p, tmp_path), tmp_path)
    s = odds.load(tmp_path / "sets.json.gz")["species"]["oranguru"]
    [(item, p1)] = s["items"]
    assert item == "sitrusberry" and 0.5 < p1 < 1


def test_a_set_outside_the_legal_list_is_refused(pack, tmp_path):
    p = copy.deepcopy(pack)
    t = next(t for t in p["teams"] if t["section"] == "top" and t["split"] == "train")
    f = t["packed"].split("|")
    f[2] = "Masterball"
    t["packed"] = "|".join(f)
    with pytest.raises(ValueError, match="masterball"):
        odds.build(write_pack(p, tmp_path), tmp_path)


# ---- files, check, command line ------------------------------------------------------------------------------------

def test_only_train_teams_of_top_and_mutant_count(pack, tmp_path, made):
    p = copy.deepcopy(pack)
    for t in p["teams"]:
        if t["split"] == "heldout" or t["section"] == "legal":
            t["packed"] = t["packed"].replace("Bashful", "Docile")
        if t["split"] == "heldout":     # of a random legal train team, its forms and weight count and nothing else
            t["weight"] = 1.0
    odds.build(write_pack(p, tmp_path), tmp_path)
    for name in ("buckets.json.gz", "sets.json.gz"):
        a, b = odds.load(tmp_path / name), odds.load(made / name)
        for key in ("rows", "species"):
            assert a.get(key) == b.get(key)


def test_a_second_build_gives_the_same_bytes_and_the_committed_files_are_these(made, tmp_path):
    odds.build(PACK, tmp_path)
    for name in ("buckets.json.gz", "sets.json.gz"):
        data = (tmp_path / name).read_bytes()
        assert data == (made / name).read_bytes()
        assert (tmp_path / f"{name}.sha256").read_text() == f"{hashlib.sha256(data).hexdigest()}  {name}\n"
        assert odds.load(TINY / name) == odds.load(tmp_path / name)     # the content: another zlib may pack it otherwise


def test_check_finds_nothing_in_a_good_folder_and_names_what_is_wrong(made, tmp_path, universe, monkeypatch):
    assert odds.check(PACK, made) == []
    assert odds.check(PACK, TINY) == []

    def broken(name, change):
        for f in made.iterdir():
            (tmp_path / f.name).write_bytes(f.read_bytes())
        d = odds.load(tmp_path / name)
        change(d)
        odds.write(d, tmp_path / name)
        return "\n".join(odds.check(PACK, tmp_path))

    assert "weights sum to" in broken("buckets.json.gz", lambda d: d["rows"]["Gengar"][0].update(weight=0.0))
    assert "rep" in broken("buckets.json.gz", lambda d: d["rows"]["Gengar"][0].update(rep="Hardy:0/0/0/0/0/0"))
    assert "Garchomp" in broken("buckets.json.gz", lambda d: d["rows"].pop("Garchomp"))
    assert "Gengar-Mega" in broken("buckets.json.gz", lambda d: d["megas"].pop("Gengar-Mega"))
    assert "pack" in broken("buckets.json.gz", lambda d: d.update(stats_table_sha256="pack:0"))
    assert "gengar" in broken("sets.json.gz", lambda d: d["species"]["gengar"]["items"].reverse())
    assert "gengar" in broken("sets.json.gz", lambda d: d["species"]["gengar"]["moves"][0].__setitem__(1, 1.0))
    assert "outside" in broken("sets.json.gz", lambda d: d["species"]["gengar"].update(outside=0.0))
    assert "pack" in broken("sets.json.gz", lambda d: d.update(pack_sha256="0"))
    assert "not what the pack gives" in broken("sets.json.gz", lambda d: d["species"]["gengar"].update(total=1.0))
    for f in made.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    (tmp_path / "sets.json.gz.sha256").write_text("0  sets.json.gz\n")
    assert "sha256" in "\n".join(odds.check(PACK, tmp_path))
    (tmp_path / "sets.json.gz.sha256").unlink()
    assert "missing" in "\n".join(odds.check(PACK, tmp_path))


def test_the_mix_is_v2s_and_a_settings_file_can_give_another(tmp_path):
    settings = json.loads((ROOT / "models" / "md-v2.json").read_text())
    assert odds.MIX == settings["teams"]["mix"] == MIX
    settings["teams"]["mix"] = {"top": 0.4, "mutant": 0.4, "legal": 0.2}
    (tmp_path / "m.json").write_text(json.dumps(settings))
    assert cli.main(["build", "--pack", str(PACK), "--out", str(tmp_path), "--settings", str(tmp_path / "m.json")]) == 0
    got = odds.load(tmp_path / "buckets.json.gz")
    assert got["method"]["mix"] == settings["teams"]["mix"] == odds.load(tmp_path / "sets.json.gz")["mix"]
    assert got["rows"] != odds.load(TINY / "buckets.json.gz")["rows"]
    assert cli.main(["check", "--pack", str(PACK), "--dir", str(tmp_path)]) == 0
    with pytest.raises(ValueError, match="mix"):
        odds.build(PACK, tmp_path, mix={"top": 0.0, "mutant": 0.0, "legal": 1.0})


def test_the_command_line(tmp_path, capsys):
    out = tmp_path / "o"
    assert cli.main(["build", "--pack", str(PACK), "--out", str(out)]) == 0
    assert cli.main(["check", "--pack", str(PACK), "--dir", str(out)]) == 0
    assert cli.main(["report", "--dir", str(out), "--stats", str(ROOT / "data" / "stats-table.json.gz"),
                     "--out", str(tmp_path / "report.md")]) == 0
    text = (tmp_path / "report.md").read_text()
    assert "| Tyranitar |" in text and text.count("\n| ") >= 100
    (out / "buckets.json.gz.sha256").write_text("0  buckets.json.gz\n")
    assert cli.main(["check", "--pack", str(PACK), "--dir", str(out)]) == 1
    assert "sha256" in capsys.readouterr().out


def test_overlap_is_the_shared_part_of_two_rankings():
    a, b = {"x": 0.5, "y": 0.3, "z": 0.2}, {"x": 0.25, "z": 0.75}
    assert report.overlap(a, a, 10) == (3, 1.0)
    assert report.overlap(a, b, 10) == (2, 0.45)
    assert report.overlap(a, b, 1) == (0, 0.0)
    assert report.overlap(a, {}, 10) == (0, 0.0)


# ---- calibration: what the generator draws is what the table says ---------------------------------------------------

def draws_from_weights(pack, table, universe, n, seed):
    """n teams drawn as section 2.4 says, from the pack's weights: [(section, form, spread kind, spread text)]."""
    r = random.Random(seed)
    of = {s: [t for t in pack["teams"] if (t["section"], t["split"]) == (s, "train")] for s in MIX}
    cum = {s: list(itertools.accumulate(t["weight"] for t in ts)) for s, ts in of.items()}
    names = {i: s["name"] for i, s in universe.species.items()}
    rows = {k: ([b["rep"] for b in v], list(itertools.accumulate(b["weight"] for b in v))) for k, v in table["rows"].items()}

    def pick(cums):
        return min(bisect.bisect_right(cums, r.random() * cums[-1]), len(cums) - 1)

    for _ in range(n):
        u = r.random()
        s = "top" if u < MIX["top"] else "mutant" if u < MIX["top"] + MIX["mutant"] else "legal"
        t = of[s][pick(cum[s])]
        for form, text in zip(t["forms"], t["packed"].split("]"), strict=True):
            u = r.random()
            if u < SHARES["own"] and s != "legal":            # a random team has no habit: its share goes to the row
                f = text.split("|")
                yield s, form, "own", f"{f[5]}:" + "/".join(x or "0" for x in f[6].split(","))
            elif u < SHARES["own"] + SHARES["species"]:
                reps, cums = rows[names[form]]
                yield s, form, "species", reps[pick(cums)]
            else:
                yield s, form, "unusual", None


def gaps(draws, table, universe, expected=None):
    """The 30 most drawn forms: {form: the widest gap between a bucket's share of the draws and its weight}. Every team
    drawn counts, random ones too: their spreads come from the row (W12a). Only the unusual ones have no bucket."""
    drawn, hits, n = Counter(), defaultdict(Counter), Counter()
    where = {name: {m: k for k, b in enumerate(row) for m in b["members"]} for name, row in table["rows"].items()}
    for section, form, kind, text in draws:
        drawn[form] += 1
        assert (section, kind) != ("legal", "own")
        if kind == "unusual":
            continue
        n[form] += 1
        hits[form][where[universe.species[form]["name"]][text]] += 1        # KeyError: a spread the row does not have
    out = {}
    for form, _ in drawn.most_common(30):
        row = table["rows"][universe.species[form]["name"]]
        want = expected(form) if expected else [b["weight"] for b in row]
        out[form] = max(abs(hits[form][k] / n[form] - w) for k, w in enumerate(want))
    return out


@pytest.fixture(scope="module")
def varied(pack, tmp_path_factory):
    """The tiny pack with every train team there 20 times, each time with other spreads, so that no row needs generic
    spreads. The Pokemon, items, moves and shares of the teams stay the same."""
    r = random.Random(5)
    natures = [n for n in bk.NATURES]
    p = copy.deepcopy(pack)
    teams = []
    for t in p["teams"]:
        if t["split"] != "train" or t["section"] == "legal":
            teams.append(t)
            continue
        for k in range(20):
            mons = []
            for text in t["packed"].split("]"):
                f = text.split("|")
                sp = [0] * 6
                for _ in range(66):
                    sp[r.choice([i for i in range(6) if sp[i] < 32])] += 1
                f[5], f[6] = r.choice(natures), ",".join(str(x or "") for x in sp)
                mons.append("|".join(f))
            teams.append({**t, "id": hashlib.sha256(f"{t['id']}:{k}".encode()).hexdigest()[:16], "packed": "]".join(mons),
                          "weight": t["weight"] / 20})
    p["teams"] = teams
    p["counts"] = pk.counts(teams)
    out = tmp_path_factory.mktemp("varied")
    odds.build(write_pack(p, out), out)
    return out


def test_calibration_from_the_packs_weights(varied, universe):
    """The plan's check: the 30 most drawn forms, every bucket within 0.02 of its weight."""
    table = odds.load(varied / "buckets.json.gz")
    assert table["method"]["topped_up"] == {}
    got = gaps(draws_from_weights(pk.load(varied / "pack.json.gz"), table, universe, DRAWS, 1), table, universe)
    assert len(got) == 30 and max(got.values()) <= 0.02, got


def after_top_up(table, universe):
    """What the own and species draws of a topped-up row must come to: the generic share is in the row, never in a team."""
    def expected(form):
        name = universe.species[form]["name"]
        added = table["method"]["topped_up"].get(name, [])
        share = table["method"]["generic_share"] if added else 0.0
        own, species = SHARES["own"], SHARES["species"]
        out = []
        for b in table["rows"][name]:
            generic = share * sum(m in added for m in b["members"]) / max(len(added), 1)
            out.append((own * (b["weight"] - generic) / (1 - share) + species * b["weight"]) / (own + species))
        return out
    return expected


def test_calibration_of_the_tiny_pack_with_its_topped_up_rows(pack, table, universe):
    """Nearly every tiny row is topped up. A topped-up row is off its draws by at most the generic share x 0.7 / 0.9, which must
    stay below 1 point; the draws are held against the weights with that part worked out, at the same 0.02."""
    assert spreads.GENERIC_SHARE * SHARES["own"] / (SHARES["own"] + SHARES["species"]) < 0.01
    expected = after_top_up(table, universe)
    for i in universe.species:
        row = table["rows"][universe.species[i]["name"]]
        assert max(abs(b["weight"] - w) for b, w in zip(row, expected(i), strict=True)) <= spreads.GENERIC_SHARE * 0.7 / 0.9 + 1e-12
    got = gaps(draws_from_weights(pack, table, universe, DRAWS, 1), table, universe, expected)
    assert len(got) == 30 and max(got.values()) <= 0.02, got


GENERATOR = r"""
const {derive, teamFromSeed} = require('./engine/src/teamgen');
const {loadSource} = require('./engine/src/teamgen/pack');
const D = require('pokemon-showdown').Dex.mod('champions');
const o = JSON.parse(require('fs').readFileSync(0));
const source = loadSource('pack:' + o.pack, {mix: o.mix, spreads: o.spreads, buckets: o.buckets});
const n = {};
for (let i = 0; i < o.draws; i++) {
	const t = teamFromSeed(derive(1, i) & 0x7fffffff, {source});
	for (const m of t.mons) {
		const k = JSON.stringify([t.source, D.species.get(m.species).id, m.spread, m.spread === 'unusual' ? null : m.spreadText]);
		n[k] = (n[k] || 0) + 1;
	}
}
console.log(JSON.stringify(Object.entries(n).map(([k, c]) => [...JSON.parse(k), c])));
"""


@pytest.mark.skipif(not (ROOT / "engine/src/teamgen/pack.js").is_file(), reason="the pack generator (W4) is not merged yet")
def test_calibration_of_the_generator(varied, universe):
    table = odds.load(varied / "buckets.json.gz")
    rows = node(GENERATOR, {"pack": str(varied / "pack.json.gz"), "buckets": str(varied / "buckets.json.gz"), "mix": MIX,
                            "spreads": SHARES, "draws": DRAWS})
    got = gaps(((s, form, kind, text) for s, form, kind, text, c in rows for _ in range(c)), table, universe)
    assert len(got) == 30 and max(got.values()) <= 0.02, got
