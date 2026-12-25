"""The whole switch (vespasian/ops/switch.py) rehearsed with the real training system, on scratch copies, on the CPU.

    python tools/switch/rehearsal.py --work DIR --old-addon FILE [--old-commit b08c1b7]

DIR must not exist. It gets `main`, a clone at the old commit with the calculator add-on given (built from that commit), and
`new`, a clone of this folder's HEAD with this folder's add-ons, whose calc/manifest.json is changed there, and only there, to
approve the new build in place of the old one. A tiny run (the real "phase5" trainer: real games, the real learner process) is
launched in `main` the way ops/launch.py does it, and then:

    train, a version check, stop | plan | to | start, train | kill -9 of the run: the supervisor restarts it, no override |
    stop | undo (training kept) | the old code goes on | `to` again, now with ppo5.FLAT_ADAM on in the new code | train |
    undo: plain Adam loads that state | train | `to` and `undo` at once: byte for byte the same folder

At every start the run compares, field by field, what it restored with what was live when the save was made (ops/resume.py:
weights, optimiser state, learning rate, update count, versions, gate history, opponent statistics, ...; the witness was
written by the code that saved, the comparison is made by the code that resumes), and the shuffle generator. Only the
configuration's hash may differ, and only where the code changed. Prints a line per claim; exit 1 at the first that fails.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import sysconfig
import time
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CALC = "calc/target/release/vespasian_calc.node"
ENCODER = "encoder/target/release/vespasian_encoder.node"
T0 = time.monotonic()


def claim(ok, text: str) -> None:
    print(f"[{time.monotonic() - T0:5.0f} s] {'ok  ' if ok else 'FAIL'} {text}", flush=True)
    if not ok:
        raise SystemExit(1)


def sh(*cmd, cwd=None, rc=0, env=None) -> str:
    p = subprocess.run([str(x) for x in cmd], cwd=cwd, env=env, capture_output=True, text=True, timeout=1200)
    if p.returncode != rc:
        raise SystemExit(f"{cmd}: exit {p.returncode}\n{p.stdout[-3000:]}\n{p.stderr[-3000:]}")
    return p.stdout


def git(root, *a) -> str:
    return sh("git", "-c", "user.email=r@r", "-c", "user.name=rehearsal", *a, cwd=root).strip()


def folder(root: Path, commit: str, calc: Path) -> None:
    git(ROOT, "clone", "-q", "--no-hardlinks", ROOT, root)
    git(root, "checkout", "-q", commit)
    venv.create(root / ".venv", with_pip=False, symlinks=True)              # leads to this Python's packages
    site = next((root / ".venv").glob("lib/python*/site-packages"))
    (site / "real.pth").write_text(sysconfig.get_paths()["purelib"] + "\n")
    sh("cp", "-Rp", (ROOT / "node_modules").resolve(), root / "node_modules")
    for src, rel in ((calc, CALC), (ROOT / ENCODER, ENCODER)):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, root / rel)


def python(root: Path, *args, rc=0) -> str:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONSAFEPATH")}
    return sh(root / ".venv/bin/python", *args, cwd=root, rc=rc, env=env)


LAUNCH = """
import sys
from pathlib import Path
from vespasian.ops import launch, run, runcfg
cfg = run.dev_config(7727, k_updates=3, gate_pairs=1, eval_pairs=1, rating_pairs=1, checkpoint_every_s=5, batch=192,
                     witness=True)
cfg["ppo"].update(target_kl=0.004)          # a tiny model's rate moves at once, so that a rate that went back would show
cfg.update(runcfg.live_builds(launch.ROOT))
sys.exit(launch._start(Path(sys.argv[1]), cfg))
"""


class Run:
    def __init__(self, work: Path):
        self.main, self.new = work / "main", work / "new"
        self.rd = self.main / "runs/v1"
        self.sup = None

    def read(self, name) -> dict:
        return json.loads((self.rd / name).read_text())

    def lines(self, name) -> list:
        p = self.rd / name
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def save(self) -> dict:
        found = sorted((self.rd / "rolling").glob("ckpt-*.json"))
        return json.loads(found[-1].read_text()) if found else {"seq": 0}

    def payload(self) -> dict:
        import torch
        return torch.load(self.rd / f"rolling/ckpt-{self.save()['seq']:08d}.pt", weights_only=True)

    def state(self) -> str:
        """Everything the newest save holds that training goes on from, as one hash per part."""
        from vespasian.ops.resume import tensor_sha256
        p = self.payload()
        return json.dumps({"seq": self.save()["seq"], "league": tensor_sha256(p["league"]),
                           **{k: tensor_sha256(v) for k, v in p["trainer"].items()}}, sort_keys=True)

    def wait(self, done, what: str, limit: float = 400) -> None:
        end = time.monotonic() + limit
        while not done():
            if time.monotonic() > end:
                raise SystemExit(f"waited {limit:.0f} s for {what}\n" + (self.rd / "supervisor.stderr.log").read_text()[-2000:])
            time.sleep(0.5)

    def train(self, saves: int = 2, checks: int = 0) -> None:
        seq, want = self.save()["seq"] + saves, len(self.read("league.json")["checks"]) + checks if checks else 0
        self.wait(lambda: self.save()["seq"] >= seq and (not checks or len(self.read("league.json")["checks"]) >= want),
                  f"{saves} saves and {checks} checks")

    def start(self) -> None:
        """The usual supervisor command from the project folder, asking each run for the comparison at its start."""
        self.sup = subprocess.Popen([self.main / ".venv/bin/python", "-m", "vespasian.ops.supervisor", "runs/v1", "--",
                                     "--witness"], cwd=self.main, start_new_session=True, stdout=subprocess.DEVNULL,
                                    stderr=open(self.rd / "supervisor.stderr.log", "a"))

    def resumed(self, what: str, before: str, changed: bool) -> None:
        n = len(self.lines("resumes.jsonl"))
        self.start()
        self.compare(n, what, changed)
        claim(True, f"{what}: goes on from save {json.loads(before)['seq']}")

    def compare(self, n: int, what: str, changed: bool) -> None:
        self.wait(lambda: len(self.lines("resumes.jsonl")) > n, "the resumed run's comparison")
        r = self.lines("resumes.jsonl")[-1]
        fields = [d["field"] for d in r["field_differences"]]
        claim(fields == (["config_hash"] if changed else []), f"{what}: weights, optimiser, rate, updates, versions and the "
              f"rest restored exactly (update {r['updates']}; differs: {fields or 'nothing'})")
        claim(r["shuffle_generator"]["equal"] is True, f"{what}: the shuffle state goes on")
        claim(r["learning_rate"]["restored"] != r["learning_rate"]["start"],
              f"{what}: the learning rate is the saved {r['learning_rate']['restored']:.3g}, not the starting "
              f"{r['learning_rate']['start']:.3g}")

    def stop(self) -> None:
        sh(self.main / "stop.sh")
        if self.sup is not None:
            self.sup.wait(timeout=30)
            self.sup = None

    def switch(self, *a) -> str:
        t = time.monotonic()
        out = python(self.new, "-m", "vespasian.ops.switch", *a)
        print("        | " + out.strip().replace("\n", "\n        | "), flush=True)
        print(f"        ({a[0]} took {time.monotonic() - t:.0f} s)", flush=True)
        return out

    def commit(self) -> str:
        return self.read("pin.json")["commit"]

    def reasons(self) -> list:
        return [s["reason"] for s in self.read("run-history.json")["segments"]]


def files(top: Path) -> dict:
    return {p.relative_to(top).as_posix(): os.readlink(p) if p.is_symlink() else hashlib.sha256(p.read_bytes()).hexdigest()
            for p in top.rglob("*") if (p.is_symlink() or p.is_file()) and "__pycache__" not in p.parts}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--old-addon", type=Path, required=True)
    ap.add_argument("--old-commit", default="b08c1b7")
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    from vespasian.calc.buildhash import build_hash

    work = a.work.resolve()
    work.mkdir(parents=True)
    r = Run(work)
    folder(r.main, a.old_commit, a.old_addon)
    folder(r.new, git(ROOT, "rev-parse", "HEAD"), ROOT / CALC)
    m = json.loads((r.new / "calc/manifest.json").read_text())
    old_build, new_build = build_hash(r.main), build_hash(r.new)
    m["build_hash"] = new_build
    m["focused_recheck"] = {**m.get("focused_recheck", {}), "previous_build": old_build}
    (r.new / "calc/manifest.json").write_text(json.dumps(m, indent=1) + "\n")
    git(r.new, "commit", "-qam", "rehearsal only: approve the new build", "--allow-empty")
    old, new = git(r.main, "rev-parse", "HEAD"), git(r.new, "rev-parse", "HEAD")
    claim(old_build != new_build, f"two folders: main at {old[:8]} (build {old_build[:8]}), new at {new[:8]} ({new_build[:8]})")
    try:
        print(python(r.main, "-c", LAUNCH, r.rd).strip(), flush=True)
        r.wait(lambda: (r.rd / "league.json").exists(), "the first save")
        r.train(saves=3, checks=1)
        r.stop()
        claim(r.commit() == old, f"launched and trained on the old code, stopped: save {r.save()['seq']}, "
                                 f"{r.payload()['trainer']['step']} updates, best V{r.read('league.json')['best']}")

        s, before = r.state(), files(r.rd)
        r.switch("plan", r.rd, "--commit", new)
        claim(files(r.rd) == before, "plan changed nothing")
        r.switch("to", r.rd, "--commit", new, "--reason", "rehearsal: the faster calculator")
        claim(r.commit() == new and r.state() == s, "the run is on the new code, with the same save")
        r.resumed("new code", s, True)
        r.train(checks=1)
        n = len(r.lines("resumes.jsonl"))
        crashes = sum(e["event"] == "crash" for e in r.lines("supervisor.jsonl"))
        os.kill(r.read("heartbeat.json")["pid"], signal.SIGKILL)
        r.compare(n, "after kill -9", False)
        ev = r.lines("supervisor.jsonl")
        claim(sum(e["event"] == "crash" for e in ev) == crashes + 1 and ev[-1]["event"] == "start" and len(r.reasons()) == 2,
              "the supervisor restarted it, without an override and without another segment")
        r.train()
        r.stop()

        s = r.state()
        out = r.switch("undo", r.rd)
        claim("Kept: all training" in out and r.commit() == old and r.state() == s and len(r.reasons()) == 3,
              "undo after new training: old code and stamp, the training kept, a third segment")
        r.resumed("old code on the new code's save", s, True)
        r.train(checks=1)
        r.stop()

        ppo5 = r.new / "vespasian/train/ppo5.py"
        text = ppo5.read_text()
        claim(text.count("\nFLAT_ADAM = False\n") == 1, "ppo5.FLAT_ADAM found")
        ppo5.write_text(text.replace("\nFLAT_ADAM = False\n", "\nFLAT_ADAM = True\n"))
        git(r.new, "commit", "-qam", "rehearsal only: FLAT_ADAM on")
        flat = git(r.new, "rev-parse", "HEAD")
        s = r.state()
        r.switch("to", r.rd, "--commit", flat, "--reason", "rehearsal: again, with the flat Adam")
        claim(r.commit() == flat and r.state() == s and len(r.reasons()) == 4, "`to` after an undo, now with FLAT_ADAM on")
        r.resumed("flat Adam on plain Adam's state", s, True)
        r.train()
        r.stop()
        s = r.state()
        r.switch("undo", r.rd)
        claim(r.commit() == old and r.state() == s and len(r.reasons()) == 5, "undone again")
        r.resumed("plain Adam on the flat Adam's state", s, True)
        r.train(checks=1)
        r.stop()

        before = files(r.rd)
        r.switch("to", r.rd, "--commit", flat, "--reason", "rehearsal: there and back")
        r.switch("undo", r.rd)
        claim(files(r.rd) == before, "`to` and `undo` with nothing in between: the very same folder, byte for byte")
        print(sh(r.main / "start.sh", "runs/v1").strip())
        r.train()
        r.stop()
        lg = r.read("league.json")
        steps = [x["step"] for x in r.lines("metrics/losses.jsonl")]
        claim(set(steps) == set(range(1, max(steps) + 1)), f"started with ./start.sh; no update is missing from 1 to {max(steps)}, "
              f"{len(lg['checks'])} checks, versions {[v['version'] for v in lg['records']]}")
        print("history:", *r.reasons(), sep="\n  ")
    finally:
        for line in subprocess.run(["ps", "-axww", "-o", "pid=", "-o", "command="], capture_output=True,
                                   text=True).stdout.splitlines():
            if f"{work}/main/runs/v1" in line and "vespasian" in line and str(os.getpid()) not in line.split()[:1]:
                os.kill(int(line.split()[0]), signal.SIGKILL)
    print(f"all claims hold ({(time.monotonic() - T0) / 60:.0f} min)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
