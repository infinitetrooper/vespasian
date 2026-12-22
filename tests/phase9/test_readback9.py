"""9.11's per-worker readback on the Python side, written before the code:
    soak.aggregate_readback(dir) -> [one entry per worker slot]: the files every worker incarnation wrote
        (engine/src/readback.js: worker-<w>-gen<gen>-pid<pid>.json, from any bridge of the run) merged per slot:
        format_id (the one id read back, or the sorted list when there were several), format_ids (counts),
        calculator_build_hash (the one hash, or the sorted list), manifest_ok (every file), other_fact_calls (sum),
        smogon_calc_loaded (any), caching, games, incarnations, purposes
    soakrun.supervisor_env(out_dir) -> the supervisor's environment, with VESPASIAN_READBACK_DIR = out/worker-readback
    soakrun.run_soak writes out/worker-readback.json (the aggregate) after the soak
    soak.judge_9_11 fails a worker that loaded Smogon's calculator, read back another format, another build, a failed
    manifest check, or a damage call outside the Rust calculator, and a slot that wrote nothing
"""
from __future__ import annotations

import json

H = "731bab52526f0878004727fddd8c8a77d878ce0e50b171031b3cfc013de8e9da"
F = "gen9championsvgc2026regmd"


def _file(d, w, gen, pid, **over):
    x = {"format": "vespasian-worker-readback/1", "worker": w, "gen": gen, "pid": pid, "mode": "match",
         "purpose": "training", "time": 1.0, "format_ids": {F: 10}, "games": 10, "calculator_build_hash": H,
         "calc_mode": "production", "manifest_ok": True, "manifest_build_hash": H, "other_fact_calls": 0,
         "smogon_calc_loaded": False, "caching": "off"}
    x.update(over)
    (d / f"worker-{w}-gen{gen}-pid{pid}.json").write_text(json.dumps(x))


def _cfg():
    from vespasian.config import FROZEN

    return {"frozen": dict(FROZEN), "opponent_mix": {"past_share": 0.2}, "caching": "off", "run_seed": 5,
            "calculator_build_hash": H, "encoder_build_hash": "e" * 64, "k_updates": 400}


def _record():
    from vespasian.config import FROZEN

    return {"equal": True, "actual": {k: FROZEN[k] for k in ("format_id", "workers", "transport", "operating_point",
                                                             "ppo_passes")}}


def _judge(readback):
    from vespasian.ops import soak

    return soak.judge_9_11(_cfg(), dict(_cfg(), run_seed=None), _record(), readback, live_calc_hash=H)


def test_files_merge_per_slot_across_incarnations_and_bridges(tmp_path):
    from vespasian.ops import soak

    for w in range(8):
        _file(tmp_path, w, 1, 100 + w)
        _file(tmp_path, w, 1, 200 + w, purpose="evaluation", format_ids={F: 3}, games=3)
    _file(tmp_path, 4, 2, 300, format_ids={F: 5}, games=5, other_fact_calls=0)     # the replaced Node worker
    (tmp_path / "worker-0-gen1-pid999.json.tmp").write_text("{")                     # a write cut by a kill
    rb = soak.aggregate_readback(tmp_path)
    assert [x["worker"] for x in rb] == list(range(8))
    four = rb[4]
    assert four["format_id"] == F and four["format_ids"] == {F: 18} and four["games"] == 18
    assert four["incarnations"] == 3 and four["purposes"] == ["evaluation", "training"]
    assert four["calculator_build_hash"] == H and four["manifest_ok"] is True and four["other_fact_calls"] == 0
    assert _judge(rb)["ok"]


def test_9_11_fails_on_each_bad_readback(tmp_path):
    from vespasian.ops import soak

    cases = {"smogon": {"smogon_calc_loaded": True}, "format": {"format_ids": {F: 9, "gen9vgc2025regh": 1}},
             "build": {"calculator_build_hash": "f" * 64}, "manifest": {"manifest_ok": False},
             "calls": {"other_fact_calls": 2}}
    for name, over in cases.items():
        d = tmp_path / name
        d.mkdir()
        for w in range(8):
            _file(d, w, 1, 100 + w, **(over if w == 6 else {}))
        r = _judge(soak.aggregate_readback(d))
        assert not r["ok"], name
        assert [x["worker"] for x in r["bad_workers"]] == [6], name
    d = tmp_path / "seven"
    d.mkdir()
    for w in range(7):
        _file(d, w, 1, 100 + w)
    r = _judge(soak.aggregate_readback(d))
    assert not r["ok"] and any("workers_read_back_7" in f for f in r["failed"])
    assert soak.aggregate_readback(tmp_path / "absent") is None


def test_the_soak_sets_the_readback_folder_and_writes_the_aggregate(tmp_path):
    from vespasian.ops import soak, soakrun

    env = soakrun.supervisor_env(tmp_path)
    assert env["VESPASIAN_READBACK_DIR"] == str(tmp_path / "worker-readback")
    d = tmp_path / "worker-readback"
    d.mkdir()
    for w in range(8):
        _file(d, w, 1, 100 + w)
    soakrun.write_readback(tmp_path)
    got = json.loads((tmp_path / "worker-readback.json").read_text())
    assert len(got) == 8 and got[0]["format_id"] == F
    assert soak.load(tmp_path)["readback"] == got


def test_slots_that_never_played_are_reported_not_failed(tmp_path):
    """The hunt's dev soak (round 3): the bridge fills slot 0 with games first (games_per_worker in flight), so with a
    development run's few games slots 1-7 were started and stopped 79 times each without a game. Every slot that
    played must show the format; a slot that never played in the whole soak is listed, not failed; no game in any
    slot fails."""
    from vespasian.ops import soak

    for w in range(8):
        for i in range(3):
            played = w == 0 and i != 1
            _file(tmp_path, w, i, 1000 * w + i, format_ids={F: 4} if played else {}, games=4 if played else 0)
    rb = soak.aggregate_readback(tmp_path)
    assert rb[0]["format_id"] == F and rb[0]["games"] == 8 and rb[0]["incarnations"] == 3
    assert rb[3]["games"] == 0 and rb[3]["format_id"] is None and rb[3]["incarnations"] == 3
    r = _judge(rb)
    assert r["ok"], r
    assert r["idle_slots"] == [1, 2, 3, 4, 5, 6, 7] and r["slots_played"] == [0]
    # an idle slot with a bad build still fails: build, manifest and calls are judged on every slot
    d = tmp_path / "bad"
    d.mkdir()
    for w in range(8):
        _file(d, w, 0, w, format_ids={F: 2} if w == 0 else {}, games=2 if w == 0 else 0,
              **({"manifest_ok": False} if w == 5 else {}))
    r = _judge(soak.aggregate_readback(d))
    assert not r["ok"] and [x["worker"] for x in r["bad_workers"]] == [5]
    # a slot that played another format fails; no game anywhere fails
    d = tmp_path / "other"
    d.mkdir()
    for w in range(8):
        _file(d, w, 0, w, format_ids={"gen9vgc2025regh": 2} if w == 2 else {}, games=2 if w == 2 else 0)
    r = _judge(soak.aggregate_readback(d))
    assert not r["ok"] and [x["worker"] for x in r["bad_workers"]] == [2]
    d = tmp_path / "none"
    d.mkdir()
    for w in range(8):
        _file(d, w, 0, w, format_ids={}, games=0)
    r = _judge(soak.aggregate_readback(d))
    assert not r["ok"] and "no_worker_played_a_game" in r["failed"]
