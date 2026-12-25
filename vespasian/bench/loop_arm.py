"""One arm of the switch trial (vespasian/bench/switch_trial.py): the league's trainer, whole, on one tree of this project's
code, timed. The same file runs V1's old code and the new code, so the clock and the counting are the same for both.

    TREE/.venv/bin/python -P THIS_FILE --tree TREE --config RUN_CONFIG --out DIR --weights V.pt [--past V.pt ...]
        --warmup-s S --minutes M [--every-s 60] [--seed N] [--facts production|verify] [--learner '{"flat_adam": true}']
        [--smoke]                                                           (PYTHONPATH=TREE, PYTHONSAFEPATH=1)

It imports only the standard library here, and below only what commit b08c1b7 (the code V1 was launched with) has; it stops if
the `vespasian` it gets is not TREE's. The trainer gets the settings of RUN_CONFIG through that tree's own
ops.run.trainer_options, the weights and optimiser state of --weights and 1 game in 5 against the --past versions. The
games come from --seed, so every arm gets the same teams and battle seeds in the same order.

DIR gets settings.json, minutes.jsonl (a row a minute, also printed; "counted" false in the warm-up), summary.json and the
trainer's own files (DIR/run). It checks nothing about other runs: the trial does that, and stops it.
    --learner   the learner's speed switches, for a tree that has them
    --smoke     the tiny model on the CPU: tests the tool, measures nothing
"""
import argparse
import dataclasses
import json
import os
import signal
import sys
import time
from pathlib import Path

SEED = 90_419
COUNTS = ("rows_nonfinite", "encode_errors")
BAD = (*COUNTS, "updates_skipped", "worker_deaths", "games_discarded")
HEAT = ("nominal", "fair", "serious", "critical")


class TimeUp(Exception):
    pass


def edges(warm: float, counted: float, every: float) -> list:
    """[(seconds since the start, counted)]: where each row ends. A part's last row is up to half a step longer or shorter."""
    out = []
    for start, length, mine in ((0.0, warm, False), (warm, counted, True)):
        if length > 0:
            n = max(1, int(length / every + 0.5))
            out += [(start + k * every, mine) for k in range(1, n)] + [(start + length, mine)]
    return out


def summarise(rows: list, complete: bool, error=None) -> dict:
    """The counted rows as one record. Rates are over the whole counted time, waiting included."""
    rows = [r for r in rows if r["counted"]]
    s = {"complete": bool(complete), "error": error, "rows": len(rows)}
    if not rows:
        return s
    secs, dec, ups = (sum(r[k] for r in rows) for k in ("seconds", "decisions", "updates"))
    work = [x for r in rows for x in r["update_s"]]
    ends = [x for r in rows for x in r["updates_at"]]
    heat = [r["thermal"] for r in rows]
    known = [h for h in heat if h in HEAT]
    half = len(rows) // 2
    rate = lambda rs: sum(r["decisions"] for r in rs) / max(1e-9, sum(r["seconds"] for r in rs))       # noqa: E731
    s.update(seconds=secs, decisions=dec, decisions_per_s=dec / secs, updates=ups,
             games=sum(r["games"] for r in rows),
             # the loop, playing and training together: from the first update that ended in the counted time to the last
             seconds_per_update=(ends[-1] - ends[0]) / (len(ends) - 1) if len(ends) > 1 else None,
             learner_s_per_update=sum(work) / len(work) if work else None,      # the learner's own work on one update
             first_half_per_s=rate(rows[:half]) if half else None, second_half_per_s=rate(rows[half:]),
             thermal_worst=max(known, key=HEAT.index) if known else "unknown",
             thermal_rows={h: heat.count(h) for h in dict.fromkeys(heat)},
             bad={k: sum(r[k] for r in rows) for k in BAD})
    return s


def _write(path: Path, obj) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True, default=str) + "\n")
    os.replace(tmp, path)


class Recorder:
    def __init__(self, tr, out: Path, a, thermal):
        self.tr, self.thermal = tr, thermal
        self.fh = open(out / "minutes.jsonl", "w")
        self.metrics = tr.tdir / "metrics.jsonl"
        self.pos, self.rows, self.ends = 0, [], []
        self.edges = edges(a.warmup_s, 60 * a.minutes, a.every_s)
        self.t0 = time.monotonic()
        self.last = self._read()
        self.seen = tr.updates

    def _read(self) -> dict:
        tr = self.tr
        return {"t": time.monotonic(), "decisions": tr.actor.c["decisions"], "updates": tr.updates, "games": tr.games,
                "updates_skipped": tr.skipped, "worker_deaths": tr.srv.totals()["deaths"], "games_discarded": tr.discarded,
                **{k: tr.actor.c[k] for k in COUNTS}}

    def _learner_rows(self) -> list:
        if not self.metrics.exists():
            return []
        with open(self.metrics, "rb") as fh:
            fh.seek(self.pos)
            data = fh.read()
        data = data[:data.rfind(b"\n") + 1]
        self.pos += len(data)
        return [json.loads(x) for x in data.splitlines()]

    def tick(self) -> None:
        if self.tr.updates > self.seen:
            self.ends += [round(time.monotonic() - self.t0, 2)] * (self.tr.updates - self.seen)
            self.seen = self.tr.updates
        if time.monotonic() - self.t0 < self.edges[0][0]:
            return
        _, counted = self.edges.pop(0)
        old, new, ups = self.last, self._read(), self._learner_rows()
        self.last = new
        r = {"at_s": round(new["t"] - self.t0, 1), "counted": counted, "seconds": new["t"] - old["t"],
             **{k: new[k] - old[k] for k in new if k != "t"},
             "updates_at": self.ends, "update_s": [u["update_s"] for u in ups], "kl": [u.get("approx_kl") for u in ups], "thermal": self.thermal()}
        self.rows.append(r)
        self.ends = []
        self.fh.write(json.dumps(r) + "\n")
        self.fh.flush()
        print(f"{r['at_s']:7.0f} s{'' if counted else ' (warm-up)'}: {r['decisions'] / r['seconds']:6.1f} decisions/s, "
              f"{r['updates']} updates, heat {r['thermal']}", flush=True)
        if not self.edges:
            raise TimeUp


def run(a) -> dict:
    import vespasian

    tree = Path(a.tree).resolve()
    if Path(vespasian.__file__).resolve().parent != tree / "vespasian":
        raise SystemExit(f"this Python takes vespasian from {vespasian.__file__}, not from {tree}")
    from vespasian import envlog
    from vespasian.league import model_api, versions
    from vespasian.league.trainer5 import Trainer5
    from vespasian.ops import run as ops_run, runcfg

    def thermal():
        try:
            return envlog.THERMAL_NAMES.get(envlog.thermal_state_raw(), "unknown")
        except Exception:                               # noqa: BLE001  a missing reading must not end a measurement
            return "unknown"

    class Timed(Trainer5):
        """Trainer5 itself; `tick` is called at every turn of its training loop."""
        tick = None

        def _observe(self):
            got = super()._observe()
            if self.tick is not None:
                self.tick()
            return got

    out = Path(a.out).resolve()
    out.mkdir(parents=True)                             # a new folder, always
    opts = ops_run.trainer_options(runcfg.load(a.config))
    if a.smoke:
        opts.update(model_config=model_api.tiny_config(), device="cpu", amp=False, compile=False, pool="top25",
                    max_in_flight=16, ppo=dataclasses.replace(opts["ppo"], batch_size=256))
    elif opts["device"] != model_api.play_device():
        raise SystemExit(f"the run trains on {opts['device']!r}, which this computer does not have")
    if a.learner:
        opts["learner_options"] = json.loads(a.learner)
    if a.facts:
        model_api.facts_option = lambda: {"mode": a.facts}
    start, meta = versions.load_version(a.weights)
    if meta["model_config"] != opts["model_config"]:
        raise SystemExit(f"{a.weights} is a {meta['model_config']} model, the run's is {opts['model_config']}")
    adam = versions.load_optimizer_state(a.weights)
    settings = {"tree": str(tree), "builds": runcfg.live_builds(tree), "seed": a.seed, "warmup_s": a.warmup_s,
                "minutes": a.minutes, "facts": model_api.facts_option(), "weights": str(a.weights),
                "optimiser_state": adam is not None, "past": [str(p) for p in a.past], "smoke": a.smoke,
                "options": {k: dataclasses.asdict(v) if dataclasses.is_dataclass(v) else v for k, v in opts.items()}}
    _write(out / "settings.json", settings)
    tr = rec = error = None
    complete = False
    try:
        tr = Timed(out / "run", a.seed, **opts)
        tr.load(start.state_dict(), adam)
        for p in a.past:
            tr.add_opponent(versions.read_meta(p)["version"], p)
        tr.resume()
        _write(out / "settings.json", {**settings, "live": tr.live_settings()})
        rec = Recorder(tr, out, a, thermal)
        tr.tick = rec.tick
        try:
            tr.train_updates(10 ** 9)
        except TimeUp:
            complete = True
    except BaseException as e:
        error = f"{type(e).__name__}: {e}"
        raise
    finally:
        try:
            if tr is not None:
                tr.tick = None
                tr.close()
        finally:
            s = summarise(rec.rows if rec else [], complete, error)
            _write(out / "summary.json", s)
    return s


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="loop_arm.py", description="One timed arm of the switch trial.")
    for k in ("--tree", "--config", "--out", "--weights"):
        ap.add_argument(k, required=True)
    ap.add_argument("--past", nargs="*", default=[])
    ap.add_argument("--warmup-s", type=float, required=True)
    ap.add_argument("--minutes", type=float, required=True)
    ap.add_argument("--every-s", type=float, default=60.0)
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--facts", choices=("production", "verify"))
    ap.add_argument("--learner")
    ap.add_argument("--smoke", action="store_true")
    return ap


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))       # so that the trainer is closed on the way out
    s = run(parser().parse_args())
    print(f"{s['decisions_per_s']:.1f} decisions/s, {s['updates']} updates")
