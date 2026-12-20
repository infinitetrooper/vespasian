"""The soak driver's pieces (vespasian/ops/soakrun.py), on synthetic inputs: the readers of the machine's numbers,
when each planned kill is due, when a kill counts as recovered, and one sample written from a fake run folder.
A real soak (8 h, 8 workers) is never started here; the scripted end-to-end run is test_scripted_soak_end_to_end.
"""
from __future__ import annotations

import json
import os


def test_swap_and_speed_limit_parsers():
    from vespasian.ops import soakrun

    assert soakrun.parse_swapusage("total = 2048.00M  used = 1234.50M  free = 813.50M  (encrypted)") == \
        int(1234.5 * 2**20)
    assert soakrun.parse_swapusage("total = 0.00M  used = 0.00M  free = 0.00M") == 0
    assert soakrun.parse_swapusage("vm.swapusage: total = 4.00G  used = 1.25G  free = 2.75G") == int(1.25 * 2**30)
    assert soakrun.parse_swapusage("") is None
    assert soakrun.parse_speed_limit("Note: No thermal warning level has been recorded\nCPU_Speed_Limit = 87") == 87
    assert soakrun.parse_speed_limit("Note: No thermal warning level has been recorded") is None


def _hb(**kw):
    d = {"phase": "train", "session": "s1", "pid": 1, "updates": 10, "eval_done": 0, "fresh": True}
    d.update(kw)
    return d


def test_node_worker_kill_waits_for_a_game_of_the_first_gate_check_and_the_saved_copy():
    from vespasian.ops import soakrun

    p = soakrun.KillPlan(8 * 3600, 4 * 3600)
    roles = {"node_worker": [11, 12], "trainer": [1]}
    assert not p.due("node_worker", elapsed_s=100, hb=_hb(), roles=roles, saved_exists=True)
    assert not p.due("node_worker", elapsed_s=100, hb=_hb(phase="gate"), roles=roles, saved_exists=True)
    assert not p.due("node_worker", elapsed_s=100, hb=_hb(phase="gate", eval_done=3), roles=roles, saved_exists=False)
    assert p.due("node_worker", elapsed_s=100, hb=_hb(phase="gate", eval_done=3), roles=roles, saved_exists=True)
    assert not p.due("node_worker", elapsed_s=100, hb=_hb(phase="gate", eval_done=3, fresh=False), roles=roles,
                     saved_exists=True)
    p.done.add("node_worker")
    assert not p.due("node_worker", elapsed_s=100, hb=_hb(phase="gate", eval_done=3), roles=roles, saved_exists=True)
    # without a saved-copy folder asked for, the copy is not waited for
    q = soakrun.KillPlan(60, 30, need_saved=False)
    assert q.due("node_worker", elapsed_s=1, hb=_hb(phase="gate", eval_done=1), roles=roles, saved_exists=False)


def test_trainer_kill_at_its_time_while_training_only():
    from vespasian.ops import soakrun

    p = soakrun.KillPlan(8 * 3600, 4 * 3600)
    roles = {"node_worker": [11], "trainer": [1]}
    assert not p.due("trainer", elapsed_s=4 * 3600 - 1, hb=_hb(), roles=roles, saved_exists=True)
    assert not p.due("trainer", elapsed_s=4 * 3600 + 5, hb=_hb(phase="gate"), roles=roles, saved_exists=True)
    assert p.due("trainer", elapsed_s=4 * 3600 + 5, hb=_hb(), roles=roles, saved_exists=True)
    assert not soakrun.KillPlan(10, 5, kinds=("node_worker",)).due("trainer", elapsed_s=6, hb=_hb(), roles=roles,
                                                                    saved_exists=True)


def test_recovery_rules():
    from vespasian.ops import soakrun

    wk = {"kind": "node_worker", "pid": 11, "workers_before": [11, 12], "session_before": "s1",
          "progress_at_kill": 13}
    assert not soakrun.recovered(wk, _hb(phase="gate", eval_done=5), {"node_worker": [12]}, {})
    assert not soakrun.recovered(wk, _hb(phase="gate", updates=10, eval_done=2), {"node_worker": [12, 99]}, {})
    assert soakrun.recovered(wk, _hb(phase="gate", updates=10, eval_done=5), {"node_worker": [12, 99]}, {})
    assert not soakrun.recovered(wk, _hb(session="s2", eval_done=5), {"node_worker": [12, 99]}, {})
    tk = {"kind": "trainer", "pid": 1, "workers_before": [], "session_before": "s1", "progress_at_kill": 50}
    first: dict = {}
    assert not soakrun.recovered(tk, _hb(updates=60), {}, first)                       # same session: still dying
    assert not soakrun.recovered(tk, _hb(session="s2", phase="start", updates=48), {}, first)
    assert not soakrun.recovered(tk, _hb(session="s2", updates=48), {}, first)        # the first heartbeat
    assert soakrun.recovered(tk, _hb(session="s2", updates=49), {}, first)
    assert not soakrun.recovered(tk, _hb(session="s2", updates=49, fresh=False), {}, {"hb": _hb(session="s2")})


def test_one_sample_from_a_fake_run_folder(tmp_path):
    from vespasian.ops import soakrun

    rd = tmp_path / "run"
    rd.mkdir()
    now = 1_800_000_100.0
    (rd / "heartbeat.json").write_text(json.dumps({"pid": os.getpid(), "session": "s1", "time": now - 5,
                                                   "phase": "train", "updates": 7, "decisions": 900,
                                                   "eval_done": 0, "checks": 0}))
    (rd / "roles.json").write_text(json.dumps({"trainer": [os.getpid()], "node_worker": [101, 102], "time": now}))
    s = soakrun.sample(rd, t0=now - 100, now=lambda: now,
                       env=lambda: {"thermal_state": "nominal", "pmset_therm": "CPU_Speed_Limit = 100", "ac": True},
                       swap=lambda: 5, pressure=lambda: "normal",
                       rss=lambda pids: {p: 1000 * p for p in pids if p != 102})
    assert s["elapsed_s"] == 100.0 and s["hb"]["fresh"] and s["hb"]["decisions"] == 900
    assert s["procs"] == {str(os.getpid()): {"role": "trainer", "rss": 1000 * os.getpid()},
                          "101": {"role": "node_worker", "rss": 101000}}
    assert s["memory_bytes"] == 1000 * os.getpid() + 101000
    assert s["thermal"] == {"state": "nominal", "speed_limit": 100} and s["ac"] is True
    assert s["swap_used_bytes"] == 5 and s["pressure"] == "normal" and s["run_bytes"] > 0
    stale = soakrun.sample(rd, t0=now - 100, now=lambda: now + 120, env=lambda: {}, swap=lambda: None,
                           pressure=lambda: None, rss=lambda pids: {})
    assert stale["hb"]["fresh"] is False


def test_the_live_readers_answer_on_this_mac():
    from vespasian.ops import soakrun

    sw = soakrun.parse_swapusage(soakrun._sh(["sysctl", "-n", "vm.swapusage"]))
    assert sw is None or sw >= 0
    assert soakrun.pressure_level() in (None, "normal", "warn", "critical") or \
        soakrun.pressure_level().startswith("level-")
    assert soakrun.rss_by_pid([os.getpid()])[os.getpid()] > 0


def test_scripted_soak_end_to_end(tmp_path):
    """The driver on the scripted trainer and player (no engine, one process): the supervisor starts the run with the
    witness limit, the watcher samples, kills the run's trainer at its time, sees the new session resume and stops the
    supervisor at the soak's end; the analysis reads 7.2a and 9.1 from the files."""
    from vespasian.ops import run, soak, soakrun

    cfg = run.dev_config(4242, k_updates=4, trainer="scripted", player="scripted", max_checks=100_000,
                         gate_script={str(c): 0.6 for c in range(1, 2000, 3)}, scripted={"update_sleep_s": 0.4})
    out = tmp_path / "soak"
    summary = soakrun.run_soak(out, cfg, soak_s=40, every_s=1, trainer_kill_at_s=12, seed=5, save_dir=None,
                               kinds=("trainer",), final=False)
    assert summary["ended"] == "stopped_by_watcher" and summary["kills"] == ["trainer"]
    d = soak.load(out)
    assert 30 <= len(d["samples"]) <= 45
    k = d["kills"][0]
    assert k["ok"] and k["session_after"] != k["session_before"] and k["recovery_s"] < 30
    assert len(d["resumes"]) == 1 and d["resumes"][0]["field_differences"] == []
    r = soak.judge_7_2_soak(d["kills"], d["resumes"], d["league"], loss_gaps=soak.loss_gaps(d["run"]),
                            version_files=soak.version_files(d["run"]))
    assert r["7.2a"]["ok"] and r["7.2c"]["ok"] and r["7.2d"]["ok"], r
    one = soak.judge_9_1(d["sup_events"], d["kills"], nan_triggers=[], explanations=[], ended=summary["ended"])
    assert one["ok"] and len(one["planned_restarts"]) == 1, one
    rates = soak.hourly(d["samples"], d["kills"], hour_s=5, hours=8)
    assert sum(1 for h in rates if h["rate"]) >= 5
    assert any(e.get("event") == "stopped" for e in d["sup_events"])


class _Sup:
    pid = 4242


def _kill_with(monkeypatch, tmp_path, *, gone, roles_now, not_ours=()):
    """soakrun._kill with procs.kill_descendant faked: pids in `gone` exited before the signal (ProcessLookupError,
    the hunt's round-3 dev soak), pids in `not_ours` are live non-descendants (NotOurs); roles.json then holds
    `roles_now` (the bridge replaced the worker)."""
    import json
    import random

    from vespasian.ops import procs, soakrun

    sent = []

    def fake(pid, ancestor, sig=None):
        if pid in gone:
            raise ProcessLookupError(3, "No such process")
        if pid in not_ours:
            raise procs.NotOurs(f"pid {pid} is not ours")
        sent.append(pid)

    monkeypatch.setattr(procs, "kill_descendant", fake)
    monkeypatch.setattr(procs, "alive", lambda pid: pid not in gone)
    (tmp_path / "roles.json").write_text(json.dumps(roles_now))
    k = soakrun._kill("node_worker", tmp_path, _Sup(), {"session": "s1", "phase": "gate"},
                      {"node_worker": [11, 12]}, random.Random(1), 100.0, 90.0)
    return k, sent


def test_a_kill_target_that_vanished_is_replaced_by_another_live_one(monkeypatch, tmp_path):
    k, sent = _kill_with(monkeypatch, tmp_path, gone={11, 12}, roles_now={"node_worker": [11, 12, 13]})
    assert sent == [13] and k["pid"] == 13 and "error" not in k
    assert sorted(k["vanished"]) == [11, 12]


def test_no_live_target_left_records_the_kill_as_not_done(monkeypatch, tmp_path):
    k, sent = _kill_with(monkeypatch, tmp_path, gone={11, 12}, roles_now={"node_worker": [11, 12]})
    assert sent == [] and k["ok"] is False and k["not_done"] is True
    assert "not done" in k["error"] and "exited before" in k["error"]
    from vespasian.ops import soak

    one = soak.judge_9_1([], [k], nan_triggers=[], explanations=[], ended="stopped_by_watcher")
    assert not one["ok"] and any("not done" in u for u in one["unrecovered"]), one


def test_a_live_process_that_is_not_ours_is_never_retried(monkeypatch, tmp_path):
    k, sent = _kill_with(monkeypatch, tmp_path, gone=set(), roles_now={"node_worker": [11, 12]},
                         not_ours={11, 12})
    assert sent == [] and k["ok"] is False and "not ours" in k["error"] and not k.get("not_done")
