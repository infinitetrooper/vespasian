"""Checks 6.7 (plateau), 6.10 (step-down) and 6.11 (rollback rule): the league's long-run state machine [A9, C21, C22].

Fed one gate outcome per check, it decides what the loop must do, in this order when several apply (reading 9):
  promote   the check passed: a new version. Resets the failed-check count.
  stepdown  exactly the 6th failed check in a row: halve the learning rate and the exploration (entropy) bonus. At
            most 3 step-downs in the whole run. Nothing more happens at failures 7-11.
  rollback  the challenger scored below 45% against the current best at two checks in a row (exactly 45% is not
            below): reload the best version's weights and optimiser state. The count of checks below 45% is not reset
            by a rollback (the plan: a rollback "doesn't reset any count"; reading 8), so a third such check in a row
            rolls back again. Both checks still count as failed for the plateau rule.
  stop      12 failed checks in a row: the run halts cleanly (state "plateau"); nothing is deleted and it can be
            continued (continue_after_plateau resets the failed-check count, not the step-down level or rollback
            count; reading 10). A rollback on the 12th failure comes before the stop, so a continued run starts from
            the best version.
Neither step-downs nor rollbacks reset the failed-check count. The state is plain JSON, saved atomically, and its
`stamp()` is written into every checkpoint so the counts and current values survive a restart.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
from pathlib import Path

from vespasian.league import gate
from vespasian.verify.thresholds6 import THRESHOLDS as _T

FORMAT = "vespasian-league-state-v1"
PLATEAU = _T["6.7"]["plateau"]                  # 12
STEPDOWN_AT = _T["6.10"]["stepdown_at"]          # 6
MAX_STEPDOWNS = _T["6.10"]["max_stepdowns"]      # 3
FACTOR = _T["6.10"]["factor"]                    # 0.5
BELOW_RATE = _T["6.11"]["below_rate"]            # 0.45
IN_A_ROW = _T["6.11"]["in_a_row"]                # 2
ACTION_ORDER = ("promote", "stepdown", "rollback", "stop")

_FIELDS = ("lr0", "entropy0", "lr", "entropy_coef", "consecutive_failures", "stepdowns", "below45_streak",
           "rollbacks", "promotions", "checks", "last_check", "stopped", "history", "segments")
_STAMP = ("stepdowns", "lr", "entropy_coef", "consecutive_failures", "below45_streak", "rollbacks", "checks",
          "promotions", "stopped")


class Halted(RuntimeError):
    """The run has stopped on the plateau rule; continue_after_plateau() is needed before another check."""


def _positive_float(name, x) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x <= 0:
        raise ValueError(f"{name} must be a positive finite number, got {x!r}")
    return float(x)


class LeagueState:
    def __init__(self, **fields):
        missing = [f for f in _FIELDS if f not in fields]
        if missing:
            raise ValueError(f"league state lacks {missing}")
        for f in _FIELDS:
            setattr(self, f, fields[f])

    # ---- creation and persistence -------------------------------------------------------------------------------
    @classmethod
    def new(cls, lr: float, entropy_coef: float) -> "LeagueState":
        lr = _positive_float("lr", lr)
        ent = _positive_float("entropy_coef", entropy_coef)
        return cls(lr0=lr, entropy0=ent, lr=lr, entropy_coef=ent, consecutive_failures=0, stepdowns=0,
                   below45_streak=0, rollbacks=0, promotions=0, checks=0, last_check=0, stopped=None, history=[],
                   segments=[{"from_check": 1, "reason": "start"}])

    def to_json(self) -> dict:
        d = {"format": FORMAT}
        for f in _FIELDS:
            d[f] = json.loads(json.dumps(getattr(self, f)))
        return d

    @classmethod
    def from_json(cls, d: dict) -> "LeagueState":
        if d.get("format") != FORMAT:
            raise ValueError(f"not a league state ({FORMAT}): format is {d.get('format')!r}")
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
        """What every checkpoint carries: the step-down level and current values, and every count."""
        return {k: getattr(self, k) for k in _STAMP}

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
            else:
                raise ValueError(f"check {c}: a failed check needs its rule ('best' or 'older:<versions>'), "
                                 f"got {rule!r}")

    def on_gate(self, outcome: dict) -> list:
        """Apply one check's outcome; return the actions for the loop, in ACTION_ORDER."""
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
            self.consecutive_failures += 1
            self.below45_streak = self.below45_streak + 1 if below else 0
            if self.consecutive_failures == STEPDOWN_AT and self.stepdowns < MAX_STEPDOWNS:
                self.lr = self.lr * FACTOR
                self.entropy_coef = self.entropy_coef * FACTOR
                self.stepdowns += 1
                actions.append("stepdown")
            if self.below45_streak >= IN_A_ROW:
                self.rollbacks += 1
                actions.append("rollback")
            if self.consecutive_failures >= PLATEAU:
                self.stopped = "plateau"
                actions.append("stop")
        self.checks += 1
        self.last_check = outcome["check"]
        self.history.append({"check": outcome["check"], "promoted": outcome["promoted"],
                             "best_score": float(score), "best_games": int(games),
                             "best_rate": gate.rate(score, games), "failed_rule": outcome["failed_rule"],
                             "below45": below, "actions": list(actions), "stepdown": "stepdown" in actions,
                             "rollback": "rollback" in actions, "consecutive_failures": self.consecutive_failures,
                             "below45_streak": self.below45_streak, "stepdowns": self.stepdowns,
                             "lr": self.lr, "entropy_coef": self.entropy_coef})
        assert actions == [a for a in ACTION_ORDER if a in actions]
        return actions

    def continue_after_plateau(self, reason: str) -> None:
        """Continue a run that stopped on the plateau rule: resets the failed-check count only (reading 10)."""
        if self.stopped is None:
            raise ValueError("the run has not stopped; nothing to continue")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("give the reason for continuing")
        self.stopped = None
        self.consecutive_failures = 0
        self.segments.append({"from_check": self.last_check + 1, "reason": reason})
