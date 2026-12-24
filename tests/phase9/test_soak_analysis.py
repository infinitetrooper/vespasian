"""The soak's pass/fail analysis (vespasian/ops/soak.py), written before the code: the plan's "Tests to write first"
for Phase 9 (synthetic logs with a planted memory leak and a planted slowdown, both flagged; clean logs pass), plus
the other plants each check must catch and the readings of docs/verification/phase-9-design.md.
"""
from __future__ import annotations

import pytest

from tests.phase9 import synth9

E0 = 651.6


# ---------------------------------------------------------------------------------------------- 9.2 throughput
def test_clean_throughput_passes_and_reports_training_time_rates():
    from vespasian.ops import soak

    s = synth9.soak()
    r = soak.judge_9_2(s["samples"], s["kills"], hour_s=3600, hours=8, e0=E0)
    assert r["ok"], r
    assert len(r["hours"]) == 8
    for h in r["hours"]:
        assert h["rate"] == pytest.approx(600.0, rel=0.02), h
    # hour 3 holds gate check 1 (training paused): its wall-clock rate is lower, its training rate is not
    h3 = r["hours"][2]
    assert h3["wall_rate"] < 0.9 * h3["rate"]


def test_planted_slowdown_is_flagged():
    from vespasian.ops import soak

    s = synth9.soak(slow_from_h=6.0, slow_factor=0.6)
    r = soak.judge_9_2(s["samples"], s["kills"], hour_s=3600, hours=8, e0=E0)
    assert not r["ok"]
    assert "final_hour_below" in " ".join(r["failed"]) and "hour_below" in " ".join(r["failed"])


def test_a_mild_slowdown_within_the_marks_passes():
    from vespasian.ops import soak

    s = synth9.soak(slow_from_h=5.0, slow_factor=0.88)
    assert soak.judge_9_2(s["samples"], s["kills"], hour_s=3600, hours=8, e0=E0)["ok"]


def test_hour_two_must_reach_the_5_3a_rate():
    from vespasian.ops import soak

    s = synth9.soak(rate=213.0)
    r = soak.judge_9_2(s["samples"], s["kills"], hour_s=3600, hours=8, e0=E0)
    assert not r["ok"] and any("214" in f for f in r["failed"])
    assert soak.judge_9_2(synth9.soak(rate=215.0)["samples"], [], hour_s=3600, hours=8, e0=E0)["ok"]


def test_stale_heartbeats_while_the_run_is_down_are_not_training_time():
    from vespasian.ops import soak

    s = synth9.soak(trainer_kill_h=4.0, restart_s=600)
    r = soak.judge_9_2(s["samples"], s["kills"], hour_s=3600, hours=8, e0=E0)
    assert r["hours"][4]["rate"] == pytest.approx(600.0, rel=0.02)     # hour 5 holds the restart
    assert r["ok"]


# ---------------------------------------------------------------------------------------------- 9.3 memory
def test_clean_memory_passes():
    from vespasian.ops import soak

    s = synth9.soak()
    r = soak.judge_9_3(s["samples"], hour_s=3600, hours=8)
    assert r["ok"], r
    assert abs(r["slope_bytes_per_hour"]) < 10e6
    assert "plain_slope_bytes_per_hour" in r and r["sessions"] == 2


def test_planted_leak_is_flagged():
    from vespasian.ops import soak

    s = synth9.soak(leak_bph=100e6)
    r = soak.judge_9_3(s["samples"], hour_s=3600, hours=8)
    assert not r["ok"]
    assert r["slope_bytes_per_hour"] == pytest.approx(100e6, rel=0.1)
    assert "slope" in " ".join(r["failed"])


def test_the_restart_ramp_is_settled_out_not_read_as_a_leak():
    from vespasian.ops import soak

    s = synth9.soak()
    raw = soak.memory_fit(s["samples"], start_s=2 * 3600, settle_s=0)
    assert raw["slope"] > 50e6                       # without the settle window the reload ramp would fail 9.3
    settled = soak.memory_fit(s["samples"], start_s=2 * 3600, settle_s=900)
    assert abs(settled["slope"]) < 10e6


def test_peak_swap_and_pressure_are_flagged():
    from vespasian.ops import soak

    assert not soak.judge_9_3(synth9.soak(base_mem=12.5e9)["samples"], hour_s=3600, hours=8)["ok"]
    r = soak.judge_9_3(synth9.soak(swap_growth=1.5e9)["samples"], hour_s=3600, hours=8)
    assert not r["ok"] and "swap" in " ".join(r["failed"])
    r = soak.judge_9_3(synth9.soak(critical_at_h=5.0)["samples"], hour_s=3600, hours=8)
    assert not r["ok"] and "pressure" in " ".join(r["failed"])


# ---------------------------------------------------------------------------------------------- 9.4 heat
def test_heat_passes_by_throughput_and_needs_a_reading_every_minute():
    from vespasian.ops import soak

    s = synth9.soak()
    r = soak.judge_9_4(s["samples"], s["kills"], every_s=60, throughput_ok=True)
    assert r["ok"] and r["min_speed_limit"] == 100
    assert not soak.judge_9_4(s["samples"], s["kills"], every_s=60, throughput_ok=False)["ok"]
    g = synth9.soak(gap_at_h=3.0)
    r = soak.judge_9_4(g["samples"], g["kills"], every_s=60, throughput_ok=True)
    assert not r["ok"] and r["gaps"]


def test_the_planned_restart_is_no_thermal_gap():
    from vespasian.ops import soak

    s = synth9.soak(restart_s=240)
    assert soak.judge_9_4(s["samples"], s["kills"], every_s=60, throughput_ok=True)["ok"]


# ---------------------------------------------------------------------------------------------- 9.5 disk
def test_disk_growth_matches_phase_7_and_projects_under_25_gb():
    from vespasian.ops import soak

    s = synth9.soak(run_rate_bph=20e6)
    assert soak.judge_9_5(s["run_bytes"], phase7_bytes_per_hour=21e6)["ok"]
    r = soak.judge_9_5(s["run_bytes"], phase7_bytes_per_hour=12e6)
    assert not r["ok"] and "phase_7" in " ".join(r["failed"])
    big = synth9.soak(run_rate_bph=40e6)
    r = soak.judge_9_5(big["run_bytes"], phase7_bytes_per_hour=40e6)
    assert not r["ok"] and "projection" in " ".join(r["failed"])
    r = soak.judge_9_5(s["run_bytes"], phase7_bytes_per_hour=None)
    assert not r["ok"] and r["waiting_for"] == "7.7d"


# ---------------------------------------------------------------------------------------------- 9.1 stays up
def test_the_planned_restart_is_not_counted_and_unplanned_ones_need_explaining():
    from vespasian.ops import soak

    s = synth9.soak()
    r = soak.judge_9_1(s["sup_events"], s["kills"], nan_triggers=[], explanations=[], ended="stopped_by_watcher")
    assert r["ok"] and r["unplanned_restarts"] == [] and len(r["planned_restarts"]) == 1
    e = synth9.soak(extra_crash_h=(6.0,))
    r = soak.judge_9_1(e["sup_events"], e["kills"], nan_triggers=[], explanations=[], ended="stopped_by_watcher")
    assert not r["ok"] and len(r["unexplained"]) == 1
    why = [{"kind": "restart", "at": e["t0"] + 6 * 3600, "why": "a Node worker hit an engine assertion (bug #12)"}]
    assert soak.judge_9_1(e["sup_events"], e["kills"], nan_triggers=[], explanations=why,
                          ended="stopped_by_watcher")["ok"]
    three = synth9.soak(extra_crash_h=(5.0, 6.0, 7.0))
    whys = [{"kind": "restart", "at": three["t0"] + h * 3600, "why": "x"} for h in (5.0, 6.0, 7.0)]
    assert not soak.judge_9_1(three["sup_events"], three["kills"], nan_triggers=[], explanations=whys,
                              ended="stopped_by_watcher")["ok"]


def test_an_early_end_or_a_crash_loop_is_an_unrecovered_failure_and_nan_triggers_need_explaining():
    from vespasian.ops import soak

    s = synth9.soak()
    assert not soak.judge_9_1(s["sup_events"], s["kills"], nan_triggers=[], explanations=[],
                              ended="run_exited_3")["ok"]
    loop = s["sup_events"] + [{"event": "crash_loop", "wall": s["t0"] + 7 * 3600, "code": 1}]
    assert not soak.judge_9_1(loop, s["kills"], nan_triggers=[], explanations=[], ended="stopped_by_watcher")["ok"]
    t = s["t0"] + 3 * 3600
    assert not soak.judge_9_1(s["sup_events"], s["kills"], nan_triggers=[t], explanations=[],
                              ended="stopped_by_watcher")["ok"]
    assert soak.judge_9_1(s["sup_events"], s["kills"], nan_triggers=[t], ended="stopped_by_watcher",
                          explanations=[{"kind": "nan", "at": t, "why": "fp16 overflow in one batch"}])["ok"]


# ---------------------------------------------------------------------------------------------- 9.6 recovery
def _integrity_ok():
    return {"ok": True, "double_counted": 0, "mismatched": [], "eval_games_ok": True}


def test_recovery_passes_with_both_kills_recovered_and_consistent_counters():
    from vespasian.ops import soak

    s = synth9.soak()
    r = soak.judge_9_6(s["kills"], s["resumes"], s["league"], gate_integrity=_integrity_ok(), loss_gaps=[],
                       version_files=[0, 1, 2, 3], samples=s["samples"])
    assert r["ok"], r
    assert r["kills"]["trainer"]["work_lost_s"] == pytest.approx(300.0)
    assert r["kills"]["node_worker"]["work_lost_s"] == 0.0


def test_a_new_sessions_start_heartbeat_before_its_restore_is_no_step_back():
    """Found on the scripted development soak: the resumed run beats "start" with 0 updates before it has restored
    the checkpoint; only its heartbeats after that count."""
    from vespasian.ops import soak

    s = synth9.soak()
    first = next(x for x in s["samples"] if (x["hb"] or {}).get("session") == "s2")
    first["hb"] = dict(first["hb"], phase="start", updates=0)
    r = soak.judge_9_6(s["kills"], s["resumes"], s["league"], gate_integrity=_integrity_ok(), loss_gaps=[],
                       version_files=[0, 1, 2, 3], samples=s["samples"])
    assert r["ok"], r
    later = next(x for x in s["samples"] if (x["hb"] or {}).get("session") == "s2" and x["hb"]["phase"] == "train")
    later["hb"] = dict(later["hb"], updates=1)
    assert not soak.judge_9_6(s["kills"], s["resumes"], s["league"], gate_integrity=_integrity_ok(), loss_gaps=[],
                              version_files=[0, 1, 2, 3], samples=s["samples"])["ok"]


def test_recovery_fails_on_a_missing_kill_lost_work_or_broken_counters():
    from vespasian.ops import soak

    s = synth9.soak()
    only_trainer = [k for k in s["kills"] if k["kind"] == "trainer"]
    assert not soak.judge_9_6(only_trainer, s["resumes"], s["league"], gate_integrity=_integrity_ok(), loss_gaps=[],
                              version_files=[0, 1, 2, 3], samples=s["samples"])["ok"]
    old = [dict(s["resumes"][0], checkpoint_time=s["resumes"][0]["checkpoint_time"] - 400)]
    assert not soak.judge_9_6(s["kills"], old, s["league"], gate_integrity=_integrity_ok(), loss_gaps=[],
                              version_files=[0, 1, 2, 3], samples=s["samples"])["ok"]
    bad = dict(_integrity_ok(), ok=False, double_counted=3)
    assert not soak.judge_9_6(s["kills"], s["resumes"], s["league"], gate_integrity=bad, loss_gaps=[],
                              version_files=[0, 1, 2, 3], samples=s["samples"])["ok"]
    assert not soak.judge_9_6(s["kills"], s["resumes"], s["league"], gate_integrity=_integrity_ok(), loss_gaps=[17],
                              version_files=[0, 1, 2, 3], samples=s["samples"])["ok"]
    unrec = [dict(k, ok=False, error="no recovery") if k["kind"] == "node_worker" else k for k in s["kills"]]
    assert not soak.judge_9_6(unrec, s["resumes"], s["league"], gate_integrity=_integrity_ok(), loss_gaps=[],
                              version_files=[0, 1, 2, 3], samples=s["samples"])["ok"]


# ---------------------------------------------------------------------------------------------- 7.2 from the soak
def test_7_2_from_the_soaks_trainer_kill():
    from vespasian.ops import soak

    s = synth9.soak()
    r = soak.judge_7_2_soak(s["kills"], s["resumes"], s["league"], loss_gaps=[], version_files=[0, 1, 2, 3])
    assert all(r[c]["ok"] for c in ("7.2a", "7.2b", "7.2c", "7.2d")), r
    # the rate is reported, never a pass mark: moved, unmoved ("not exercised") or an older record without it
    from vespasian.ops import resume
    assert r["7.2a"]["learning_rate"]["reset_to_start_test"].startswith("not recorded")
    for restored, word in ((2e-4, "exercised"), (3e-4, "not exercised")):
        rec = [dict(s["resumes"][0], learning_rate=resume.rate_report(3e-4, restored))]
        got = soak.judge_7_2_soak(s["kills"], rec, s["league"], loss_gaps=[], version_files=[0, 1, 2, 3])["7.2a"]
        assert got["ok"] and got["learning_rate"]["reset_to_start_test"].startswith(word)
    diff = [dict(s["resumes"][0], field_differences=["opponent_stats"])]
    assert not soak.judge_7_2_soak(s["kills"], diff, s["league"], loss_gaps=[], version_files=[0, 1, 2, 3])["7.2a"]["ok"]
    # no gate check committed after the resume: the gate never fired after the kill
    no_cycle = synth9.league_doc(sessions=("s1", "s1", "s1"))
    assert not soak.judge_7_2_soak(s["kills"], s["resumes"], no_cycle, loss_gaps=[],
                                   version_files=[0, 1, 2, 3])["7.2a"]["ok"]
    assert not soak.judge_7_2_soak(s["kills"], s["resumes"], s["league"], loss_gaps=[],
                                   version_files=[0, 1, 3])["7.2c"]["ok"]
    assert not soak.judge_7_2_soak(s["kills"], s["resumes"], s["league"], loss_gaps=[5],
                                   version_files=[0, 1, 2, 3])["7.2d"]["ok"]


# ---------------------------------------------------------------------------------------------- 9.7, 9.8, 9.9
def test_gate_and_league_live():
    from vespasian.ops import soak

    assert soak.judge_9_7(synth9.league_doc(), games=1000)["ok"]
    assert not soak.judge_9_7(synth9.league_doc(checks=2, promotions=2), games=1000)["ok"]
    assert not soak.judge_9_7(synth9.league_doc(promotions=0), games=1000)["ok"]
    d = synth9.league_doc()
    del d["checks"][1]["yardstick_detail"]["maxdamage"]
    assert not soak.judge_9_7(d, games=1000)["ok"]


def test_final_evaluation_mark():
    from vespasian.ops import soak

    good = {"games": 1000, "score": 712.5, "opponent": "random", "sampling": "trimmed", "schedule": ["final", 0]}
    assert soak.judge_9_8(good, games=1000)["ok"]
    assert not soak.judge_9_8(dict(good, score=695.0), games=1000)["ok"]
    assert not soak.judge_9_8(dict(good, games=600, score=600.0), games=1000)["ok"]
    assert not soak.judge_9_8(dict(good, sampling="top"), games=1000)["ok"]
    assert not soak.judge_9_8(None, games=1000)["ok"]


def test_projection_states_every_item():
    from vespasian.ops import soak

    s = synth9.soak()
    r = soak.projection_9_9(s["league"], soak_s=8 * 3600, disk_bytes_per_hour=20e6)
    assert r["ok"], r
    assert r["items"]["checks_per_day"] == pytest.approx(9.0)
    assert r["items"]["games_per_day"] == pytest.approx(1_200_000.0)
    assert r["items"]["draw_cap_rate"] == pytest.approx(500 / 400_000)
    assert r["items"]["disk_bytes_per_day"] == pytest.approx(480e6)
    assert not soak.projection_9_9(s["league"], soak_s=8 * 3600, disk_bytes_per_hour=None)["ok"]


# ---------------------------------------------------------------------------------------------- 7.8a on the soak
def test_7_8a_excuses_only_the_planned_restarts_gap():
    from vespasian.ops import soak

    t0 = synth9.T0
    kills = [{"kind": "trainer", "t": t0 + 1000, "recovered_t": t0 + 1150, "ok": True}]
    j = {"ok": False, "start_record_equal": True, "missing": [],
         "series": {"memory": {"rows": 100, "gaps": [(t0 + 960, t0 + 1170)], "short": False},
                    "losses": {"rows": 50, "gaps": []}}}
    r = soak.judge_7_8a(j, kills, every_s=60)
    assert r["ok"] and r["excused"]["memory"] == [[t0 + 960, t0 + 1170]]
    j2 = {**j, "series": {"memory": {"rows": 100, "gaps": [(t0 + 5000, t0 + 5300)], "short": False}}}
    assert not soak.judge_7_8a(j2, kills, every_s=60)["ok"]
    j3 = {**j, "start_record_equal": False}
    assert not soak.judge_7_8a(j3, kills, every_s=60)["ok"]
    j4 = {**j, "missing": ["rating"]}
    assert not soak.judge_7_8a(j4, kills, every_s=60)["ok"]


# ---------------------------------------------------------------------------------------------- 9.11, 9.12
def _cfg():
    from vespasian.config import FROZEN

    return {"frozen": dict(FROZEN), "opponent_mix": {"past_share": 0.2}, "caching": "off", "run_seed": 5,
            "calculator_build_hash": "609b198a74e328dd91d948d1ede1abbbe6de717f5298441efb25770a1a0bc0c1",
            "encoder_build_hash": "e" * 64, "trainer": {"compile": False}, "k_updates": 400}


def _record():
    from vespasian.config import FROZEN

    return {"equal": True, "actual": {k: FROZEN[k] for k in ("format_id", "workers", "transport", "operating_point",
                                                             "ppo_passes")}}


def _readback(n=8, **over):
    w = {"format_id": "gen9championsvgc2026regmd",
         "calculator_build_hash": "609b198a74e328dd91d948d1ede1abbbe6de717f5298441efb25770a1a0bc0c1",
         "manifest_ok": True, "other_fact_calls": 0, "caching": "off", "games": 10}
    w.update(over)
    return [dict(w, worker=i) for i in range(n)]


def test_runs_as_the_rules_chose():
    from vespasian.ops import soak

    final = dict(_cfg(), run_seed=None)
    assert soak.judge_9_11(_cfg(), final, _record(), _readback(), live_calc_hash=_cfg()["calculator_build_hash"])["ok"]
    other = dict(_cfg(), k_updates=401)
    r = soak.judge_9_11(other, final, _record(), _readback(), live_calc_hash=_cfg()["calculator_build_hash"])
    assert not r["ok"] and "k_updates" in r["config_differences"]
    r = soak.judge_9_11(_cfg(), final, _record(), _readback(other_fact_calls=3),
                        live_calc_hash=_cfg()["calculator_build_hash"])
    assert not r["ok"]
    r = soak.judge_9_11(_cfg(), final, _record(), _readback(n=7), live_calc_hash=_cfg()["calculator_build_hash"])
    assert not r["ok"] and "workers" in " ".join(r["failed"])
    r = soak.judge_9_11(_cfg(), final, _record(), None, live_calc_hash=_cfg()["calculator_build_hash"])
    assert not r["ok"] and r["readback"] == "not built"


def test_cached_facts_check_while_caching_is_off():
    from vespasian.ops import soak

    assert soak.judge_9_12(_cfg(), {"cache_code_files": [], "loaded_cache_modules": []})["ok"]
    assert not soak.judge_9_12(dict(_cfg(), caching="on"), {"cache_code_files": [], "loaded_cache_modules": []})["ok"]
    assert not soak.judge_9_12(_cfg(), {"cache_code_files": ["x.py"], "loaded_cache_modules": []})["ok"]
