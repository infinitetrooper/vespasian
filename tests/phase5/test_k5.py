"""Check 5.11: K, the number of updates between Phase 6's gates, computed by code from 5.10's run log (never by hand).
Written before the code.

Contract (vespasian/selfplay/kfix.py):
    k_from_log(metrics_path) -> {"k", "updates_last_hour", "window_start", "window_end", "updates_per_hour"}
        metrics_path: the learner's metrics.jsonl (one line per update: {"update": int, "t": unix seconds, ...},
        plus lines without "update" that are ignored). The window is the final hour of the run: from the last update's
        t minus 3600 s (exclusive) to the last update's t (inclusive). K = updates in that window x 2 (two hours of
        updates), rounded to the nearest whole number with halves rounded up (the plan's rule). Refuses (KError) a log
        that covers less than one hour, has no updates, or whose update numbers or times go backwards.
    record_k(result, path) -> writes the K record (k, the window, the log's sha256) as JSON; refuses to overwrite a
        different K (K is fixed for Phase 6 once recorded).
"""
from __future__ import annotations

import json

import pytest


def _log(tmp_path, times, extra=()):
    p = tmp_path / "metrics.jsonl"
    lines = [json.dumps({"update": i + 1, "t": t, "policy_loss": 0.1}) for i, t in enumerate(times)]
    lines[1:1] = [json.dumps(e) for e in extra]
    p.write_text("\n".join(lines) + "\n")
    return p


def test_counts_the_final_hour_and_doubles_it(tmp_path):
    from vespasian.selfplay.kfix import k_from_log

    t0 = 1_000_000.0
    times = [t0 + 30 * i for i in range(241)]  # one update every 30 s for two hours: 120 updates per hour
    r = k_from_log(_log(tmp_path, times, extra=[{"event": "snapshot", "t": t0 + 5}]))
    assert r["updates_last_hour"] == 120  # (t_last - 3600, t_last]: 3600 / 30 = 120 updates
    assert r["k"] == 240
    assert r["window_end"] == times[-1] and r["window_start"] == times[-1] - 3600


def test_window_edges(tmp_path):
    from vespasian.selfplay.kfix import k_from_log

    t_last = 10_000.0
    times = [t_last - 3600, t_last - 3599.5, t_last - 10, t_last]  # the first lies exactly on the open edge
    r = k_from_log(_log(tmp_path, [t_last - 7200] + times))
    assert r["updates_last_hour"] == 3 and r["k"] == 6


def test_halves_round_up():
    from vespasian.selfplay.kfix import round_half_up

    assert round_half_up(240.5) == 241
    assert round_half_up(241.49) == 241
    assert round_half_up(2.5) == 3  # Python's round() would give 2
    assert round_half_up(3.5) == 4


def test_refusals(tmp_path):
    from vespasian.selfplay.kfix import KError, k_from_log

    with pytest.raises(KError):
        k_from_log(_log(tmp_path, [0.0, 100.0, 200.0]))  # less than an hour
    with pytest.raises(KError):
        k_from_log(_log(tmp_path, [0.0, 4000.0, 3999.0]))  # time goes backwards
    p = tmp_path / "empty.jsonl"
    p.write_text(json.dumps({"event": "start", "t": 0}) + "\n")
    with pytest.raises(KError):
        k_from_log(p)


def test_k_is_recorded_once(tmp_path):
    from vespasian.selfplay.kfix import KError, k_from_log, record_k

    times = [1000.0 + 60 * i for i in range(121)]
    r = k_from_log(_log(tmp_path, times))
    out = tmp_path / "k.json"
    record_k(r, out)
    rec = json.loads(out.read_text())
    assert rec["k"] == r["k"] == 120 and len(rec["log_sha256"]) == 64
    record_k(r, out)  # the same K again is fine
    with pytest.raises(KError):
        record_k(dict(r, k=r["k"] + 1), out)


# ---- a 1-hour 5.10 and 5.10 folded into the soak's first hour (user decision 2026-12-21, cuts 4 and 5;
# docs/decisions.md "Path to launch: cuts to the formal schedule"). Written before the code.
#   k_from_log(path, time_key, window_s, clock_start=None, window_end=None)
#     clock_start: where the clock the log is timed on started (0.0 for the learner's training clock). The log then
#       covers the hour when window_end - clock_start >= window_s, even though its first update comes some seconds
#       after the clock started (a 1-hour run's log never spans a full hour from its first update to its last).
#     window_end: the end of the hour counted (default: the last update's time). The window is
#       (window_end - window_s, window_end]; refused when the log stops before window_end.

def _tlog(tmp_path, times):
    p = tmp_path / "metrics.jsonl"
    p.write_text("\n".join(json.dumps({"update": i, "training_s": t}) for i, t in enumerate(times)) + "\n")
    return p


def test_one_hour_run_from_clock_zero(tmp_path):
    from vespasian.selfplay.kfix import KError, k_from_log
    times = [47.7 + 42.0 * i for i in range(85)]          # first update 47.7 s after the clock started; last 3575.7
    times.append(3601.0)                                  # the run's final update, just past the hour
    p = _tlog(tmp_path, times)
    with pytest.raises(KError):                           # first to last spans 3553 s < 3600 s
        k_from_log(p, time_key="training_s")
    r = k_from_log(p, time_key="training_s", clock_start=0.0)
    assert r["updates_last_hour"] == 86 and r["k"] == 172
    assert r["window_start"] == pytest.approx(1.0) and r["window_end"] == pytest.approx(3601.0)


def test_first_hour_of_a_longer_log(tmp_path):
    from vespasian.selfplay.kfix import KError, k_from_log
    times = [40.0 * i + 20.0 for i in range(300)]         # 20, 60, ..., 11980: goes on well past the hour
    p = _tlog(tmp_path, times)
    r = k_from_log(p, time_key="training_s", clock_start=0.0, window_end=3600.0)
    assert r["updates_last_hour"] == 90 and r["k"] == 180  # 20 ... 3580 are in (0, 3600]
    assert r["window_start"] == 0.0 and r["window_end"] == 3600.0
    short = _tlog(tmp_path, [20.0 + 40.0 * i for i in range(50)])   # stops at 1980 s, before the hour's end
    with pytest.raises(KError):
        k_from_log(short, time_key="training_s", clock_start=0.0, window_end=3600.0)
    with pytest.raises(KError):                           # the window may not reach back before the clock started
        k_from_log(p, time_key="training_s", clock_start=0.0, window_end=1800.0)


def test_a_run_that_stopped_because_no_further_update_fitted_its_hour(tmp_path):
    """5.10, 2026-12-22: the trainer stops when another update would end past the hour, so its last update came at
    3,568.6 s. With run_s the count is the whole hour's when the time left is shorter than any recent update; else the
    log is refused as before."""
    from vespasian.selfplay.kfix import KError, k_from_log

    p = _log(tmp_path, [40.0 * i for i in range(1, 90)])            # last at 3,560 s, 40 s left: one more would fit
    with pytest.raises(KError):
        k_from_log(p, clock_start=0.0, run_s=3600.0)
    p = _log(tmp_path, [39.0 * i for i in range(1, 92)])            # last at 3,549 s, 51 s left
    with pytest.raises(KError):
        k_from_log(p, clock_start=0.0, run_s=3600.0)
    p = _log(tmp_path, [38.5 * i for i in range(1, 94)])            # last at 3,580.5 s, 19.5 s left: none fits
    r = k_from_log(p, clock_start=0.0, run_s=3600.0)
    assert (r["updates_last_hour"], r["k"], r["window_start"], r["window_end"]) == (93, 186, 0.0, 3600.0)
    assert r["time_left_s"] == pytest.approx(19.5) and r["shortest_recent_update_s"] == pytest.approx(38.5)
    with pytest.raises(KError):                                     # without run_s: refused, as before
        k_from_log(p, clock_start=0.0)
    with pytest.raises(KError):                                     # one quick recent update could have fitted
        k_from_log(_log(tmp_path, [38.5 * i for i in range(1, 93)] + [3560.0]), clock_start=0.0, run_s=3600.0)
    long = _log(tmp_path, [40.0 * i for i in range(1, 91)])         # reaches the hour: run_s changes nothing
    assert k_from_log(long, clock_start=0.0, run_s=3600.0)["k"] == k_from_log(long, clock_start=0.0)["k"] == 180
