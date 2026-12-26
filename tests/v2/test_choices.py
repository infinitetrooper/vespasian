"""MD V2 package W12b: does V1 still choose as it did (vespasian/league/choices.py)?"""
from __future__ import annotations

import json

import pytest

from vespasian.league import choices, golden
from vespasian.v2 import standin


def rows(*probs, game=0, **changed):
    return [{"game": game, "gameSeed": 5, "side": "p1", "turn": i, "n": len(p), "opts_sha256": "o", "sha256": "a", "probs": p,
             **changed} for i, p in enumerate(probs)]


def test_the_expected_share_is_half_the_summed_change():
    old = rows([0.6, 0.4], [1.0, 0.0], [0.25, 0.75])
    assert choices.compare(old, old)["expected_share"] == 0
    new = rows([0.4, 0.6], [1.0, 0.0], [0.25, 0.75])
    new[0]["sha256"] = "b"
    r = choices.compare(old, new)
    assert r["expected_share"] == pytest.approx(0.2 / 3) and (r["compared"], r["lost"]) == (3, 0)
    assert (r["inputs_changed"], r["favourite_changed"]) == (1, 1)
    assert r["changed_by_more_than"] == {"0.001": 1, "0.01": 1, "0.1": 1} and not r["within"]
    assert r["largest"] == [{"game": 0, "decision": 0, "side": "p1", "turn": 0, "change": 0.2, "favourite_changed": True,
                             "same_inputs": False}]


def test_the_limit_is_one_decision_in_a_hundred():
    old = rows(*[[0.5, 0.5]] * 100)
    for change, within in ((0.009, True), (0.011, False)):
        r = choices.compare(old, rows(*[[0.5 + change, 0.5 - change]] * 100))
        assert r["within"] is within and r["expected_share"] == pytest.approx(change)


def test_a_position_that_is_not_reached_counts_as_changed():
    """Never left out: another list of options, and everything after it in that game."""
    old = rows(*[[0.5, 0.5]] * 4) + rows([0.5, 0.5], game=1)
    new = [dict(r) for r in old]
    new[2]["opts_sha256"] = "other"
    r = choices.compare(old, new)
    assert (r["compared"], r["lost"], r["positions"]) == (3, 2, 5) and r["expected_share"] == pytest.approx(0.4)
    r = choices.compare(old, old[:3] + old[4:])                                    # a game that is one decision shorter
    assert r["lost"] == 1
    r = choices.compare(old, old[:4])                                              # the last game cut off by the count
    assert r["lost"] == 0 and r["compared"] == 4


def test_the_same_code_gives_the_same_choices(tmp_path, capsys):
    out = tmp_path / "r.json"
    args = ["--version-file", str(golden.GOLDEN), "--positions", "60"]
    assert choices.main([*args, "--old", str(choices.ROOT), "--out", str(out)]) == 0
    r = json.loads(out.read_text())
    assert r["compared"] == 60 and r["expected_share"] == r["lost"] == r["inputs_changed"] == 0
    assert r["old"] == r["new"] and "WITHIN THE LIMIT" in capsys.readouterr().out


def test_without_another_checkout_nothing_is_compared(tmp_path, capsys):
    standin.make(tmp_path / "v1.pt", 3, schema="v1")
    assert choices.main(["--version-file", str(tmp_path / "v1.pt"), "--positions", "5"]) == 3
    assert "NOT COMPARED" in capsys.readouterr().out
    assert choices.main(["--version-file", str(tmp_path / "v1.pt"), "--positions", "5", "--old", str(tmp_path)]) == 2
    assert "not a folder of this project" in capsys.readouterr().err
    assert choices.main(["--version-file", str(tmp_path / "gone.pt")]) == 2
