"""The soak's extension for 6.8 (orchestrator decision 2026-12-21, taken overnight on the user's instruction): the
same run keeps going past 8 h until V3 appears, at most 2 further gate checks; every 9.x check is judged on the first
8 h only; 6.8 and its riders on the whole run. Written before the code.

    soakrun.extension_decision(league, *, checks_at_8h, until_version, max_checks) -> None (go on) | "v3" | "cap"
    soak.first_window(d) -> the loaded soak (soak.load) cut at the 8-hour mark: samples, kills, supervisor events,
        resume records and disk samples up to it; the league as it stood then (league-8h.json); 9.1's "ended" read
        at the mark
    soak.judge_6_8_extended(j68, extension) -> j68 with the reason named when the cap was reached without V3
    run_soak(..., extend_until_version=3, extend_max_checks=2): at 8 h league.json and the rolling checkpoints are
        copied (league-8h.json, at-8h/rolling: 9.7, 9.9 and 9.8's checkpoint), then the run goes on until V3 or the
        cap; summary.json gets "ended_at_8h" and "extension"
"""
from __future__ import annotations

import json

from tests.phase9 import synth9

E0 = 651.6


def test_the_extension_goes_on_until_v3_or_the_cap():
    from vespasian.ops import soakrun

    lg = synth9.league_doc(promotions=2, checks=3)
    assert soakrun.extension_decision(lg, checks_at_8h=3, until_version=3, max_checks=2) is None
    lg4 = synth9.league_doc(promotions=3, checks=4)
    assert soakrun.extension_decision(lg4, checks_at_8h=3, until_version=3, max_checks=2) == "v3"
    lg5 = synth9.league_doc(promotions=2, checks=5)
    assert soakrun.extension_decision(lg5, checks_at_8h=3, until_version=3, max_checks=2) == "cap"
    assert soakrun.extension_decision(synth9.league_doc(promotions=2, checks=4), checks_at_8h=3, until_version=3,
                                      max_checks=2) is None
    # V3 already there at 8 h: no extension
    assert soakrun.extension_decision(synth9.league_doc(promotions=3, checks=3), checks_at_8h=3, until_version=3,
                                      max_checks=2) == "v3"


def _with_extension(tmp_path):
    """A 10-hour synthetic soak whose last 2 hours (the extension) hold a slowdown, a leak-like climb, an unplanned
    crash and 2 more gate checks; the first 8 h are clean."""
    s = synth9.soak(hours=10, slow_from_h=8.2, slow_factor=0.3, extra_crash_h=(9.0,), gate_at_h=(2.0, 4.3, 6.6, 8.9))
    for x in s["samples"]:
        if x["elapsed_s"] > 8 * 3600:
            x["memory_bytes"] += int((x["elapsed_s"] - 8 * 3600) * 300_000)       # ~1 GB/h after 8 h
    out = tmp_path / "soak"
    (out / "run").mkdir(parents=True)
    w = lambda name, rows: (out / name).write_text("".join(json.dumps(r) + "\n" for r in rows))  # noqa: E731
    w("samples.jsonl", s["samples"])
    w("kills.jsonl", s["kills"])
    w("run/supervisor.jsonl", s["sup_events"])
    w("run/resumes.jsonl", s["resumes"])
    (out / "run" / "league.json").write_text(json.dumps(synth9.league_doc(promotions=3, checks=5)))
    (out / "league-8h.json").write_text(json.dumps(synth9.league_doc(promotions=2, checks=3)))
    (out / "summary.json").write_text(json.dumps({
        "ended": "stopped_by_watcher", "ended_at_8h": "running", "soak_s": 8 * 3600, "every_s": 60, "t0": s["t0"],
        "extension": {"ran": True, "checks_at_8h": 3, "checks_added": 2, "ended_because": "v3"}}))
    return out, s


def test_9x_reads_only_the_first_8_hours(tmp_path):
    from vespasian.ops import soak

    out, s = _with_extension(tmp_path)
    d = soak.load(out)
    whole_rates = soak.judge_9_2(d["samples"], d["kills"], hour_s=3600, hours=10, e0=E0)
    assert not whole_rates["ok"]                                   # the extension's slowdown, if it were read
    f = soak.first_window(d)
    assert max(x["elapsed_s"] for x in f["samples"]) <= 8 * 3600
    assert soak.judge_9_2(f["samples"], f["kills"], hour_s=3600, hours=8, e0=E0)["ok"]
    assert soak.judge_9_3(f["samples"], hour_s=3600, hours=8)["ok"]
    assert soak.judge_9_1(f["sup_events"], f["kills"], nan_triggers=[], explanations=[], ended=f["ended"])["ok"]
    assert not soak.judge_9_1(d["sup_events"], d["kills"], nan_triggers=[], explanations=[], ended="x")["ok"]
    assert len(f["league"]["checks"]) == 3 and len(d["league"]["checks"]) == 5
    p = soak.projection_9_9(f["league"], soak_s=8 * 3600, disk_bytes_per_hour=20e6)
    assert p["items"]["checks_per_day"] == 9.0
    assert all(b[0] <= 8 * 3600 for b in f["run_bytes"])


def test_without_an_extension_the_window_is_the_whole_soak(tmp_path):
    from vespasian.ops import soak

    out, s = _with_extension(tmp_path)
    (out / "league-8h.json").unlink()
    sm = json.loads((out / "summary.json").read_text())
    sm.pop("ended_at_8h")
    sm.pop("extension")
    (out / "summary.json").write_text(json.dumps(sm))
    f = soak.first_window(soak.load(out))
    assert len(f["league"]["checks"]) == 5 and f["ended"] == "stopped_by_watcher"


def test_6_8_is_judged_on_the_whole_run_and_names_the_cap():
    from vespasian.ops import soak

    ok = {"ok": True, "failed": [], "promotions": 3}
    assert soak.judge_6_8_extended(ok, {"ran": True, "ended_because": "v3", "checks_added": 1})["ok"]
    short = {"ok": False, "failed": ["promotions_2_below_3", "v3_random_not_above_v0"], "promotions": 2}
    r = soak.judge_6_8_extended(short, {"ran": True, "ended_because": "cap", "checks_added": 2, "checks_at_8h": 3})
    assert not r["ok"]
    assert any("no V3 after the 8-hour soak and 2 further gate checks" in x for x in r["failed"]), r["failed"]
    assert r["extension"]["ended_because"] == "cap"
    # V3 there (at the mark or in the extension) but 6.8 failing its own marks: no "no V3" message (dev call, r3 fix)
    v3_low = {"ok": False, "failed": ["v3_random_not_above_v0"], "promotions": 16}
    r = soak.judge_6_8_extended(v3_low, {"ran": False, "ended_because": "v3", "checks_added": 0})
    assert r["failed"] == ["v3_random_not_above_v0"], r["failed"]
    r = soak.judge_6_8_extended(short, None)
    assert not r["ok"] and r["extension"] is None


def test_scripted_soak_runs_on_to_the_cap_and_keeps_the_8_hour_state(tmp_path):
    """No promotion ever (every gate check fails): the run goes on past the soak's end for exactly 2 more gate
    checks; league-8h.json and the 8-hour rolling copy hold the state at the mark."""
    from vespasian.ops import run, soak, soakrun

    cfg = run.dev_config(4343, k_updates=4, trainer="scripted", player="scripted", max_checks=100_000,
                         gate_script={str(c): 0.4 for c in range(1, 500)}, scripted={"update_sleep_s": 0.3})
    out = tmp_path / "soak"
    sm = soakrun.run_soak(out, cfg, soak_s=10, every_s=1, trainer_kill_at_s=10_000, seed=3, save_dir=None,
                          kinds=("trainer",), final=False, extend_until_version=3, extend_max_checks=2)
    assert sm["ended_at_8h"] == "running" and sm["ended"] == "stopped_by_watcher"
    ext = sm["extension"]
    assert ext["ran"] and ext["ended_because"] == "cap" and ext["checks_added"] >= 2
    at8 = json.loads((out / "league-8h.json").read_text())
    whole = json.loads((out / "run" / "league.json").read_text())
    assert len(whole["checks"]) >= len(at8["checks"]) + 2 == ext["checks_at_8h"] + 2
    assert any(p.name.endswith(".pt") for p in (out / "at-8h" / "rolling").iterdir())
    d = soak.load(out)
    assert max(x["elapsed_s"] for x in d["samples"]) > 10
    assert max(x["elapsed_s"] for x in soak.first_window(d)["samples"]) <= 10
