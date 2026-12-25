"""CPU time of the move chooser's work around the model, with the wire-block switches off and on (docs/decisions.md, "Move
chooser: positions stay wire blocks"): what a frame costs on arrival, what a batch costs, what a finished game costs.

    python -m vespasian.bench.chooser_parts [--games 60] [--seed 1] [--rounds 7] [--out FILE]
        [--save FILE | --load FILE]

Plays real training games on one worker (the tiny model against itself; the frames and games do not depend on the model's
size), keeps every decide and end frame, then times on them, one thread, the switches in turn within each round (the median
round is told):
    arrive + batch    Frames5.position of N frames and Frames5.collate of them, for several N, per batch
    keep              Frames5.slim of a frame, per decision
    game end          TrainProgram._write_arrays into a list instead of the ring, per decision written
Before it times anything it compares: a batch or a record that differs by one byte is an error (exit 1). --save / --load
keep the games, so that two versions of the code are timed on the same ones. The forward pass is not in here, and the times
are this machine's: they say nothing about another one.
"""
from __future__ import annotations

import argparse
import json
import pickle
import statistics
import sys
import time

SIZES = (1, 3, 16, 100)
ARMS = {"off": (False, False), "on": (True, True)}


class _Ring:
    def __init__(self):
        self.records = []

    def put(self, payload, n, wait=None):
        self.records.append((payload, n))
        return True


def play(games: int, seed: int) -> list:
    """[(end frame, {q: decide frame}, {q: (action, log-prob, value, entropy)})] of finished training games."""
    from vespasian.bridge.server import BridgeServer, _Slot
    from vespasian.config import run_config
    from vespasian.league import model_api
    from vespasian.rsenc import match_identity
    from vespasian.selfplay.actor import Actor, TrainProgram

    seen, over = {}, []

    class Keeping(Actor):
        def _record(self, G, m, role, pos, a, lp, v, ent):
            frames, said = seen.setdefault(G.g, ({}, {}))
            frames[int(m["q"])], said[int(m["q"])] = dict(m), (a, lp, v, ent)
            return super()._record(G, m, role, pos, a, lp, v, ent)

        def on_end(self, msg):
            if msg.get("result") is not None:
                over.append((msg, *seen.pop(str(msg["g"]), ({}, {}))))
            return super().on_end(msg)

    prog = TrainProgram("selfplay", match_identity.gen_teams(12, seed), seed, 0.95, _Ring())
    actor = Keeping(model_api.play_encoder(), "cpu", seed)
    actor.set_model("learner", model_api.build(model_api.tiny_config(), seed=seed))
    actor.program = prog
    srv = BridgeServer(run_config(seed=seed), mode="match", batch_policy=actor, scheduler=actor, games_per_worker=16,
                       **model_api.bridge_options("training"))
    srv.n_workers, srv.slots = 1, [_Slot(0)]
    with srv:
        srv.wait_ready(600)
        srv.go()
        srv.run_until(lambda: prog.c["games"] >= games, 3600)
    return over[:games]


def _switch(arm: str) -> None:
    from vespasian.model5 import frames

    frames.FROM_BLOCKS, frames.FAST_END = ARMS[arm]


def _finish(games: list, clock) -> tuple:
    """Every game's end with the switches as they are -> (seconds in _write_arrays, the records)."""
    from vespasian.model5.frames import Frames5
    from vespasian.selfplay.actor import TrainProgram, _Game, _Lite

    ring, enc = _Ring(), Frames5()
    prog = TrainProgram("selfplay", [], 0, 0.95, ring)
    ready = []
    for end, frames, said in games:
        g = str(end["g"])
        prog.builder.begin(g, {"p1": "learner", "p2": "learner"})
        G = _Game(g=g, program=prog, sides={}, meta={}, arrays=True, enc=enc)
        for q, m in frames.items():
            pos = enc.position(m)
            G.lite[q] = _Lite(side=m["s"], rq=int(m["rq"]), n=int(pos.n), tk=pos.tk, block=pos.block, slim=enc.slim(pos))
            a, lp, v, G.ent[q] = said[q]
            prog.builder.decide({k: m[k] for k in ("t", "g", "s", "q", "rq", "kind", "n") if k in m})
            prog.builder.act(g, q, a, lp, v)
        ready.append((G, prog.builder.end(end)))
    t = clock()
    for G, trajs in ready:
        prog._write_arrays(G, trajs)
    return clock() - t, ring.records


def _bytes(batch) -> dict:
    return {k: (v.dtype, v.shape, v.numpy().tobytes()) for k, v in batch.items()}


def measure(games: list, rounds: int = 7) -> dict:
    import torch

    from vespasian.model5 import frames as F

    clock, enc = time.thread_time, F.Frames5()
    msgs = [m for _, frames, _ in games for m in frames.values()]
    if not msgs:
        raise ValueError("no finished game to time")
    was, threads = (F.FROM_BLOCKS, F.FAST_END), torch.get_num_threads()
    torch.set_num_threads(1)
    times: dict = {}
    try:
        got = {}
        for arm in ARMS:                                                        # the same bytes, or nothing is timed
            _switch(arm)
            got[arm] = ([_bytes(enc.collate([enc.position(m) for m in msgs[i:i + n]]))
                         for n in SIZES for i in range(0, len(msgs), max(n, len(msgs) // 20))], _finish(games, clock)[1])
        if got["on"] != got["off"]:
            raise AssertionError("the two ways differ: a batch or a record is not the same bytes")
        written = sum(n for _, n in got["on"][1])
        del got
        for r in range(rounds):
            for arm in (ARMS if r % 2 else reversed(ARMS)):
                _switch(arm)
                row = times.setdefault(arm, {})
                for n in SIZES:
                    k = max(4, 400 // n)
                    picks = [[msgs[(j * n + i) % len(msgs)] for i in range(n)] for j in range(k)]
                    t = clock()
                    for p in picks:
                        enc.collate([enc.position(m) for m in p])
                    row.setdefault(f"arrive + batch of {n}, ms", []).append(1e3 * (clock() - t) / k)
                some = [enc.position(m) for m in msgs[:300]]
                t = clock()
                kept = [enc.slim(p) for p in some]
                row.setdefault("keep, ms per decision", []).append(1e3 * (clock() - t) / len(kept))
                row.setdefault("game end, ms per decision", []).append(1e3 * _finish(games, clock)[0] / written)
    finally:
        F.FROM_BLOCKS, F.FAST_END = was
        torch.set_num_threads(threads)
    med = {a: {k: statistics.median(v) for k, v in row.items()} for a, row in times.items()}
    return {"games": len(games), "decisions": len(msgs), "written": written, "rounds": rounds, **med}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.bench.chooser_parts", description=__doc__.split("\n\n")[0])
    ap.add_argument("--games", type=int, default=60)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--rounds", type=int, default=7)
    ap.add_argument("--out", help="also write the result there, as JSON")
    files = ap.add_mutually_exclusive_group()
    files.add_argument("--save", help="keep the games played in this file")
    files.add_argument("--load", help="time the games of this file (one of --save's: a pickle, so only your own)")
    a = ap.parse_args(argv)
    if a.load:
        with open(a.load, "rb") as fh:
            games = pickle.load(fh)
    else:
        games = play(a.games, a.seed)
    if a.save:
        with open(a.save, "wb") as fh:
            pickle.dump(games, fh)
    try:
        r = measure(games, a.rounds)
    except AssertionError as e:
        print(e, file=sys.stderr)
        return 1
    print(f"{r['games']} games, {r['decisions']} decisions, {r['written']} written; one thread, median of {r['rounds']} "
          f"rounds; the bytes are the same both ways")
    for k in r["on"]:
        print(f"{k:<30}{r['off'][k]:>9.4f} -> {r['on'][k]:.4f}   ({r['off'][k] / r['on'][k]:.1f} times)")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(r, fh, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
