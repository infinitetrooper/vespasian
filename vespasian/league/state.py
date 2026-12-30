"""Checks 6.7 (plateau), 6.10 (no step-down) and 6.11 (rollback rule): the league's long-run state machine [A9, C22].

Fed one gate outcome per check, it decides what the loop must do, in this order when several apply (reading 9):
  promote   the check passed: a new version. Resets the failed-check count.
  rollback  the challenger scored below 45% against the current best at two checks in a row (exactly 45% is not
            below): reload the best version's weights and optimiser state. The count of checks below 45% is not reset
            by a rollback (the plan: a rollback "doesn't reset any count"; reading 8), so a third such check in a row
            rolls back again. Both checks still count as failed for the plateau rule.
  stop      12 failed checks in a row (or the run's own number, MD V2's gate.plateau: 20): the run halts cleanly (state "plateau"); nothing is deleted and it can be
            continued (continue_after_plateau resets the failed-check count, not the rollback
            count; reading 10). A rollback on the last failure comes before the stop, so a continued run starts from
            the best version.
A check that failed on a slice only (MD V2: at least 55% in all, but too little with one kind of sheets) is left out of the
count of those: it neither adds to it nor sets it back. The learner did improve, so it says nothing of a plateau; and a run
that goes on failing its other checks still ends (simulation: docs/verification/v2/w12b.md). But a run whose checks fail on a
slice every time would never end: at 12 of them in a row it stops with a reason of its own, "slice_floor". Any other check, a
promotion or a continue begins that count again. It is read from the history, so a run without slices saves what it always did.
Failures 1-11 ask for nothing else: the step-down of [C21] (learning rate and entropy bonus halved at the 6th failure) was
removed by user decision 2026-12-22 (docs/decisions.md): ppo.next_lr is the only thing that changes the learning rate, and
the entropy bonus stays at its configured value. This state therefore holds neither; the rate lives in the optimiser state.
A rollback doesn't reset the failed-check count. The state is plain JSON, saved atomically, and its `stamp()` is written
into every checkpoint so the counts survive a restart. A state saved by a version that had the step-down (FORMAT v1) is
refused with a message that says so.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from vespasian.league import gate
from vespasian.verify.thresholds6 import THRESHOLDS as _T

FORMAT = "vespasian-league-state-v2"
FORMAT_WITH_STEPDOWN = "vespasian-league-state-v1"
PLATEAU = _T["6.7"]["plateau"]                  # 12
SLICES_IN_A_ROW = PLATEAU                       # MD V2: checks in a row that failed on a slice only
SLICE_STOP = "slice_floor"                      # ... and the reason of that stop
GAIN_STOP = "rating_gain"                       # the stop of a run with gate.min_gain (rating.gains, halt)
BELOW_RATE = _T["6.11"]["below_rate"]            # 0.45
IN_A_ROW = _T["6.11"]["in_a_row"]                # 2
ACTION_ORDER = ("promote", "rollback", "stop")

_FIELDS = ("consecutive_failures", "below45_streak", "rollbacks", "promotions", "checks", "last_check", "stopped",
           "history", "segments")
_STAMP = ("consecutive_failures", "below45_streak", "rollbacks", "checks", "promotions", "stopped")


class Halted(RuntimeError):
    """The run has stopped on the plateau rule, on SLICE_STOP or on GAIN_STOP; continue_after_plateau() is needed before another check."""


class LeagueState:
    def __init__(self, **fields):
        missing = [f for f in _FIELDS if f not in fields]
        if missing:
            raise ValueError(f"league state lacks {missing}")
        for f in _FIELDS:
            setattr(self, f, fields[f])

    # ---- creation and persistence -------------------------------------------------------------------------------
    @classmethod
    def new(cls) -> "LeagueState":
        return cls(consecutive_failures=0, below45_streak=0, rollbacks=0, promotions=0, checks=0, last_check=0,
                   stopped=None, history=[], segments=[{"from_check": 1, "reason": "start"}])

    def to_json(self) -> dict:
        d = {"format": FORMAT}
        for f in _FIELDS:
            d[f] = json.loads(json.dumps(getattr(self, f)))
        return d

    @classmethod
    def from_json(cls, d: dict) -> "LeagueState":
        if d.get("format") == FORMAT_WITH_STEPDOWN:
            raise ValueError(f"this run was saved by a version that still had the step-down rule ({FORMAT_WITH_STEPDOWN}); "
                             f"the rule was removed on 2026-12-22 and such a run cannot be continued: start a new run "
                             f"folder")
        if d.get("format") != FORMAT:
            raise ValueError(f"not a league state ({FORMAT}): format is {d.get('format')!r}")
        extra = sorted(set(d) - set(_FIELDS) - {"format"})
        if extra:
            raise ValueError(f"the league state holds unknown fields {extra}")
        return cls(**{f: json.loads(json.dumps(d[f])) for f in _FIELDS if f in d})

    def save(self, path) -> Path:
        """Atomic: written to a temporary file in the same folder, flushed to disk, then renamed over `path`."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(self.to_json(), fh, indent=1, sort_keys=True)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
            raise
        return path

    @classmethod
    def load(cls, path) -> "LeagueState":
        return cls.from_json(json.loads(Path(path).read_text()))

    def stamp(self) -> dict:
        """What every checkpoint carries: every count."""
        return {k: getattr(self, k) for k in _STAMP}

    def slice_failures(self) -> int:
        """How many of the last checks in a row, since the start or the last continue, failed on a slice only."""
        n = 0
        for h in reversed(self.history):
            if h["check"] < self.segments[-1]["from_check"] or not str(h["failed_rule"]).startswith("slice:"):
                break
            n += 1
        return n

    # ---- the rules ---------------------------------------------------------------------------------------------------
    def _validate(self, o: dict) -> None:
        for k in ("check", "promoted", "best_score", "best_games", "failed_rule"):
            if k not in o:
                raise ValueError(f"gate outcome lacks {k!r}")
        c = o["check"]
        if isinstance(c, bool) or not isinstance(c, int):
            raise ValueError(f"check must be an integer, got {c!r}")
        if c != self.last_check + 1:
            raise ValueError(f"gate outcomes must come in order: expected check {self.last_check + 1}, got {c}")
        if not isinstance(o["promoted"], bool):
            raise ValueError(f"promoted must be True or False, got {o['promoted']!r}")
        best_passed = gate.passes_best(o["best_score"], o["best_games"])   # also validates score and games
        rule = o["failed_rule"]
        if o["promoted"]:
            if rule is not None or not best_passed:
                raise ValueError(f"check {c}: promoted needs a passing score against the best and no failed rule "
                                 f"(score {o['best_score']} of {o['best_games']}, rule {rule!r})")
        else:
            if rule == "best":
                if best_passed:
                    raise ValueError(f"check {c}: failed rule 'best' but the score against the best passes")
            elif isinstance(rule, str) and rule.startswith("older:") and len(rule) > len("older:"):
                if not best_passed:
                    raise ValueError(f"check {c}: older versions are played only after the best passes")
            elif isinstance(rule, str) and rule.startswith("slice:") and len(rule) > len("slice:"):
                if not best_passed:             # MD V2: the open or the closed games against the best below their floor
                    raise ValueError(f"check {c}: a slice is judged only after the best passes")
            else:
                raise ValueError(f"check {c}: a failed check needs its rule ('best', 'slice:<sheets>' or 'older:<versions>'), "
                                 f"got {rule!r}")

    def on_gate(self, outcome: dict, plateau: int = PLATEAU) -> list:
        """Apply one check's outcome; return the actions for the loop, in ACTION_ORDER. plateau: the failed checks in a row
        that stop the run. SLICES_IN_A_ROW does not move with it."""
        if self.stopped is not None:
            raise Halted(f"the run stopped ({self.stopped}) after check {self.last_check}; continue it first")
        self._validate(outcome)
        score, games = outcome["best_score"], outcome["best_games"]
        below = gate.below(score, games, BELOW_RATE)
        actions = []
        if outcome["promoted"]:
            self.promotions += 1
            self.consecutive_failures = 0
            self.below45_streak = 0
            actions.append("promote")
        else:
            if not outcome["failed_rule"].startswith("slice:"):
                self.consecutive_failures += 1
            self.below45_streak = self.below45_streak + 1 if below else 0
            if self.below45_streak >= IN_A_ROW:
                self.rollbacks += 1
                actions.append("rollback")
            if self.consecutive_failures >= plateau:
                self.stopped = "plateau"
                actions.append("stop")
            if outcome["failed_rule"].startswith("slice:") and self.slice_failures() + 1 >= SLICES_IN_A_ROW:
                self.stopped = SLICE_STOP
                actions.append("stop")
        self.checks += 1
        self.last_check = outcome["check"]
        self.history.append({"check": outcome["check"], "promoted": outcome["promoted"],
                             "best_score": float(score), "best_games": int(games),
                             "best_rate": gate.rate(score, games), "failed_rule": outcome["failed_rule"],
                             "below45": below, "actions": list(actions),
                             "rollback": "rollback" in actions, "consecutive_failures": self.consecutive_failures,
                             "below45_streak": self.below45_streak})
        assert actions == [a for a in ACTION_ORDER if a in actions]
        return actions

    def halt(self, reason: str) -> None:
        """Stop after the check just applied, for a reason judged outside this state (GAIN_STOP)."""
        self.stopped = reason
        self.history[-1]["actions"].append("stop")

    def continue_after_plateau(self, reason: str) -> None:
        """Continue a run that stopped on the plateau rule, SLICE_STOP or GAIN_STOP: resets the count of failed checks (reading 10)."""
        if self.stopped is None:
            raise ValueError("the run has not stopped; nothing to continue")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("give the reason for continuing")
        self.stopped = None
        self.consecutive_failures = 0
        self.segments.append({"from_check": self.last_check + 1, "reason": reason})
