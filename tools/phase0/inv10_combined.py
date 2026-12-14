#!/usr/bin/env python3
"""Phase 0, investigation 0.10 (throwaway measurement script, not product code): combined load (B5).

Plan row 0.10: simulator workers, batched inference and training steps run AT THE SAME TIME with a
synthetic ~5M PyTorch model (settings as in docs/architecture.md, "Model and framework settings") and 2 PPO passes per batch.
One 15-minute run per candidate: the two fastest worker counts from 0.5 that the operating point can
run (8 and 6; operating point full load from 0.12/0.6) x the two fastest transports from 0.7 (TCP
loopback, stdin/stdout pipes), with a 5-minute cool-down between runs. Reg M-D. Record (a) decisions
generated per second and (b) training positions consumed per second; the compared figure is the
end-to-end rate min(a, b / 2) over the last 5-minute window. Trust check: total memory < 12 GB, swap
growth <= 1 GB, the three 5-minute windows agree within 10% on both figures.

Processes in one run:
  - N Node workers (tools/phase0/inv10_worker.js): Showdown direct mode, random-vs-random, about 256
    games in flight in all; every decision (both seats, forced ones too) sends a 16,544-byte
    observation frame over the bridge and waits for the model's action.
  - this process ("actor"): the bridge server (0.7's single-threaded selector loop) and batched
    inference on the Mac's GPU (MPS) with the ~5M model in fp16: frames are batched (up to 512),
    padded to a multiple of 64, run through the model, actions sampled from the masked policy,
    replies sent. Each position (obs fp16, mask, sampled actions, log-prob, value) is written into a
    shared-memory ring for the learner. It reloads the learner's weights whenever a new version is
    published.
  - one learner process (this script, role `learner`): waits for a full rollout of R = 8,192 new
    positions, copies it to the GPU, runs 2 PPO passes over it in shuffled minibatches of 512
    (fp16 autocast + torch.compile, Adam, grad-norm clip 0.5), publishes the weights, repeats.
  The ring holds at most one rollout ahead of the one being trained on; when it is full the actor
  stops answering (back-pressure), so generation can't run ahead of learning and starve the GPU.

usage:
  inv10_combined.py smoke                         # 2 workers, 60 s, both transports
  inv10_combined.py run --workers 8 --transport tcp [--minutes 15] [--warmup 30] [--tag T]
  inv10_combined.py schedule [--cooldown 300]     # the four candidates, 5-minute cool-down before each
  inv10_combined.py report                        # runs/phase-0/results/0.10-summary.json + 0.10-tables.md
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import resource
import selectors
import socket
import statistics
import struct
import subprocess
import sys
import threading
import time
import zlib
from datetime import datetime, timezone
from multiprocessing import shared_memory
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import inv05_speed as i5  # noqa: E402  (0.5's power / thermalState / heavy-process helpers)

ROOT = HERE.parents[1]
RUN = ROOT / "runs" / "phase-0" / "inv10"
RESULTS = ROOT / "runs" / "phase-0" / "results"
WORKER = HERE / "inv10_worker.js"
FORMAT = "gen9championsvgc2026regmd"
TEAMS = ROOT / "runs" / "phase-0" / "inv06" / f"teams-{FORMAT}.json"  # 0.6's 500 Reg M-D teams

MAGIC_OBS = 0x50534556
MAGIC_ACT = 0x31544341
MAGIC_HELO = 0x4F4C4548
HDR = struct.Struct("<IIHHII")
REP = struct.Struct("<IHHIIBBH")   # magic, worker, slot, seq, crc, action0, action1, status
N_TOK, N_FEAT, N_SLOT, N_ACT = 16, 256, 2, 64
OBS_BYTES = N_TOK * N_FEAT * 4
MASK_BYTES = N_SLOT * N_ACT
FRAME = 32 + OBS_BYTES + MASK_BYTES   # 16,544 B, as in 0.7
TOTAL_GAMES = 256                     # games in flight in all (8 x 32 as in 0.7; 6 x 43 = 258)
MAX_INFER = 512                       # B6 settings (docs/architecture.md): 256-512 positions per call
PAD = 64                              # pad each inference batch to a multiple of 64 (fixed shapes)
MIN_BATCH, MIN_WAIT_S = 256, 0.050    # B6 settings 256-512 per call: wait up to 50 ms for 256 frames
ROLLOUT = 8192                        # PPO batch (positions per update)
MINIBATCH = 512                       # B6 settings (docs/architecture.md): 512-1024; 512 measured faster here
PPO_PASSES = 2                        # [B5]
RING = 2 * ROLLOUT                    # one rollout being filled + one being (or about to be) trained on
GRAD_CLIP = 0.5
SOCK_BUF = 4 << 20
MEM_LIMIT_GB = 12.0                   # plan 0.10 trust check
SWAP_LIMIT_GB = 1.0                   # plan 0.10 trust check
WINDOW_AGREE = 0.10                   # plan 0.10 trust check
CANDIDATES = [(8, "tcp"), (8, "pipe"), (6, "tcp"), (6, "pipe")]
AC_LINE = "Now drawing from 'AC Power'"     # re-run 1 rule: refuse to start a run unless pmset -g batt shows this
COLD_STEP_MS = 261.0                  # learner step, GPU alone, cold (measured before the first schedule)
CONTAM_CPU = 100.0                    # re-run 1 rule: another process > 1 core in the measured window = contaminated

# header slots (int64) in shared memory
H_WRITE, H_RELEASED, H_WVER, H_STOP, H_READY, H_UPDATES = range(6)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(msg: str) -> None:
    RUN.mkdir(parents=True, exist_ok=True)
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(RUN / "run.log", "a") as f:
        f.write(line + "\n")


# ------------------------------------------------------------------ shared memory layout
def n_params() -> int:
    import inv10_model as M
    return M.expected_params(**M.SIZE_5M)


def layout(npar: int) -> dict:
    off = 0
    spec = {}
    for name, dtype, shape in (("hdr", np.int64, (16,)), ("obs", np.float16, (RING, N_TOK, N_FEAT)),
                               ("mask", np.uint8, (RING, N_SLOT, N_ACT)), ("act", np.int16, (RING, N_SLOT)),
                               ("logp", np.float32, (RING,)), ("value", np.float32, (RING,)),
                               ("w0", np.float32, (npar,)), ("w1", np.float32, (npar,))):
        size = int(np.prod(shape)) * np.dtype(dtype).itemsize
        spec[name] = (off, dtype, shape)
        off += (size + 63) // 64 * 64
    spec["_size"] = off
    return spec


def views(shm, spec) -> dict:
    return {k: np.ndarray(v[2], dtype=v[1], buffer=shm.buf, offset=v[0])
            for k, v in spec.items() if not k.startswith("_")}


def flat_params(model):
    import torch
    return torch.cat([p.detach().float().reshape(-1) for p in model.parameters()]).cpu().numpy()


def load_flat(model, flat: np.ndarray, device, dtype) -> None:
    import torch
    i = 0
    with torch.no_grad():
        for p in model.parameters():
            n = p.numel()
            p.copy_(torch.from_numpy(flat[i:i + n].copy()).view_as(p).to(device, dtype=dtype))
            i += n


# ------------------------------------------------------------------ learner process
def cmd_learner(a) -> None:
    import torch
    import inv10_model as M
    shm = shared_memory.SharedMemory(name=a.shm, track=False)
    spec = layout(n_params())
    V = views(shm, spec)
    H = V["hdr"]
    dev = torch.device("mps")
    torch.manual_seed(1)
    model = M.BattleNet(**M.SIZE_5M).to(dev).train()
    opt = torch.optim.Adam(model.parameters(), lr=M.LR)
    loss_fn = torch.compile(M.ppo_loss)
    opt_step = torch.compile(opt.step)
    sync = torch.mps.synchronize
    out = open(a.log, "w")

    def emit(rec):
        out.write(json.dumps(rec) + "\n")

    def train_step(obs, mask, act, old, adv, ret):
        opt.zero_grad(set_to_none=True)
        with torch.autocast(device_type="mps", dtype=torch.float16):
            loss = loss_fn(model, obs, mask, act, old, adv, ret)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), GRAD_CLIP)
        opt_step()
        return loss

    # warm-up / compile on a synthetic minibatch (not timed, before the workers start)
    t0 = time.time()
    g = torch.Generator().manual_seed(0)
    B = MINIBATCH
    wb = [torch.randn(B, N_TOK, N_FEAT, generator=g), torch.rand(B, N_SLOT, N_ACT, generator=g) < 0.5,
          torch.randint(0, N_ACT, (B, N_SLOT), generator=g), -torch.rand(B, generator=g) * 6,
          torch.randn(B, generator=g), torch.rand(B, generator=g)]
    wb[1].scatter_(-1, wb[2].unsqueeze(-1), True)
    wb = [t.to(dev) for t in wb]
    for _ in range(4):
        train_step(*wb)
    sync()
    emit({"ev": "warmup", "s": time.time() - t0, "params": M.count_params(model), "torchThreads": torch.get_num_threads(),
          "torch": torch.__version__})
    V["w0"][:] = flat_params(model)
    H[H_WVER] = 1
    H[H_READY] = 1
    out.flush()

    k = 0
    wver = 1
    while not H[H_STOP]:
        tw = time.time()
        while H[H_WRITE] < (k + 1) * ROLLOUT and not H[H_STOP]:
            time.sleep(0.001)
        if H[H_STOP]:
            break
        t_take = time.time()
        s0 = (k * ROLLOUT) % RING
        sl = slice(s0, s0 + ROLLOUT)   # RING is a multiple of ROLLOUT: a rollout never wraps
        obs = torch.from_numpy(V["obs"][sl].copy()).to(dev).float()
        mask = torch.from_numpy(V["mask"][sl].copy()).to(dev).bool()
        act = torch.from_numpy(V["act"][sl].astype(np.int64)).to(dev)
        old = torch.from_numpy(V["logp"][sl].copy()).to(dev)
        val = torch.from_numpy(V["value"][sl].copy()).to(dev)
        sync()
        H[H_RELEASED] = (k + 1) * ROLLOUT   # the actor may now fill these slots again
        t_copied = time.time()
        # synthetic advantages / returns (the real ones need game outcomes; their cost is negligible)
        adv = torch.randn(ROLLOUT, device=dev)
        adv = (adv - adv.mean()) / (adv.std() + 1e-8)
        ret = (val + 0.1 * torch.randn(ROLLOUT, device=dev)).clamp(0, 1)
        steps = []
        for _p in range(PPO_PASSES):
            perm = torch.randperm(ROLLOUT, device=dev)
            for i in range(0, ROLLOUT, MINIBATCH):
                idx = perm[i:i + MINIBATCH]
                ts = time.time()
                loss = train_step(obs[idx], mask[idx], act[idx], old[idx], adv[idx], ret[idx])
                sync()
                te = time.time()
                steps.append([te, MINIBATCH, te - ts])
        lossv = float(loss.item())
        tp = time.time()
        dst = "w1" if wver % 2 == 1 else "w0"
        V[dst][:] = flat_params(model)
        wver += 1
        H[H_WVER] = wver
        k += 1
        H[H_UPDATES] = k
        emit({"ev": "update", "k": k, "tWaitStart": tw, "tTake": t_take, "waitS": t_take - tw, "copyS": t_copied - t_take,
              "publishS": time.time() - tp, "steps": steps, "loss": lossv,
              "mpsDriverMB": torch.mps.driver_allocated_memory() / 2**20,
              "mpsCurrentMB": torch.mps.current_allocated_memory() / 2**20,
              "rssMaxMB": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20})
        out.flush()
    emit({"ev": "end", "t": time.time(), "updates": k})
    out.close()
    shm.close()


def cmd_probe(a) -> None:
    """GPU-alone learner step time: the learner's exact train step (fp16 autocast + compiled loss and
    opt.step, Adam, grad clip) on one synthetic rollout of 8,192 already on the GPU, 2 passes of
    shuffled minibatches of 512 (= one PPO update, 32 steps), after 4 compile/warm-up steps. Prints JSON.
    Used as the thermal-start gate before each run (re-run 1)."""
    import torch
    import inv10_model as M
    dev = torch.device("mps")
    torch.manual_seed(1)
    model = M.BattleNet(**M.SIZE_5M).to(dev).train()
    opt = torch.optim.Adam(model.parameters(), lr=M.LR)
    loss_fn = torch.compile(M.ppo_loss)
    opt_step = torch.compile(opt.step)
    sync = torch.mps.synchronize

    def train_step(obs, mask, act, old, adv, ret):
        opt.zero_grad(set_to_none=True)
        with torch.autocast(device_type="mps", dtype=torch.float16):
            loss = loss_fn(model, obs, mask, act, old, adv, ret)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), GRAD_CLIP)
        opt_step()
        return loss

    t0 = time.time()
    g = torch.Generator().manual_seed(0)
    R = ROLLOUT
    obs = torch.randn(R, N_TOK, N_FEAT, generator=g).to(dev)
    act = torch.randint(0, N_ACT, (R, N_SLOT), generator=g)
    mask = torch.rand(R, N_SLOT, N_ACT, generator=g) < 0.5
    mask.scatter_(-1, act.unsqueeze(-1), True)
    mask, act = mask.to(dev), act.to(dev)
    old = (-torch.rand(R, generator=g) * 6).to(dev)
    adv = torch.randn(R, generator=g).to(dev)
    ret = torch.rand(R, generator=g).to(dev)
    for i in range(4):
        idx = torch.arange(i * MINIBATCH, (i + 1) * MINIBATCH, device=dev)
        train_step(obs[idx], mask[idx], act[idx], old[idx], adv[idx], ret[idx])
    sync()
    warm = time.time() - t0
    ms = []
    for _p in range(PPO_PASSES):
        perm = torch.randperm(R, device=dev)
        for i in range(0, R, MINIBATCH):
            idx = perm[i:i + MINIBATCH]
            ts = time.time()
            train_step(obs[idx], mask[idx], act[idx], old[idx], adv[idx], ret[idx])
            sync()
            ms.append((time.time() - ts) * 1000)
    print(json.dumps({"at": now(), "medianMs": statistics.median(ms), "minMs": min(ms), "maxMs": max(ms),
                      "steps": len(ms), "warmS": warm, "thermalState": i5.thermal_state(),
                      "batt": i5.sh(["pmset", "-g", "batt"]).replace("\n", " | ")}), flush=True)


def probe_once() -> dict:
    out = subprocess.run([sys.executable, str(Path(__file__).resolve()), "probe"], cwd=ROOT, capture_output=True, text=True)
    lines = [l for l in out.stdout.splitlines() if l.startswith("{")]
    if not lines:
        raise RuntimeError(f"probe failed: {out.stderr[-2000:]}")
    return json.loads(lines[-1])


# ------------------------------------------------------------------ actor (bridge + inference)
class Conn:
    def __init__(self, worker: int, rfd: int, wfd: int, keep=None):
        self.worker, self.rfd, self.wfd, self.keep = worker, rfd, wfd, keep
        self.buf = bytearray(8 << 20)
        self.mv = memoryview(self.buf)
        self.n = 0
        self.out = bytearray()
        self.expect_seq = 0
        self.frames = self.crc_bad = self.seq_err = self.bad_header = 0
        self.closed = False
        self.want_write = False


class Actor:
    def __init__(self, V, model, dev):
        import torch
        self.torch = torch
        self.V, self.H, self.model, self.dev = V, V["hdr"], model, dev
        cap = 2048
        self.obs = np.zeros((cap, N_TOK, N_FEAT), np.float32)
        self.mask = np.zeros((cap, N_SLOT, N_ACT), np.uint8)
        self.meta: list[tuple] = []   # (conn, worker, slot, seq, crc, status, t_arrive)
        self.wver = 0
        self.stats = {"calls": 0, "positions": 0, "batchHist": {}, "inferS": 0.0, "stallS": 0.0, "stallEvents": 0,
                      "reloads": 0, "reloadS": 0.0, "waitMinBatchS": 0.0, "replyBytes": 0, "maxPending": 0}

    def reload(self):
        v = int(self.H[H_WVER])
        if v != self.wver and v > 0:
            t = time.time()
            src = self.V["w0"] if v % 2 == 1 else self.V["w1"]
            load_flat(self.model, src, self.dev, self.torch.float16)
            self.wver = v
            self.stats["reloads"] += 1
            self.stats["reloadS"] += time.time() - t

    def infer(self, B: int):
        torch = self.torch
        t0 = time.time()
        Bp = min(MAX_INFER, (B + PAD - 1) // PAD * PAD)
        with torch.inference_mode():
            x = torch.from_numpy(self.obs[:Bp]).to(self.dev, dtype=torch.float16)
            m = torch.from_numpy(self.mask[:Bp]).to(self.dev).bool()
            if Bp > B:
                m[B:] = False   # padding rows (stale or other pending frames) are ignored
            logits, value = self.model(x)
            logits = logits.float().masked_fill(~m, -1e9)
            u = torch.rand_like(logits).clamp_(1e-9, 1 - 1e-9)
            a = (logits - torch.log(-torch.log(u))).argmax(-1)              # sample (Gumbel-max)
            logp = torch.log_softmax(logits, -1).gather(-1, a.unsqueeze(-1)).squeeze(-1).sum(-1)
            res = torch.cat([a.float(), logp.unsqueeze(-1), value.float().unsqueeze(-1)], -1).cpu().numpy()
        res = res[:B]
        acts = res[:, :2].astype(np.int16)
        # write the positions into the ring
        w = int(self.H[H_WRITE])
        s = w % RING
        n1 = min(B, RING - s)
        V = self.V
        for lo, hi, dst in ((0, n1, s), (n1, B, 0)):
            if hi > lo:
                d = slice(dst, dst + hi - lo)
                V["obs"][d] = self.obs[lo:hi]
                V["mask"][d] = self.mask[lo:hi]
                V["act"][d] = acts[lo:hi]
                V["logp"][d] = res[lo:hi, 2]
                V["value"][d] = res[lo:hi, 3]
        self.H[H_WRITE] = w + B
        # replies
        pack = REP.pack_into
        touched = set()
        for i in range(B):
            c, worker, slot, seq, crc, status, _t = self.meta[i]
            o = len(c.out)
            c.out.extend(b"\0" * 20)
            pack(c.out, o, MAGIC_ACT, worker, slot, seq, crc, int(acts[i, 0]), int(acts[i, 1]), status)
            touched.add(c)
        # drop the served rows
        rest = len(self.meta) - B
        if rest:
            self.obs[:rest] = self.obs[B:B + rest]
            self.mask[:rest] = self.mask[B:B + rest]
        del self.meta[:B]
        st = self.stats
        st["calls"] += 1
        st["positions"] += B
        st["batchHist"][Bp] = st["batchHist"].get(Bp, 0) + 1
        st["inferS"] += time.time() - t0
        return touched


def serve(actor: Actor, conns: list[Conn], deadline: float) -> dict:
    sel = selectors.DefaultSelector()
    for c in conns:
        os.set_blocking(c.rfd, False)
        os.set_blocking(c.wfd, False)
        sel.register(c.rfd, selectors.EVENT_READ, c)
    wsel = {}
    open_n = len(conns)
    unpack = HDR.unpack_from
    crc32 = zlib.crc32
    H = actor.H
    timed_out = False
    stall_since = None
    small_since = None

    def flush_out(c):
        if not c.out:
            return
        try:
            k = os.write(c.wfd, c.out)
        except BlockingIOError:
            k = 0
        except (BrokenPipeError, ConnectionResetError):
            c.out.clear()
            return
        if k:
            del c.out[:k]
        if c.out and not c.want_write:
            c.want_write = True
            if c.wfd == c.rfd:
                sel.modify(c.rfd, selectors.EVENT_READ | selectors.EVENT_WRITE, c)
            else:
                sel.register(c.wfd, selectors.EVENT_WRITE, c)
        elif not c.out and c.want_write:
            c.want_write = False
            if c.wfd == c.rfd:
                sel.modify(c.rfd, selectors.EVENT_READ, c)
            else:
                sel.unregister(c.wfd)

    while open_n or actor.meta:
        if time.time() > deadline:
            timed_out = True
            break
        P = len(actor.meta)
        space = int(H[H_RELEASED]) + ROLLOUT - int(H[H_WRITE])
        ready = P > 0 and space > 0 and (P >= min(MIN_BATCH, space) or (small_since is not None and time.time() - small_since >= MIN_WAIT_S))
        timeout = 0 if ready else (0.0005 if P else 0.05)
        for key, mask in sel.select(timeout=timeout):
            c = key.data
            if c.closed:
                continue
            if mask & selectors.EVENT_WRITE:
                flush_out(c)
            if not mask & selectors.EVENT_READ:
                continue
            try:
                k = os.readv(c.rfd, [c.mv[c.n:]])
            except BlockingIOError:
                continue
            except ConnectionResetError:
                k = 0
            if k == 0:
                sel.unregister(c.rfd)
                if c.want_write and c.wfd != c.rfd:
                    sel.unregister(c.wfd)
                c.closed = True
                open_n -= 1
                if c.wfd != c.rfd:
                    try:
                        c.keep.stdin.close()
                    except (OSError, BrokenPipeError):
                        pass
                continue
            c.n += k
            off, n, buf = 0, c.n, c.buf
            tnow = time.time()
            while n - off >= 32:
                magic, flen, worker, slot, seq, crc = unpack(buf, off)
                if magic != MAGIC_OBS or flen != FRAME or worker != c.worker:
                    c.bad_header += 1
                    off = n
                    break
                if n - off < flen:
                    break
                status = 0 if crc32(c.mv[off + 32:off + flen]) == crc else 1
                if status:
                    c.crc_bad += 1
                if seq != c.expect_seq:
                    c.seq_err += 1
                c.expect_seq = seq + 1
                c.frames += 1
                i = len(actor.meta)
                if i >= actor.obs.shape[0]:
                    raise RuntimeError("staging full")
                actor.obs[i] = np.frombuffer(buf, np.float32, N_TOK * N_FEAT, off + 32).reshape(N_TOK, N_FEAT)
                actor.mask[i] = np.frombuffer(buf, np.uint8, MASK_BYTES, off + 32 + OBS_BYTES).reshape(N_SLOT, N_ACT)
                actor.meta.append((c, worker, slot, seq, crc, status, tnow))
                off += flen
            if off:
                rem = n - off
                if rem:
                    buf[:rem] = buf[off:n]
                c.n = rem
        P = len(actor.meta)
        actor.stats["maxPending"] = max(actor.stats["maxPending"], P)
        if not P:
            small_since = None
            continue
        actor.reload()
        space = int(H[H_RELEASED]) + ROLLOUT - int(H[H_WRITE])
        if space <= 0:
            if stall_since is None:
                stall_since = time.time()
                actor.stats["stallEvents"] += 1
            continue
        if stall_since is not None:
            actor.stats["stallS"] += time.time() - stall_since
            stall_since = None
        if P < min(MIN_BATCH, space):
            if small_since is None:
                small_since = time.time()
                continue
            if time.time() - small_since < MIN_WAIT_S:
                continue
            actor.stats["waitMinBatchS"] += time.time() - small_since
        small_since = None
        for c in actor.infer(min(P, MAX_INFER, space)):
            flush_out(c)
    sel.close()
    return {"timedOut": timed_out}


# ------------------------------------------------------------------ monitoring
def footprint_mb(pids: list[int]) -> dict:
    if not pids:
        return {}
    args = ["footprint"]
    for p in pids:
        args += ["-p", str(p)]
    out = subprocess.run(args, capture_output=True, text=True).stdout
    res = {}
    for m in re.finditer(r"\[(\d+)\]: 64-bit\s+Footprint: ([\d.]+) (KB|MB|GB)", out):
        v = float(m.group(2)) * {"KB": 1 / 1024, "MB": 1, "GB": 1024}[m.group(3)]
        res[int(m.group(1))] = v
    return res


def rss_mb(pids: list[int]) -> dict:
    if not pids:
        return {}
    out = subprocess.run(["ps", "-o", "pid=,rss=", "-p", ",".join(map(str, pids))], capture_output=True, text=True).stdout
    return {int(a): int(b) / 1024 for a, b in (l.split() for l in out.splitlines() if l.strip())}


def vm_used_gb() -> dict:
    out = i5.sh(["vm_stat"])
    page = int(re.search(r"page size of (\d+)", out).group(1))
    get = lambda k: int(re.search(rf"{k}:\s+(\d+)", out).group(1))
    act, wired, comp = get("Pages active"), get("Pages wired down"), get("Pages occupied by compressor")
    inact, free = get("Pages inactive"), get("Pages free")
    return {"activeWiredCompressedGB": (act + wired + comp) * page / 2**30, "freeGB": free * page / 2**30,
            "inactiveGB": inact * page / 2**30, "compressorGB": comp * page / 2**30}


def swap_used_mb() -> float:
    out = i5.sh(["sysctl", "-n", "vm.swapusage"])
    m = re.search(r"used = ([\d.]+)M", out)
    return float(m.group(1)) if m else float("nan")


def monitor(stop: threading.Event, pids_fn, samples: list, mem: list, actor_mps) -> None:
    last_env = 0.0
    while not stop.wait(10.0):
        t = time.time()
        pids = pids_fn()
        mem.append({"t": t, "footprintMB": footprint_mb(pids), "rssMB": rss_mb(pids), "vm": vm_used_gb(),
                    "swapUsedMB": swap_used_mb(), "actorMpsDriverMB": actor_mps()})
        if t - last_env >= 59:
            last_env = t
            samples.append({"t": t, "at": now(), "power": i5.power(outside_window=False), "ps": i5.ps_sample(set(pids))})


# ------------------------------------------------------------------ one run
def run_once(n: int, transport: str, minutes: float, warmup_s: float, tag: str, games_total: int = TOTAL_GAMES) -> dict:
    import torch
    import inv10_model as M
    d = RUN / tag
    d.mkdir(parents=True, exist_ok=True)
    pre_power = i5.power()
    pre_top = i5.top_sample(set())
    pre_swap = swap_used_mb()
    pre_vm = vm_used_gb()
    spec = layout(n_params())
    shm = shared_memory.SharedMemory(create=True, size=spec["_size"])
    V = views(shm, spec)
    V["hdr"][:] = 0
    learner = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "learner", "--shm", shm.name,
                                "--log", str(d / "learner.jsonl")], cwd=ROOT,
                               stdout=open(d / "learner.stdout", "w"), stderr=subprocess.STDOUT)
    dev = torch.device("mps")
    torch.manual_seed(2)
    model = M.BattleNet(**M.SIZE_5M).to(dev).eval().to(torch.float16)
    actor = Actor(V, model, dev)
    # warm up every padded inference shape (before the workers start)
    tw = time.time()
    for Bp in range(PAD, MAX_INFER + 1, PAD):
        for _ in range(2):
            with torch.inference_mode():
                lg, v = model(torch.zeros(Bp, N_TOK, N_FEAT, device=dev, dtype=torch.float16))
                lg.float().cpu()
    infer_warm_s = time.time() - tw
    t_ready = time.time()
    while not V["hdr"][H_READY]:
        if learner.poll() is not None:
            raise RuntimeError(f"learner exited early: {(d / 'learner.stdout').read_text()[-3000:]}")
        if time.time() - t_ready > 600:
            raise RuntimeError("learner not ready after 600 s")
        time.sleep(0.2)
    learner_ready_wait = time.time() - t_ready
    actor.reload()
    # workers
    per = [games_total // n + (1 if w < games_total % n else 0) for w in range(n)]
    listener, port = None, 0
    if transport == "tcp":
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(64)
        port = listener.getsockname()[1]
    start_at = time.time() + 5.0
    end_at = start_at + warmup_s + minutes * 60
    procs = []
    for w in range(n):
        cfg = {"transport": transport, "worker": w, "games": per[w], "frameBytes": FRAME, "formatid": FORMAT,
               "teamsFile": str(TEAMS), "seed": "sodium," + hashlib.sha256(f"inv10|{tag}|{w}".encode()).hexdigest()[:32],
               "startAt": int(start_at * 1000), "endAt": int(end_at * 1000), "snapEveryMs": 10000, "tcpPort": port,
               "resultFile": str(d / f"w{w}.json")}
        pipe = transport == "pipe"
        procs.append(subprocess.Popen(["node", str(WORKER), json.dumps(cfg)], cwd=ROOT,
                                      stdin=subprocess.PIPE if pipe else subprocess.DEVNULL,
                                      stdout=subprocess.PIPE if pipe else subprocess.DEVNULL,
                                      stderr=open(d / f"w{w}.stderr", "w")))
    conns = []
    if transport == "tcp":
        listener.settimeout(30)
        for _ in range(n):
            s, _a = listener.accept()
            s.settimeout(10)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SOCK_BUF)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SOCK_BUF)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            hello = b""
            while len(hello) < 8:
                hello += s.recv(8 - len(hello))
            magic, w = struct.unpack("<II", hello)
            assert magic == MAGIC_HELO
            conns.append(Conn(w, s.fileno(), s.fileno(), keep=s))
    else:
        for w, p in enumerate(procs):
            conns.append(Conn(w, p.stdout.fileno(), p.stdin.fileno(), keep=p))
    pids = [p.pid for p in procs] + [os.getpid(), learner.pid]
    samples, mem = [], []
    stop = threading.Event()
    mon = threading.Thread(target=monitor, args=(stop, lambda: pids, samples, mem,
                                                 lambda: torch.mps.driver_allocated_memory() / 2**20), daemon=True)
    ru0 = resource.getrusage(resource.RUSAGE_SELF)
    t0 = time.time()
    mon.start()
    srv = serve(actor, conns, deadline=end_at + 300)
    t1 = time.time()
    ru1 = resource.getrusage(resource.RUSAGE_SELF)
    for p in procs:
        try:
            p.wait(timeout=60)
        except subprocess.TimeoutExpired:
            p.kill()
            srv["killed"] = srv.get("killed", 0) + 1
    V["hdr"][H_STOP] = 1
    try:
        learner.wait(timeout=120)
    except subprocess.TimeoutExpired:
        learner.kill()
        srv["learnerKilled"] = True
    stop.set()
    mon.join(timeout=15)
    if listener:
        listener.close()
    for c in conns:
        if isinstance(c.keep, socket.socket):
            c.keep.close()
    post_power = i5.power()
    workers = []
    for w in range(n):
        f = d / f"w{w}.json"
        workers.append(json.loads(f.read_text()) if f.exists() else
                       {"worker": w, "missing": True, "stderr": (d / f"w{w}.stderr").read_text()[-2000:]})
    lrecs = [json.loads(l) for l in (d / "learner.jsonl").read_text().splitlines() if l.strip()]
    st = actor.stats
    st["batchHist"] = {str(k): v for k, v in sorted(st["batchHist"].items())}
    rec = {"tag": tag, "workers": n, "transport": transport, "gamesPerWorker": per, "minutes": minutes, "warmupS": warmup_s,
           "startAt": start_at, "measureFrom": start_at + warmup_s, "endAt": end_at, "rollout": ROLLOUT,
           "minibatch": MINIBATCH, "ppoPasses": PPO_PASSES, "ring": RING, "maxInfer": MAX_INFER, "pad": PAD,
           "inferWarmS": infer_warm_s, "learnerReadyWaitS": learner_ready_wait,
           "actorCpuS": (ru1.ru_utime - ru0.ru_utime) + (ru1.ru_stime - ru0.ru_stime), "actorWallS": t1 - t0,
           "actorMaxRssMB": ru1.ru_maxrss / 2**20, "actor": st, "server": srv,
           "exitCodes": [p.returncode for p in procs], "learnerExit": learner.returncode,
           "python": [{k: getattr(c, k) for k in ("worker", "frames", "crc_bad", "seq_err", "bad_header", "expect_seq")} for c in conns],
           "preSwapMB": pre_swap, "preVm": pre_vm, "prePower": pre_power, "preTop": pre_top, "postPower": post_power,
           "monitor": samples, "mem": mem, "pids": {"workers": [p.pid for p in procs], "actor": os.getpid(), "learner": learner.pid},
           "workerResults": workers, "learner": lrecs}
    (d / "run.json").write_text(json.dumps(rec))
    shm.close()
    shm.unlink()
    s = summarize(rec)
    log(f"{tag}: {json.dumps(s['brief'])}")
    return rec


# ------------------------------------------------------------------ analysis
def node_rate(ws: list[dict], t_lo: float, t_hi: float, key: str = "decisions") -> float:
    """Sum over workers of (counter change between the snapshots nearest t_lo and t_hi) / that interval.
    Times are seconds from startAt; snapshots are every 10 s."""
    tot = 0.0
    for w in ws:
        sn = [s for s in w["snaps"] if s["tag"] in ("start", "periodic", "final")]
        a = min(sn, key=lambda s: abs(s["tMs"] / 1000 - t_lo))
        b = min(sn, key=lambda s: abs(s["tMs"] / 1000 - t_hi))
        if b["tMs"] > a["tMs"]:
            tot += (b[key] - a[key]) / ((b["tMs"] - a["tMs"]) / 1000)
    return tot


def learner_rate(steps: list, t_lo: float, t_hi: float) -> float:
    return sum(s[1] for s in steps if t_lo <= s[0] < t_hi) / (t_hi - t_lo)


def summarize(rec: dict) -> dict:
    ws = rec["workerResults"]
    out = {"tag": rec["tag"], "workers": rec["workers"], "transport": rec["transport"]}
    if any(w.get("missing") for w in ws):
        out["brief"] = {"error": "missing worker result", "stderr": [w.get("stderr") for w in ws if w.get("missing")][:1]}
        return out
    final = [w["snaps"][-1] for w in ws]
    steps = [s for r in rec["learner"] if r["ev"] == "update" for s in r["steps"]]
    ups = [r for r in rec["learner"] if r["ev"] == "update"]
    m0 = rec["warmupS"]
    nwin = 3
    win = rec["minutes"] * 60 / nwin   # 300 s for the 15-minute runs
    wins = []
    for k in range(nwin):
        lo, hi = m0 + k * win, m0 + (k + 1) * win
        a = node_rate(ws, lo, hi)
        b = learner_rate(steps, rec["startAt"] + lo, rec["startAt"] + hi)
        wins.append({"window": k + 1, "fromS": lo - m0, "toS": hi - m0, "a": a, "b": b, "bHalf": b / PPO_PASSES,
                     "endToEnd": min(a, b / PPO_PASSES), "games": node_rate(ws, lo, hi, "gamesFinished")})
    minutes = []
    for k in range(int(rec["minutes"])):
        lo, hi = m0 + k * 60, m0 + (k + 1) * 60
        minutes.append({"minute": k + 1, "a": node_rate(ws, lo, hi),
                        "b": learner_rate(steps, rec["startAt"] + lo, rec["startAt"] + hi)})
    step_min = []
    for k in range(int(rec["minutes"])):
        lo, hi = rec["startAt"] + m0 + k * 60, rec["startAt"] + m0 + (k + 1) * 60
        ms = [s[2] * 1000 for s in steps if lo <= s[0] < hi]
        step_min.append(statistics.median(ms) if ms else None)
    meas = [x for x in rec["monitor"] if rec["measureFrom"] <= x["t"] <= rec["endAt"]]
    contam = [{"minute": round((x["t"] - rec["measureFrom"]) / 60, 1), "cmd": h["cmd"], "cpu": h["cpu"], "pid": h["pid"]}
              for x in meas for h in x["ps"]["heavy"] if h["cpu"] > CONTAM_CPU]
    spread = lambda xs: (max(xs) - min(xs)) / statistics.mean(xs) if xs and statistics.mean(xs) > 0 else float("inf")
    sa, sb = spread([w["a"] for w in wins]), spread([w["b"] for w in wins])
    last = wins[-1] if wins else {}
    # memory: our processes (footprint includes GPU / unified memory) and the system
    mem = rec["mem"]
    foot = [sum(m["footprintMB"].values()) for m in mem if m["footprintMB"]]
    rss = [sum(m["rssMB"].values()) for m in mem if m["rssMB"]]
    nfoot = [len(m["footprintMB"]) for m in mem]
    vmu = [m["vm"]["activeWiredCompressedGB"] for m in mem]
    swaps = [m["swapUsedMB"] for m in mem]
    swap_growth = (max(swaps) - rec["preSwapMB"]) / 1024 if swaps else float("nan")
    lp, ap_ = str(rec["pids"]["learner"]), str(rec["pids"]["actor"])
    lfoot = [m["footprintMB"][lp] for m in mem if lp in m["footprintMB"]]
    afoot = [m["footprintMB"][ap_] for m in mem if ap_ in m["footprintMB"]]
    wfoot = [sum(v for k, v in m["footprintMB"].items() if int(k) in rec["pids"]["workers"]) for m in mem if m["footprintMB"]]
    py = rec["python"]
    sent = sum(f["sent"] for f in final)
    rep_ok = sum(f["repliesOk"] for f in final)
    rep_bad = sum(f["repliesBad"] for f in final)
    py_frames = sum(p["frames"] for p in py)
    corrupted = rep_bad + sum(p["crc_bad"] + p["seq_err"] + p["bad_header"] for p in py)
    lost = sent - rep_ok - rep_bad
    g = sum(f["gamesFinished"] for f in final)
    pw = [rec["prePower"]] + [s["power"] for s in rec["monitor"]] + [rec["postPower"]]
    measured_s = (rec["endAt"] - rec["startAt"]) - m0
    act = rec["actor"]
    out.update({
        "windows": wins, "minutes": minutes, "spreadA": sa, "spreadB": sb,
        "a_last": last.get("a"), "b_last": last.get("b"), "endToEnd": last.get("endToEnd"),
        "E0_candidate": last.get("a"), "L0_candidate": (last.get("b") or 0) / PPO_PASSES,
        "bottleneck": ("learner" if last and last["b"] / PPO_PASSES < last["a"] else "generation") if last else None,
        "memFootprintMaxGB": max(foot) / 1024 if foot else None, "memRssMaxGB": max(rss) / 1024 if rss else None,
        "memProcessesSeen": [min(nfoot), max(nfoot)] if nfoot else None,
        "learnerFootprintMaxMB": max(lfoot) if lfoot else None, "actorFootprintMaxMB": max(afoot) if afoot else None,
        "workersFootprintMaxMB": max(wfoot) if wfoot else None,
        "systemUsedMaxGB": max(vmu) if vmu else None, "systemUsedPreGB": rec["preVm"]["activeWiredCompressedGB"],
        "swapPreMB": rec["preSwapMB"], "swapMaxMB": max(swaps) if swaps else None, "swapGrowthGB": swap_growth,
        "messagesSent": sent, "repliesOk": rep_ok, "lost": lost, "corrupted": corrupted, "pythonFrames": py_frames,
        "gamesFinished": g, "decisionsPerGame": sum(f["decisionsFinished"] for f in final) / max(1, g),
        "turnsPerGame": sum(f["turnsFinished"] for f in final) / max(1, g),
        "rejected": sum(f["rejected"] for f in final), "rejectedInvalid": sum(f["rejectedInvalid"] for f in final),
        "crashes": sum(f["crashes"] for f in final), "hangs": sum(f["hangs"] for f in final),
        "ties": sum(f["ties"] for f in final),
        "nodeCpuCores": sum(f["cpuS"] for f in final) / max(1e-9, measured_s + m0),
        "actorCores": rec["actorCpuS"] / max(1e-9, rec["actorWallS"]),
        "inferCalls": act["calls"], "inferPositions": act["positions"], "meanBatch": act["positions"] / max(1, act["calls"]),
        "batchHist": act["batchHist"], "inferShare": act["inferS"] / max(1e-9, rec["actorWallS"]),
        "stallShare": act["stallS"] / max(1e-9, rec["actorWallS"]), "stallEvents": act["stallEvents"],
        "reloads": act["reloads"], "updates": len(ups),
        "learnerWaitShare": sum(u["waitS"] for u in ups[1:]) / max(1e-9, (ups[-1]["tTake"] - ups[0]["tTake"]) if len(ups) > 1 else 1),
        "stepMsMedian": statistics.median(s[2] for s in steps) * 1000 if steps else None,
        "learnerMpsDriverMaxMB": max(u["mpsDriverMB"] for u in ups) if ups else None,
        "acAll": all(p["ac"] for p in pw), "lowPowerMode": sorted({p["lowPowerMode"] for p in pw}),
        "thermalStates": [p["thermalState"] for p in pw], "pmsetTherm": sorted({p["therm"].replace("\n", " | ") for p in pw}),
        "batt": [p["batt"].splitlines()[-1].strip() if p["batt"] else "" for p in pw],
        "heavy": [h for s in rec["monitor"] for h in s["ps"]["heavy"]] + rec["preTop"]["heavy"],
        "exitCodes": rec["exitCodes"], "learnerExit": rec["learnerExit"], "server": rec["server"],
        "stepMsPerMinute": step_min, "contamination": contam,
        "batteryMinutes": [round((x["t"] - rec["measureFrom"]) / 60, 1) for x in rec["monitor"] if not x["power"]["ac"]],
    })
    # re-run 1 rules: battery in any sample -> invalid (not counted); another process > 1 core in the
    # measured window -> contaminated (re-runnable). Neither changes a trust check.
    out["validPower"] = bool(out["acAll"])
    out["contaminated"] = bool(contam)
    out["validRun"] = out["validPower"] and not out["contaminated"]
    mem_ok = out["memFootprintMaxGB"] is not None and out["memFootprintMaxGB"] < MEM_LIMIT_GB
    swap_ok = swap_growth <= SWAP_LIMIT_GB
    agree_ok = len(wins) == 3 and sa <= WINDOW_AGREE and sb <= WINDOW_AGREE
    out["checks"] = {"memoryUnder12GB": mem_ok, "swapGrowthUnder1GB": swap_ok, "windowsAgreeA": sa <= WINDOW_AGREE,
                     "windowsAgreeB": sb <= WINDOW_AGREE, "threeWindows": len(wins) == 3}
    out["trustOk"] = bool(mem_ok and swap_ok and agree_ok)
    out["brief"] = {k: (round(out[k], 4) if isinstance(out[k], float) else out[k]) for k in
                    ("a_last", "b_last", "endToEnd", "spreadA", "spreadB", "memFootprintMaxGB", "swapGrowthGB", "trustOk",
                     "meanBatch", "stallShare", "learnerWaitShare", "lost", "corrupted", "rejectedInvalid", "acAll",
                     "contaminated", "validRun")}
    return out


# ------------------------------------------------------------------ commands
def cmd_run(a) -> None:
    RUN.mkdir(parents=True, exist_ok=True)
    tag = a.tag or f"c{a.workers}-{a.transport}"
    log(f"start {tag}")
    run_once(a.workers, a.transport, a.minutes, a.warmup, tag)


def cmd_smoke(a) -> None:
    RUN.mkdir(parents=True, exist_ok=True)
    for t in ("tcp", "pipe"):
        r = run_once(2, t, 1.0, 10, f"smoke-{t}", games_total=64)
        s = summarize(r)
        print(json.dumps({k: s.get(k) for k in ("brief", "windows", "decisionsPerGame", "batchHist", "updates")}, default=str))


def ac_gate(tag: str) -> str:
    """Re-run 1 rule: refuse to start unless pmset -g batt shows mains. Returns the pmset text."""
    batt = i5.sh(["pmset", "-g", "batt"])
    if AC_LINE not in batt:
        log(f"REFUSED {tag}: not on AC power: {batt!r}")
        (RUN / "refused.json").write_text(json.dumps({"at": now(), "tag": tag, "batt": batt}))
        sys.exit(3)
    return batt


def thermal_gate(a, tag: str) -> dict:
    """Re-run 1 rule (comparable thermal start): after the fixed cool-down, probe the learner's
    GPU-alone step time every --gate-poll s until its median is <= --gate-ms; give up (stop the
    schedule) after --gate-max s. Same rule for every candidate."""
    t0 = time.time()
    probes = []
    while True:
        p = probe_once()
        p["sinceGateStartS"] = round(time.time() - t0, 1)
        probes.append(p)
        log(f"probe before {tag}: median {p['medianMs']:.1f} ms (gate {a.gate_ms:.1f}), thermalState {p['thermalState']}")
        with open(RUN / "probes.jsonl", "a") as f:
            f.write(json.dumps({"tag": tag, **p}) + "\n")
        if p["medianMs"] <= a.gate_ms:
            return {"passed": True, "waitedS": round(time.time() - t0, 1), "probes": probes}
        if time.time() - t0 >= a.gate_max:
            log(f"GATE NOT REACHED before {tag} after {a.gate_max:.0f} s; schedule stopped")
            sys.exit(4)
        time.sleep(a.gate_poll)


def cmd_schedule(a) -> None:
    RUN.mkdir(parents=True, exist_ok=True)
    meta = {"started": now(), "node": i5.sh(["node", "--version"]), "python": sys.version,
            "teamsSha256": hashlib.sha256(TEAMS.read_bytes()).hexdigest(), "format": FORMAT, "pmsetFull": i5.sh(["pmset", "-g"]),
            "candidates": CANDIDATES, "cooldownS": a.cooldown, "minutes": a.minutes, "warmupS": a.warmup,
            "suffix": a.suffix, "only": a.only, "gateMs": a.gate_ms, "gatePollS": a.gate_poll, "gateMaxS": a.gate_max}
    (RUN / f"meta{a.suffix}.json").write_text(json.dumps(meta, indent=1))
    order = CANDIDATES if not a.only else [c for c in CANDIDATES if f"c{c[0]}-{c[1]}" in a.only]
    for n, t in order:
        tag = f"c{n}-{t}{a.suffix}"
        if (RUN / tag / "run.json").exists():
            log(f"{tag}: already done, skipped")
            continue
        ac_gate(tag)
        log(f"cool-down {a.cooldown:.0f} s before {tag}")
        t_cool = time.time()
        time.sleep(a.cooldown)
        gate = thermal_gate(a, tag) if a.gate_ms > 0 else None
        wn = i5.wait_nominal()
        batt = ac_gate(tag)
        idle = time.time() - t_cool
        log(f"start {tag} (idle {idle:.0f} s incl. probes; thermalState wait {wn}; {batt.splitlines()[-1].strip()})")
        rec = run_once(n, t, a.minutes, a.warmup, tag)
        rec["cool"] = {"cooldownS": a.cooldown, "waitNominal": wn, "gate": gate, "idleTotalS": idle, "battAtStart": batt}
        (RUN / tag / "run.json").write_text(json.dumps(rec))
    log("schedule done")


def cmd_report(_a) -> None:
    runs = {}
    for f in sorted(RUN.glob("*/run.json")):
        if f.parent.name.startswith("smoke"):
            continue
        rec = json.loads(f.read_text())
        s = summarize(rec)
        s["cool"] = rec.get("cool")
        s["startAtIso"] = datetime.fromtimestamp(rec["startAt"]).isoformat(timespec="seconds")
        runs[rec["tag"]] = s
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "0.10-summary.json").write_text(json.dumps(runs, indent=1, default=str))
    (RESULTS / "0.10-tables.md").write_text(tables(runs))
    print(json.dumps({k: v["brief"] for k, v in runs.items()}, indent=1))


def tables(runs: dict) -> str:
    f0 = lambda x: f"{x:,.0f}" if isinstance(x, (int, float)) else str(x)
    f1 = lambda x: f"{x:.1f}" if isinstance(x, (int, float)) else str(x)
    pct = lambda x: f"{100 * x:.1f}%" if isinstance(x, (int, float)) else str(x)
    L = ["## Candidates (last 5-minute window = minutes 10-15 of the measured 15)\n",
         "| run | started | (a) decisions/s | (b) positions/s | (b)/2 | end-to-end min(a, b/2) | bottleneck | spread (a) | spread (b) | memory max GB (footprint, our processes) | swap growth GB | trust check |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in runs.items():
        L.append(f"| {k} | {v.get('startAtIso')} | {f0(v['a_last'])} | {f0(v['b_last'])} | {f0(v['b_last'] / 2)} | **{f0(v['endToEnd'])}** | "
                 f"{v['bottleneck']} | {pct(v['spreadA'])} | {pct(v['spreadB'])} | {v['memFootprintMaxGB']:.2f} | {v['swapGrowthGB']:.2f} | "
                 f"{'PASS' if v['trustOk'] else 'FAIL'} |")
    L += ["\n## 5-minute windows\n", "| run | window | (a) decisions/s | (b) positions/s | (b)/2 | end-to-end | games/s |", "|---|---|---|---|---|---|---|"]
    for k, v in runs.items():
        for w in v["windows"]:
            L.append(f"| {k} | {w['window']} ({w['fromS'] / 60:.0f}-{w['toS'] / 60:.0f} min) | {f0(w['a'])} | {f0(w['b'])} | {f0(w['bHalf'])} | {f0(w['endToEnd'])} | {f1(w['games'])} |")
    L += ["\n## Per minute: (a) decisions/s / (b) positions/s\n", "| minute | " + " | ".join(runs) + " |", "|---|" + "---|" * len(runs)]
    nmin = max((len(v["minutes"]) for v in runs.values()), default=0)
    for i in range(nmin):
        L.append(f"| {i + 1} | " + " | ".join(f"{f0(v['minutes'][i]['a'])} / {f0(v['minutes'][i]['b'])}" if i < len(v["minutes"]) else "-" for v in runs.values()) + " |")
    L += ["\n## Process detail\n", "| run | mean inference batch | inference share of actor wall | actor stalled (ring full) | learner waiting for data | PPO updates | step ms (median) | actor cores | Node cores | learner footprint max MB | actor footprint max MB | workers footprint max MB | system used max GB (pre) | swap pre / max MB |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in runs.items():
        L.append(f"| {k} | {f1(v['meanBatch'])} | {pct(v['inferShare'])} | {pct(v['stallShare'])} | {pct(v['learnerWaitShare'])} | {v['updates']} | {f1(v['stepMsMedian'])} | "
                 f"{v['actorCores']:.2f} | {v['nodeCpuCores']:.2f} | {f0(v['learnerFootprintMaxMB'])} | {f0(v['actorFootprintMaxMB'])} | {f0(v['workersFootprintMaxMB'])} | "
                 f"{v['systemUsedMaxGB']:.2f} ({v['systemUsedPreGB']:.2f}) | {f0(v['swapPreMB'])} / {f0(v['swapMaxMB'])} |")
    L += ["\n## Games and bridge\n", "| run | games | decisions/game | turns/game | ties | invalid choices (rejected) | crashes / hangs | messages | lost | corrupted | AC all samples | lowpowermode | thermalState samples | pmset -g therm | heavy procs |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, v in runs.items():
        L.append(f"| {k} | {f0(v['gamesFinished'])} | {v['decisionsPerGame']:.2f} | {v['turnsPerGame']:.2f} | {v['ties']} | {v['rejectedInvalid']} ({v['rejected']}) | "
                 f"{v['crashes']} / {v['hangs']} | {f0(v['messagesSent'])} | {v['lost']} | {v['corrupted']} | {v['acAll']} | {v['lowPowerMode']} | "
                 f"{sorted(set(v['thermalStates']))} | {'; '.join(v['pmsetTherm'])} | {len(v['heavy'])} |")
    L += ["\n## Learner step time per minute, median ms (GPU alone, cold: 261)\n", "| minute | " + " | ".join(runs) + " |", "|---|" + "---|" * len(runs)]
    for i in range(nmin):
        L.append(f"| {i + 1} | " + " | ".join(f1(v["stepMsPerMinute"][i]) if i < len(v.get("stepMsPerMinute", [])) else "-" for v in runs.values()) + " |")
    L += ["\n## Run validity (re-run 1 rules: battery in any sample = invalid; another process > 1 core in the measured window = contaminated)\n",
          "| run | AC every sample | battery samples (minute) | contamination (minute: process cpu%) | valid run | idle before start s | gate probes (median ms) |", "|---|---|---|---|---|---|---|"]
    for k, v in runs.items():
        c = v.get("cool") or {}
        g = (c.get("gate") or {}).get("probes") or []
        con = "; ".join(f"{x['minute']}: {x['cmd']} {x['cpu']:.0f}%" for x in v.get("contamination", [])) or "none"
        L.append(f"| {k} | {v['acAll']} | {v.get('batteryMinutes')} | {con} | {v.get('validRun')} | {f0(c.get('idleTotalS', c.get('cooldownS')))} | "
                 f"{', '.join(f1(x['medianMs']) for x in g) or '-'} |")
    L += ["\n## Batch-size histogram (padded size: calls)\n"]
    for k, v in runs.items():
        L.append(f"- {k}: {v['batchHist']}")
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    l = sub.add_parser("learner")
    l.add_argument("--shm", required=True)
    l.add_argument("--log", required=True)
    r = sub.add_parser("run")
    r.add_argument("--workers", type=int, required=True)
    r.add_argument("--transport", choices=["tcp", "pipe"], required=True)
    r.add_argument("--minutes", type=float, default=15)
    r.add_argument("--warmup", type=float, default=30)
    r.add_argument("--tag")
    sub.add_parser("smoke")
    s = sub.add_parser("schedule")
    s.add_argument("--cooldown", type=float, default=300)
    s.add_argument("--minutes", type=float, default=15)
    s.add_argument("--warmup", type=float, default=30)
    s.add_argument("--only", nargs="*")
    s.add_argument("--suffix", default="")
    s.add_argument("--gate-ms", type=float, default=0.0, help="thermal gate: probe median step ms must be <= this (0 = off)")
    s.add_argument("--gate-poll", type=float, default=120.0)
    s.add_argument("--gate-max", type=float, default=3600.0)
    sub.add_parser("report")
    sub.add_parser("probe")
    a = ap.parse_args()
    {"learner": cmd_learner, "probe": cmd_probe, "run": cmd_run, "smoke": cmd_smoke, "schedule": cmd_schedule, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    main()
