#!/usr/bin/env python3
"""Phase 0, investigation 0.7 (throwaway measurement script, not product code): bridge cost (B5).

Plan row 0.7: round-trip a realistic observation-sized message (and the action back) between Node
workers and ONE Python process for 2-3 candidate transports, with a do-nothing Python policy.
Trust check: 1,000,000 messages, 0 lost or corrupted. Report decisions/s versus 0.5 to give overhead.

This script is that one Python process: it spawns the Node workers (tools/phase0/inv07_worker.js),
serves every worker from a single thread (selectors/kqueue), checks every frame (magic, length,
per-worker sequence number, CRC-32 of the payload) and answers each one at once with action 0
(the do-nothing policy). Workers check every reply (seq outstanding, CRC echo, action, status).

Candidate transports (no extra downloads; Node has no shared-memory mmap without a native npm
package, which is not pre-approved):
  uds   Unix-domain stream socket per worker (runs/phase-0/inv07/bridge.sock)
  pipe  the worker's stdin/stdout pipes (Python spawns the worker)
  tcp   TCP loopback socket per worker (127.0.0.1, TCP_NODELAY on both ends)
All three carry the same length-prefixed binary frames (see the header of inv07_worker.js).

Runs (all at 8 workers = the B8 operating point chosen in 0.12, full load):
  synth  pure transport, no simulator: 8 workers x 32 slots, 1,000,000 round trips per transport,
         at the primary frame size (16,544 B) and at 4x (65,696 B, sensitivity).
  lat    1 worker, 1 slot, 100,000 round trips per transport (unloaded round-trip latency).
  e2e    real games (direct mode, random-vs-random, Reg M-D, 0.5/0.6 decision code), 8 workers x 32
         games in flight; every decision is one round trip; 1,000,000 messages per transport. Plus
         the same loop with no bridge ('none'), before and after the transports (in-session baseline
         and drift check). Each e2e run starts after a 300 s cool-down and thermalState 0, as in the
         0.5 re-runs, so all start from the same thermal condition.

usage:
  inv07_bridge.py smoke              # small runs of every transport, both kinds
  inv07_bridge.py run [--cooldown 300] [--only e2e|synth]
  inv07_bridge.py report             # runs/phase-0/results/0.7-tables.md + 0.7-summary.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import inv05_speed as i5  # noqa: E402  (reuse 0.5's power / thermalState / heavy-process helpers)

ROOT = HERE.parents[1]
RUN = ROOT / "runs" / "phase-0" / "inv07"
RESULTS = ROOT / "runs" / "phase-0" / "results"
WORKER = HERE / "inv07_worker.js"
FORMAT = "gen9championsvgc2026regmd"
TEAMS = ROOT / "runs" / "phase-0" / "inv06" / f"teams-{FORMAT}.json"  # 0.6's 500 Reg M-D teams

MAGIC_OBS = 0x50534556
MAGIC_ACT = 0x31544341
MAGIC_HELO = 0x4F4C4548
HDR = struct.Struct("<IIHHII")       # magic, frameBytes, worker, slot, seq, crc (first 20 of 32 bytes)
REP = struct.Struct("<IHHIIHH")      # magic, worker, slot, seq, crc, action, status (20 bytes)
FRAME_PRIMARY = 32 + 16 * 256 * 4 + 2 * 64   # 16,544 B
FRAME_LARGE = 32 + 4 * 16 * 256 * 4 + 2 * 64  # 65,696 B (4x observation, sensitivity)
TOTAL_MESSAGES = 1_000_000
WORKERS = 8
GAMES = 32
TRANSPORTS = ["uds", "pipe", "tcp"]
SOCK_BUF = 4 << 20


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(RUN / "run.log", "a") as f:
        f.write(line + "\n")


class Conn:
    def __init__(self, worker: int, rfd: int, wfd: int, frame: int, keep=None):
        self.worker, self.rfd, self.wfd, self.frame = worker, rfd, wfd, frame
        self.keep = keep  # socket object (keeps the fd alive)
        size = max(8 << 20, 4 * frame)
        self.buf = bytearray(size)
        self.mv = memoryview(self.buf)
        self.n = 0
        self.out = bytearray()
        self.expect_seq = 0
        self.frames = self.crc_bad = self.seq_err = self.bad_header = 0
        self.bytes_in = self.bytes_out = self.reads = self.writes = 0
        self.closed = False
        self.want_write = False


INJECT_DROP_EVERY = 0  # self-test only: Python drops every Nth reply


def serve(conns: list[Conn], frame: int, deadline: float) -> dict:
    """Single-threaded do-nothing policy: read, verify, answer action 0 at once."""
    sel = selectors.DefaultSelector()
    for c in conns:
        os.set_blocking(c.rfd, False)
        os.set_blocking(c.wfd, False)
        sel.register(c.rfd, selectors.EVENT_READ, (c, "r"))
    open_n = len(conns)
    pack = REP.pack_into
    unpack = HDR.unpack_from
    crc32 = zlib.crc32
    timed_out = False
    while open_n:
        if time.time() > deadline:
            timed_out = True
            break
        for key, mask in sel.select(timeout=1.0):
            c, _what = key.data
            if c.closed:
                continue
            if mask & selectors.EVENT_WRITE:
                flush_out(c, sel)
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
            c.reads += 1
            c.bytes_in += k
            c.n += k
            off = 0
            n = c.n
            buf = c.buf
            out = c.out
            while n - off >= 32:
                magic, flen, worker, slot, seq, crc = unpack(buf, off)
                if magic != MAGIC_OBS or flen != frame or worker != c.worker:
                    c.bad_header += 1   # framing lost: nothing after this can be trusted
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
                if INJECT_DROP_EVERY and c.frames % INJECT_DROP_EVERY == 0:
                    off += flen
                    continue
                o = len(out)
                out.extend(b"\0" * 20)
                pack(out, o, MAGIC_ACT, worker, slot, seq, crc, 0, status)
                off += flen
            if off:
                rem = n - off
                if rem:
                    buf[:rem] = buf[off:n]
                c.n = rem
            if out:
                flush_out(c, sel)
    for c in conns:
        if not c.closed:
            try:
                sel.unregister(c.rfd)
            except (KeyError, ValueError):
                pass
    sel.close()
    return {"timedOut": timed_out}


def flush_out(c: Conn, sel) -> None:
    try:
        k = os.write(c.wfd, c.out)
    except BlockingIOError:
        k = 0
    except (BrokenPipeError, ConnectionResetError):
        c.out.clear()
        return
    if k:
        c.writes += 1
        c.bytes_out += k
        del c.out[:k]
    if c.out and not c.want_write:
        if c.wfd == c.rfd:
            sel.modify(c.rfd, selectors.EVENT_READ | selectors.EVENT_WRITE, (c, "rw"))
        else:
            sel.register(c.wfd, selectors.EVENT_WRITE, (c, "w"))
        c.want_write = True
    elif not c.out and c.want_write:
        if c.wfd == c.rfd:
            sel.modify(c.rfd, selectors.EVENT_READ, (c, "r"))
        else:
            sel.unregister(c.wfd)
        c.want_write = False


def worker_seed(tag: str, w: int) -> str:
    return "sodium," + hashlib.sha256(f"inv07|{tag}|{w}".encode()).hexdigest()[:32]


def monitor(stop: threading.Event, exclude: set[int], samples: list, every: float = 30.0) -> None:
    while not stop.wait(every):
        samples.append({"at": now(), "power": i5.power(outside_window=False), "ps": i5.ps_sample(exclude)})


def run_once(kind: str, transport: str, n: int, slots: int, total: int, frame: int, tag: str,
             extra: dict | None = None, deadline_s: float = 1800) -> dict:
    d = RUN / tag
    d.mkdir(parents=True, exist_ok=True)
    pre_power = i5.power()
    pre_top = i5.top_sample(set())
    quota = total // n
    lead = 5.0 if kind == "e2e" else 2.0
    listener = None
    udspath = RUN / "bridge.sock"
    port = 0
    if transport == "uds":
        if udspath.exists():
            udspath.unlink()
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(udspath))
        listener.listen(64)
    elif transport == "tcp":
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(64)
        port = listener.getsockname()[1]
    start_at_ms = int((time.time() + lead) * 1000)
    procs = []
    for w in range(n):
        cfg = {"kind": kind, "transport": transport, "worker": w, "quota": quota, "games": slots,
               "frameBytes": frame, "formatid": FORMAT, "teamsFile": str(TEAMS), "seed": worker_seed(tag, w),
               "startAt": start_at_ms, "snapEveryMs": 10000, "udsPath": str(udspath), "tcpPort": port,
               "resultFile": str(d / f"w{w}.json"), "rttSamples": transport != "none", **(extra or {})}
        err = open(d / f"w{w}.stderr", "w")
        pipe = transport == "pipe"
        p = subprocess.Popen(["node", str(WORKER), json.dumps(cfg)], cwd=ROOT,
                             stdin=subprocess.PIPE if pipe else subprocess.DEVNULL,
                             stdout=subprocess.PIPE if pipe else subprocess.DEVNULL, stderr=err)
        procs.append(p)
    conns: list[Conn] = []
    if transport in ("uds", "tcp"):
        listener.settimeout(30)
        for _ in range(n):
            s, _a = listener.accept()
            s.settimeout(10)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SOCK_BUF)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, SOCK_BUF)
            if transport == "tcp":
                s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            hello = b""
            while len(hello) < 8:
                hello += s.recv(8 - len(hello))
            magic, w = struct.unpack("<II", hello)
            assert magic == MAGIC_HELO, hex(magic)
            conns.append(Conn(w, s.fileno(), s.fileno(), frame, keep=s))
    elif transport == "pipe":
        for w, p in enumerate(procs):
            conns.append(Conn(w, p.stdout.fileno(), p.stdin.fileno(), frame, keep=p))
    exclude = {p.pid for p in procs}
    samples: list = []
    stop = threading.Event()
    mon = threading.Thread(target=monitor, args=(stop, exclude, samples), daemon=True)
    ru0 = resource.getrusage(resource.RUSAGE_SELF)
    t0 = time.time()
    mon.start()
    if conns:
        srv = serve(conns, frame, deadline=time.time() + deadline_s)
    else:
        srv = {"timedOut": False}
    for p in procs:
        try:
            p.wait(timeout=deadline_s if not srv.get("timedOut") else 1)
        except subprocess.TimeoutExpired:
            p.kill()
            srv["killed"] = srv.get("killed", 0) + 1
    t1 = time.time()
    ru1 = resource.getrusage(resource.RUSAGE_SELF)
    stop.set()
    mon.join(timeout=5)
    if listener:
        listener.close()
    if transport == "uds" and udspath.exists():
        udspath.unlink()
    post_power = i5.power()
    workers = []
    for w in range(n):
        f = d / f"w{w}.json"
        workers.append(json.loads(f.read_text()) if f.exists() else {"worker": w, "missing": True,
                                                                     "stderr": (d / f"w{w}.stderr").read_text()[-2000:]})
    rec = {
        "tag": tag, "kind": kind, "transport": transport, "workers": n, "slots": slots, "frameBytes": frame,
        "totalTarget": total, "quotaPerWorker": quota, "startAtMs": start_at_ms, "wallFromStartS": t1 - start_at_ms / 1000,
        "pythonCpuS": (ru1.ru_utime - ru0.ru_utime) + (ru1.ru_stime - ru0.ru_stime),
        "pythonWallS": t1 - t0, "pythonMaxRssMB": ru1.ru_maxrss / 1048576,
        "server": srv, "exitCodes": [p.returncode for p in procs],
        "python": [{k: getattr(c, k) for k in ("worker", "frames", "crc_bad", "seq_err", "bad_header", "bytes_in",
                                               "bytes_out", "reads", "writes", "expect_seq")} for c in conns],
        "prePower": pre_power, "preTop": pre_top, "postPower": post_power, "monitor": samples,
        "workerResults": workers,
    }
    for c in conns:
        if isinstance(c.keep, socket.socket):
            c.keep.close()
    (d / "run.json").write_text(json.dumps(rec, indent=1))
    s = summarize(rec)
    log(f"{tag}: {json.dumps(s['brief'])}")
    return rec


# ------------------------------------------------------------------ analysis
def summarize(rec: dict) -> dict:
    ws = rec["workerResults"]
    ok = all(not w.get("missing") for w in ws)
    out = {"tag": rec["tag"], "kind": rec["kind"], "transport": rec["transport"], "frameBytes": rec["frameBytes"],
           "workers": rec["workers"], "slots": rec["slots"]}
    if not ok:
        out["brief"] = {"error": "missing worker result"}
        return out
    final = [w["snaps"][-1] for w in ws]
    start = [w["snaps"][0] for w in ws]
    sent = sum(f["sent"] for f in final)
    rep_ok = sum(f["repliesOk"] for f in final)
    rep_bad = sum(f["repliesBad"] for f in final)
    py = rec["python"]
    py_frames = sum(p["frames"] for p in py)
    py_crc = sum(p["crc_bad"] for p in py)
    py_seq = sum(p["seq_err"] for p in py)
    py_hdr = sum(p["bad_header"] for p in py)
    outstanding = sum(w.get("outstandingAtEnd", 0) for w in ws)
    bridged = rec["transport"] != "none"
    dur = max(f["tMs"] for f in final) / 1000  # from common start to last worker done
    decisions = sum(f["decisions"] for f in final)
    out.update({
        "messagesSent": sent, "repliesOk": rep_ok, "repliesBad": rep_bad, "pythonFramesOk": py_frames - py_crc,
        "pythonFrames": py_frames, "pythonCrcBad": py_crc, "pythonSeqErr": py_seq, "pythonBadHeader": py_hdr,
        "outstandingAtEnd": outstanding, "lost": sent - rep_ok - rep_bad if bridged else 0,
        "corrupted": rep_bad + py_crc + py_hdr + py_seq if bridged else 0,
        "exitCodes": rec["exitCodes"], "timedOut": rec["server"].get("timedOut"),
        "durationS": dur, "pythonCpuS": rec["pythonCpuS"], "pythonCores": rec["pythonCpuS"] / max(1e-9, rec["pythonWallS"]),
        "nodeCpuS": sum(f["cpuS"] for f in final), "decisions": decisions,
        "encodeMsTotal": sum(f["encodeMs"] for f in final),
        "maxRssMB": max(max(s["rssMB"] for s in w["snaps"]) for w in ws),
    })
    out["trustOk"] = bool(bridged and sent == rec["totalTarget"] and rep_ok == sent and rep_bad == 0 and py_frames == sent
                          and py_crc == 0 and py_seq == 0 and py_hdr == 0 and outstanding == 0
                          and all(c == 0 for c in rec["exitCodes"]))
    if rec["kind"] == "synth":
        out["roundTripsPerS"] = sent / dur
        out["mbPerS"] = sent * rec["frameBytes"] / dur / 1e6
    if bridged:
        r = [w["rttMs"] for w in ws if w.get("rttMs")]
        if r:
            out["rttMs"] = {k: (statistics.median(x[k] for x in r) if k != "max" else max(x[k] for x in r))
                            for k in ("p50", "p90", "p99", "p999", "max", "mean")}
    if rec["kind"] == "e2e":
        out.update(e2e_windows(ws))
        g = sum(f["gamesFinished"] for f in final)
        out["gamesFinished"] = g
        out["decisionsPerGame"] = sum(f["decisionsFinished"] for f in final) / max(1, g)
        out["turnsPerGame"] = sum(f["turnsFinished"] for f in final) / max(1, g)
        out["rejected"] = sum(f["rejected"] for f in final)
        out["rejectedInvalid"] = sum(f["rejectedInvalid"] for f in final)
        out["crashes"] = sum(f["crashes"] for f in final)
        out["hangs"] = sum(f["hangs"] for f in final)
        out["ties"] = sum(f["ties"] for f in final)
        if not bridged:
            out["trustOk"] = decisions >= rec["totalTarget"] and all(c == 0 for c in rec["exitCodes"])
    # power / heavy processes
    mons = rec["monitor"]
    pw = [rec["prePower"]] + [m["power"] for m in mons] + [rec["postPower"]]
    out["acAll"] = all(p["ac"] for p in pw)
    out["lowPowerMode"] = sorted({p["lowPowerMode"] for p in pw})
    out["thermalStates"] = [p["thermalState"] for p in pw]
    out["pmsetTherm"] = sorted({p["therm"].replace("\n", " | ") for p in pw})
    out["heavy"] = [h for m in mons for h in m["ps"]["heavy"]] + rec["preTop"]["heavy"]
    out["brief"] = {k: out.get(k) for k in ("messagesSent", "lost", "corrupted", "trustOk", "durationS",
                                              "roundTripsPerS", "decPerSecMeasured", "pythonCores", "acAll")}
    return out


def e2e_windows(ws: list[dict]) -> dict:
    """0.5's method: per worker, decisions between consecutive 10 s snapshots / its own interval; a
    window counts only if every worker has it. Window 0 (0-10 s) is the warm-up (0.5: 10 s)."""
    per = []
    for w in ws:
        sn = [s for s in w["snaps"] if s["tag"] in ("start", "periodic")]
        rates = []
        for a, b in zip(sn, sn[1:]):
            rates.append((b["decisions"] - a["decisions"]) / ((b["tMs"] - a["tMs"]) / 1000))
        per.append(rates)
    k = min(len(r) for r in per)
    win = [sum(r[i] for r in per) for i in range(k)]
    meas = win[1:]
    minutes = [statistics.mean(meas[i:i + 6]) for i in range(0, len(meas) - 5, 6)]
    return {"windows10s": win, "decPerSecMeasured": statistics.mean(meas) if meas else None,
            "measuredWindows": len(meas), "minuteMeans": minutes}


# ------------------------------------------------------------------ commands
def cool(cooldown: float) -> dict:
    log(f"cool-down {cooldown:.0f} s")
    time.sleep(cooldown)
    w = i5.wait_nominal()
    return {"cooldownS": cooldown, "waitNominal": w}


def cmd_smoke(_args) -> None:
    RUN.mkdir(parents=True, exist_ok=True)
    for t in TRANSPORTS:
        r = run_once("synth", t, 2, 4, 20000, FRAME_PRIMARY, f"smoke-synth-{t}")
        print(json.dumps(summarize(r)["brief"]))
    for t in ["none"] + TRANSPORTS:
        r = run_once("e2e", t, 2, 8, 20000, FRAME_PRIMARY, f"smoke-e2e-{t}")
        s = summarize(r)
        print(json.dumps(s["brief"]), s.get("decisionsPerGame"), s.get("rejectedInvalid"), s.get("crashes"))


def cmd_selftest(_args) -> None:
    """Negative controls: the checks must catch a corrupted payload, a lost message (sequence gap)
    and a dropped reply. Each case must come out trustOk = False with the matching counter > 0."""
    global INJECT_DROP_EVERY
    RUN.mkdir(parents=True, exist_ok=True)
    res = {}
    for t in TRANSPORTS:
        for case, extra in (("corrupt", {"injectCorruptEvery": 997}), ("skipseq", {"injectSkipSeqEvery": 1009})):
            s = summarize(run_once("synth", t, 2, 4, 20000, FRAME_PRIMARY, f"selftest-{case}-{t}", extra, 60))
            res[f"{case}-{t}"] = {k: s.get(k) for k in ("trustOk", "pythonCrcBad", "repliesBad", "pythonSeqErr",
                                                       "lost", "corrupted", "messagesSent")}
        INJECT_DROP_EVERY = 1013
        s = summarize(run_once("synth", t, 2, 4, 20000, FRAME_PRIMARY, f"selftest-drop-{t}", None, 15))
        INJECT_DROP_EVERY = 0
        res[f"drop-{t}"] = {"trustOk": s.get("trustOk", False), "brief": s["brief"]}
    (RUN / "selftest.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


def cmd_run(args) -> None:
    RUN.mkdir(parents=True, exist_ok=True)
    meta = {"started": now(), "node": i5.sh(["node", "--version"]), "python": sys.version,
            "teamsSha256": hashlib.sha256(TEAMS.read_bytes()).hexdigest(), "format": FORMAT,
            "framePrimary": FRAME_PRIMARY, "frameLarge": FRAME_LARGE, "workers": WORKERS, "games": GAMES,
            "pmsetFull": i5.sh(["pmset", "-g"]),
            "sysctl": {k: i5.sh(["sysctl", "-n", k]) for k in
                       ("net.local.stream.sendspace", "net.local.stream.recvspace", "kern.ipc.maxsockbuf",
                        "net.inet.tcp.sendspace", "net.inet.tcp.recvspace")}}
    (RUN / f"meta-{args.only or 'all'}.json").write_text(json.dumps(meta, indent=1))
    sched = []
    if args.only in (None, "synth"):
        for t in TRANSPORTS:
            sched.append(("synth", t, WORKERS, GAMES, TOTAL_MESSAGES, FRAME_PRIMARY, f"synth-{t}-16k", 0))
        for t in TRANSPORTS:
            sched.append(("synth", t, WORKERS, GAMES, TOTAL_MESSAGES, FRAME_LARGE, f"synth-{t}-64k", 0))
        for t in TRANSPORTS:
            sched.append(("synth", t, 1, 1, 100_000, FRAME_PRIMARY, f"lat-{t}-16k", 0))
    if args.only == "synthrev":  # repeat of the 16 KB transport-alone runs in reverse order (ranking check)
        for t in reversed(TRANSPORTS):
            sched.append(("synth", t, WORKERS, GAMES, TOTAL_MESSAGES, FRAME_PRIMARY, f"synth-{t}-16k-rev", 0))
    if args.only in (None, "e2e"):
        for t in ["none"] + TRANSPORTS + ["none"]:
            tag = f"e2e-{t}" if not any(s[6] == f"e2e-{t}" for s in sched) else f"e2e-{t}-2"
            sched.append(("e2e", t, WORKERS, GAMES, TOTAL_MESSAGES, FRAME_PRIMARY, tag, args.cooldown))
    for kind, t, n, slots, total, frame, tag, cd in sched:
        if (RUN / tag / "run.json").exists():
            log(f"{tag}: already done, skipped")
            continue
        c = cool(cd) if cd else None
        log(f"start {tag}")
        rec = run_once(kind, t, n, slots, total, frame, tag)
        rec["cool"] = c
        (RUN / tag / "run.json").write_text(json.dumps(rec, indent=1))
    log("schedule done")


def cmd_report(_args) -> None:
    runs = {}
    for f in sorted(RUN.glob("*/run.json")):
        if f.parent.name.startswith(("smoke", "selftest", "probe")):
            continue
        rec = json.loads(f.read_text())
        s = summarize(rec)
        s["cool"] = rec.get("cool")
        runs[rec["tag"]] = s
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / "0.7-summary.json").write_text(json.dumps(runs, indent=1))
    (RESULTS / "0.7-tables.md").write_text(tables(runs))
    print(json.dumps({k: v["brief"] for k, v in runs.items()}, indent=1))


# reference figures from earlier investigations (copied from 0.5.md / 0.6.md / 0.6-summary.json)
REF = {
    "0.5 direct random 8 workers, 3 x 60 s mean (Reg M-C; 0.5 INCONCLUSIVE)": 6815,
    "0.5 same cell, window 1": 7398,
    "0.6 full load, minutes 1-3 mean (Reg M-D)": (7520 + 6829 + 6569) / 3,
    "0.6 full load, minutes 1-2 mean": 7175,
    "S0 = 0.6 full load, minutes 26-30 mean": 5828,
}


def tables(runs: dict) -> str:
    L = []
    f0 = lambda x: f"{x:,.0f}" if isinstance(x, (int, float)) else str(x)
    f2 = lambda x: f"{x:.2f}" if isinstance(x, (int, float)) else str(x)
    L.append("## Trust check per run (1,000,000 messages, 0 lost, 0 corrupted)\n")
    L.append("| run | messages sent | Python frames verified | replies ok | lost | corrupted (Py CRC / Py seq / Py header / Node bad reply) | outstanding at end | exit codes | AC all samples | lowpowermode | thermalState samples | heavy procs | pass |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for k, v in runs.items():
        if v["transport"] == "none":
            continue
        L.append(f"| {k} | {f0(v['messagesSent'])} | {f0(v['pythonFramesOk'])} | {f0(v['repliesOk'])} | {v['lost']} | "
                 f"{v['corrupted']} ({v['pythonCrcBad']} / {v['pythonSeqErr']} / {v['pythonBadHeader']} / {v['repliesBad']}) | "
                 f"{v['outstandingAtEnd']} | {sorted(set(v['exitCodes']))} | {v['acAll']} | {v['lowPowerMode']} | "
                 f"{sorted(set(v['thermalStates']))} | {len(v['heavy'])} | {'PASS' if v['trustOk'] else 'FAIL'} |")
    L.append("\n## Transport alone (no simulator), 8 workers x 32 slots\n")
    L.append("| run | frame bytes | round trips/s | MB/s Node->Python | duration s | Python cores | RTT ms p50 / p99 / max (median over workers) |")
    L.append("|---|---|---|---|---|---|---|")
    for k, v in runs.items():
        if v["kind"] == "synth":
            r = v.get("rttMs", {})
            L.append(f"| {k} | {f0(v['frameBytes'])} | {f0(v['roundTripsPerS'])} | {f0(v['mbPerS'])} | {f2(v['durationS'])} | "
                     f"{f2(v['pythonCores'])} | {r.get('p50', 0):.3f} / {r.get('p99', 0):.3f} / {r.get('max', 0):.2f} |")
    L.append("\n(lat-* rows: 1 worker, 1 slot, 100,000 round trips: unloaded latency.)\n")
    L.append("## End to end: Showdown games through the bridge (8 workers x 32 games, direct mode, random-vs-random, Reg M-D)\n")
    L.append("| run | decisions/s (mean of 10 s windows after the 10 s warm-up) | 60 s means | measured windows | vs in-session baseline (mean of both 'none' runs) | Python cores | Node CPU s | encode+CRC CPU s (Node) | RTT ms p50 / p99 | decisions/game | rejected (invalid) | crashes / hangs | max RSS MB | cool-down wait | thermalState samples |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    base = [v["decPerSecMeasured"] for v in runs.values() if v["kind"] == "e2e" and v["transport"] == "none"]
    b = statistics.mean(base) if base else None
    for k, v in runs.items():
        if v["kind"] != "e2e":
            continue
        r = v.get("rttMs", {})
        rel = f"{(v['decPerSecMeasured'] / b - 1) * 100:+.1f}%" if b else "-"
        cw = (v.get("cool") or {}).get("waitNominal", {})
        L.append(f"| {k} | {f0(v['decPerSecMeasured'])} | {', '.join(f0(m) for m in v['minuteMeans'])} | {v['measuredWindows']} | {rel} | "
                 f"{f2(v['pythonCores'])} | {f0(v['nodeCpuS'])} | {v['encodeMsTotal'] / 1000:.1f} | "
                 f"{r.get('p50', 0):.2f} / {r.get('p99', 0):.2f} | {v['decisionsPerGame']:.2f} | {v['rejected']} ({v['rejectedInvalid']}) | "
                 f"{v['crashes']} / {v['hangs']} | {f0(v['maxRssMB'])} | {cw.get('waitedS', '-')} s | {v['thermalStates']} |")
    L.append("\n## Versus 0.5 and 0.6 (decisions/s)\n")
    hdr = [k for k, v in runs.items() if v["kind"] == "e2e"]
    L.append("| reference | value | " + " | ".join(hdr) + " |")
    L.append("|---|---|" + "---|" * len(hdr))
    for name, val in REF.items():
        L.append(f"| {name} | {f0(val)} | " + " | ".join(f"{(runs[h]['decPerSecMeasured'] / val - 1) * 100:+.1f}%" for h in hdr) + " |")
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("smoke")
    sub.add_parser("selftest")
    r = sub.add_parser("run")
    r.add_argument("--cooldown", type=float, default=300)
    r.add_argument("--only", choices=["e2e", "synth", "synthrev"])
    sub.add_parser("report")
    a = ap.parse_args()
    {"smoke": cmd_smoke, "selftest": cmd_selftest, "run": cmd_run, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    main()
