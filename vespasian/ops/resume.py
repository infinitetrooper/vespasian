"""Check 7.2: resume restores everything [A11].

Every field the plan lists, read from the live objects of a League (vespasian/league/loop.py), so that a resumed run
can be compared field by field with the run at the checkpoint it resumed from:

    model              tensor_sha256 of the trainer's snapshot weights
    optimizer          tensor_sha256 of the trainer's optimiser state
    updates            the trainer's update count
    league             {"versions": [[version, weights_sha256], ...], "best"}
    gate_history       the state machine's history (one entry per check)
    plateau_count      its consecutive failed checks
    lr                 [the rate the trainer reports, the rate inside its saved optimiser state, the distinct rates of
                       the live optimiser's groups (asked from the learner process when the trainer can:
                       learner_hparams, Phase 5's trainer)]. The witness holds the rate at the checkpoint, so a resume that
                       went back to the starting rate, or to any other, differs
    entropy_coef       [the trainer's value, its learner's]
    below45_streak     its count of consecutive checks below 45% against the best
    nan_guard          the not-a-number guard's trigger times
    ratings            the rating store's JSON (every result, the references, every stored rating)
    references         the fixed reference versions
    report_schedule    the weekly reports' JSON (weeks written, the base and previous status)
    opponent_stats     the opponent mix's JSON (per-version results, the game counter, the loaded set)
    yardstick_history  every version's and every check's yardstick results
    config_hash        the configuration hash the league runs under

    FIELDS = thresholds7 "7.2" fields
    fields_of(league) -> {field: JSON value}
    compare(before, after) -> [{"field", "before", "after"}]   (empty when every field is equal)
    rate_report(start, restored) -> {"start", "restored", "reset_to_start_test"}   whether a resume could have shown a rate
                           wrongly reset to the starting one ("not exercised" when it had not moved); information only
    shuffle_report(league) -> {"saved", "live", "updates", "equal"}   right after a resume: the minibatch-shuffle
                           generator in the checkpoint against the live trainer's (hashes); equal None when the trainer
                           has none. Beside the comparison, not one of its FIELDS: information only (the loop itself
                           refuses a resume where they differ)
    tensor_sha256(obj) -> hex   canonical sha256 over nested dicts / lists / tuples of tensors and plain values
"""
from __future__ import annotations

import hashlib
import json
import math
import os

from vespasian.verify.thresholds7 import THRESHOLDS as _T

FIELDS = tuple(_T["7.2"]["fields"])


# ---------------------------------------------------------------------------------------------- hashing
def _feed(h, obj) -> None:
    import torch

    if isinstance(obj, torch.Tensor):
        t = obj.detach().to("cpu").contiguous()
        h.update(b"T")
        h.update(str(t.dtype).encode() + b"|" + str(tuple(t.shape)).encode() + b"|")
        raw = (t.view(torch.int16) if t.dtype == torch.bfloat16 else t).numpy().tobytes()
        h.update(len(raw).to_bytes(8, "big"))
        h.update(raw)
    elif isinstance(obj, dict):
        h.update(b"D" + len(obj).to_bytes(8, "big"))
        for k in sorted(obj, key=lambda k: (type(k).__name__, str(k))):
            _feed(h, k)
            _feed(h, obj[k])
    elif isinstance(obj, (list, tuple)):
        h.update((b"L" if isinstance(obj, list) else b"U") + len(obj).to_bytes(8, "big"))
        for v in obj:
            _feed(h, v)
    elif obj is None:
        h.update(b"N")
    elif isinstance(obj, bool):
        h.update(b"B1" if obj else b"B0")
    elif isinstance(obj, int):
        s = str(obj).encode()
        h.update(b"I" + len(s).to_bytes(8, "big") + s)
    elif isinstance(obj, float):
        s = repr(obj).encode()
        h.update(b"F" + len(s).to_bytes(8, "big") + s)
    elif isinstance(obj, str):
        s = obj.encode()
        h.update(b"S" + len(s).to_bytes(8, "big") + s)
    elif isinstance(obj, bytes):
        h.update(b"Y" + len(obj).to_bytes(8, "big") + obj)
    else:
        s = repr(obj).encode()
        h.update(b"R" + len(s).to_bytes(8, "big") + s)


def tensor_sha256(obj) -> str:
    h = hashlib.sha256()
    _feed(h, obj)
    return h.hexdigest()


def _jsonable(x):
    def default(o):
        if isinstance(o, (tuple, set)):
            return list(o)
        return str(o)

    return json.loads(json.dumps(x, sort_keys=True, default=default))


# ---------------------------------------------------------------------------------------------- the fields
def _trainer_value(st: dict, trainer, key):
    if isinstance(st, dict) and key in st:
        return st[key]
    return getattr(trainer, key, None)


def fields_of(league) -> dict:
    from vespasian.train.ppo import saved_lr

    tr = league.trainer
    snap = tr.snapshot()
    st = tr.state() if hasattr(tr, "state") else {}
    st = st if isinstance(st, dict) else {}
    sm = league.state
    hp = tr.learner_hparams() if callable(getattr(tr, "learner_hparams", None)) else None
    if hp is not None:
        live, live_ent = sorted(set(hp.get("param_group_lrs") or [])), hp["entropy_coef"]
    else:
        live, live_ent = [_trainer_value(st, tr, "lr")], _trainer_value(st, tr, "entropy_coef")
    lr = [_trainer_value(st, tr, "lr"), saved_lr(snap["optimizer"]), live]
    ent = [_trainer_value(st, tr, "entropy_coef"), live_ent]
    nan = st.get("nan_guard")
    triggers = list(nan.get("triggers", [])) if isinstance(nan, dict) else (list(nan) if nan else [])
    out = {
        "model": tensor_sha256(snap["weights"]),
        "optimizer": tensor_sha256(snap["optimizer"]),
        "updates": int(snap["step"]),
        "league": {"versions": [[r["version"], r["weights_sha256"]] for r in league.records], "best": league.best},
        "gate_history": sm.history,
        "plateau_count": sm.consecutive_failures,
        "lr": lr,
        "entropy_coef": ent,
        "below45_streak": sm.below45_streak,
        "nan_guard": triggers,
        "ratings": league.ratings.to_json(),
        "references": list(league.ratings.references),
        "report_schedule": league.reports.to_json(),
        "opponent_stats": st.get("mix"),
        "yardstick_history": {"versions": [[r["version"], r.get("yardstick_detail")] for r in league.records],
                              "checks": [[c["check"], c.get("yardstick_detail")] for c in league.checks]},
        "config_hash": getattr(league, "config_hash", None),
    }
    assert set(out) == set(FIELDS), sorted(set(out) ^ set(FIELDS))
    return _jsonable(out)


def _equal(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    return a == b


def compare(before: dict, after: dict) -> list:
    """Field by field, in FIELDS order (then any extra field): [{"field", "before", "after"}] for each that differs
    (a field missing on one side differs)."""
    b, a = _jsonable(before), _jsonable(after)
    names = list(FIELDS) + sorted((set(b) | set(a)) - set(FIELDS))
    diffs = []
    for f in names:
        if f not in b and f not in a:
            continue
        vb, va = b.get(f, "<missing>"), a.get(f, "<missing>")
        if f not in b or f not in a or not _equal(vb, va):
            diffs.append({"field": f, "before": vb, "after": va})
    return diffs


def rate_report(start, restored) -> dict:
    if restored is None or start is None:
        word = "not recorded"
    elif float(restored) == float(start):
        word = "not exercised: the restored rate equals the starting rate, so a reset to it would not show"
    else:
        word = "exercised"
    return {"start": start, "restored": restored, "reset_to_start_test": word}


def shuffle_report(league) -> dict:
    saved = league.shuffle_saved
    if saved is None:
        return {"saved": None, "live": None, "updates": None, "equal": None}
    live = league.trainer.snapshot()["shuffle"]
    a, b = tensor_sha256(saved), tensor_sha256(live)
    return {"saved": a, "live": b, "updates": int(saved["updates"]), "equal": a == b}


# ---------------------------------------------------------------------------------------------- verify jobs (7.2)
def _result(cid: str, ok: bool, measured, threshold) -> dict:
    return {"id": cid, "pass": bool(ok), "measured": measured, "threshold": threshold}


def witness(run_dir, seq: int) -> dict:
    from pathlib import Path

    return json.loads((Path(run_dir) / "rolling" / f"witness-{int(seq):08d}.json").read_text())


def _recorder():
    from vespasian.league import loop

    class Rec(loop.LoopHooks):
        def __init__(self):
            self.steps, self.ckpts = [], []

        def after_chunk(self, league, info):
            self.steps.append((info["step"], info["session"]))

        def on_checkpoint(self, league, sidecar):
            self.ckpts.append({"seq": sidecar["seq"], "run_time_s": sidecar["run_time_s"],
                               "config_hash": sidecar["config_hash"], "session": league.session})

    return Rec()


def step_gaps(steps) -> dict:
    """7.2d on (step, session) pairs in the order they were logged: a step logged by two sessions counts once (the
    later session's), and the steps must run 1..n with no gap."""
    order = []
    for _, s in steps:
        if s not in order:
            order.append(s)
    latest = {}
    for st, s in steps:
        if st not in latest or order.index(s) >= order.index(latest[st]):
            latest[st] = s
    have = sorted(latest)
    gaps = [x for x in range(1, (have[-1] if have else 0) + 1) if x not in latest]
    return {"sessions": len(order), "steps": len(have), "last": have[-1] if have else None, "gaps": gaps}


def _stamped(run_dir, h: str) -> dict:
    """Every valid rolling checkpoint in run_dir carries hash h (sidecar and payload) and the full payload."""
    from pathlib import Path

    import torch

    from vespasian.ops.ckpt import RollingStore

    bad = []
    valid = RollingStore(Path(run_dir) / "rolling").valid()
    for v in valid:
        raw = torch.load(v["path"], map_location="cpu", weights_only=True)
        miss = [k for k in ("config_hash", "session", "run_time_s", "league", "trainer", "segment") if k not in raw]
        miss += [f"trainer.{k}" for k in ("weights", "optimizer", "step", "state") if k not in raw.get("trainer", {})]
        if miss or raw.get("config_hash") != h or v["config_hash"] != h:
            bad.append({"seq": v["seq"], "missing": miss, "hash": v["config_hash"]})
    return {"checkpoints": len(valid), "bad": bad, "ok": bool(valid) and not bad}


def run_checks(seed: int, out_dir, dev: bool = True, updates: int | None = None, record_pid=None,
               progress=None) -> list:
    """7.2a-d with the scripted trainer (verify's "now" version; the real trainer's is re-run after integration),
    plus the loop's side of 7.9a (every rolling checkpoint stamped) and 7.9b (another hash refused; an override
    starts segment n+1), as rows "7.9a:loop" and "7.9b:loop".
      7.2a  a child process runs the loop and is killed with SIGKILL (this job's own child, by its pid) at or after
            `updates` updates (the plan's 50); the resumed League's fields equal the witness of the checkpoint it
            resumed from (the newest valid one): 0 differences, on a state with promotions, rollbacks, an adapted
            learning rate (not the starting one), not-a-number triggers and opponent statistics
      7.2b  work lost (training run time between that checkpoint and the kill) <= 600 s; during training no two
            checkpoints more than 600 s of run time apart
      7.2c  after the resume and further checks the versions are V0..Vn exactly once each (records and files)
      7.2d  update steps continue across a kill without a gap
    -> [{"id", "pass", "measured", "threshold"}]"""
    import random
    import signal
    import subprocess
    import sys
    from pathlib import Path

    from vespasian.league import loop
    from vespasian.ops import runcfg, scripted7
    from vespasian.ops.ckpt import RollingStore

    M = _T["7.2"]
    n = int(updates if updates is not None else M["updates"])
    every = float(M["checkpoint_every_s"])
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    run_seed = rng.randrange(2**31)
    k = 7
    say = progress or (lambda msg: None)
    script = scripted7.gate_script(200, promote=(2, 5, 9), below45=(3, 4))
    # ---- 7.2a / 7.2b / 7.2c: a real kill -9 of a child running the loop
    run = out / "7.2-kill"
    kill_at = n + rng.randrange(0, 2 * k)
    root = Path(__file__).resolve().parents[2]
    child = subprocess.Popen([sys.executable, "-u", "-m", "vespasian.ops.scripted7", str(run), str(run_seed), str(k),
                              str(8 * n + 100), str(rng.randrange(1, 2**20))], cwd=root, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    if record_pid is not None:
        record_pid(child.pid, "7.2a scripted loop child")
    last = 0
    try:
        for line in child.stdout:
            if line.startswith("UPDATES"):
                last = int(line.split()[1])
                if last >= kill_at:
                    os.kill(child.pid, signal.SIGKILL)          # this job's own child, by its pid
                    break
    finally:
        if child.poll() is None:
            child.kill()
        rest, err = child.communicate(timeout=120)
    for line in rest.splitlines():
        if line.startswith("UPDATES"):
            last = int(line.split()[1])
    say(f"7.2a: child killed after {last} updates (aimed at {kill_at})")
    rec = _recorder()
    tr2 = scripted7.ScriptedTrainer7(seed=rng.randrange(2**20) + 7, clock=scripted7.FakeClock(5_000.0))
    lg2 = scripted7.league(run, tr2, tr2.clock, run_seed=run_seed, script=script, k=k, hooks=rec)
    newest = max(v["seq"] for v in lg2.store.valid())
    seq = lg2.resumed_from["seq"]
    before, after = witness(run, seq), fields_of(lg2)
    diffs = compare(before, after)
    trivial = {"versions": len(after["league"]["versions"]) >= 3, "nan_guard": len(after["nan_guard"]) >= 2,
               "rollbacks_or_failures": after["plateau_count"] >= 1 or lg2.state.rollbacks >= 1,
               "opponent_stats": (after["opponent_stats"] or {}).get("past_games", 0) > 0,
               "adapted_rate": after["lr"][0] != scripted7.ADAPTIVE["lr"],
               "gate_history": bool(after["gate_history"]), "ratings": bool(after["ratings"]["results"])}
    r72a = _result("7.2a", last >= n and seq == newest and not diffs and all(trivial.values()),
                   {"updates_before_kill": last, "resumed_seq": seq, "newest_valid_seq": newest,
                    "resumed_updates": after["updates"], "differences": diffs[:5], "n_differences": len(diffs),
                    "fields": len(after), "state_not_trivial": trivial,
                    "learning_rate": rate_report(scripted7.ADAPTIVE["lr"], after["lr"][0])},
                   {"updates": M["updates"], "fields": list(FIELDS)})
    lost_s = (last - lg2.trainer.updates) * scripted7.SECONDS_PER_UPDATE
    lg2.run(checks=4)
    vs = [r["version"] for r in lg2.records]
    files = sorted(p.name for p in (run / "versions").glob("V*.pt") if not p.name.endswith(".optim.pt"))
    want_files = sorted(f"V{v}.pt" for v in range(len(vs)))
    r72c = _result("7.2c", vs == list(range(len(vs))) and files == want_files and len(vs) >= 3,
                   {"versions": vs, "version_files": files},
                   {"max_version_gaps": M["max_version_gaps"], "max_version_duplicates": M["max_version_duplicates"]})
    # ---- 7.2d (and more of 7.2b): an in-process kill mid-segment, steps and checkpoint gaps across it
    run2 = out / "7.2-steps"
    rec2 = _recorder()
    die = rng.randrange(20, 39)
    t1 = scripted7.ScriptedTrainer7(seed=3, clock=scripted7.FakeClock(), die_at_update=die)
    try:
        scripted7.league(run2, t1, t1.clock, run_seed=run_seed + 1, script=script, k=40, hooks=rec2).run(checks=3)
        died = False
    except scripted7.Died:
        died = True
    t2 = scripted7.ScriptedTrainer7(seed=4, clock=scripted7.FakeClock(9_000.0))
    lg3 = scripted7.league(run2, t2, t2.clock, run_seed=run_seed + 1, script=script, k=40, hooks=rec2)
    first_resumed = lg3.trainer.updates + 1
    lost2_s = (die - 1 - lg3.trainer.updates) * scripted7.SECONDS_PER_UPDATE
    lg3.run(checks=2)
    sg = step_gaps(rec2.steps)
    resumed_steps = [st for st, s in rec2.steps if s == lg3.session]
    r72d = _result("7.2d", died and sg["sessions"] == 2 and not sg["gaps"] and resumed_steps
                   and min(resumed_steps) == first_resumed,
                   {**sg, "first_resumed_step": first_resumed, "died_before_update": die},
                   {"max_metric_step_gaps": M["max_metric_step_gaps"]})

    def train_gaps(r):
        # run time between consecutive checkpoints of one session (the scripted player's games take no run time,
        # so every such gap is training time)
        return [b["run_time_s"] - a["run_time_s"] for a, b in zip(r.ckpts, r.ckpts[1:]) if a["session"] == b["session"]]

    gaps = train_gaps(rec) + train_gaps(rec2)
    r72b = _result("7.2b", lost_s <= every and lost2_s <= every and gaps and max(gaps) <= every,
                   {"work_lost_s": lost_s, "work_lost_in_process_s": lost2_s,
                    "max_training_gap_s": max(gaps) if gaps else None, "training_checkpoints": len(gaps)},
                   {"checkpoint_every_s": every})
    # ---- 7.9a / 7.9b on the loop
    st_kill, st_steps = _stamped(run, "hash-A"), _stamped(run2, "hash-A")
    r79a = _result("7.9a:loop", st_kill["ok"] and st_steps["ok"], {"kill_run": st_kill, "steps_run": st_steps}, {})
    try:
        scripted7.league(run2, scripted7.ScriptedTrainer7(seed=5, clock=scripted7.FakeClock()),
                         scripted7.FakeClock(), run_seed=run_seed + 1, script=script, k=40, config_hash="hash-B")
        named = False
    except runcfg.ConfigMismatch as e:
        named = "hash-A" in str(e) and "hash-B" in str(e)
    t5 = scripted7.ScriptedTrainer7(seed=5, clock=scripted7.FakeClock())
    lg5 = scripted7.league(run2, t5, t5.clock, run_seed=run_seed + 1, script=script, k=40, config_hash="hash-B",
                           override="7.9b development check")
    lg5.run(checks=1)
    segs = runcfg.History(run2).segments
    newest_hash = RollingStore(run2 / "rolling").valid()[0]["config_hash"]
    r79b = _result("7.9b:loop", named and [s["n"] for s in segs] == [1, 2] and segs[1]["config_hash"] == "hash-B"
                   and newest_hash == "hash-B",
                   {"refused_naming_both": named, "segments": segs, "newest_checkpoint_hash": newest_hash}, {})
    assert isinstance(lg2, loop.League)
    return [r72a, r72b, r72c, r72d, r79a, r79b]
