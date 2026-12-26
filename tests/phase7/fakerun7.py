"""A fake training run for the kill-matrix harness tests (tests/phase7/test_killmatrix.py). Part B owns it.

Pure Python, no engine and no torch, so a trial takes seconds. It behaves like the real run in the ways the harness
looks at (docs/verification/phase-7.md, "Contracts between the parts"):
  - roles.json: inference, trainer and gate_runner are this process (as with the Phase 6 stand-in); node_worker is
    two child processes (sleepers) that it replaces when one dies (like the bridge);
  - heartbeat.json: {"pid", "session", "time", "phase": "train" | "gate", "updates", "eval_done"} every 0.1 s;
  - state.json is its checkpoint (every 5 updates, at a check's start and at its commit); a restart resumes from it,
    and a check that was in progress is replayed from its first game with the next attempt number;
  - league.json and games.jsonl in the loop's format: committed check records {"check", "session", "attempt",
    "vs_best": {"opponent": 0, "games": 20}, "vs_older": []}, "eval_games": {"gate": n}, and one line per gate game
    {"check", "session", "attempt", "purpose": "gate", "a", "b": "I0", "game"}.
It exits 0 on SIGTERM.

    python tests/phase7/fakerun7.py RUN_DIR
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

GAMES = 20
UPDATES_PER_CHECK = 10
STEP_S = 0.1


def _atomic(path: Path, obj) -> None:
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    tmp.write_text(json.dumps(obj))
    os.replace(tmp, path)


def main(run_dir: str) -> int:
    rd = Path(run_dir)
    rd.mkdir(parents=True, exist_ok=True)
    session = f"{time.time():.6f}-{os.getpid()}"
    state_p = rd / "state.json"
    st = json.loads(state_p.read_text()) if state_p.exists() else {
        "updates": 0, "check": 0, "in_progress": None, "checks": [], "eval_games": {"gate": 0}}
    workers: list = []
    stop = {"now": False}
    signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__("now", True))

    def spawn():
        return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3600)"])

    def roles():
        _atomic(rd / "roles.json", {"node_worker": [w.pid for w in workers], "inference": [os.getpid()],
                                    "trainer": [os.getpid()], "gate_runner": [os.getpid()], "time": time.time()})

    def tend(phase):
        for i, w in enumerate(workers):
            if w.poll() is not None:
                workers[i] = spawn()
                roles()
        _atomic(rd / "heartbeat.json", {"pid": os.getpid(), "session": session, "time": time.time(), "phase": phase,
                                         "updates": st["updates"], "eval_done": st.get("eval_done", 0)})

    def persist():
        _atomic(state_p, st)
        _atomic(rd / "league.json", {"checks": st["checks"], "eval_games": st["eval_games"]})

    workers.extend(spawn() for _ in range(2))
    roles()
    try:
        while not stop["now"]:
            if st["in_progress"] is None:
                for _ in range(UPDATES_PER_CHECK - st.get("seg_done", 0)):
                    if stop["now"]:
                        return 0
                    time.sleep(STEP_S)
                    st["updates"] += 1
                    st["seg_done"] = st.get("seg_done", 0) + 1
                    tend("train")
                    if st["updates"] % 5 == 0:
                        persist()
                st["check"] += 1
                st["seg_done"] = 0
                st["in_progress"] = {"check": st["check"], "attempt": 0}
            ip = st["in_progress"]
            ip["attempt"] += 1
            st["eval_done"] = 0
            persist()
            lines = []
            for g in range(GAMES):
                if stop["now"]:
                    return 0
                time.sleep(STEP_S)
                lines.append({"check": ip["check"], "session": session, "attempt": ip["attempt"], "purpose": "gate",
                              "a": f"C{ip['check']}", "b": "I0", "game": g})
                with open(rd / "games.jsonl", "a") as fh:
                    fh.write(json.dumps(lines[-1]) + "\n")
                st["eval_done"] += 1
                tend("gate")
            st["checks"].append({"check": ip["check"], "session": session, "attempt": ip["attempt"],
                                 "vs_best": {"opponent": 0, "games": GAMES}, "vs_older": []})
            st["eval_games"]["gate"] += GAMES
            st["in_progress"] = None
            st["eval_done"] = 0
            persist()
        return 0
    finally:
        for w in workers:
            if w.poll() is None:
                w.kill()
                w.wait()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
