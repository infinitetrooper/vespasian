"""The throughput-drop alert (check 7.6): decisions per second below half of the norm for 15 minutes of training.

Monitoring only: it writes an alert (through the alert callable it is given) and changes nothing in the run.

Reading 10 (docs/verification/phase-7.md): rates are decisions per second over each whole minute of training time
(time while training was paused for a gate check, stopped or in a disk pause is left out, from both the norm and the
window); the norm is the median per-minute rate over the 2 h of training time before the 15-minute window; the alert
fires once when every minute of the window is strictly below half the norm, and re-arms after a minute at or above
half. No alert until there are 2 h + 15 min of training time.
"""
from __future__ import annotations

import statistics
import time

from vespasian.verify.thresholds7 import THRESHOLDS

_T = THRESHOLDS["7.6"]
RATIO = float(_T["ratio"])
WINDOW_S = float(_T["window_s"])
NORM_S = float(_T["norm_s"])
MINUTE_S = float(_T["minute_s"])


class ThroughputAlert:
    def __init__(self, alert, *, ratio=RATIO, window_s=WINDOW_S, norm_s=NORM_S, minute_s=MINUTE_S,
                 clock=time.monotonic):
        self.alert = alert
        self.ratio = float(ratio)
        self.minute_s = float(minute_s)
        self.window_n = int(round(float(window_s) / self.minute_s))
        self.norm_n = int(round(float(norm_s) / self.minute_s))
        self.clock = clock
        self.minutes: list = []           # decisions per second, one per whole minute of training time
        self._prev = None                 # (t, decisions_total) of the last sample
        self._acc_t = 0.0                 # training seconds in the minute being filled
        self._acc_n = 0.0                 # decisions in it
        self.armed = True
        self.alerts = 0
        self._norm = None
        self._window_max = None

    def sample(self, t, decisions_total, training=True) -> None:
        t, total = float(t), float(decisions_total)
        prev, self._prev = self._prev, (t, total)
        if prev is None or not training:
            return
        dt, dn = t - prev[0], total - prev[1]
        if dt <= 0:
            return
        rate = dn / dt
        while dt > 0:
            room = self.minute_s - self._acc_t
            take = min(room, dt)
            self._acc_t += take
            self._acc_n += rate * take
            dt -= take
            if self._acc_t >= self.minute_s - 1e-9:
                self._close_minute(self._acc_n / self._acc_t)
                self._acc_t, self._acc_n = 0.0, 0.0

    def _close_minute(self, rate: float) -> None:
        self.minutes.append(rate)
        if len(self.minutes) > self.norm_n + self.window_n:
            del self.minutes[: len(self.minutes) - (self.norm_n + self.window_n)]
        if len(self.minutes) <= self.window_n:
            return
        norm_part = self.minutes[-(self.norm_n + self.window_n):-self.window_n]
        self._norm = statistics.median(norm_part)
        window = self.minutes[-self.window_n:]
        self._window_max = max(window)
        limit = self.ratio * self._norm
        if not self.armed and rate >= limit:
            self.armed = True
        if len(self.minutes) < self.norm_n + self.window_n:
            return
        if self.armed and all(r < limit for r in window):
            self.armed = False
            self.alerts += 1
            self.alert("throughput_drop",
                       f"decisions per second fell below {self.ratio:.0%} of the norm ({self._norm:.1f}/s) for every "
                       f"minute of the last {self.window_n} minutes of training (highest {self._window_max:.1f}/s); "
                       f"monitoring only, nothing was paused or changed",
                       norm=self._norm, window_max=self._window_max, window_min=min(window), limit=limit,
                       ratio=self.ratio, window_minutes=self.window_n, norm_minutes=self.norm_n)

    def state(self) -> dict:
        return {"norm": self._norm, "window_max": self._window_max, "armed": self.armed, "alerts": self.alerts,
                "minutes": len(self.minutes)}
