"""Game results [C2]: scores and the draw/cap-rate alert (checks 1.8a scoring, 1.8c).

    score(result) -> {"p1": float, "p2": float}
        result = {"winner": "p1" | "p2" | None, "reason": "win" | "tie" | "turncap"} (the shape
        engine/src/game.js records). A win is 1 / 0; an engine tie or a game stopped at the 150-turn cap
        is a draw worth 0.5 to each side. An inconsistent result (a winner with reason tie/turncap, no
        winner with reason win, an unknown reason or winner) raises ValueError.
    is_draw(result) -> bool

    DrawMonitor(alert_dir, threshold=0.01)
        .add(result)  count one finished game
        .check() -> bool  True when an alert was written by this call. An alert is written when
            (ties + capped games) / games is strictly above the threshold: a file
            draw-rate-alert-<UTC time>-<n>.json in alert_dir holding {games, draws, ties, capped, rate,
            threshold, at}. The rule is "alert, not stop" [C2]: check() never raises and never stops
            anything, even when the alert can't be written (then .last_error says why and it returns False).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

DRAW_VALUE = 0.5                # [C2]
DRAW_ALERT_THRESHOLD = 0.01     # [C2] alert above 1% of games
SIDES = ("p1", "p2")


def score(result: dict) -> dict:
    winner, reason = result.get("winner"), result.get("reason")
    if reason == "win":
        if winner not in SIDES:
            raise ValueError(f"result with reason 'win' needs a winner p1/p2, got {winner!r}")
        return {s: (1.0 if s == winner else 0.0) for s in SIDES}
    if reason in ("tie", "turncap"):
        if winner is not None:
            raise ValueError(f"result with reason {reason!r} can't have a winner ({winner!r})")
        return {s: DRAW_VALUE for s in SIDES}
    raise ValueError(f"unknown result reason {reason!r}")


def is_draw(result: dict) -> bool:
    return result.get("reason") in ("tie", "turncap")


class DrawMonitor:
    def __init__(self, alert_dir, threshold: float = DRAW_ALERT_THRESHOLD):
        self.alert_dir = Path(alert_dir)
        self.threshold = float(threshold)
        self.games = 0
        self.ties = 0
        self.capped = 0
        self.unreadable = 0
        self.alerts = 0
        self.last_error: str | None = None

    @property
    def draws(self) -> int:
        return self.ties + self.capped

    @property
    def rate(self) -> float:
        return self.draws / self.games if self.games else 0.0

    def add(self, result: dict) -> None:
        try:
            self.games += 1
            reason = result.get("reason")
            if reason == "tie":
                self.ties += 1
            elif reason == "turncap":
                self.capped += 1
            elif reason != "win":
                self.unreadable += 1
        except Exception as e:  # never stops the run
            self.unreadable += 1
            self.last_error = f"add: {type(e).__name__}: {e}"

    def check(self) -> bool:
        try:
            if not self.games or self.rate <= self.threshold:
                return False
            now = datetime.now(timezone.utc)
            body = {"games": self.games, "draws": self.draws, "ties": self.ties, "capped": self.capped,
                    "rate": self.draws / self.games, "threshold": self.threshold,
                    "at": now.isoformat(timespec="seconds")}
            self.alert_dir.mkdir(parents=True, exist_ok=True)
            p = self.alert_dir / f"draw-rate-alert-{now.strftime('%Y%m%dT%H%M%S%fZ')}-{os.getpid()}-{self.alerts + 1}.json"
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(json.dumps(body, indent=1))
            tmp.replace(p)
            self.alerts += 1
            return True
        except Exception as e:  # alert, not stop [C2]
            self.last_error = f"check: {type(e).__name__}: {e}"
            return False
