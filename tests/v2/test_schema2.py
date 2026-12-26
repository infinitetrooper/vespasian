"""Schema version 2 (docs/v2-plan.md 2.6, W7): beliefs in the encoder, confidences in the marker columns, and versions
stamped with V1's schema.

A belief is obs4.opp[k].belief = {item, itemP, ability, abilityP, moves: [{id, p}]} in a closed game: the bot's best
guess of what it has not been shown. Until package W6's player makes beliefs itself they come from believed_play.js."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import subprocess
import sys

import numpy as np
import pytest

from tests.phase4 import scripted
from tests.v2 import make_v1_fixture as fx

ROOT = fx.ROOT
PLAYER = "tests/v2/believed_play.js"
V1_SCHEMA_SHA256 = "83a51913009558baf1d5cbdd45ee2dc57750ae67a14b4b808c493e6e6ad303cc"
CONFIDENCES = {("mon", "item_known"), ("mon", "ability_known"), ("move", "move_known"), ("fact", "move_known"),
               ("fact", "known")}


# the golden version's game of seed 60401, played before the schema changed
GOLDEN_GAME = {"finished": True, "reason": "win", "result": {"winner": "p1", "draw": False, "turns": 6}, "turns": 6,
               "score": 1.0, "decisions": 8, "battle_seed": 2414277728, "tainted": 0,
               "team_seed": {"A": 2934306459, "B": 3066817242}}


@pytest.fixture(scope="module")
def encoder():
    from vespasian.encoder import Encoder4

    return Encoder4()


@pytest.fixture(scope="module")
def schema():
    from vespasian.encoder import schema

    return schema.build()


# ------------------------------------------------------------------------------------------------ the schema
def test_the_schema_is_v1s_but_for_the_five_markers(schema):
    """The same tensors and columns in the same places: putting back the five kinds gives V1's file, byte for byte."""
    from vespasian.encoder import schema as S

    assert S.SCHEMA_VERSION == schema["schema_version"] == 2 and S.load() == schema
    old = copy.deepcopy(schema)
    old["schema_version"] = 1
    changed = set()
    for f in old["fields"]:
        if f["version"] == 2:
            changed.add((f["group"], f["name"]))
            assert f["kind"] == "num" and f["range"] == [0.0, 1.0] and f["unknown_value"] == 0.0 and f["about"]
            f.update(kind="flag", version=1)
            del f["about"]
            if (f["group"], f["name"]) == ("fact", "known"):
                f["about"] = ("closed sheets: 0 when the fact depends on an unrevealed opponent detail (its values then "
                              "read neutral)")
    assert changed == CONFIDENCES
    text = json.dumps(old, indent=1, sort_keys=True) + "\n"
    assert hashlib.sha256(text.encode()).hexdigest() == V1_SCHEMA_SHA256


# ------------------------------------------------------------------------------------------------ examples
@pytest.fixture(scope="module")
def closed_row():
    """A closed-sheet decision with both of the opponent's Pokémon on the field and nothing of them shown."""
    rows = scripted.node_lines("sample", "--games", 6, "--seed", 707, "--rules", "closed")
    for r in rows:
        opp = r["obs4"]["opp"]
        active = [m for m in opp if m["position"] is not None]
        if len(active) == 2 and all(m["item"] is None and m["ability"] is None and not m["moves"] for m in opp):
            return r
    raise AssertionError("no such decision in the sample")


def _fact(attacker, target, move, **kw):
    return {"attacker": attacker, "target": target, "move": move, "kind": "damage", "accuracy": 100, "typeMod": 0,
            "certainKO": False, "possibleKO": True, "range": {"lo": 10, "hi": 20, "critLo": 15, "critHi": 30}, **kw}


def _believed(row):
    """The row with a hand-made belief for every opponent and hand-made facts. The two on the field are Charizard (a
    guessed stone) and the row's other one."""
    obs = copy.deepcopy(row["obs4"])
    a, b = sorted((m for m in obs["opp"] if m["position"] is not None), key=lambda m: m["position"])
    a.update(species="charizard", types=["Fire", "Flying"])
    a["belief"] = {"item": "charizarditey", "itemP": 0.6, "ability": "blaze", "abilityP": 0.9,
                   "moves": [{"id": "protect", "p": 0.55}, {"id": "heatwave", "p": 0.8}, {"id": "airslash", "p": 0.55}]}
    b["belief"] = {"item": "sitrusberry", "itemP": 0.4, "ability": "intimidate", "abilityP": 0.7,
                   "moves": [{"id": "fakeout", "p": 0.3}]}
    for m in obs["opp"]:
        if m["position"] is None:
            m["belief"] = {"item": "", "itemP": 0, "ability": "pressure", "abilityP": 0.25, "moves": []}
    return obs, a, b


def _side(obs):
    me = obs["side"]
    return me, "p2" if me == "p1" else "p1"


def test_a_guess_fills_the_token_and_its_confidence(encoder, closed_row):
    obs, a, b = _believed(closed_row)
    obs["facts"] = None
    obs["megaUsed"]["opp"] = False
    ex = encoder.explain(encoder.encode(obs, closed_row["opts"]))
    n = f"opp:{a['name']}"
    want = {"item": "charizarditey", "item_vec": "items:charizarditey", "item_known": 0.6, "ability": "blaze",
            "ability_known": 0.9, "mega_stone": True, "can_mega": True, "mega_species": "charizardmegay",
            "mega_type1": "fire", "mega_type2": "flying", "mega_ability": "drought",
            "mega_ability_vec": "abilities:drought", "mega_base_spa": 159 / 255, "item_revealed": False,
            "ability_revealed": False}
    for k, v in want.items():
        assert scripted.same(ex[f"{n}.{k}"], v), (k, ex[f"{n}.{k}"], v)
    m = f"opp:{b['name']}"
    want = {"item": "sitrusberry", "item_known": 0.4, "mega_stone": False, "can_mega": False, "mega_species": "",
            "mega_ability": "", "ability": "intimidate", "ability_known": 0.7}
    for k, v in want.items():
        assert scripted.same(ex[f"{m}.{k}"], v), (k, ex[f"{m}.{k}"], v)
    # confidence 0: no guess, the unknown value
    rest = next(x for x in obs["opp"] if x["position"] is None)
    assert ex[f"opp:{rest['name']}.item"] == ex[f"opp:{rest['name']}.mega_species"] == "<unknown>"
    assert ex[f"opp:{rest['name']}.item_known"] is False
    assert math.isclose(ex[f"opp:{rest['name']}.ability_known"], 0.25)


def test_a_mega_guess_follows_the_game(encoder, closed_row):
    obs, a, _ = _believed(closed_row)
    obs["facts"] = None
    n = f"opp:{a['name']}"
    for change, key in ((lambda: obs["megaUsed"].update(opp=True), "can_mega"), (lambda: a.update(fainted=True), "can_mega"),
                        (lambda: a.update(isMega=True), "mega_species")):
        obs["megaUsed"]["opp"], a["fainted"], a["isMega"] = False, False, False
        change()
        ex = encoder.explain(encoder.encode(obs, closed_row["opts"]))
        assert ex[f"{n}.mega_stone"] is True and not ex[f"{n}.{key}"]


def test_every_stone_gives_the_mega_form_the_observer_gives(encoder):
    """The Mega columns of a guessed stone come from the dictionary, those of a shown one from the observer's megaForm."""
    code = """
const {megaForm, isMegaStone, speciesInfo} = require('./engine/src/obs');
const c = JSON.parse(require('fs').readFileSync('data/dictionary.json', 'utf8')).categories;
const out = [];
for (const i of c.items.entries) for (const s of c.species.entries) {
  const f = speciesInfo(s.name).isMega ? null : megaForm(i.key, s.name);
  if (f) out.push([i.key, s.key, f]);
}
console.log(JSON.stringify({forms: out, stones: c.items.entries.filter(i => isMegaStone(i.key)).map(i => i.key)}));"""
    p = subprocess.run(["node", "-e", code], cwd=ROOT, capture_output=True, text=True, check=True)
    js = json.loads(p.stdout)
    want = {(i, s): f for i, s, f in js["forms"]}
    assert len(want) > 80
    ctx = encoder.ctx
    for i in ctx.entries["items"]:
        assert ctx.is_stone(i) == (i in js["stones"])
        for s, e in ctx.entries["species"].items():
            f = None if e.get("isMega") else ctx.mega_form(i, s)
            w = want.get((i, s))
            assert (f is None) == (w is None), (i, s)
            if f:
                toid = scripted_id
                assert [toid(f["species"]), [toid(t) for t in f["types"]], f["baseStats"], toid(f["ability"])] == [
                    w["species"], [toid(t) for t in w["types"]], w["baseStats"], toid(w["ability"])], (i, s)


def scripted_id(s):
    return "".join(ch for ch in s.lower() if ch.isalnum())


def test_guessed_moves_follow_the_shown_ones_by_confidence(encoder, closed_row):
    obs, a, b = _believed(closed_row)
    obs["facts"] = None
    a["moves"] = [{"id": "flamethrower"}]
    a["belief"]["moves"].append({"id": "flamethrower", "p": 1})      # a shown move is left out of the guesses
    pos = encoder.encode(obs, closed_row["opts"])
    k = 6 + obs["opp"].index(a)
    assert pos.meta["moves"][k] == ["flamethrower", "heatwave", "airslash", "protect"]   # equal confidence: by id
    col = encoder.ctx.cols["move_num"]["move_known"]
    assert np.allclose(pos["move_num"][k, :, col], [1, 0.8, 0.55, 0.55])
    ex = encoder.explain(pos)
    n = f"opp:{a['name']}"
    assert ex[f"{n}.move[heatwave].move"] == "heatwave" and ex[f"{n}.move[heatwave].type"] == "fire"
    assert ex[f"{n}.move[heatwave].revealed"] is False and ex[f"{n}.move[flamethrower].move_known"] is True
    k = 6 + obs["opp"].index(b)
    assert pos.meta["moves"][k] == ["fakeout", "?1", "?2", "?3"]     # slots without a guess stay unknown
    assert ex[f"opp:{b['name']}.move[?1].move_known"] is False and ex[f"opp:{b['name']}.move[?1].move"] == "<unknown>"


def test_a_fact_is_as_sure_as_its_least_sure_part_and_no_row_is_left_out(encoder, closed_row):
    obs, a, b = _believed(closed_row)
    me, foe = _side(obs)
    own = next(m for m in obs["own"] if m["position"] == 0)
    bench = next(m for m in obs["opp"] if m["position"] is None)
    bench["belief"].update(item="leftovers", itemP=0.2)
    mv = own["moves"][0]["id"]
    groups = {"active": [_fact(f"{foe}a", f"{me}a", "heatwave"), _fact(f"{foe}a", f"{me}a", "protect"),
                         _fact(f"{foe}b", f"{me}a", "fakeout"), _fact(f"{me}a", f"{foe}a", mv)],
              "myToTheirNonActive": [_fact(f"{me}a", f"{foe}:{bench['sheet']}", mv, targetStatus="unseen",
                                           whatIf={"side": foe, "index": bench["sheet"], "pos": 0})],
              "theirMega": [_fact(f"{foe}a", f"{me}a", "airslash",
                                  whatIf={"side": foe, "index": a["sheet"], "pos": 0, "mega": True})]}
    obs["facts"] = {"groups": groups}

    def known(o):
        ex = encoder.explain(encoder.encode(o, closed_row["opts"]))
        rows = sorted({k.rsplit("].", 1)[0] for k in ex if k.startswith("fact[")})
        assert len(rows) == 6
        A, B, O = f"opp:{a['name']}", f"opp:{b['name']}", f"own:{own['name']}"
        names = {"heat": f"fact[active|{A}|{O}|heatwave", "protect": f"fact[active|{A}|{O}|protect",
                 "fake": f"fact[active|{B}|{O}|fakeout", "mine": f"fact[active|{O}|{A}|{mv}",
                 "bench": f"fact[myToTheirNonActive|{O}|opp:{bench['name']}|{mv}|place@a",
                 "mega": f"fact[theirMega|{A}|{O}|airslash|mega@a"}
        assert set(names.values()) == set(rows)
        for r in names.values():                     # values are there whenever anything is known
            assert ex[f"{r}].dmg_hi"] > 0 and ex[f"{r}].kind"] == "damage" and ex[f"{r}].move"] == r.split("|")[3]
        return {k: (float(ex[f"{r}].known"]), float(ex[f"{r}].move_known"])) for k, r in names.items()}

    def same(got, want):
        assert {k: pytest.approx(v) for k, v in want.items()} == got

    # on the field: items 0.6 and 0.4, abilities 0.9 and 0.7
    same(known(obs), {"heat": (0.4, 0.8), "protect": (0.4, 0.55), "fake": (0.3, 0.3), "mine": (0.4, 1), "bench": (0.2, 1),
                      "mega": (0.4, 0.55)})
    b.update(item="sitrusberry", ability="intimidate", megaStone=False)     # shown now: what is left is Charizard's
    same(known(obs), {"heat": (0.6, 0.8), "protect": (0.55, 0.55), "fake": (0.3, 0.3), "mine": (0.6, 1),
                      "bench": (0.2, 1), "mega": (0.55, 0.55)})


def test_a_fact_about_something_not_guessed_is_unknown_but_kept(encoder, closed_row):
    obs, a, b = _believed(closed_row)
    me, foe = _side(obs)
    obs["facts"] = {"groups": {"active": [_fact(f"{foe}a", f"{me}a", "roost"), _fact(f"{foe}a", f"{me}a", "heatwave")]}}
    pos = encoder.encode(obs, closed_row["opts"])
    fc, fn = encoder.ctx.cols["fact_cat"], encoder.ctx.cols["fact_num"]
    assert pos["fact_mask"].sum() == 2
    row = next(i for i in range(2) if "roost" in pos.meta["facts"][i])
    assert pos["fact_cat"][row, fc["move"]] == 1 and pos["fact_cat"][row, fc["move_vec"]] == 0
    assert pos["fact_num"][row].tolist() == [0.0] * len(fn) and pos["fact_cat"][row, fc["kind"]] == 0
    b["belief"]["itemP"] = 0                         # no guess for one on the field: nothing about the field is known
    pos = encoder.encode(obs, closed_row["opts"])
    assert pos["fact_mask"].sum() == 2 and not pos["fact_num"][:2, fn["known"]].any()
    assert not pos["fact_num"][:2, fn["dmg_hi"]].any()


BAD = {
    "a belief under open sheets": lambda o, a: o.update(rules="open"),
    "a confidence above 1": lambda o, a: a["belief"].update(itemP=1.5),
    "a confidence below 0": lambda o, a: a["belief"].update(abilityP=-0.1),
    "no confidence": lambda o, a: a["belief"].pop("itemP"),
    "a flag for a confidence": lambda o, a: a["belief"].update(itemP=True),
    "text for a confidence": lambda o, a: a["belief"]["moves"][0].update(p="0.5"),
    "an item the dictionary does not have": lambda o, a: a["belief"].update(item="nosuchitem"),
    "an item that is no text": lambda o, a: a["belief"].update(item=3),
    "an ability the dictionary does not have": lambda o, a: a["belief"].update(ability="nosuchability"),
    "a move the dictionary does not have": lambda o, a: a["belief"]["moves"][0].update(id="nosuchmove"),
    "a move without a name": lambda o, a: a["belief"]["moves"][0].update(id=""),
    "a move twice": lambda o, a: a["belief"]["moves"].append({"id": "protect", "p": 0.2}),
    "five moves": lambda o, a: a["belief"]["moves"].extend([{"id": "roost", "p": 0.2}, {"id": "tailwind", "p": 0.2}]),
    "a belief that is a list": lambda o, a: a.update(belief=[1]),
    "moves that are no list": lambda o, a: a["belief"].update(moves={"id": "roost"}),
}
GOOD = {
    "as it is": lambda o, a: None,
    "no belief for one Pokémon": lambda o, a: a.pop("belief"),
    "null for one Pokémon": lambda o, a: a.update(belief=None),
    "an empty belief": lambda o, a: a.update(belief={}),
    "null details": lambda o, a: a["belief"].update(item=None, itemP=None, ability=None, abilityP=None, moves=None),
    "whole numbers": lambda o, a: a["belief"].update(itemP=1, abilityP=0),
    "holds nothing, a guess": lambda o, a: a["belief"].update(item="", itemP=0.3),
    "a form of its own": lambda o, a: (a.update(species="tatsugiridroopy"), a["belief"].update(item="tatsugirinite")),
    "a stone of another species": lambda o, a: a["belief"].update(item="gengarite"),
    "a Mega already": lambda o, a: a.update(species="charizardmegay", isMega=True),
    "a move without confidence": lambda o, a: a["belief"]["moves"][0].update(p=0),
    "a shown move with a bad confidence": lambda o, a: (a.update(moves=[{"id": "protect"}]),
                                                        a["belief"]["moves"][0].update(p=7)),
    "a shown item with a bad guess": lambda o, a: (a.update(item="leftovers", megaStone=False),
                                                   a["belief"].update(item="nosuchitem", itemP=9)),
}


def test_both_encoders_agree_on_odd_beliefs(encoder, schema, closed_row):
    from vespasian.encoder import EncodeError
    from vespasian.rsenc import client

    rows, want = [], []
    for what, change in [*BAD.items(), *GOOD.items()]:
        obs, a, _ = _believed(closed_row)
        me, foe = _side(obs)
        obs["facts"] = {"groups": {"active": [_fact(f"{foe}a", f"{me}a", "heatwave"), _fact(f"{foe}a", f"{me}a", "protect")]}}
        change(obs, a)
        rows.append({"obs4": obs, "opts": closed_row["opts"], "what": what})
    for r in client.filter_rows(rows):
        if r["what"] in BAD:
            with pytest.raises(EncodeError):
                encoder.encode(r["obs4"], r["opts"])
            assert r.get("rs_error"), f"Rust encoded {r['what']}"
        else:
            assert "rs_error" not in r, (r["what"], r.get("rs_error"))
            n, diffs = client.compare(encoder.encode(r["obs4"], r["opts"]), client.arrays(r), schema)
            assert n == 0, (r["what"], diffs)


def test_the_order_of_the_guesses_and_of_the_pokemon_does_not_matter(encoder, closed_row):
    """shuffle_position moves beliefs with their Pokémon and mixes the guessed moves: the same tokens come out."""
    from vespasian.encoder import shuffle_position

    obs, a, b = _believed(closed_row)
    obs["facts"] = None
    base = encoder.explain(encoder.encode(obs, closed_row["opts"]))
    moved = 0
    for seed in range(6):
        o, opts = shuffle_position(obs, closed_row["opts"], seed)
        moved += [m["id"] for m in next(m for m in o["opp"] if m["key"] == a["key"])["belief"]["moves"]] != [
            m["id"] for m in a["belief"]["moves"]]
        ex = encoder.explain(encoder.encode(o, opts))
        for n in (f"opp:{a['name']}.", f"opp:{b['name']}."):
            assert {k: v for k, v in ex.items() if k.startswith(n)} == {k: v for k, v in base.items() if k.startswith(n)}
    assert moved


# ------------------------------------------------------------------------------------------------ leaks
def test_a_hidden_detail_never_reaches_the_encoder(encoder):
    """Two games that differ in one detail of the opponent's sheet: every block of the viewer is the same up to the
    first view line that differs."""
    p = subprocess.run(["node", "tests/v2/believed_pairs.js", "--games", "120", "--seed", "4242"], cwd=ROOT,
                       capture_output=True, text=True, timeout=500)
    assert p.returncode == 0, p.stderr[-2000:]
    r = json.loads(p.stdout.splitlines()[-1])
    assert set(r["kinds"]) == {"item", "ability", "move", "spread"} and min(r["kinds"].values()) >= 25
    assert r["positions"] >= 1000 and r["guessed"] >= 1000
    assert r["different"] == 0 and r["examples"] == []
    assert r["planted_different"] > 100       # the control: with the true sheet given away, the check sees it


# ------------------------------------------------------------------------------------------------ versions
def _stored(tmp_path, schema=None, config="tiny"):
    from vespasian.v2 import standin

    f = tmp_path / f"{schema}.pt"
    standin.make(f, 3, config, schema)
    return f


def test_a_v1_version_loads_for_open_sheets_only(tmp_path):
    from vespasian.encoder import schema as S
    from vespasian.league import model_api, versions
    from vespasian.v2 import standin

    assert S.OPEN_COMPATIBLE == {standin.V1_SCHEMA} and V1_SCHEMA_SHA256.startswith(standin.V1_SCHEMA.split(":")[1])
    now = model_api.schema_stamp()["schema_version"]
    assert now.startswith("phase4-schema2:") and now not in S.OPEN_COMPATIBLE
    model, meta = versions.load_version(_stored(tmp_path, "v1"))
    assert model.open_only is True and meta["schema_version"] == standin.V1_SCHEMA
    model, meta = versions.load_version(_stored(tmp_path))
    assert model.open_only is False and meta["schema_version"] == now
    assert model_api.build(model_api.tiny_config(), 0).open_only is False
    from tests.v2.test_benchmark import v2_settings
    from vespasian.league import export

    with pytest.raises(export.ModelFileError, match="no input_profile"):   # schema 2 without its settings
        export.export_version(tmp_path / "None.pt", tmp_path / "None.safetensors")
    # a published model file the same (V1's needs no settings; any other model's says which odds it reads)
    for schema, only, settings in (("v1", True, None), (None, False, v2_settings())):
        export.export_version(tmp_path / f"{schema}.pt", tmp_path / f"{schema}.safetensors", settings)
        assert export.load_model_file(tmp_path / f"{schema}.safetensors")[0].open_only is only
    versions.save_version(tmp_path / "again.pt", versions.load_version(tmp_path / "v1.pt")[0], version=1, training_step=1)
    model, meta = versions.load_version(tmp_path / "again.pt")          # saved again, it does not lose the mark
    assert model.open_only is True and meta["schema_version"] == standin.V1_SCHEMA


@pytest.mark.parametrize("stamp", ["999", "phase4-schema1:83a519130095:wire2", "phase4-schema1:000000000000:wire1",
                                   "phase4-schema2:83a519130095:wire1", None])
def test_any_other_stamp_is_refused(tmp_path, stamp):
    from vespasian.league import guard, versions

    f = _stored(tmp_path)
    raw = versions._raw(f)
    raw["meta"]["schema_version"] = stamp
    guard.atomic_torch_save(raw, f)
    with pytest.raises(versions.VersionMismatch, match="schema_version"):
        versions.load_version(f)


def test_another_difference_is_refused_in_a_v1_version_too(tmp_path):
    from vespasian.league import guard, versions

    f = _stored(tmp_path, "v1")
    raw = versions._raw(f)
    raw["meta"]["dictionary_sha256"] = "0" * 64
    guard.atomic_torch_save(raw, f)
    with pytest.raises(versions.VersionMismatch, match="dictionary_sha256"):
        versions.load_version(f)


def test_the_golden_version_still_plays_its_game():
    from vespasian.league import golden, play, versions

    model, meta = versions.load_version(golden.GOLDEN)
    assert model.open_only is True and golden.check()["pass"]
    g = play.play_one_game(golden.GOLDEN, opponent="random", seed=60401)
    assert {k: g[k] for k in GOLDEN_GAME} == GOLDEN_GAME


def test_the_standard_model_has_the_same_size():
    from vespasian.league import model_api

    m = model_api.build(model_api.standard_config(), 0)
    assert sum(p.numel() for p in m.parameters()) == 5_014_791


# ------------------------------------------------------------------------------------------------ Rust = Python
def rust_equals_python(rules, positions, seed):
    """Check 4.28a over one kind of observation: no byte and no refusal apart."""
    args = ["--positions", str(positions), "--seed", str(seed), "--rules", rules]
    if rules == "believed":
        args += ["--player", PLAYER]
    p = subprocess.run(["node", "engine/tools/encoder_identity.js", *args, "--python", sys.executable], cwd=ROOT,
                       capture_output=True, text=True, timeout=1200)
    assert p.returncode in (0, 1), p.stderr[-2000:]
    r = json.loads(p.stdout)
    assert r["passed"] and r[rules] >= positions, r
    assert (r["differing_positions"], r["differing_bytes"], r["refusal_mismatches"], r["both_refused"],
            r["header_mismatches"]) == (0, 0, 0, 0, 0)
    assert r["hidden"] > 0 and r["preview"] > 0 and r["variants"] >= positions // 10
    return r


@pytest.mark.parametrize("rules,positions,seed", [("believed", 8400, 7101), ("closed", 2200, 7103)])
def test_rust_equals_python_on_closed_sheets(rules, positions, seed):
    """With test_open_identity.py's 9,400 open ones: 20,000 decisions."""
    r = rust_equals_python(rules, positions, seed)
    if rules == "believed":
        assert min(r["guesses"].values()) >= positions
