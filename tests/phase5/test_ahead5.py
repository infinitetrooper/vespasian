"""The learner's waiting between two batches, taken out without changing what is learned (docs/decisions.md): only the decisions
that are learned from are decoded (learner.RawBatch), the next batch is made on a thread while this one trains
(selfplay/ahead.py, FastPPOTrainer.prepare) with its room in the ring freed no earlier, and the weights go to the actor through
shared memory (selfplay/weights.py). The learner's process gives the weights, statistics, and generator of a plain loop over
the same batches, bit for bit, also over a save and a load made while a batch is ready.
"""
from __future__ import annotations

import json
import multiprocessing as mp
import queue
import threading
import time
from types import SimpleNamespace

import pytest
import torch

from tests.phase5.conftest import decoded
from tests.phase5.test_pack5 import _traj
from vespasian.league import model_api
from vespasian.model5.pack import pack5
from vespasian.selfplay import learner, weights
from vespasian.selfplay.ahead import Ahead
from vespasian.selfplay.ring import Ring
from vespasian.train import ppo, ppo5

SEED = 57101
BS, MB = 96, 24


@pytest.fixture(scope="module")
def records(real_rows, real_arrays, real_closed_rows):
    """Ring records (payload, decisions) of 5 to 11 real positions, with numbers that differ from row to row."""
    g, out = torch.Generator().manual_seed(SEED), []
    for rows, arrays in ((real_rows, real_arrays), (real_closed_rows, decoded(real_closed_rows))):
        blocks, ns, opp, nums = _traj(rows, arrays, k=10 ** 6)
        m = len(blocks)
        nums |= {"logp": (-3 * torch.rand(m, generator=g)).tolist(), "value": torch.rand(m, generator=g).tolist(),
                 "adv": torch.randn(m, generator=g).tolist(), "ret": torch.rand(m, generator=g).tolist()}
        a, k = 0, 0
        while a < m:
            b = min(m, a + 5 + k % 7)
            out.append((pack5(blocks[a:b], ns[a:b], opp[a:b], **{x: v[a:b] for x, v in nums.items()}), b - a))
            a, k = b, k + 1
    return out


def feed(records, decisions):
    """Records, again and again in an order of their own, until they hold `decisions`."""
    g, out, n = torch.Generator().manual_seed(SEED + 1), [], 0
    while n < decisions:
        out.append(records[int(torch.randint(0, len(records), (1,), generator=g))])
        n += out[-1][1]
    return out


@pytest.fixture
def ring():
    r = Ring.create(64 << 20, mp.get_context("spawn"),
                    extra=weights.room(model_api.build(model_api.tiny_config(), seed=0).state_dict()))
    yield r
    r.close()
    r.unlink()


def fill(ring, recs):
    for p, n in recs:
        assert ring.put(p, n)


# ------------------------------------------------------------------------------------------- decoding only what is asked for
def test_a_raw_batch_gives_the_whole_batchs_rows(records):
    raw = [s for p, _ in records for s in learner.raw_samples5(p)]
    ro, e = learner.rollout5_from_raw(raw)
    late, e2 = learner.rollout5_from_raw(raw, later=True)
    assert isinstance(late.batch, learner.RawBatch) and len(late) == len(ro) and e == e2
    late.validate()
    shortest = torch.tensor([min(range(len(raw)), key=lambda i: raw[i][1])])        # (padded as the whole batch all the same)
    for rows in (torch.randperm(len(raw), generator=torch.Generator().manual_seed(1))[:40], shortest, None):
        a, b = (ro.batch, late.batch.whole()) if rows is None else (ro.batch.index(rows), late.batch.index(rows))
        assert list(a) == list(b)
        for k in a:
            assert a[k].dtype == b[k].dtype and a[k].shape == b[k].shape and torch.equal(a[k], b[k]), k


def test_a_wrong_block_is_refused_in_the_old_words(records):
    raw = [s for p, _ in records[:4] for s in learner.raw_samples5(p)]
    raw[3] = (b"XXXX" + bytes(raw[3][0])[4:], *raw[3][1:])
    said = []
    for later in (False, True):
        with pytest.raises(Exception, match="magic") as e:
            learner.rollout5_from_raw(raw, later=later)
        said.append((e.type, str(e.value)))
    assert said[0] == said[1]


# ------------------------------------------------------------------------------------------- the ring and the thread
def test_peek_frees_no_room_and_take_does(ring):
    fill(ring, [(bytes([k]) * (100 + k), k) for k in range(1, 6)])
    before = ring.stats()
    got, mark = ring.peek(5)
    assert got == [(bytes([k]) * (100 + k), k) for k in (1, 2, 3)] and ring.stats() == before
    ring.take(mark)
    after = ring.stats()
    assert after["backlog"] == 9 and after["records_read"] == 3 and after["used_bytes"] < before["used_bytes"]
    assert [d for _, d in ring.get(100)] == [4, 5]


def _ahead(ring, size=10, build=None):
    return Ahead(ring, size, list, build or (lambda s, k: (k, s)))


def _until(ok, s=10):
    t = time.monotonic()
    while not ok():
        assert time.monotonic() - t < s
        time.sleep(0.002)                                      # (a tight loop would keep the threads from Python)
    return True


def test_batches_come_whole_in_order_and_free_their_room_when_taken(ring):
    sent = [bytes(range(k, k + 7)) for k in range(0, 70, 7)]
    fill(ring, [(p, len(p)) for p in sent])
    a, got = _ahead(ring), []
    for k in range(6):
        a.start(k)
        a.start(99)                                            # one is under way: nothing happens
        backlog = ring.backlog()
        assert _until(a.ready) and ring.backlog() == backlog == 70 - 7 * -(-10 * k // 7)
        number, samples = a.take()
        assert number == k and len(samples) == 10
        got += samples
        assert ring.backlog() + len(a.carry) == 70 - 10 * (k + 1)
    assert got == list(range(60))


def test_rest_stops_the_waiting_and_drop_leaves_the_records(ring):
    a = _ahead(ring)
    a.start(1)
    assert not a.ready()
    a.settle()                                                 # held: too little data, nothing made
    assert a.pending is None and not a.ready()
    fill(ring, [(bytes(range(12)), 12)])
    a.start(2)
    assert _until(a.ready)
    a.settle()
    assert a.pending == (2, list(range(10)))
    a.drop()
    assert a.pending is None and ring.backlog() == 12 and a.carry == []


def test_what_goes_wrong_on_the_thread_is_raised_by_the_learner(ring):
    def bad(samples, k):
        raise ValueError("a bad batch")

    fill(ring, [(bytes(12), 12)])
    a = _ahead(ring, build=bad)
    a.start(0)
    with pytest.raises(ValueError, match="a bad batch"):
        _until(a.ready)
    a.close()


# ------------------------------------------------------------------------------------------- the weights
def test_shared_weights_are_the_same_bytes_and_never_half_of_two_sets(ring):
    a, b, c = (model_api.build(model_api.tiny_config(), seed=k).state_dict() for k in (1, 2, 3))
    w, r = weights.SharedWeights(ring, a), weights.SharedWeights(ring, a)
    with pytest.raises(RuntimeError, match="no weights"):
        r.read()
    for s in (a, b, c):
        w.write(s)
        got = r.read()
        assert list(got) == list(s) and learner.weights_sha256(got) == learner.weights_sha256(s)
    # two sets written while the reader copies: its slot was written over, so it reads again
    head, n = r._head, []

    def slow():
        n.append(1)
        if len(n) == 2:
            w.write(a)
            w.write(b)
        return head()

    r._head = slow
    assert learner.weights_sha256(r.read()) == learner.weights_sha256(b) and len(n) == 4
    with pytest.raises(ValueError, match="other names"):
        w.write({**a, "more": torch.zeros(1)})


# ------------------------------------------------------------------------------------------- the learner itself
class Learner:
    """learner_main on a thread of this process."""

    def __init__(self, ring, path, cfg, **spec):
        self.ring, self.msgs, self.cmds = ring, queue.Queue(), queue.Queue()
        num = lambda v: SimpleNamespace(value=v)                                         # noqa: E731
        self.ctl = {"stop": threading.Event(), "pause": threading.Event(), "idle": threading.Event(), "version": num(-1),
                    "last_update_s": num(0.0), "clock": (num(0.0), num(-1.0)), "until": num(0), "updates": num(0),
                    "skipped": num(0), "cmdq": self.cmds}
        c = model_api.tiny_config()
        self.log = path / "metrics.jsonl"
        spec = {"width": 0, "model": "full5", "arch": model_api.arch_of(c), "any_size": True, "init_seed": 5,
                "trainer_seed": 9, "ppo": cfg, "batch_size": BS, "device": "cpu", "amp": False, "compile": False,
                "metrics_path": str(self.log), "threads": torch.get_num_threads(), **spec}
        self.thread = threading.Thread(target=learner.learner_main, args=(spec, ring.handle(), self.ctl, self.msgs))
        self.thread.start()

    def to(self, updates):
        self.ctl["until"].value = updates
        assert _until(lambda: self.ctl["updates"].value >= updates and self.ctl["idle"].is_set() or not self.thread.is_alive(), 120)
        assert self.thread.is_alive(), list(self.msgs.queue)

    def ask(self, **cmd):
        self.cmds.put(dict(cmd, id=1))
        while True:
            m = self.msgs.get(timeout=60)
            if m["t"] == "reply":
                assert m["ok"], m
                return m

    def rows(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()]

    def end(self):
        self.ctl["stop"].set()
        self.thread.join(60)
        assert not self.thread.is_alive()


def plain(recs, cfg, updates, nan_at=(), share_every=2):
    """The same training without any of it: batches cut from the records in order, one update after the other."""
    raw = [s for p, _ in recs for s in learner.raw_samples5(p)]
    m = model_api.build(model_api.tiny_config(), seed=5)
    tr, stats, gens = ppo5.FastPPOTrainer(m, ppo.PPOConfig(**cfg), seed=9), [], []
    for k in range(updates):
        ro, _ = learner.rollout5_from_raw(raw[k * BS:(k + 1) * BS])
        if k in nan_at:
            ro.returns[0] = float("nan")
        stats.append(tr.update(ro, measure_share=k % share_every == 0))
        gens.append(tr.gen.get_state())
    return tr, stats, gens


def same_rows(rows, stats):
    assert len(rows) == len(stats)
    for r, s in zip(rows, stats, strict=True):
        for k in ("samples", "passes", "nonfinite", "skipped", "policy_loss", "value_loss", "pred_loss", "grad_share",
                  "approx_kl", "clip_frac", "grad_norm", "lr", "lr_next"):
            assert repr(r[k]) == repr(s[k]) or str(r[k]) == str(s[k]), k


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(ppo, "MINIBATCH", MB)
    monkeypatch.setattr(ppo5, "MINIBATCH", MB)
    monkeypatch.setattr(learner, "GRAD_SHARE_EVERY", 2)


CFG = dict(lr=3e-3, entropy_coef=0.01, batch_size=BS, gae_lambda=0.95)


@pytest.mark.parametrize("cfg", [{}, {"passes": 1}, {"passes": 1, "keep": 0.5}, {"keep": 0.5, "accumulate": 2}], ids=str)
def test_the_learner_learns_what_a_plain_loop_learns(records, ring, tmp_path, small, cfg):
    cfg, recs = {**CFG, **cfg}, feed(records, 5 * BS + 40)
    fill(ring, recs)
    tr, stats, gens = plain(recs, cfg, 5, nan_at=(1,))
    ln = Learner(ring, tmp_path, cfg, nan_updates=[1])
    try:
        ln.to(3)
        # held with the next batch made or on its way: the save is the state after update 3, without that batch's draws
        ln.ask(t="save", path=str(tmp_path / "s.pt"))
        saved = torch.load(tmp_path / "s.pt", weights_only=True)
        assert torch.equal(saved["shuffle"]["generator"], gens[2]) and saved["shuffle"]["updates"] == 3
        ln.to(5)
        same_rows(ln.rows(), stats)
        assert [r["skipped"] for r in ln.rows()] == [False, True, False, False, False]
        assert all(0 <= r["wait_data_s"] <= r["wait_s"] and r["batch_s"] > 0 for r in ln.rows())
        want = learner.weights_sha256(tr.model)
        got = weights.SharedWeights(ring, tr.model.state_dict()).read()
        assert learner.weights_sha256(got) == want and ln.ctl["version"].value == 5
    finally:
        ln.end()


def test_the_next_updates_first_copies_are_made_before_the_results_are_read(records, small):
    """Prepared.send while the update before runs: the same training, and nothing left to copy when its turn comes."""
    cfg, recs = {**CFG, "passes": 1}, feed(records, 3 * BS)
    tr, stats, _ = plain(recs, cfg, 3)
    raw = [s for p, _ in recs for s in learner.raw_samples5(p)]
    early = ppo5.FastPPOTrainer(model_api.build(model_api.tiny_config(), seed=5), ppo.PPOConfig(**cfg), seed=9)
    todo = [early.prepare(learner.rollout5_from_raw(raw[k * BS:(k + 1) * BS])[0], measure_share=k % 2 == 0) for k in range(3)]
    early.while_gpu_works = lambda: todo[1].send(early.device) if len(todo) > 1 else None
    got = []
    while todo:
        assert (todo[0].sent is not None) == bool(got)
        got.append(early.update(todo[0]))
        del todo[0]
    assert learner.weights_sha256(early.model) == learner.weights_sha256(tr.model)
    assert [x["policy_loss"] for x in got] == [x["policy_loss"] for x in stats]


@pytest.mark.parametrize("resume", [True, False])
def test_a_load_drops_the_batch_that_was_ready(records, ring, tmp_path, small, resume):
    """Resume: a saved state goes on as if nothing had happened. Rollback: the generator runs on from the last update made."""
    cfg = {**CFG, "passes": 1, "keep": 0.5}
    recs = feed(records, 3 * BS)
    fill(ring, recs)
    tr, _, gens = plain(recs, cfg, 2)
    ln = Learner(ring, tmp_path, cfg)
    try:
        ln.to(2)
        ln.ask(t="save", path=str(tmp_path / "s.pt"))
        saved = torch.load(tmp_path / "s.pt", weights_only=True)
        if not resume:
            del saved["shuffle"]
            torch.save(saved, tmp_path / "s.pt")
        ln.ask(t="load", path=str(tmp_path / "s.pt"))
        ln.ask(t="save", path=str(tmp_path / "t.pt"))
        after = torch.load(tmp_path / "t.pt", weights_only=True)
        assert torch.equal(after["shuffle"]["generator"], gens[1])
        assert learner.weights_sha256(after["weights"]) == learner.weights_sha256(tr.model)
        ring.get(ring.backlog())                                       # as the league does after a load
        more = feed(records[::-1], BS)
        fill(ring, more)
        ln.to(3)
        tr.fresh = True
        want = tr.update(learner.rollout5_from_raw([s for p, _ in more for s in learner.raw_samples5(p)][:BS])[0],
                         measure_share=True)
        same_rows(ln.rows()[2:], [want])
    finally:
        ln.end()


def test_the_learner_ends_while_it_waits_for_data(ring, tmp_path, small):
    ln = Learner(ring, tmp_path, CFG)
    ln.ctl["until"].value = 5
    time.sleep(0.2)
    ln.end()
    assert ln.ctl["updates"].value == 0 and [m["t"] for m in ln.msgs.queue] == ["start", "stopped"]


def test_the_log_tells_waiting_for_data_from_making_the_batch(records, ring, tmp_path, small, monkeypatch):
    real = learner.rollout5_from_raw
    monkeypatch.setattr(learner, "rollout5_from_raw", lambda *a, **k: time.sleep(0.3) or real(*a, **k))
    fill(ring, feed(records, BS))
    ln = Learner(ring, tmp_path, CFG)
    try:
        ln.to(1)
        time.sleep(0.5)                                                # held: counts as neither
        ln.ctl["until"].value = 2
        time.sleep(0.5)                                                # no data
        fill(ring, feed(records, BS))
        ln.to(2)
        a, b = ln.rows()
        assert a["wait_data_s"] < 0.2 and a["wait_s"] >= 0.3 and a["batch_s"] >= 0.3
        assert 0.4 <= b["wait_data_s"] <= 0.9 and b["wait_s"] >= b["wait_data_s"] + 0.3
    finally:
        ln.end()
