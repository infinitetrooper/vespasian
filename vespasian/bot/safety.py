"""Local-and-safe measurements (docs/verification/phase-8.md, Part C; checks 8.11a, 8.11b, 8.11c, 8.11e).

Every function looks only at the processes it is given (the ones a session or a test started itself), never at the
whole machine.

    listening(pids) -> [{"pid", "address", "port", "family"}]
        the TCP listening sockets of those processes only (lsof -a -p <pids> -iTCP -sTCP:LISTEN); "*" for a socket
        bound to every interface
    loopback_only(entries) -> (ok, offenders)        ok when every address is 127.0.0.1 or ::1
    lan_address() -> str | None                      the Mac's own network address (IPv4, not loopback, not
                                                     link-local), read from ifconfig; None when it has none
    refused(address, port, timeout=2) -> bool        a TCP connection there is refused, times out or is not routed
    ConnectionCounter(pids, every_s=1.0, reader=None)
        .start(), .stop() -> {"samples", "seen", "outside"}
        samples the network connections of those processes every every_s seconds (reader(pids) -> [{"pid",
        "remote"}], default read_connections, from lsof): "seen" = every distinct (pid, remote) in the order first
        seen, "outside" = those whose remote address is not 127.0.0.1 or ::1
    read_connections(pids) -> [{"pid", "remote", "local", "proto"}]   connected TCP and UDP sockets of those pids
    find_secret(secret, roots, skip_dirs=()) -> [Path]               every file under roots containing the secret
                                                                     (byte search, files read in overlapping chunks)
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import threading
from pathlib import Path

LOOPBACK = ("127.0.0.1", "::1")
LSOF = "/usr/sbin/lsof"


def _lsof(args: list[str]) -> str:
    exe = LSOF if Path(LSOF).exists() else "lsof"
    p = subprocess.run([exe, *args], capture_output=True, text=True, timeout=30)
    # lsof exits 1 when it finds nothing; anything it printed is still valid
    return p.stdout


def _split_addr(name: str) -> tuple[str, int | None]:
    """'127.0.0.1:5000' / '[::1]:5000' / '*:5000' -> (address, port)."""
    name = name.strip()
    m = re.match(r"^\[(.*)\]:(\d+|\*)$", name) or re.match(r"^(.*):(\d+|\*)$", name)
    if not m:
        return name, None
    port = m.group(2)
    return m.group(1), (int(port) if port.isdigit() else None)


def _records(out: str):
    """lsof -F output -> [{"pid", "fields": {...}}] one per file descriptor."""
    pid = None
    cur = None
    for line in out.splitlines():
        if not line:
            continue
        tag, val = line[0], line[1:]
        if tag == "p":
            pid = int(val)
        elif tag == "f":
            cur = {"pid": pid}
            yield cur
        elif cur is not None:
            cur[tag] = val


def _pids_arg(pids) -> str | None:
    ps = sorted({int(p) for p in pids if p})
    return ",".join(map(str, ps)) if ps else None


def listening(pids) -> list[dict]:
    arg = _pids_arg(pids)
    if arg is None:
        return []
    out = _lsof(["-nP", "-a", "-p", arg, "-iTCP", "-sTCP:LISTEN", "-F", "pftn"])
    want = {int(p) for p in pids}
    ents = []
    for r in list(_records(out)):
        if "n" not in r or r["pid"] not in want:
            continue
        addr, port = _split_addr(r["n"])
        ents.append({"pid": r["pid"], "address": addr, "port": port, "family": r.get("t")})
    return ents


def loopback_only(entries) -> tuple[bool, list]:
    offenders = [e for e in entries if e.get("address") not in LOOPBACK]
    return (not offenders), offenders


def lan_address() -> str | None:
    p = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True, timeout=10)
    for m in re.finditer(r"\binet (\d+\.\d+\.\d+\.\d+)", p.stdout):
        a = m.group(1)
        if a.startswith("127.") or a.startswith("169.254.") or a == "0.0.0.0":
            continue
        return a
    return None


def refused(address: str, port: int, timeout: float = 2) -> bool:
    try:
        s = socket.create_connection((address, int(port)), timeout=timeout)
    except (ConnectionRefusedError, socket.timeout, TimeoutError, OSError):
        return True
    s.close()
    return False


def read_connections(pids) -> list[dict]:
    arg = _pids_arg(pids)
    if arg is None:
        return []
    out = _lsof(["-nP", "-a", "-p", arg, "-i", "-F", "pftPn"])
    want = {int(p) for p in pids}
    rows = []
    for r in list(_records(out)):
        name = r.get("n", "")
        if r["pid"] not in want or "->" not in name:
            continue
        local, remote = name.split("->", 1)
        rows.append({"pid": r["pid"], "remote": remote.strip(), "local": local.strip(), "proto": r.get("P")})
    return rows


def _host(remote: str) -> str:
    return _split_addr(remote)[0]


class ConnectionCounter:
    def __init__(self, pids, every_s: float = 1.0, reader=None):
        self.pids = list(pids)
        self.every_s = float(every_s)
        self.reader = reader or read_connections
        self.samples = 0
        self.errors = 0
        self._seen: dict = {}
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, name="connection-counter", daemon=True)

    def add_pids(self, pids) -> None:
        self.pids = sorted({*self.pids, *map(int, pids)})

    def _sample(self) -> None:
        try:
            rows = self.reader(list(self.pids))
        except Exception:  # noqa: BLE001 - a failed read is counted, never a crash of the session
            self.errors += 1
            return
        self.samples += 1
        for r in rows:
            k = (int(r["pid"]), str(r["remote"]))
            if k not in self._seen:
                self._seen[k] = {"pid": int(r["pid"]), "remote": str(r["remote"])}

    def _loop(self):
        while True:
            self._sample()
            if self._stop.wait(self.every_s):
                return

    def start(self) -> "ConnectionCounter":
        self._t.start()
        return self

    def report(self) -> dict:
        seen = list(self._seen.values())
        return {"samples": self.samples, "seen": seen,
                "outside": [x for x in seen if _host(x["remote"]) not in LOOPBACK], "read_errors": self.errors}

    def stop(self) -> dict:
        self._stop.set()
        if self._t.is_alive():
            self._t.join(timeout=60)
        return self.report()


def find_secret(secret: str, roots, skip_dirs=()) -> list[Path]:
    needle = secret.encode("utf-8")
    if not needle:
        raise ValueError("an empty secret")
    skip = set(skip_dirs)
    chunk = 1 << 20
    hits: list[Path] = []
    for root in roots:
        root = Path(root)
        if root.is_file():
            files = [root]
        else:
            files = []
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                dirnames[:] = sorted(d for d in dirnames if d not in skip)
                files += [Path(dirpath) / f for f in sorted(filenames)]
        for f in files:
            try:
                if f.is_symlink() or not f.is_file():
                    continue
                with f.open("rb") as fh:
                    tail = b""
                    while True:
                        b = fh.read(chunk)
                        if not b:
                            break
                        if needle in tail + b:
                            hits.append(f)
                            break
                        tail = (tail + b)[-(len(needle) - 1):] if len(needle) > 1 else b""
            except OSError:
                continue
    return hits


__all__ = ["listening", "loopback_only", "lan_address", "refused", "ConnectionCounter", "read_connections",
           "find_secret", "LOOPBACK"]
