"""Power and heat snapshot for every timing measurement (standing rule "Power, alerts, backup"; check 1.7c).

    snapshot() -> {"at", "pmset_batt", "pmset_therm", "thermal_state", "thermal_state_raw", "ac",
                   "low_power_mode"}
        pmset_batt / pmset_therm: the full text of `pmset -g batt` / `pmset -g therm`.
        thermal_state: NSProcessInfo.thermalState as "nominal" | "fair" | "serious" | "critical", read
            in this process through the Objective-C runtime (the ctypes route of
            tools/phase0/inv05_speed.py, about 0.5 us, no subprocess), falling back to osascript.
            Phase 0 found `pmset -g therm` reports nothing on Apple Silicon, so this is the heat signal.
        ac: True when `pmset -g batt` says the Mac is drawing from AC power.
        low_power_mode: the `lowpowermode` line of `pmset -g` (0 / 1), or None if absent.
    EnvLogger(path, every_s=60): context manager; writes one JSON line per snapshot to `path` (one at
        start, then every `every_s` seconds from a background thread, one at stop). `.records` keeps them.

Nothing here changes any setting (no keep-awake, no power change: A12, C26).
"""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import re
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

THERMAL_NAMES = {0: "nominal", 1: "fair", 2: "serious", 3: "critical"}


def _sh(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        return f"<{cmd[0]} failed: {e}>"


def _thermal_osascript() -> int:
    out = _sh(["osascript", "-l", "JavaScript", "-e",
               "ObjC.import('Foundation'); $.NSProcessInfo.processInfo.thermalState"])
    try:
        return int(out)
    except ValueError:
        return -1


def _thermal_reader():
    try:
        objc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("objc"))
        ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Foundation.framework/Foundation")
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send_p = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        send_l = ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(("objc_msgSend", objc))
        pi = send_p(objc.objc_getClass(b"NSProcessInfo"), objc.sel_registerName(b"processInfo"))
        sel = objc.sel_registerName(b"thermalState")
        return lambda: int(send_l(pi, sel))
    except Exception:  # pragma: no cover - fall back to osascript
        return _thermal_osascript


thermal_state_raw = _thermal_reader()


def snapshot() -> dict:
    batt = _sh(["pmset", "-g", "batt"])
    full = _sh(["pmset", "-g"])
    m = re.search(r"^\s*lowpowermode\s+(\d+)", full, re.M)
    raw = thermal_state_raw()
    return {
        "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "pmset_batt": batt,
        "pmset_therm": _sh(["pmset", "-g", "therm"]),
        "thermal_state": THERMAL_NAMES.get(raw, "unknown"),  # "unknown" only if it could not be read
        "thermal_state_raw": raw,
        "ac": "drawing from 'AC Power'" in batt,
        "low_power_mode": int(m.group(1)) if m else None,
    }


class EnvLogger:
    def __init__(self, path, every_s: float = 60.0) -> None:
        self.path = Path(path) if path is not None else None
        self.every_s = float(every_s)
        self.records: list[dict] = []
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._fh = None

    def _write(self, tag: str) -> dict:
        rec = {"tag": tag, **snapshot()}
        with self._lock:
            self.records.append(rec)
            if self._fh is not None:
                self._fh.write(json.dumps(rec) + "\n")
                self._fh.flush()
        return rec

    def _loop(self) -> None:
        # Fixed ticks from the start, so the gap between snapshots never grows by the time one takes.
        start = time.monotonic()
        k = 1
        while not self._stop.wait(max(0.0, start + k * self.every_s - time.monotonic())):
            self._write("periodic")
            k += 1
            while start + k * self.every_s <= time.monotonic():
                k += 1  # a snapshot took longer than the interval: skip to the next tick

    def __enter__(self) -> "EnvLogger":
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.path, "a", encoding="utf-8")
        self._write("start")
        self._thread = threading.Thread(target=self._loop, name="envlog", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        self._write("stop")
        if self._fh is not None:
            self._fh.close()
            self._fh = None
