"""Check 6.14: the weekly report [C21, C23].

Every time the run's own run-time counter passes another 7 days, one report is written as
report-week-NNN.json with a plain-English report-week-NNN.md beside it. Late ticks catch up (one report per
week, none skipped, none twice). The schedule survives a restart through to_json / from_json. Nothing here can
stop or limit a run: there is no deadline or stop API.

An MD V2 run's status also has "sheets" ({"training_games": {"open", "closed"}, "maxdamage": the best version's win rate
against the max-damage bot with each kind of sheets and teams}); the report shows it and nothing of it is kept.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DAY = 86_400.0


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _human_bytes(n: float) -> str:
    n = float(n)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000.0
    return f"{n:.1f} TB"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def format_markdown(r: dict) -> str:
    gain = r["rating_gained"]
    gain_total = r["rating_gained_total"]
    verb = "gained" if gain >= 0 else "lost"
    verb_t = "gained" if gain_total >= 0 else "lost"
    lines = [
        f"# Weekly report: week {r['week']}",
        "",
        f"The run has been going for {r['run_days']:.1f} days of its own run time.",
        "",
        f"- Strength (rating): {r['rating']:.1f}. It {verb} {abs(gain):.1f} points this week "
        f"and has {verb_t} {abs(gain_total):.1f} points since the first check.",
        f"- Promotions: {r['promotions']} in total, {r['promotions_this_week']} this week.",
        f"- Games played: {r['games']:,} in total, {r['games_this_week']:,} this week.",
        f"- Disk used by the run: {_human_bytes(r['disk_bytes'])}.",
        f"- Rollbacks (going back to the best version after a drop): {r['rollbacks']}.",
    ]
    if r.get("sheets"):
        n, y = r["sheets"]["training_games"], r["sheets"]["maxdamage"]
        lines += [f"- Training games so far: {n.get('open', 0):,} with open sheets, {n.get('closed', 0):,} with closed sheets.",
                  "- The best version against the max-damage bot: " + ", ".join(
                      f"{k} {'no games' if v is None else format(v, '.1%')}" for k, v in y.items()) + "."]
    if r.get("late_by_weeks"):
        lines += ["", f"Note: this check came late, so this report was written together with "
                      f"{_plural(r['late_by_weeks'], 'other report')}."]
    return "\n".join(lines) + "\n"


class WeeklyReports:
    def __init__(self, dir, every_days: float = 7) -> None:
        self.dir = Path(dir)
        self.every_days = every_days
        self.dir.mkdir(parents=True, exist_ok=True)
        self.reports: list[Path] = []
        self._base: dict | None = None        # status at the first tick
        self._prev: dict | None = None        # status at the previous report (or the first tick)
        self._weeks_written = 0

    def tick(self, status: dict, run_time_s: float) -> Path | None:
        if self._base is None:
            self._base = self._snap(status)
            self._prev = dict(self._base)
        due = int(run_time_s // (self.every_days * DAY))
        if due <= self._weeks_written:
            return None
        cur = self._snap(status)
        last = None
        behind = due - self._weeks_written
        while self._weeks_written < due:
            self._weeks_written += 1
            last = self._write(self._weeks_written, cur, run_time_s, behind - 1, status.get("sheets"))
            self._prev = dict(cur)
        return last

    @staticmethod
    def _snap(s: dict) -> dict:
        return {k: s[k] for k in ("rating", "promotions", "games", "disk_bytes", "rollbacks")}

    def _write(self, week: int, cur: dict, run_time_s: float, late: int, sheets: dict | None = None) -> Path:
        r = {
            "week": week,
            "run_days": run_time_s / DAY,
            "rating": cur["rating"],
            "rating_gained": cur["rating"] - self._prev["rating"],
            "rating_gained_total": cur["rating"] - self._base["rating"],
            "promotions": cur["promotions"],
            "promotions_this_week": cur["promotions"] - self._prev["promotions"],
            "games": cur["games"],
            "games_this_week": cur["games"] - self._prev["games"],
            "disk_bytes": cur["disk_bytes"],
            "rollbacks": cur["rollbacks"],
            "late_by_weeks": late,
        }
        if sheets:
            r["sheets"] = sheets
        path = self.dir / f"report-week-{week:03d}.json"
        _atomic_write(path, json.dumps(r, indent=2) + "\n")
        _atomic_write(path.with_suffix(".md"), format_markdown(r))
        self.reports.append(path)
        return path

    def to_json(self) -> dict:
        return {"every_days": self.every_days, "base": self._base, "prev": self._prev,
                "weeks_written": self._weeks_written, "reports": [p.name for p in self.reports]}

    @classmethod
    def from_json(cls, d: dict, dir) -> "WeeklyReports":
        w = cls(dir, every_days=d["every_days"])
        w._base, w._prev, w._weeks_written = d["base"], d["prev"], d["weeks_written"]
        w.reports = [w.dir / n for n in d["reports"]]
        return w
