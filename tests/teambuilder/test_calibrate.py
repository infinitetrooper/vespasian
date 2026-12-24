"""The preview estimate against real games (plan 4.9), on made-up judges. The formal sizes are C14's in `verify`."""
from __future__ import annotations

import json

import pytest

from vespasian.teambuilder import calibrate as ca
from vespasian.teambuilder import evolve as se
from vespasian.teambuilder.finalists import finalists
from vespasian.teambuilder.generate import accept_all
from vespasian.teambuilder.judge import SyntheticJudge
from vespasian.teambuilder.matchups import SyntheticMatchups
from vespasian.teambuilder.universe import SyntheticUniverse

U = SyntheticUniverse(1, n_species=40, n_moves=12, learn=8, n_items=8)
TRUTH = SyntheticJudge(U, 1)


def go(out, provider, **kw):
    return ca.calibrate(TRUTH, provider, U, accept_all, out, **{"teams": 20, "games": 6, "strata": ["random"], **kw})


@pytest.mark.parametrize("rank, skill, gap, want", [
    (0.60, 0.021, 0.08, "PASS"), (0.59, 0.5, 0.0, "WEAK"), (0.9, 0.02, 0.0, "WEAK"), (0.9, 0.5, 0.081, "WEAK"),
    (0.30, 0.001, 0.5, "WEAK"), (0.29, 0.5, 0.0, "FAIL"), (0.9, 0.0, 0.0, "FAIL")])
def test_the_verdict_marks(rank, skill, gap, want):
    assert ca.verdict(rank, skill, gap) == want


def test_measures_by_hand():
    estimates = {("a", "b"): 0.8, ("a", "c"): 0.55, ("b", "c"): 0.3}
    results = [{"a": a, "b": b, "score": s} for a, b, scores in
               (("a", "b", (1, 1, 0, 0.5)), ("a", "c", (1, 0)), ("b", "c", (0, 0))) for s in scores]
    m = ca.measure(["a", "b", "c"], estimates, results)
    brier = (0.04 + 0.04 + 0.64 + 0.09 + 0.2025 + 0.3025 + 0.09 + 0.09) / 8
    assert m["skill"] == pytest.approx(1 - brier / (7 * 0.25 / 8), abs=1e-6)
    assert m["favourite"] == {"pairs": 2, "games": 6, "score": pytest.approx(4.5 / 6)}
    assert m["games"] == 8 and m["unplayable"] == 0 and sum(b["n"] for b in m["bins"]) == 8
    assert ca.measure(["a", "b", "c"], estimates, [*results, {"a": "a", "b": "b", "score": None}]) == {**m, "unplayable": 1}


def test_a_good_estimate_passes_and_a_shuffled_one_fails(tmp_path):
    good = go(tmp_path / "good", SyntheticMatchups(SyntheticJudge(U, 1, noise=0.3)))["strata"]["random"]
    assert good["verdict"] == "PASS" and good["games"] == 190 * 6
    bad = go(tmp_path / "bad", ca.Shuffled(SyntheticMatchups(TRUTH)))["strata"]["random"]
    assert bad["verdict"] == "FAIL"
    text = (tmp_path / "bad" / "calibration.md").read_text()
    assert "FAIL" in text and "--matchups games" in text


def test_strata_are_added_to_the_same_judges_file_and_another_judge_is_refused(tmp_path):
    run = tmp_path / "run"
    go(run, SyntheticMatchups(TRUTH), strata=["random", "pool"])
    settings = se.Settings(survivors=20, children=30, immigrants=5, opponents=6, panel=8, generations=1)
    se.search(run, U, SyntheticMatchups(TRUTH), settings, 3, accept_all, log=lambda _: None)
    finalists(run, U, SyntheticMatchups(TRUTH), accept_all, count=20, top=20)
    go(run, SyntheticMatchups(TRUTH), strata=[], finalists_of=run, teams=6)
    d = json.loads((run / "calibration.json").read_text())
    assert set(d["strata"]) == {"random", "pool", "finalists"} and d["strata"]["finalists"]["teams"] == 6
    with pytest.raises(ValueError, match="another judge"):
        ca.calibrate(SyntheticJudge(U, 2), SyntheticMatchups(TRUTH), U, accept_all, run, teams=4, games=2, strata=["random"])
    with pytest.raises(ValueError, match="stratum"):
        go(tmp_path / "x", SyntheticMatchups(TRUTH), strata=["best"])


def test_finalists_are_spread_evenly():
    assert ca.spread_evenly(list(range(100)), 5) == [0, 25, 50, 74, 99]
    assert ca.spread_evenly([1, 2], 5) == [1, 2]


def test_the_shuffle_spread_names_the_number_of_shuffles():
    assert [ca.shuffles_for(sd) for sd in (0.02, 0.03, 0.05, 0.06)] == [1, 2, 2, 4]
