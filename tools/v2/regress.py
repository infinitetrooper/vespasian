"""The work behind tools/v2/regress.sh (see there for the options).

Each test file is one part: its own process, its own log, its own time limit (PART_TIMEOUT_S, or the one LONG names for it).
Parts run JOBS at a time, those in LONG first, so that nothing waits for them at the end;
the files in SERIAL run one at a time after them, because they use ports, start and stop other processes, or measure
time. A part that runs out of time or dies counts as a failure of its own: `<file> [part timed out]` (with the test that
was running) or `<file> [part exited N]`, never as a pass.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASELINE = ROOT / "docs" / "verification" / "v2" / "baseline-failing.txt"
PART_TIMEOUT_S = 570
LONG = {
    # 46 real switches of a planted run, each ended and gone on with: 18 minutes alone on the cloud machine, one test 340 s
    "tests/phase9/test_switch.py": 3600,
}
PY_TESTS = ("tests", "showdown-live/tests")
JS_TESTS = ("engine/test", "showdown-live/tests")
SERIAL = frozenset({
    # ports, or a server or browser stand-in
    "engine/test/readback.test.js", "showdown-live/tests/bot_client.test.js", "showdown-live/tests/bot_standin.test.js",
    "showdown-live/tests/long_session.test.js", "showdown-live/tests/main.test.js",
    "showdown-live/tests/release_ladder.test.js", "showdown-live/tests/test_brain8.py",
    "showdown-live/tests/test_connection.py", "showdown-live/tests/test_ladder10.py", "showdown-live/tests/test_live8.py",
    "showdown-live/tests/test_model_file.py", "showdown-live/tests/test_pin_live.py",
    "showdown-live/tests/test_safety8.py", "showdown-live/tests/test_session8.py", "showdown-live/tests/test_standin8.py",
    "showdown-live/tests/v2_bot_profile.test.js",
    # start, watch and stop processes
    "tests/phase3/test_clean_run.py", "tests/phase3/test_hunt.py", "tests/phase7/test_ckpt.py",
    "tests/phase7/test_integration7.py", "tests/phase7/test_killmatrix.py", "tests/phase7/test_launchd.py",
    "tests/phase7/test_procs.py", "tests/phase7/test_resume.py", "tests/phase7/test_run7.py",
    "tests/phase7/test_supervisor.py", "tests/phase9/test_run_hooks9.py", "tests/phase9/test_soakrun.py",
    # measure time
    "tests/phase1/test_bridge.py", "tests/phase1/test_throughput.py", "tests/phase5/test_chooser_trial5.py",
    "tests/phase5/test_onepass5.py", "tests/phase6/test_teamsupply.py", "tests/phase6/test_trainer5.py",
    "tests/phase9/test_extension9.py", "engine/test/calc_speedwork.test.js",
})


def all_parts() -> list[str]:
    py = [p.relative_to(ROOT).as_posix() for d in PY_TESTS for p in (ROOT / d).rglob("test_*.py")]
    js = [p.relative_to(ROOT).as_posix() for d in JS_TESTS for p in (ROOT / d).glob("*.test.js")]
    return sorted(py) + sorted(js)


def parts_of(paths: list[str]) -> list[str]:
    """The parts the given paths name; a path that names no test is an error, not an empty pass."""
    every = all_parts()
    if not paths:
        return every
    out: list[str] = []
    for raw in paths:
        name, _, test = raw.partition("::")
        p = Path(name)
        p = (p if p.is_absolute() else ROOT / p).resolve()
        if not p.is_relative_to(ROOT):
            raise SystemExit(f"regress: {raw} is not in {ROOT}")
        rel = p.relative_to(ROOT).as_posix()
        got = [rel + "::" + test] if test and rel in every else [
            x for x in every if x == rel or rel == "." or x.startswith(rel + "/")]
        if not got:
            raise SystemExit(f"regress: no tests at {raw}")
        out += [x for x in got if x not in out]
    return out


def limit_of(part: str) -> int:
    return LONG.get(part.partition("::")[0], PART_TIMEOUT_S)


def run_part(part: str, out: Path) -> dict:
    """{"part", "seconds", "failed": {name: why}, "passed", "skipped"}"""
    stem = part.replace("/", "__").replace("::", "--")[:180]
    events, log = out / f"{stem}.jsonl", out / f"{stem}.log"
    events.write_text("")
    env = {**os.environ, "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "PYTHONDONTWRITEBYTECODE": "1",
           "VESPASIAN_PYTHON": sys.executable, "VESPASIAN_REGRESS_OUT": str(events)}
    node = part.endswith(".js")
    if node:
        argv = ["node", "--test", f"--test-reporter={ROOT / 'tools/v2/regress_node.mjs'}",
                f"--test-reporter-destination={events}", "--test-reporter=spec", "--test-reporter-destination=stdout", part]
    else:
        env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "tools" / "v2")] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
        argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "regress_plugin", part]
    t0 = time.monotonic()
    timed_out = False
    with open(log, "wb") as f:
        p = subprocess.Popen(argv, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                             start_new_session=True)
        try:
            code = p.wait(limit_of(part))
        except subprocess.TimeoutExpired:
            timed_out = True
            os.killpg(p.pid, signal.SIGKILL)   # this part's own process group, started just above
            code = p.wait()
    return {"part": part, "seconds": round(time.monotonic() - t0, 1),
            **judge(part, events.read_text(encoding="utf-8"), code, timed_out)}


def judge(part: str, text: str, code: int, timed_out: bool) -> dict:
    """The part's result from its events and exit code. Every way to end badly gives at least one failure."""
    file = part.partition("::")[0]
    failed: dict[str, str] = {}
    seen = {"passed": 0, "skipped": 0}
    running = None
    for line in text.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue   # the last line of a stopped part may be cut
        if "start" in e:
            running = e["start"]
            continue
        if "collect" in e:
            failed[f"{file} [does not load]"] = e["why"]
            continue
        running = None
        name = f"{file} > {e['id']}" if file.endswith(".js") else e["id"]
        if e["outcome"] in ("failed", "error"):
            failed[name] = e["why"]
        else:
            seen[e["outcome"]] += 1
    if timed_out:
        failed[f"{file} [part timed out]"] = f"no end after {limit_of(part)} s; running: {running}"
    elif code != 0 and not failed and not (code == 5 and seen["skipped"]):   # 5: pytest ran nothing (all skipped)
        failed[f"{file} [part exited {code}]"] = f"exit code {code} with no failing test; running: {running}"
    elif code == 0 and not (seen["passed"] or seen["skipped"]):
        failed[f"{file} [no tests ran]"] = "exit code 0 but no test was reported"
    return {"failed": failed, **seen}


def one_line(name: str) -> str:
    return name.replace("\\", "\\\\").replace("\n", "\\n")


def read_baseline(path: Path = BASELINE) -> set[str]:
    if not path.exists():
        return set()
    return {ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")}


def run_all(parts: list[str], out: Path, jobs: int) -> list[dict]:
    results: list[dict] = []
    lock = threading.Lock()

    def drain(queue: list[str], total: int) -> None:
        while True:
            with lock:
                if not queue:
                    return
                part = queue.pop(0)
            r = run_part(part, out)
            with lock:
                results.append(r)
                print(f"[{len(results)}/{total}] {part}: {r['passed']} passed, {r['skipped']} skipped, "
                      f"{len(r['failed'])} failed, {r['seconds']} s", flush=True)

    both = [p for p in parts if p.partition("::")[0] not in SERIAL], [p for p in parts if p.partition("::")[0] in SERIAL]
    for queue, n in zip(both, (jobs, 1)):
        queue.sort(key=lambda p: -limit_of(p))          # stable: the rest keep their order
        threads = [threading.Thread(target=drain, args=(queue, len(parts))) for _ in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    return results


def usual_signals() -> None:
    """Started with `nohup ... &`, this process ignores SIGHUP and SIGINT, and every program it starts would too. A signal that
    is caught here, to no effect, has its default again in them."""
    for s in (signal.SIGHUP, signal.SIGINT):
        if signal.getsignal(s) == signal.SIG_IGN:
            signal.signal(s, lambda *_: None)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tools/v2/regress.sh")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--retry", action="store_true")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--write-baseline", type=Path)
    ap.add_argument("paths", nargs="*")
    a = ap.parse_args(argv)
    if a.jobs < 1:
        ap.error("--jobs must be at least 1")
    usual_signals()
    parts = parts_of(a.paths)
    out = a.out.resolve() if a.out else Path(tempfile.mkdtemp(prefix="vespasian-regress-"))
    out.mkdir(parents=True, exist_ok=True)
    print(f"regress: {len(parts)} parts of {ROOT}, {a.jobs} at a time, logs in {out}", flush=True)
    t0 = time.monotonic()
    results = run_all(parts, out, a.jobs)
    failed = {one_line(k): v for r in results for k, v in r["failed"].items()}
    baseline = read_baseline()
    new = sorted(set(failed) - baseline)
    flaky: list[str] = []
    if a.retry and new:
        (out / "retry").mkdir(exist_ok=True)
        again: set[str] = set()
        for part in [r["part"] for r in results if {one_line(k) for k in r["failed"]} & set(new)]:
            print(f"again, alone: {part}", flush=True)
            again |= {one_line(k) for k in run_part(part, out / "retry")["failed"]}
        flaky = [n for n in new if n not in again]
        new = sorted(again - baseline)
    seconds = round(time.monotonic() - t0, 1)
    ran = {r["part"].partition("::")[0] for r in results if "::" not in r["part"]}
    gone = sorted(b for b in baseline - set(failed) if b.split(" > ")[0].split("::")[0].split(" [")[0] in ran)
    (out / "result.json").write_text(json.dumps({"root": str(ROOT), "seconds": seconds, "new": new, "flaky": flaky,
                                                 "baseline_now_passing": gone, "failed": failed, "parts": results}, indent=1))
    if a.write_baseline:
        a.write_baseline.write_text("".join(f"{n}\n" for n in sorted(failed)), encoding="utf-8")
    for title, names in (("in the baseline but not failing now (fine)", gone), ("FLAKY: failed, then passed alone", flaky),
                         ("NEW FAILURES", new)):
        if names:
            print(f"\n{title}: {len(names)}")
            for n in names:
                print(f"  {n}")
                if n in failed and names is not gone:
                    print("      " + (failed[n].splitlines() or [""])[0][:200])
    print(f"\nregress: {sum(r['passed'] for r in results)} passed, {sum(r['skipped'] for r in results)} skipped, "
          f"{len(failed)} failed ({len(set(failed) & baseline)} in the baseline list, {len(new)} new, {len(flaky)} flaky) "
          f"in {seconds} s; {out / 'result.json'}")
    return 1 if new else 0


if __name__ == "__main__":
    sys.exit(main())
