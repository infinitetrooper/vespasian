"""Check 4.25 [C7]: counters and the last 2 turns (written before the code).

(a) >= 30 scripted positions, 100%: turns left on weather, terrain, Trick Room, Tailwind and screens; Protect
    streak; first turn on the field; last move used by each Pokémon; move locks and their timers; for each of the
    last 2 turns each side's actions and targets, who moved first, and damage dealt as % of HP. Scenarios under
    tests/phase4/positions/history/ (format in tests/phase4/scripted.py; each lists its "topics").
(b) Built from the player's view only: pairs differing only in unobserved information encode identically (formal:
    200 pairs; here a small count on a fixed seed).
Unit tests of vespasian.encoder.history run inside track E2; the scripted and pair tests need the whole encoder
(track E1's) and pass once the tracks are merged.
"""
from __future__ import annotations

import json
import subprocess

import numpy as np
import pytest

from . import scripted

C425_TOPICS = ("weather_turns_left", "terrain_turns_left", "trick_room_turns_left", "tailwind_turns_left",
               "screen_turns_left", "protect_streak", "first_turn", "last_move", "locks_and_timers",
               "last2_actions", "last2_targets", "last2_first", "last2_damage")
FILES = scripted.scenarios("history")
HISTORY_JS = scripted.ROOT / "engine" / "tools" / "history4.js"


def history_position(path):
    """Track E2's own path (no Observer4 or Encoder4 needed): play the scenario through the engine's Game, feed the
    view side's lines to History, and return {snapshot, tokens, token_of} (tokens: 12 labels, own sheet then the
    opponent's, in team order)."""
    r = subprocess.run(["node", str(HISTORY_JS), "scenario", str(path)], cwd=scripted.ROOT, capture_output=True,
                       text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"history.js scenario failed on {path.name}: {r.stderr[-2000:]}")
    return json.loads(r.stdout)


@pytest.fixture(scope="module")
def encoder():
    from vespasian.encoder import Encoder4

    return Encoder4()


def test_history_fields_are_declared():
    """The history group (vespasian/encoder/schema_history.py) is in the schema, with every field versioned."""
    from vespasian.encoder import schema, schema_history

    assert schema_history.FIELDS, "no history fields declared"
    hist = [f for f in schema.build()["fields"] if f["group"] == "history"]
    assert len(hist) == len(schema_history.FIELDS)


def test_encode_history_unit():
    """vespasian.encoder.history turns an obs4 history/counters snapshot into the declared columns."""
    from vespasian.encoder import history, schema_history

    empty = {"last": [None, None], "mons": {}, "field": {}}
    out = history.encode_history(empty, token_of={})
    assert schema_history.TENSORS, "no history tensors declared"
    assert set(out) == set(schema_history.TENSORS)
    for name, arr in out.items():
        assert arr.shape == tuple(schema_history.TENSORS[name]["shape"]), name
        assert np.isfinite(arr).all()


def _snapshot(**over):
    turn = {"turn": 3, "first": "opp:b", "actions": {
        "own": {"a": {"kind": "move", "move": "dragonclaw", "target": "opp:b", "mega": False, "actor": "own:garchomp",
                      "damage": [{"target": "opp:b", "pct": 30.0}]},
                "b": {"kind": "switch", "move": "", "target": None, "mega": False, "actor": "own:farigiraf",
                      "damage": []}},
        "opp": {"a": {"kind": "cant", "move": "ironhead", "target": None, "mega": False, "actor": "opp:dragonite",
                      "damage": []},
                "b": {"kind": "move", "move": "protect", "target": None, "mega": True, "actor": "opp:whimsicott",
                      "damage": []}}}}
    snap = {"last": [turn, None],
            "mons": {"own:garchomp": {"protectStreak": 0, "firstTurn": False, "lastMove": "dragonclaw", "active": True,
                                      "locks": {"choice": {"move": "dragonclaw"}, "choiceKnown": True}},
                     "opp:dragonite": {"protectStreak": 0, "firstTurn": False, "lastMove": "ironhead", "active": True,
                                       "locks": {"choice": None, "choiceKnown": False,
                                                 "disable": {"move": "ironhead", "turnsLeft": 3},
                                                 "taunt": {"turnsLeft": 2}}},
                     "opp:whimsicott": {"protectStreak": 2, "firstTurn": True, "lastMove": "protect", "active": True,
                                        "locks": {"encore": {"move": "protect", "turnsLeft": 2},
                                                  "rampage": None, "choiceKnown": True}}},
            "field": {"weather": {"id": "sandstorm", "turnsLeft": 3, "known": True},
                      "terrain": {"id": "psychicterrain", "turnsLeft": None, "known": False},
                      "trickRoom": {"active": True, "turnsLeft": 4},
                      "tailwind": {"own": {"active": False, "turnsLeft": 0}, "opp": {"active": True, "turnsLeft": 2}},
                      "screens": {"own": {"reflect": {"active": True, "turnsLeft": 5, "known": True}},
                                  "opp": {"lightscreen": {"active": True, "turnsLeft": None, "known": False}}}}}
    snap.update(over)
    return snap


LABELS = ["own:Garchomp", "own:Incineroar", "own:Farigiraf", "own:Charizard", "", "",
          "opp:Whimsicott", "opp:Sinistcha", "opp:Dragonite", "opp:Tyranitar", "", ""]
TOKEN_OF = {"own:garchomp": 0, "own:incineroar": 1, "own:farigiraf": 2, "own:charizard": 3,
            "opp:whimsicott": 6, "opp:sinistcha": 7, "opp:dragonite": 8, "opp:tyranitar": 9}


def test_encode_history_values_unit():
    """Every part of a hand-built snapshot lands in its declared column (read back through explain_history)."""
    from vespasian.encoder import history

    got = history.explain_history(history.encode_history(_snapshot(), TOKEN_OF), LABELS)
    want = {
        "hist[0].present": True, "hist[1].present": False, "hist[0].first": "opp:b", "hist[1].first": "",
        "hist[0].own.a.kind": "move", "hist[0].own.a.move": "dragonclaw", "hist[0].own.a.target": "opp:b",
        "hist[0].own.a.actor": "own:Garchomp", "hist[0].own.a.dmg_opp_b": 0.30, "hist[0].own.a.dmg_opp_a": 0.0,
        "hist[0].own.b.kind": "switch", "hist[0].own.b.actor": "own:Farigiraf", "hist[0].own.b.move": "",
        "hist[0].opp.a.kind": "cant", "hist[0].opp.a.move": "ironhead", "hist[0].opp.b.mega": True,
        "hist[0].opp.b.target": "", "hist[1].own.a.kind": "none", "hist[1].opp.b.actor": "",
        "own:Garchomp.lock_choice_move": "dragonclaw", "own:Garchomp.lock_choice_known": True,
        "own:Garchomp.last_move": "dragonclaw", "own:Garchomp.first_turn": False,
        "opp:Dragonite.lock_choice_move": "<unknown>", "opp:Dragonite.lock_choice_known": False,
        "opp:Dragonite.lock_disable_move": "ironhead", "opp:Dragonite.lock_disable_turns_left": 3,
        "opp:Dragonite.lock_taunt_turns_left": 2, "opp:Whimsicott.protect_streak": 2,
        "opp:Whimsicott.first_turn": True, "opp:Whimsicott.lock_encore_move": "protect",
        "opp:Whimsicott.lock_encore_turns_left": 2, "opp:Whimsicott.lock_rampage_move": "",
        "opp:Tyranitar.last_move": "", "opp:Tyranitar.lock_choice_known": True,
        "field.weather_turns_left": 3, "field.weather_turns_known": True,
        "field.terrain_turns_left": 0, "field.terrain_turns_known": False, "field.trick_room_turns_left": 4,
        "field.own.tailwind_turns_left": 0, "field.opp.tailwind_turns_left": 2,
        "field.own.reflect_turns_left": 5, "field.own.lightscreen_turns_left": 0,
        "field.opp.lightscreen_turns_left": 0, "field.opp.lightscreen_turns_known": False,
        "field.opp.reflect_turns_left": 0, "field.opp.reflect_turns_known": True,
    }
    bad = {k: (got.get(k, "<missing>"), v) for k, v in want.items() if k not in got or not scripted.same(got[k], v)}
    assert bad == {}


def test_history_fields_follow_the_schema_form():
    """Every history field has the schema's keys, sits in a declared history tensor, and every column of every
    history tensor is declared exactly once; opponent details name a flag marker in the same group; move columns are
    name IDs (4.24) and nothing else is."""
    from vespasian.encoder import schema_history as SH

    keys = {"name", "group", "tensor", "column", "kind", "side", "opp_detail", "marker", "name_id", "observed",
            "unknown_value", "version"}
    by_tensor, by_name = {}, {}
    for f in SH.FIELDS:
        assert keys <= set(f), f
        assert f["group"] == "history" and f["kind"] in ("cat", "num", "flag") and f["tensor"] in SH.TENSORS, f
        assert ("vocab" in f) if f["kind"] == "cat" else ("range" in f), f
        assert f["name"] not in by_name, f"declared twice: {f['name']}"
        by_name[f["name"]] = f
        by_tensor.setdefault(f["tensor"], []).append(f["column"])
    for t, cols in by_tensor.items():
        assert sorted(cols) == list(range(SH.TENSORS[t]["shape"][-1])), t
    assert set(by_tensor) == set(SH.TENSORS)
    for f in SH.FIELDS:
        if f["opp_detail"]:
            m = by_name.get(f["marker"])
            assert m and m["kind"] == "flag" and not m["opp_detail"], f["name"]
        assert f["name_id"] == (f["kind"] == "cat" and f["vocab"] == "moves"), f["name"]
    assert by_name["act_dmg_own_a"]["observed"] and by_name["hist_first"]["observed"]


def test_unknown_values_are_written_for_unknown_details():
    """Closed sheets: an unknown choice lock reads the unknown ID with its marker off; an unknown timer reads the
    field's unknown value (4.14a)."""
    from vespasian.encoder import history, schema_history as SH

    arr = history.encode_history(_snapshot(), TOKEN_OF)
    f = {x["name"]: x for x in SH.FIELDS}
    assert arr[f["lock_choice_move"]["tensor"]][8, f["lock_choice_move"]["column"]] == f["lock_choice_move"]["unknown_value"]
    t = f["terrain_turns_left"]
    assert arr[t["tensor"]][..., t["column"]] == t["unknown_value"]


def test_encode_history_refuses_what_it_cannot_encode():
    from vespasian.encoder import history

    with pytest.raises(ValueError):
        history.encode_history(_snapshot(mons={"own:nobody": {"protectStreak": 1}}), TOKEN_OF)
    bad = _snapshot()
    bad["last"][0]["actions"]["own"]["a"]["kind"] = "dance"
    with pytest.raises(ValueError):
        history.encode_history(bad, TOKEN_OF)


@pytest.mark.parametrize("path", FILES, ids=[p.stem for p in FILES])
def test_history_scenario_track(path):
    """4.25a through track E2's own path (History -> encode_history -> explain_history). Every expected name in a
    history scenario is a history name, so this checks every expected value; test_history_scenario checks the same
    file through the whole encoder once the tracks are merged."""
    from vespasian.encoder import history

    sc = scripted.read(path)
    other = [n for n in sc["expect"] if not history.is_history_name(n)]
    assert other == [], f"{path.name}: expected names outside the history group: {other}"
    pos = history_position(path)
    got = history.explain_history(history.encode_history(pos["snapshot"], pos["token_of"]), pos["tokens"])
    bad = [f"{n}: got {got.get(n, '<missing>')!r}, expected {v!r}" for n, v in sc["expect"].items()
           if n not in got or not scripted.same(got[n], v)]
    assert bad == []


def test_at_least_30_scenarios_covering_every_topic():
    assert len(FILES) >= 30, f"{len(FILES)} scripted history positions (need >= 30)"
    covered = set()
    for p in FILES:
        covered.update(scripted.read(p)["topics"])
    missing = [t for t in C425_TOPICS if t not in covered]
    assert missing == [], f"4.25 topics without a scripted position: {missing}"


@pytest.mark.parametrize("path", FILES, ids=[p.stem for p in FILES])
def test_history_scenario(path, encoder):
    assert scripted.mismatches(path, encoder) == []


def _history_pairs(rules, games=4, seed=4252):
    r = subprocess.run(["node", str(HISTORY_JS), "pairs", "--games", str(games), "--seed", str(seed), "--rules", rules],
                       cwd=scripted.ROOT, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"history.js pairs failed: {r.stderr[-2000:]}")
    return [json.loads(x) for x in r.stdout.splitlines() if x.strip()]


def _encoded_equal(p):
    from vespasian.encoder import history

    a = history.encode_history(p["a"]["snapshot"], p["a"]["token_of"])
    b = history.encode_history(p["b"]["snapshot"], p["b"]["token_of"])
    return all(np.array_equal(a[k], b[k]) for k in a)


def test_history_pairs_closed_sheets_encode_identically():
    """4.25b at track level (small): under closed sheets the opponent's unrevealed item, ability and moves are not
    observed, so History built on the real view and on a view whose opponent sheet says otherwise encode the same."""
    pairs = _history_pairs("closed")
    assert len(pairs) >= 30 and all(p["meta"]["sheetDiffers"] for p in pairs)
    bad = [p["meta"] for p in pairs if not _encoded_equal(p)]
    assert bad == []


def test_history_pairs_self_test_open_sheets_can_differ():
    """The comparison above can fail: under open sheets the same rewritten sheet is observed, and some pairs differ
    (choice locks and item-lengthened timers follow the sheet)."""
    pairs = _history_pairs("open")
    assert any(not _encoded_equal(p) for p in pairs)


def test_unobserved_pairs_encode_identically(encoder):
    """4.25b (small): pairs differing only in information the player has not observed."""
    pairs = scripted.node_lines("pairs", "--kind", "unobserved", "--pairs", 12, "--seed", 4251)
    assert len(pairs) >= 12
    for p in pairs:
        a = encoder.encode(p["a"]["obs4"], p["a"]["opts"])
        b = encoder.encode(p["b"]["obs4"], p["b"]["opts"])
        assert a.keys() == b.keys()
        for k in a:
            assert np.array_equal(a[k], b[k]), (p["meta"], k)
