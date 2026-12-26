"""The speed re-check (vespasian/calc/focused.py SPEED_BASIS): the faster calculator 609b198a... in place of 731bab52...
The rules it shares with the re-check of 2026-12-22 are tested in test_manifest_focused.py; here: what is its own.

  - nothing can be written while the user has not said yes (reviewed_commit None), whatever the evidence says
  - the four checks of old against new (oldnew-*): each mark, and that nothing is left out quietly
  - the old approval, its marks and its evidence folder are as they were
  - `pins --write` moves the live pins and the final configuration's hash together, or nothing
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from vespasian.calc import focused
from vespasian.calc.buildhash import planted_hash
from vespasian.calc.seeds import derive
from vespasian.verify import phase3_focused as pf

ROOT = Path(__file__).resolve().parents[2]
B = focused.SPEED_BASIS
A = focused.APPROVED[B]
NEW, OLD = A["to_build"], A["from_build"]
M = focused.SPEED_MARKS


def test_what_waits_for_the_user_is_fixed_in_the_code():
    assert OLD == "731bab52526f0878004727fddd8c8a77d878ce0e50b171031b3cfc013de8e9da" == focused.APPROVED[focused.BASIS]["to_build"]
    assert NEW.startswith("609b198a74e3") and A["old_commit"].startswith("b08c1b7")
    assert set(A["checks"]) == {"oldnew-legal", "oldnew-diff", "oldnew-games", "oldnew-control",
                                *focused.APPROVED[focused.BASIS]["checks"]}
    assert set(focused.JUDGES[B]) == set(A["checks"]) and set(pf.OLDNEW) == {c for c in A["checks"] if c.startswith("oldnew-")}
    # the name says it waits for as long as it does
    assert ("waiting" in B) == (A["reviewed_commit"] is None)
    assert all((ROOT / f).exists() for f in focused.reviewed_files(B))
    assert set(focused.REVIEWED_FILES) < set(focused.reviewed_files(B)) and focused.reviewed_files(focused.BASIS) == focused.REVIEWED_FILES


def test_the_marks_are_what_was_asked():
    assert M["minLegalCalls"] == 1_000_000 and sum(M["minGenerated"].values()) == 60_000 and M["minGames"] == 2000
    assert set(M["onlyNewAllowed"]) == {"narrowOrder"}
    assert set(M["notComparedAllowed"]) == {"buildHash", "costTake", "planted", "plants", "setPlant"}
    assert all(len(r) > 10 for k in ("onlyNewAllowed", "notComparedAllowed", "errorsAllowed") for r in M[k].values())
    games = [args for _, args in pf.OLDNEW["oldnew-games"].values()]
    assert sum(int(a[a.index("--games") + 1]) for a in games) == M["minGames"]
    assert {a[a.index("--source") + 1] for a in games} == {"gen", "illusion", "stress", "phase3", "norow"}


# ------------------------------------------------------------------------------------------------- the judges
def _ev(check: str) -> dict:
    parts = []
    for name, (script, args) in pf.OLDNEW[check].items():
        opt = {args[i][2:]: args[i + 1] for i in range(0, len(args), 2)}
        p = {"name": name, "seed": derive(9, name), "newBuild": NEW, "oldBuild": OLD, "plant": None}
        if script == pf.SPEED_GAMES:
            n = int(opt["games"])
            p.update(source=opt["source"], games=n, passed=True, where=None, diff=None, plant=opt.get("plant"),
                     totals={"games": n, "actions": n * 80, "observations": n * 50})
            if p["plant"]:
                p.update(passed=False, diff={"at": "x"}, where={"game": 1})
        else:
            calls = 200_000
            p.update(part=opt["part"], compared=calls, mismatches=0, per={"damage": {"calls": calls, "mismatches": 0, "threw": 0}},
                     onlyNew=["narrowOrder"], notCompared=["buildHash"],
                     reached={"species": ["a"], "abilities": ["b"], "items": ["c"], "moves": ["d"]})
            if opt["part"] == "situations":
                p["counts"] = {"jsErrors": {"whatIf: whatif: entry # of p# is already active": 3}}
            else:
                p["showdown"] = {"n": int(opt["n"]), "passed": True, "mismatches": 0, "errors": 0}
            if "plant" in opt:
                p.update(plant=int(opt["plant"]), plant_build=True, newBuild=planted_hash(NEW))
                if p["plant"]:
                    p["mismatches"] = p["per"]["damage"]["mismatches"] = 7
        parts.append(p)
    ev = {"check": check, "build": NEW, "old_build": OLD, "old_commit": A["old_commit"], "seed": 9, "parts": parts}
    if check == "oldnew-legal":
        ev["legal"] = {k: [f"{k}{i}" for i in range(n)] for k, n in M["legal"].items()}
        parts[0]["reached"] = json.loads(json.dumps(ev["legal"]))
    return ev


def _judge(ev, seed=9):
    return focused.judge(B, ev["check"], json.dumps(ev).encode(), NEW, ROOT, seed)


def _part(ev, name):
    return next(p for p in ev["parts"] if p["name"] == name)


@pytest.mark.parametrize("check", sorted(pf.OLDNEW))
def test_clean_evidence_passes_and_only_on_these_two_builds_and_this_seed(check):
    assert _judge(_ev(check)) is None
    assert "seed" in _judge({**_ev(check), "seed": 9}, seed=8)
    for k, words in (("build", "compared build"), ("old_build", "compared build")):
        assert words in _judge({**_ev(check), k: "e" * 64})
    ev = _ev(check)
    ev["parts"][0]["seed"] = 1
    assert "not one made from" in _judge(ev)
    ev = _ev(check)
    ev["parts"][0]["oldBuild"] = NEW
    assert "compared build" in _judge(ev)
    ev = _ev(check)
    ev["parts"].append(ev["parts"][0])
    assert "two under one name" in _judge(ev)
    assert focused.judge(
        B, check, json.dumps({**_ev(check), "check": "other"}).encode(), NEW, ROOT, 9) == "the evidence is of another check"


@pytest.mark.parametrize("check,change,words", [
    ("oldnew-legal", lambda e: _part(e, "mirror").update(mismatches=1), "another answer"),
    ("oldnew-legal", lambda e: _part(e, "mirror")["per"]["damage"].update(mismatches=1), "another answer"),
    ("oldnew-legal", lambda e: _part(e, "mirror").update(compared=5), "add up"),
    ("oldnew-legal", lambda e: _part(e, "mirror")["onlyNew"].append("facts"), "not named"),
    ("oldnew-legal", lambda e: _part(e, "mirror")["notCompared"].append("damage"), "not named"),
    ("oldnew-legal", lambda e: _part(e, "mirror")["counts"]["jsErrors"].update({"damage: boom": 1}), "the marks do not name"),
    ("oldnew-legal", lambda e: _part(e, "sweepSpecies")["reached"]["moves"].pop(), "1 legal moves not reached"),
    ("oldnew-legal", lambda e: e["legal"]["items"].pop(), "legal items, 178 expected"),
    ("oldnew-legal", lambda e: e.update(parts=e["parts"][:2]), "calls, 1000000 needed"),
    ("oldnew-legal", lambda e: _part(e, "mirror").update(plant=3), "planted error"),
    ("oldnew-diff", lambda e: _part(e, "damage-1").update(mismatches=1), "another answer"),
    ("oldnew-diff", lambda e: _part(e, "damage-1")["showdown"].update(n=9999), "damage situations"),
    ("oldnew-diff", lambda e: e["parts"].pop(), "speed situations"),
    ("oldnew-diff", lambda e: _part(e, "speed-0")["showdown"].update(passed=False, mismatches=2), "against Showdown 2"),
    ("oldnew-games", lambda e: _part(e, "gen-0").update(passed=False, diff={"at": ".snap"}), "a difference"),
    ("oldnew-games", lambda e: _part(e, "gen-0")["totals"].update(games=299), "a difference"),
    ("oldnew-games", lambda e: e["parts"].pop(), "games, 2000 needed"),
    ("oldnew-games", lambda e: [p["totals"].update(observations=1) for p in e["parts"]], "observations"),
    ("oldnew-games", lambda e: e.update(old_commit="x"), "old tree"),
    ("oldnew-games", lambda e: [p.update(source="gen") for p in e["parts"] if p["source"] == "illusion"], "games of illusion"),
    ("oldnew-control", lambda e: _part(e, "calc-planted").update(mismatches=0), "calculator error was not caught"),
    ("oldnew-control", lambda e: _part(e, "calc-clean").update(mismatches=1), "does not pass"),
    ("oldnew-control", lambda e: _part(e, "games-clean").update(passed=False), "does not pass"),
    ("oldnew-control", lambda e: _part(e, "games-buckets").update(passed=True, diff=None), "'kept' was not caught"),
    ("oldnew-control", lambda e: _part(e, "games-order").update(passed=True, diff=None), "'skip' was not caught"),
    ("oldnew-control", lambda e: e["parts"].pop(), "the parts are"),
])
def test_evidence_short_of_its_mark_is_refused(check, change, words):
    ev = _ev(check)
    change(ev)
    assert words in _judge(ev)


def test_a_difference_is_a_wrong_value_and_never_flaky():
    for check, name in (("oldnew-legal", "mirror"), ("oldnew-diff", "speed-0")):
        ev = _ev(check)
        assert not focused.wrong_values(check, json.dumps(ev).encode())
        _part(ev, name)["mismatches"] = 1
        assert focused.wrong_values(check, json.dumps(ev).encode())
    ev = _ev("oldnew-games")
    _part(ev, "norow")["diff"] = {"at": "x"}
    assert focused.wrong_values("oldnew-games", json.dumps(ev).encode())
    assert not focused.wrong_values("oldnew-control", json.dumps(_ev("oldnew-control")).encode())


# ------------------------------------------------------------------------------------------------- nothing without the yes
def test_nothing_is_written_while_the_user_has_not_said_yes(tmp_path):
    from vespasian.calc.manifest import ManifestRefused

    if A["reviewed_commit"] is not None:
        return  # the user has said yes
    man = tmp_path / "manifest.json"
    man.write_text(json.dumps({"build_hash": OLD}))
    d = tmp_path / "d"
    d.mkdir()
    rec = focused.make_record(d, NEW, B, tmp_path)
    for x in rec["checks"].values():
        x.update(status="pass", reason=None)
    (d / "record.json").write_text(json.dumps(rec))
    before = man.read_bytes()
    with pytest.raises(ManifestRefused, match="no reviewed commit"):
        focused.write_focused_manifest(man, d / "record.json", NEW, {"showdown_commit": "x", "files": {"a": "b"}}, tmp_path)
    assert man.read_bytes() == before


def test_the_committed_record_is_what_the_evidence_files_say():
    basis, d = pf.BASES["speed"]
    assert basis == B and pf.BASES["fixes"] == (focused.BASIS, pf.DIR)
    if not (d / "record.json").exists():
        return  # not run yet
    rec = json.loads((d / "record.json").read_text())
    now = focused.make_record(d, NEW, B, ROOT)
    # the fast tests' own row: this test runs inside that check, when its attempt is entered and not finished
    for r in (rec, now):
        r["checks"].pop("calc-fast-tests")
    assert rec["checks"] == now["checks"] and rec["build_hash"] == NEW and rec["previous_build"] == OLD


# ------------------------------------------------------------------------------------------------- the pins and the hash
def _copy(tmp_path) -> Path:
    from vespasian.ops import runcfg

    for rel in {*pf.LIVE_PINS, pf.FINAL_CONFIG, pf.FINAL_HASH, *runcfg.LOCK_FILES}:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    return tmp_path


def _all(root) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_the_pins_move_with_the_configurations_hash(tmp_path):
    from vespasian.ops import launch

    root = _copy(tmp_path)
    old = json.loads((ROOT / "calc/manifest.json").read_text())["build_hash"]
    new, before = "c" * 64, _all(root)
    dry = pf.move_pins(root, old, new, write=False)
    assert _all(root) == before
    assert pf.move_pins(root, old, new, write=True) == dry and dry["pins"] == dict(pf.LIVE_PINS)
    after = _all(root)
    assert {k for k in after if after[k] != before[k]} == {*pf.LIVE_PINS, pf.FINAL_HASH}
    # what a launch reads: the configuration's own hash, the locks and the rest of the file as before
    h, was = json.loads(after[pf.FINAL_HASH]), json.loads(before[pf.FINAL_HASH])
    w = json.loads(after[pf.FINAL_CONFIG])
    assert w["config"]["calculator_build_hash"] == new
    assert h == {**was, "config_hash": launch.wrapper_hash(w, root)} and h["config_hash"] == dry["config_hash"]["to"] != was["config_hash"]
    # and back again: byte for byte the first files
    pf.move_pins(root, new, old, write=True)
    assert _all(root) == before


@pytest.mark.parametrize("spoil", ["lock", "config", "pin"])
def test_pins_and_hash_move_together_or_not_at_all(tmp_path, spoil):
    root = _copy(tmp_path)
    old = json.loads((ROOT / "calc/manifest.json").read_text())["build_hash"]
    if spoil == "lock":
        (root / "uv.lock").write_text("other packages")
    elif spoil == "config":
        w = json.loads((root / pf.FINAL_CONFIG).read_text())
        w["config"]["k_updates"] = 1
        (root / pf.FINAL_CONFIG).write_text(json.dumps(w))
    else:
        p = root / list(pf.LIVE_PINS)[-1]
        p.write_text(p.read_text().replace(old, "0" * 64))
    before = _all(root)
    with pytest.raises(pf.Refused):
        pf.move_pins(root, old, "c" * 64, write=True)
    assert _all(root) == before


def test_the_command_needs_the_basis_and_refuses_another_manifest(capsys, monkeypatch, tmp_path):
    with pytest.raises(SystemExit):
        pf.main(["record"])
    man = tmp_path / "manifest.json"
    man.write_text(json.dumps({"build_hash": NEW, "focused_recheck": {"basis": focused.BASIS}}))
    monkeypatch.setattr(pf.p3, "MANIFEST", man)
    assert pf.main(["--basis", "speed", "pins"]) == 2
    assert "was not written from" in capsys.readouterr().err
