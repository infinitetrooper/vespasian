"""Check 6.1: the gate rule [A7, C4].

A snapshot of the learner (the challenger) becomes the next official version only if:
  1. it scores at least 55% against the current best over one check (1,000 games = 500 team-swapped pairs), and
  2. after that passes, it is never below 45% against any of the older versions A7 selects (exactly 45% passes).
Draws (ties and 150-turn caps) count half. Rates are compared exactly as fractions, so 550 of 1,000 passes and 549.5
fails with no rounding doubt (docs/verification/phase-6.md, reading 1).

A7's choice of older versions (reading 2): the league is every promoted version including the current best; the
older versions are the others. Up to 10 are all played; with more, the 5 newest plus 5 spread evenly through the rest
(oldest included), at positions (i x (m - 1) + 2) // 4 for i = 0..4 over the m remaining.

One check (reading 3 and 4): training is paused before the first game and resumed after the last (also when a game
fails); both sides sample trimmed [C4]; the check's one gate schedule is played against the best and, only if that
passes, against every selected older version (all of them, even after one has failed, so the record is complete).

MD V2 (docs/v2-plan.md 2.7): with run_check(..., rules_of, slice_floor) the games against the best with open and with closed
sheets must also each score at least their floor (judge_slices). A failed slice fails the check ("slice:closed") and the
older versions are not played. Such a check is left out of the count that ends the run (state.py). Without a floor nothing
changes.
"""
from __future__ import annotations

import numbers
from fractions import Fraction
from typing import Callable, Sequence

from vespasian.verify.thresholds6 import THRESHOLDS as _T

_M = _T["6.1"]
BEST_MIN = Fraction(str(_M["best_min_rate"]))        # 11/20
OLDER_MIN = Fraction(str(_M["older_min_rate"]))      # 9/20
DRAW = _M["draw_value"]
PAIRS = _M["pairs"]
MAX_OLDER = _M["max_older"]
NEWEST = _M["newest"]
SPREAD = _M["spread"]
SAMPLING = "trimmed"                                  # both sides of every gate game [C4]


class ScheduleError(ValueError):
    """A check's schedule is not `pairs` team-swapped pairs as 6.1 requires."""


# ---- scores and the two pass marks ------------------------------------------------------------------------------
def _game_value(x) -> Fraction:
    if isinstance(x, bool) or not isinstance(x, numbers.Real):
        raise ValueError(f"a game result must be 1 (win), 0 (loss) or 0.5 (draw), got {x!r}")
    if x not in (0, DRAW, 1):
        raise ValueError(f"a game result must be 1 (win), 0 (loss) or 0.5 (draw), got {x!r}")
    return Fraction(x)


def score(results: Sequence) -> float:
    """Total score of per-game results: 1 win, 0 loss, 0.5 draw (ties and 150-turn caps). Anything else is refused."""
    return float(sum((_game_value(x) for x in results), Fraction(0)))


def _rate(score_: float, games: int) -> Fraction:
    if isinstance(games, bool) or not isinstance(games, numbers.Integral) or games <= 0:
        raise ValueError(f"games must be a positive integer, got {games!r}")
    if isinstance(score_, bool) or not isinstance(score_, numbers.Real):
        raise ValueError(f"score must be a number, got {score_!r}")
    s = Fraction(score_)
    if s < 0 or s > games:
        raise ValueError(f"score {score_} is outside 0..{games}")
    return s / int(games)


def rate(score_: float, games: int) -> float:
    return float(_rate(score_, games))


def passes_best(score_: float, games: int) -> bool:
    """score / games >= 55%, compared exactly."""
    return _rate(score_, games) >= BEST_MIN


def passes_older(score_: float, games: int) -> bool:
    """score / games not below 45% (exactly 45% passes), compared exactly."""
    return _rate(score_, games) >= OLDER_MIN


def below(score_: float, games: int, mark) -> bool:
    """score / games strictly below `mark` (a rate such as 0.45), compared exactly (used by the rollback rule)."""
    return _rate(score_, games) < Fraction(str(mark))


# ---- A7: which older versions a check plays ---------------------------------------------------------------------
def select_older(league: Sequence[int], best: int) -> list:
    """A7: every older version if there are at most 10, else the 5 newest plus 5 spread through the rest."""
    versions = list(league)
    if len(set(versions)) != len(versions):
        raise ValueError(f"league has duplicate versions: {versions}")
    if best not in versions:
        raise ValueError(f"the best version {best} is not in the league")
    older = sorted(v for v in versions if v != best)
    if len(older) <= MAX_OLDER:
        return older
    newest = older[-NEWEST:]
    rest = older[:-NEWEST]
    m = len(rest)
    spread = [rest[(i * (m - 1) + 2) // 4] for i in range(SPREAD)]
    assert len(set(spread)) == SPREAD and spread == sorted(spread)
    return spread + newest


# ---- the check's schedule -------------------------------------------------------------------------------------------
def validate_pairs(schedule: Sequence[dict], pairs: int = PAIRS) -> None:
    """Raise ScheduleError unless the schedule is `pairs` team-swapped pairs: each pair exactly twice (halves 0 and
    1) with the two teams reversed, side A in the same seat for both games of a pair and alternating seats from pair
    to pair (pair 0: p1), every battle seed distinct, one kind and index throughout."""
    games = list(schedule)
    if len(games) != 2 * pairs:
        raise ScheduleError(f"a check is {pairs} pairs = {2 * pairs} games; this schedule has {len(games)}")
    try:
        kinds = {(g["kind"], g["index"]) for g in games}
        by_pair: dict = {}
        for g in games:
            by_pair.setdefault(g["pair"], []).append(g)
        battle = [g["battle_seed"] for g in games]
    except (KeyError, TypeError) as e:
        raise ScheduleError(f"a game lacks a schedule field: {e}") from None
    if len(kinds) != 1:
        raise ScheduleError(f"a check's games come from one schedule; found {sorted(kinds)}")
    if sorted(by_pair) != list(range(pairs)):
        raise ScheduleError(f"pairs must be numbered 0..{pairs - 1}, each appearing twice")
    if len(set(battle)) != len(battle):
        raise ScheduleError("battle seeds repeat inside the check")
    for k in range(pairs):
        gs = by_pair[k]
        if len(gs) != 2 or sorted(g["half"] for g in gs) != [0, 1]:
            raise ScheduleError(f"pair {k} must appear exactly twice (halves 0 and 1); it appears {len(gs)} times")
        g0, g1 = sorted(gs, key=lambda g: g["half"])
        ta, tb = g0["team_seed"]["A"], g0["team_seed"]["B"]
        if ta == tb:
            raise ScheduleError(f"pair {k}: both sides have the same team")
        if (g1["team_seed"]["A"], g1["team_seed"]["B"]) != (tb, ta):
            raise ScheduleError(f"pair {k}: the second game does not reverse the teams")
        want = "p1" if k % 2 == 0 else "p2"
        for g in (g0, g1):
            seat = g["seat_of"]
            if seat.get("A") != want or seat.get("B") != ("p2" if want == "p1" else "p1"):
                raise ScheduleError(f"pair {k}: side A must sit in {want} for both games (seats alternate by pair); "
                                    f"got {seat}")


# ---- the open and the closed games of a check ---------------------------------------------------------------------------
def judge_slices(results: Sequence[dict], floor: dict) -> dict:
    """results: [{"rules": "open" | "closed", "score"}] -> {"open": {"games", "score", "rate", "pass"}, "closed": ...}.
    A slice passes at or above its floor, compared exactly; one without games shows nothing and does not pass."""
    by: dict = {"open": [], "closed": []}
    for r in results:
        if r["rules"] not in by:
            raise ValueError(f"a game's sheets are open or closed, got {r['rules']!r}")
        by[r["rules"]].append(r["score"])
    out = {}
    for name, scores in by.items():
        s, n = score(scores), len(scores)
        out[name] = {"games": n, "score": s, "rate": rate(s, n) if n else None,
                     "pass": n > 0 and not below(s, n, floor[name])}
    return out


# ---- one check ---------------------------------------------------------------------------------------------------------
def _vs(opponent, scores: Sequence, expected_games: int, passed_fn: Callable) -> dict:
    scores = list(scores)
    if len(scores) != expected_games:
        raise ValueError(f"play against {opponent} returned {len(scores)} results for {expected_games} games")
    s = score(scores)
    return {"opponent": opponent, "games": len(scores), "score": s, "rate": rate(s, len(scores)),
            "passed": passed_fn(s, len(scores))}


def run_check(check: int, best, league: Sequence[int], schedule: Sequence[dict], play: Callable,
              pause: Callable, resume: Callable, *, pairs: int = PAIRS, rules_of: Callable | None = None,
              slice_floor: dict | None = None) -> dict:
    """One gate check of the challenger.

    play(opponent, schedule, sampling) plays the schedule against `opponent` and returns the challenger's per-game
    scores (1 / 0.5 / 0). pause() is called before the first game and resume() after the last, also on error.
    `pairs` is the plan's 500 in every formal check; only a development run passes a smaller count (its schedule is
    the first `pairs` pairs of the same gate schedule, vespasian/league/schedule.py).
    slice_floor {"open", "closed"} (MD V2) also asks for each kind of sheets; rules_of(game) says which a game has.
    """
    validate_pairs(schedule, pairs=pairs)
    kind, index = schedule[0]["kind"], schedule[0]["index"]
    if kind != "gate" or index != check:
        raise ScheduleError(f"check {check} must play gate schedule {check}; got {kind} schedule {index}")
    older_selected = select_older(league, best)
    games = len(schedule)

    pause()
    try:
        scores = list(play(best, schedule, SAMPLING))
        vs_best = _vs(best, scores, games, passes_best)
        failed_slices = []
        if slice_floor is not None:
            vs_best["slices"] = judge_slices([{"rules": rules_of(g), "score": s} for g, s in zip(schedule, scores)],
                                             slice_floor)
            failed_slices = [k for k, v in vs_best["slices"].items() if not v["pass"]]
        vs_older = []
        if vs_best["passed"] and not failed_slices:
            for v in older_selected:
                vs_older.append(_vs(v, play(v, schedule, SAMPLING), games, passes_older))
    finally:
        resume()

    failed_older = [o["opponent"] for o in vs_older if not o["passed"]]
    if not vs_best["passed"]:
        failed_rule = "best"
    elif failed_slices:
        failed_rule = "slice:" + ",".join(failed_slices)
    elif failed_older:
        failed_rule = "older:" + ",".join(str(v) for v in failed_older)
    else:
        failed_rule = None
    return {"check": check, "best": best, "vs_best": vs_best, "vs_older": vs_older,
            "older_selected": older_selected, "promoted": failed_rule is None, "failed_rule": failed_rule,
            "best_score": vs_best["score"], "best_games": vs_best["games"], "sampling": SAMPLING}
