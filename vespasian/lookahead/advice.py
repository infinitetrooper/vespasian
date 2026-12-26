"""Look-ahead in training, advice mode (docs/think-ahead-plan.md 3.7 way B; docs/verification/look-ahead/LA6.md).

The learner acts exactly as without it. A share of its turn decisions is also looked ahead, beside the game, and the
looked-ahead policy goes into the ring record as the step's target, which the loss pulls the policy towards
(vespasian.train.ppo "Look-ahead in training").

    picked(run_seed, battle, side, round, share) -> bool    whether a decision gets advice: a hash of its name, so the acting
        random stream is not touched. battle: the battle's seed (the actor's game ids start again after a pause)
    Advice(cfg, run_seed, log=None)      one for a training run; cfg: vespasian.lookahead.settings.train()
        .cfg       goes into the learner's SideRole.look; .driver is the actor's Driver (selfplay.actor takes both from the
                   training program's `advice`)
        .take(g) -> {q: (option indices, probabilities)}     a game's targets, once, at its end. The worker sends a game's end
                   after its last advice, so all are there; a game that died takes what was under way with it ("lost")
        .summary() -> counts of this session (below); .flush() writes them now
    log: a file that gets the summary as a JSON line at most once a minute.

summary(): turns (the learner's turn decisions), picked, looked (gave a target), skipped {reason: n} ("top_prob": the policy was
sure, skip_top_prob), lost, by_sheets ({"open": {"decisions": picked and asked, "looked"}, "closed": ...}), differs (share of targets whose favourite is not the acting policy's), gain (mean looked-ahead win
chance of the target minus the acting policy's, both over the candidates), rows (model rows), ms_mean and ms_p90 (the worker's
time for one, waiting included), errors.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import defaultdict
from pathlib import Path

from vespasian.lookahead.driver import Driver

LOG_EVERY_S = 60.0


def picked(run_seed, battle, side: str, rnd: int, share: float) -> bool:
    h = hashlib.sha256(f"vespasian/la/advice|{run_seed}|{battle}|{side}|{rnd}".encode()).digest()
    return int.from_bytes(h[:8], "big") < share * 2.0 ** 64


class Advice:
    def __init__(self, cfg: dict, run_seed: int, log=None, clock=time.monotonic) -> None:
        self.cfg, self.run_seed, self.clock = dict(cfg), int(run_seed), clock
        self.log = Path(log) if log is not None else None
        self.driver = Driver()
        self.driver.picked = lambda battle, side, rnd: picked(self.run_seed, battle, side, rnd, self.cfg["share"])
        self.driver.on_target = self._target
        self.targets: dict = defaultdict(dict)          # game -> {q: target}
        self.differs, self.gained = 0, 0.0
        self._written = clock()

    def _target(self, key, idx, p, info) -> None:
        self.targets[key[0]][key[2]] = (idx, p)
        self.differs += info["differs"]
        self.gained += info["gain"]

    def take(self, g) -> dict:
        if self.log is not None and self.clock() - self._written >= LOG_EVERY_S:
            self.flush()
        return self.targets.pop(str(g), {})

    def summary(self) -> dict:
        d, n = self.driver.summary(), self.driver.c["looked"]
        return {"depth": self.cfg["depth"], "share": self.cfg["share"], "turns": self.driver.c["turns"],
                "picked": self.driver.c["picked"], **{k: d[k] for k in ("looked", "skipped", "lost", "by_sheets")},
                "differs": self.differs / n if n else None, "gain": self.gained / n if n else None,
                **{k: d[k] for k in ("rows", "ms_mean", "ms_p90", "errors")}}

    def flush(self) -> None:
        self._written = self.clock()
        if self.log is not None:
            with open(self.log, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"time": time.time(), **self.summary()}) + "\n")
