"""GPU work that macOS dropped, computed again (decisions.md "Dropped GPU work in the move chooser is computed again").

macOS can throw away a package of GPU work ("command buffer") that did nothing wrong: because another program's work made
the GPU reset (InnocentVictim), or to keep the display smooth (ImpactingInteractivity). torch 2.15 then raises
AcceleratorError at the next read that waits for the GPU. The dropped package wrote nothing, so whatever it was to fill holds
old bytes. That is not only the answer being read, but also anything made in that package and kept for later passes: the
model's kept tables and net's small constants. Asking again without letting go of those would give wrong answers silently.

    dropped(error)                 whether it is one of those two errors; every other error still ends the run
    mark(model)                    notes the checksum of the weights and fixed tables of a model that is still on the CPU
    mark_weights(model, state)     the same after new weights: state is the CPU copy they were loaded from
    intact(model)                  whether the model on the GPU still is what was noted; False for a model without a note
    Retry(device).run(compute, models)   compute(), and again after a drop

Only for work that changes nothing that lasts: compute() must read models and return new tensors. The learner's updates are
not such work: a drop there ends the run, and the supervisor restarts it from the last save.
"""
from __future__ import annotations

import sys
import time
from collections import deque

import torch

PREFIX = "MPS command buffer execution failed"
REASONS = ("InnocentVictim", "ImpactingInteractivity")
WAITS_S = (0.25, 1.0)              # before the first and the second new try; a third drop in a row ends the run
MOST, WINDOW_S = 5, 600.0          # a drop that finds this many others in the last ten minutes ends the run
_NOTE = "_gpufault_note"


def dropped(error: BaseException) -> bool:
    text = str(error)
    return isinstance(error, torch.AcceleratorError) and text.startswith(PREFIX) and any(r in text for r in REASONS)


# ---------------------------------------------------------------------------------------------- is the model still whole
def _fixed(model) -> dict:
    """The tensors a model holds beside its state_dict (net.py's buffers with persistent=False)."""
    saved = set(model.state_dict())
    return {k: v for k, v in model.named_buffers() if k not in saved}


def _sha(tensors) -> str:
    from vespasian.selfplay.learner import weights_sha256

    return weights_sha256(tensors)


def mark(model) -> None:
    if any(t.device.type != "cpu" for t in (*model.parameters(), *model.buffers())):
        raise ValueError("mark a model before it is moved to the GPU: what is there is what has to be checked")
    model.__dict__[_NOTE] = (_sha(model.state_dict()), _sha(_fixed(model)))


def unmark_weights(model) -> None:
    """Before new weights are written: until mark_weights the model does not pass for whole."""
    if _NOTE in model.__dict__:
        model.__dict__[_NOTE] = (None, model.__dict__[_NOTE][1])


def mark_weights(model, state: dict) -> None:
    if _NOTE in model.__dict__:
        model.__dict__[_NOTE] = (_sha(state), model.__dict__[_NOTE][1])


def intact(model) -> bool:
    note = model.__dict__.get(_NOTE)
    return note is not None and note[0] is not None and note == (_sha(model.state_dict()), _sha(_fixed(model)))


# ---------------------------------------------------------------------------------------------- computing again
def _forget(device: torch.device, models) -> None:
    """Lets go of everything kept on the GPU that a dropped package may have been making."""
    from vespasian.model5 import net

    net.forget_consts(device)
    for m in models:
        if hasattr(m, "clear_tables"):
            m.clear_tables()


class Retry:
    def __init__(self, device, clock=None, sleep=None):
        self.device = torch.device(device)
        self.clock, self.sleep = clock or time.monotonic, sleep or time.sleep
        self.recent: deque = deque()
        self.drops = 0

    def _may_go_on(self, tries: int) -> bool:
        now = self.clock()
        while self.recent and now - self.recent[0] > WINDOW_S:
            self.recent.popleft()
        self.recent.append(now)
        self.drops += 1
        return tries < len(WAITS_S) and len(self.recent) <= MOST

    def _settle(self) -> None:
        """Takes in the errors still on their way: every package sent before this has ended when it returns."""
        if self.device.type != "mps":
            return
        for _ in range(8):
            try:
                torch.mps.synchronize()
                torch.zeros(1, device=self.device).cpu()       # torch looks for errors only when it has work to wait for
                return
            except RuntimeError as e:
                if not dropped(e):
                    raise
        raise RuntimeError("the GPU keeps dropping its work")

    def run(self, compute, models):
        """compute(), whose work reads `models`. After a drop: wait, take in late errors, check that every model is whole,
        forget what is kept on the GPU, compute again. The error itself is raised when that is not possible."""
        tries = 0
        while True:
            try:
                if tries:
                    self._settle()
                    if not all(intact(m) for m in models):
                        raise RuntimeError("GPU work was dropped and a model there is no longer the one that was loaded "
                                           "(or was never noted): not computing with it") from error
                    _forget(self.device, models)
                return compute()
            except RuntimeError as e:
                if not dropped(e) or not self._may_go_on(tries):
                    raise
                error = e.with_traceback(None)                  # the traceback would hold the failed pass's tensors
            print(f"[gpu] macOS dropped the move chooser's work, computing it again (drop {self.drops} since the last "
                  f"self-test or start, try {tries + 1}): {error}", file=sys.stderr, flush=True)
            self.sleep(WAITS_S[tries])
            tries += 1
