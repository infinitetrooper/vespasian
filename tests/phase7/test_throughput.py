"""Check 7.6: a throughput-drop alert when decisions per second fall below half of the norm for 15 minutes
(vespasian/ops/throughput.py). Part B. Written before the code.

Interface:
    throughput.ThroughputAlert(alert, *, ratio=0.5, window_s=900, norm_s=7200, minute_s=60, clock=time.monotonic)
        alert(kind, message, **data) is how the alert is written (the after step binds alerts.write_alert)
        .sample(t, decisions_total, training=True)
            t: seconds (monotonic); decisions_total: the run's cumulative count of decisions with facts.
            Per-minute rates are formed from the samples (decisions over each whole minute of training time);
            minutes where training was False (paused for a gate check, stopped, disk pause) are left out of both
            the norm and the window. The norm is the median per-minute rate over the norm_s of training time before
            the window. The alert fires once, with kind "throughput_drop", when every minute of the last window_s
            of training time is below ratio * norm (strictly); it re-arms after a minute at or above ratio * norm.
            No alert until there are norm_s + window_s of training time.
        .state() -> {"norm", "window_max", "armed", "alerts", "minutes"}
"""
from __future__ import annotations


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _feed(ta, start_t, start_total, minutes, rate_per_s, training=True, step_s=10.0):
    t, total = start_t, start_total
    for _ in range(int(minutes * 60 / step_s)):
        t += step_s
        total += rate_per_s * step_s if training else 0
        ta.sample(t, total, training=training)
    return t, total


def _make():
    from vespasian.ops import throughput

    alerts = []
    ta = throughput.ThroughputAlert(lambda kind, message, **d: alerts.append((kind, message, d)))
    return ta, alerts


def test_a_drop_to_40_percent_for_16_minutes_alerts_once():
    ta, alerts = _make()
    t, n = _feed(ta, 0.0, 0, 120, 800.0)
    t, n = _feed(ta, t, n, 16, 320.0)
    assert [a[0] for a in alerts] == ["throughput_drop"]
    d = alerts[0][2]
    assert abs(d["norm"] - 800.0) < 1e-6 and d["window_max"] < 400.0
    t, n = _feed(ta, t, n, 30, 320.0)
    assert len(alerts) == 1, "one alert per drop"


def test_a_drop_shorter_than_15_minutes_does_not_alert():
    ta, alerts = _make()
    t, n = _feed(ta, 0.0, 0, 120, 800.0)
    t, n = _feed(ta, t, n, 14, 320.0)
    t, n = _feed(ta, t, n, 10, 800.0)
    assert alerts == []


def test_exactly_half_does_not_alert():
    ta, alerts = _make()
    t, n = _feed(ta, 0.0, 0, 120, 800.0)
    t, n = _feed(ta, t, n, 20, 400.0)
    assert alerts == []


def test_no_alert_before_the_norm_exists():
    ta, alerts = _make()
    t, n = _feed(ta, 0.0, 0, 60, 800.0)
    t, n = _feed(ta, t, n, 30, 100.0)
    assert alerts == []


def test_paused_minutes_are_not_a_drop_and_do_not_lower_the_norm():
    ta, alerts = _make()
    t, n = _feed(ta, 0.0, 0, 60, 800.0)
    t, n = _feed(ta, t, n, 45, 0.0, training=False)         # a long gate check: no training decisions
    t, n = _feed(ta, t, n, 60, 800.0)
    assert alerts == []
    assert abs(ta.state()["norm"] - 800.0) < 1e-6
    t, n = _feed(ta, t, n, 16, 300.0)
    assert len(alerts) == 1


def test_it_re_arms_after_recovery():
    ta, alerts = _make()
    t, n = _feed(ta, 0.0, 0, 120, 800.0)
    t, n = _feed(ta, t, n, 16, 300.0)
    t, n = _feed(ta, t, n, 5, 800.0)
    assert ta.state()["armed"] is True
    t, n = _feed(ta, t, n, 16, 300.0)
    assert len(alerts) == 2
