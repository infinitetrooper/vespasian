"""Check 6.14: the weekly report [C21, C23], with a simulated clock. Written before the code
(vespasian/league/report.py; Sonnet work: the formatting).

Interface:
    report.WeeklyReports(dir, every_days=7)
        .tick(status, run_time_s) -> path of a new report, or None
            run_time_s: the run's own run-time counter (seconds the run has been running, kept in its checkpoints, so
            a restart continues it); a report is written each time it passes another 7 days (one report per 7 days,
            never two for one week, none skipped even if a tick comes late)
            status: {"version", "rating", "promotions", "games", "disk_bytes", "rollbacks"}
        .reports -> list of report paths (report-week-NNN.json, with a .md beside it)
        .to_json() / WeeklyReports.from_json(d, dir)       the schedule survives a restart (7.2)
    Each report (JSON) holds: week, run_days, rating, rating_gained (since the previous report; the first: since the
    first tick), rating_gained_total (since the first tick), promotions, promotions_this_week, games, games_this_week,
    disk_bytes, rollbacks. There is no time limit: nothing here can stop a run.
"""
from __future__ import annotations

import json

from vespasian.verify.thresholds6 import THRESHOLDS as T

DAY = 86_400.0


def _status(h):
    return {"version": int(h // 50), "rating": 2.0 * h, "promotions": int(h // 50), "games": int(1000 * h),
            "disk_bytes": int(1e6 * h), "rollbacks": 2 if h > 500 else 0}


def test_one_report_every_7_days_of_run_time_with_every_item(tmp_path):
    from vespasian.league.report import WeeklyReports

    rep = WeeklyReports(tmp_path)
    written = []
    for h in range(0, 30 * 24 + 1):                       # 30 days, a tick every simulated hour
        p = rep.tick(_status(h), run_time_s=h * 3600.0)
        if p is not None:
            written.append((h, p))
    assert [h for h, _ in written] == [7 * 24, 14 * 24, 21 * 24, 28 * 24]
    first = json.loads(written[0][1].read_text())
    for item in T["6.14"]["items"]:
        assert item in first, item
    assert first["week"] == 1 and first["run_days"] == 7.0
    assert first["rating"] == 2.0 * 168 and first["rating_gained"] == 2.0 * 168
    second = json.loads(written[1][1].read_text())
    assert second["rating_gained"] == 2.0 * 168 and second["rating_gained_total"] == 2.0 * 336
    assert second["games_this_week"] == 1000 * 168
    assert written[0][1].with_suffix(".md").read_text().strip()
    assert "stepdowns" not in first and "tep-down" not in written[0][1].with_suffix(".md").read_text()


def test_a_late_tick_still_writes_each_week_once(tmp_path):
    from vespasian.league.report import WeeklyReports

    rep = WeeklyReports(tmp_path)
    rep.tick(_status(0), run_time_s=0.0)
    assert rep.tick(_status(10), run_time_s=6.9 * DAY) is None
    p = rep.tick(_status(400), run_time_s=15.0 * DAY)       # weeks 1 and 2 both passed
    assert p is not None
    assert [json.loads(x.read_text())["week"] for x in rep.reports] == [1, 2]
    assert rep.tick(_status(401), run_time_s=15.1 * DAY) is None


def test_the_schedule_survives_a_restart_and_there_is_no_time_limit(tmp_path):
    from vespasian.league.report import WeeklyReports

    rep = WeeklyReports(tmp_path)
    for d in range(0, 10):
        rep.tick(_status(d * 24), run_time_s=d * DAY)
    rep2 = WeeklyReports.from_json(rep.to_json(), tmp_path)
    for d in range(10, 71):
        rep2.tick(_status(d * 24), run_time_s=d * DAY)
    weeks = [json.loads(x.read_text())["week"] for x in rep2.reports]
    assert weeks == list(range(1, 11))
    assert not hasattr(rep2, "stop") and not hasattr(rep2, "deadline")
