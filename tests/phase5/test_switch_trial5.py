"""The switch trial (vespasian/bench/switch_trial.py, loop_arm.py): what it calls faster, that it goes on after a stop, what it
refuses, that its copy of V1 names V1 nowhere, and that V1's folder stays as it was. No test here measures speed; the whole
trial on real code is `--smoke`, by hand.
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import torch

from vespasian.bench import learner_trial, loop_arm
from vespasian.bench import switch_trial as T
from vespasian.ops import ckpt, pin

BAD0 = dict.fromkeys(loop_arm.BAD, 0)


def arm(rate, complete=True, **bad):
    return {"complete": complete, "decisions_per_s": rate, "bad": {**BAD0, **bad}, "error": None}


# ------------------------------------------------------------------------------------------------ the verdict
@pytest.mark.parametrize("new, old1, old2, word", [
    (130, 100, 100, "FASTER"),
    (104, 100, 100, "FASTER"),
    (103, 100, 100, "UNCLEAR"),              # exactly 3% is not more than 3%
    (102, 100, 100, "UNCLEAR"),
    (100, 100, 100, "NOT FASTER"),
    (90, 100, 100, "NOT FASTER"),
    (112, 110, 90, "UNCLEAR"),               # above both, +12%, but the old arms differ by 20%
    (125, 110, 90, "FASTER"),
    (105, 110, 90, "UNCLEAR"),               # between the two old arms
    (90, 110, 90, "NOT FASTER"),             # at the slower old arm
    (130, 100, 0, "UNCLEAR"),                # an arm without a rate says nothing
])
def test_the_verdict_rule(new, old1, old2, word):
    assert T.verdict(arm(new), arm(old1), arm(old2))["word"] == word
    assert T.verdict(arm(new), arm(old2), arm(old1))["word"] == word


def test_an_unfinished_arm_or_one_that_went_wrong_is_never_faster():
    for rows in ((arm(200, False), arm(100), arm(100)), (arm(200), arm(100, False), arm(100)), (arm(200), arm(100), arm(100, False))):
        assert T.verdict(*rows)["word"] == "UNCLEAR"
    for k in loop_arm.BAD:
        r = T.verdict(arm(200, **{k: 1}), arm(100), arm(100))
        assert r["word"] == "UNCLEAR" and k in r["why"]
        assert T.verdict(arm(200, **{k: 1}), arm(100, **{k: 1}), arm(100))["word"] == "FASTER"      # no worse than the old
        assert T.verdict(arm(50, **{k: 1}), arm(100), arm(100))["word"] == "NOT FASTER"


@pytest.mark.parametrize("flat, alone, word", [
    (110, "faster", "FASTER"), (110, "slower", "NOT FASTER"), (110, "no difference shown", "UNCLEAR"), (110, "nothing", "UNCLEAR"),
    (110, "something went wrong", "UNCLEAR"), (102, "faster", "UNCLEAR"), (100, "faster", "NOT FASTER"), (95, "faster", "NOT FASTER")])
def test_flat_adam_is_read_against_the_new_code_and_the_learner_alone(flat, alone, word):
    assert T.flat_verdict(arm(flat), arm(100), arm(80), arm(80), alone)["word"] == word


def test_flat_adam_must_beat_the_old_arms_spread_too():
    assert T.flat_verdict(arm(110), arm(100), arm(90), arm(70), "faster")["word"] == "UNCLEAR"
    assert T.flat_verdict(arm(110), arm(100), arm(90, False), arm(90), "faster")["word"] == "UNCLEAR"


@pytest.mark.parametrize("flat, skipped, word", [(20.0, 0, "faster"), (30.0, 0, "no difference shown"), (40.0, 0, "slower"),
                                                 (20.0, 1, "something went wrong")])
def test_learner_trials_own_words_are_understood(flat, skipped, word):
    a = lambda n, s, k=0: {"arm": n, "update_s": [s, s + .01, s + .02], "skipped": k, "fallbacks": {}, "weights_from_first_arm": 0.}   # noqa: E731
    s = {"smoke": False, "complete": True, "error": None, "device": "cpu",
         "arms": [a("today", 30.), a("default", 30.), a("default+flat_adam", flat, skipped), a("today again", 30.1)]}
    assert T.alone_word(learner_trial._says(s)) == word
    assert T.alone_word([]) == "nothing"


# ------------------------------------------------------------------------------------------------ one arm
def test_an_arm_imports_only_the_standard_library_before_it_knows_its_tree():
    tree = ast.parse(Path(loop_arm.__file__).read_text())
    names = {n.name.split(".")[0] for x in tree.body if isinstance(x, ast.Import) for n in x.names}
    names |= {x.module.split(".")[0] for x in tree.body if isinstance(x, ast.ImportFrom)}
    assert names <= set(sys.stdlib_module_names)


def test_an_arm_refuses_another_trees_code(tmp_path):
    p = subprocess.run([sys.executable, "-P", loop_arm.__file__, "--tree", str(tmp_path), "--config", "x", "--out", str(tmp_path / "o"),
                        "--weights", "x", "--warmup-s", "1", "--minutes", "1"], env=pin.environment(T.ROOT), capture_output=True, text=True)
    assert p.returncode != 0 and "not from" in p.stderr and not (tmp_path / "o").exists()


def test_the_warm_up_is_not_counted():
    e = loop_arm.edges(300, 1080, 60)
    assert len(e) == 5 + 18 and e[4] == (300, False) and e[5] == (360, True) and e[-1] == (1380, True)
    assert loop_arm.edges(0, 30, 60) == [(30, True)]
    row = lambda c, d, *at: {"counted": c, "seconds": 60.0, "decisions": d, "updates": 2, "games": 1, "update_s": [20.0, 22.0], "updates_at": at,
                        "thermal": "fair" if c else "critical", **BAD0}                                 # noqa: E731
    s = loop_arm.summarise([row(False, 9, 10., 40.), row(True, 6000, 80., 105.), row(True, 12000, 140., 170.)], True)
    assert s["decisions_per_s"] == 150 and s["first_half_per_s"] == 100 and s["second_half_per_s"] == 200
    assert s["seconds_per_update"] == 30 and s["learner_s_per_update"] == 21 and s["thermal_worst"] == "fair"
    assert loop_arm.summarise([], False, "x") == {"complete": False, "error": "x", "rows": 0}


# ------------------------------------------------------------------------------------------------ steps
def test_a_rerun_goes_on_after_the_last_finished_step(tmp_path):
    out, did = tmp_path / "t", []

    def step(name, fail=None):
        def f(d):
            assert list(d.iterdir()) == []                      # always a fresh folder
            did.append(name)
            (d / "x").write_text(name)
            if fail:
                raise fail
            return {"n": len(did)}
        return f
    s = T.Steps(out, {"a": 1})
    assert s.run("one", step("one")) == {"n": 1}
    with pytest.raises(T.Failed):
        s.run("two", step("two", T.Failed("broken\nmore")))
    s = T.Steps(out, {"a": 1})
    assert s.d["steps"]["two"]["status"] == "failed" and s.d["steps"]["two"]["why"] == "broken\nmore" and s.result("two") == {}
    assert s.run("one", step("one")) == {"n": 1} and did == ["one", "two"]
    with pytest.raises(KeyboardInterrupt):
        s.run("two", step("two", KeyboardInterrupt()))
    s = T.Steps(out, {"a": 1})
    assert s.d["steps"]["two"]["status"] == "interrupted"
    assert s.run("two", step("two")) == {"n": 4}
    assert sorted(p.name for p in out.iterdir()) == ["one", "steps.json", "two", "two.unfinished-1", "two.unfinished-2"]


def test_a_step_cut_off_without_a_word_is_done_again(tmp_path):
    s = T.Steps(tmp_path / "t", {})
    s.d["steps"]["one"] = {"status": "running", "started": 0}
    s._save()
    (tmp_path / "t/one").mkdir()
    assert T.Steps(tmp_path / "t", {}).run("one", lambda d: {"ok": 1}) == {"ok": 1}


def test_another_trials_folder_is_refused(tmp_path):
    T.Steps(tmp_path / "t", {"commit": "a", "short": False})
    with pytest.raises(T.Refused, match="commit"):
        T.Steps(tmp_path / "t", {"commit": "b", "short": False})
    (tmp_path / "u").mkdir()
    (tmp_path / "u/letter.txt").write_text("mine")
    with pytest.raises(T.Refused, match="something else"):
        T.Steps(tmp_path / "u", {})
    assert [p.name for p in (tmp_path / "u").iterdir()] == ["letter.txt"]


# ------------------------------------------------------------------------------------------------ running a command
def _here() -> Path:
    return T.ROOT


def test_a_command_that_fails_stops_the_trial_with_its_last_lines(tmp_path):
    run = T.Runner(lambda: None)
    assert run([sys.executable, "-c", "print('fine')"], tmp_path / "a", tree=_here()) == "fine\n"
    with pytest.raises(T.Failed, match="exit 3(.|\n)*the reason"):
        run([sys.executable, "-c", "import sys; print('the reason'); sys.exit(3)"], tmp_path / "b", tree=_here())
    with pytest.raises(T.Failed, match="not finished"):
        run([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path / "c", tree=_here(), cap_s=0.6)


def test_a_run_that_starts_meanwhile_ends_the_command_and_all_it_started(tmp_path):
    code = ("import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            "print(p.pid, flush=True); time.sleep(60)")

    def watch():
        if (tmp_path / "log").read_text():
            raise T.Failed("stopped: V1 started")
    with pytest.raises(T.Failed, match="V1 started"):
        T.Runner(watch, every=0.1)([sys.executable, "-c", code], tmp_path / "log", tree=_here())
    child = int((tmp_path / "log").read_text())
    for _ in range(50):
        st = subprocess.run(["ps", "-o", "stat=", "-p", str(child)], capture_output=True, text=True).stdout.strip()
        if not st or st.startswith("Z"):
            return
        time.sleep(0.1)
    raise AssertionError("what the command had started still runs")


# ------------------------------------------------------------------------------------------------ V1, planted
def _side(rolling: Path, seq: int, payload: dict) -> None:
    p = rolling / f"ckpt-{seq:08d}.pt"
    torch.save(payload, p)
    p.with_suffix(".json").write_text(json.dumps({"format": ckpt.FORMAT, "seq": seq, "sha256": ckpt.sha256_file(p),
                                                  "bytes": p.stat().st_size, "time": 1.0, "run_time_s": 2.0, "config_hash": "h"}))


@pytest.fixture
def v1(tmp_path):
    """A main folder with a pinned run whose files name it in every way they do."""
    main = (tmp_path / "vespasian").resolve()
    run = main / "runs/final"
    for d in ("rolling", "versions", "trainer", "metrics", f"{pin.CODE}/.venv/bin", f"{pin.CODE}/node_modules", f"{pin.CODE}/vespasian"):
        (run / d).mkdir(parents=True)
    (run / pin.CODE / ".venv/bin/python").symlink_to(sys.executable)
    (run / pin.CODE / "vespasian/x.py").write_text("x = 1\n")
    for v in (0, 2, 9, 10, 11, 12):
        torch.save({"weights": torch.zeros(2)}, run / f"versions/V{v}.pt")
        (run / f"versions/V{v}.pt.optim.pt").write_bytes(b"o")
    paths = {v: str(run / f"versions/V{v}.pt") for v in (0, 12)}
    league = {"records": [{"version": 0, "path": paths[0]}], "home": str(main), "note": f"{main}-speed is another folder"}
    payload = {"format": "x", "config_hash": "h", "league": league,
               "trainer": {"weights": {"w": torch.arange(3.)}, "optimizer": {"state": {0: {"step": torch.tensor(4.)}}, "param_groups": [{"lr": 1e-4}]},
                           "state": {"paths": {str(k): v for k, v in paths.items()}, "lr": 1e-4}}}
    for seq in (7, 8):
        _side(run / "rolling", seq, payload)
    (run / "league.json").write_text(json.dumps(league))
    (run / "supervisor.stderr.log").write_text(f"File \"{run}/code/x.py\"\n")
    (run / "metrics/a.jsonl").write_text(json.dumps({"at": str(run)}) + "\n")
    for rel in ("heartbeat.json", "trainer/ring.json"):
        (run / rel).write_text("{}")
    pin._write_record(run, {"format": pin.FORMAT, "commit": "c" * 40, "project_root": str(main), "created": 1.0,
                            "tree_sha256": pin._tree_sha256(run / pin.CODE), "earlier": []})
    return main, run


def test_the_copy_names_v1_nowhere_and_its_saves_are_valid(v1, tmp_path):
    main, run = v1
    before = T.listing(run)
    project = tmp_path / "vespasian-speed-trial/copies/project"             # begins with the main folder's own name
    new = T.copy_run(run, main, project)
    assert new == project / "runs/final" and T.paths_left(new, main) == []
    assert T.differences(before, T.listing(run)) == []
    valid = ckpt.RollingStore(new / "rolling").valid()
    assert [x["seq"] for x in valid] == [8, 7]
    p = torch.load(valid[0]["path"], weights_only=True)
    assert p["trainer"]["state"]["paths"]["12"] == str(new / "versions/V12.pt") and p["league"]["home"] == str(project)
    assert p["league"]["note"] == f"{main}-speed is another folder"         # another folder's name is not touched
    assert torch.equal(p["trainer"]["weights"]["w"], torch.arange(3.)) and p["trainer"]["optimizer"]["param_groups"] == [{"lr": 1e-4}]
    assert json.loads((new / "league.json").read_text())["records"][0]["path"] == str(new / "versions/V0.pt")
    assert pin.record(new)["project_root"] == str(project) and not pin.changed(new)
    assert not (new / "heartbeat.json").exists() and not (new / "trainer/ring.json").exists()
    assert [x.name for x in T.version_files(new)] == ["V12.pt", "V11.pt", "V10.pt", "V9.pt", "V2.pt", "V0.pt"]
    # a copy of the copy, as the rehearsal makes it
    again = T.copy_run(new, project, tmp_path / "rehearsal/project")
    assert T.paths_left(again, project) == [] and T.paths_left(again, main) == []


def test_a_path_the_copy_cannot_move_stops_it(v1, tmp_path):
    main, run = v1
    torch.save({"where": f"{run}/x"}, run / "trainer/odd.pt")
    with pytest.raises(T.Failed, match="trainer/odd.pt"):
        T.copy_run(run, main, tmp_path / "p")


def test_changed_pinned_code_stops_it(v1, tmp_path):
    main, run = v1
    (run / pin.CODE / "vespasian/x.py").write_text("x = 2\n")
    with pytest.raises(T.Failed, match="pinned code"):
        T.copy_run(run, main, tmp_path / "p")


def test_every_change_in_v1s_folder_is_seen(v1):
    _, run = v1
    a = T.listing(run)
    (run / "league.json").touch()
    (run / "new").mkdir()
    (run / "versions/V0.pt").unlink()
    st = (run / "metrics/a.jsonl").stat()
    (run / "metrics/a.jsonl").write_bytes(b"x" * st.st_size)
    os.utime(run / "metrics/a.jsonl", ns=(st.st_atime_ns, st.st_mtime_ns))          # same size and time, other contents
    assert T.differences(a, T.listing(run)) == ["league.json", "metrics/a.jsonl", "new/", "versions/V0.pt"]


# ------------------------------------------------------------------------------------------------ refusals
def _git(root, *a):
    return subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def second(v1, tmp_path, monkeypatch):
    """A clean second folder at a commit, whose add-ons "load"."""
    root = (tmp_path / "vespasian-speed").resolve()
    for d in (".venv", "node_modules", "calc/target/release", "encoder/target/release", "engine/src/calc", "engine/src/encoder4"):
        (root / d).mkdir(parents=True)
    for rel in pin.ADDONS:
        (root / rel).write_text("")
    (root / ".gitignore").write_text(".venv\nnode_modules\ntarget\n")
    (root / "engine/src/calc/binding.js").write_text("exports.load = o => { if (o.mode === 'production') throw new Error('not approved'); };")
    (root / "engine/src/encoder4/index.js").write_text("exports.load = () => 1;")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "one")
    monkeypatch.setattr(T, "ROOT", root)
    monkeypatch.setattr(T, "live", lambda main, out, smoke=False: [])
    return root


def _call(v1, *more, commit="HEAD"):
    return T.main(["--commit", commit, "--main", str(v1[0]), "--smoke", "--not-approved", *map(str, more)])


def test_it_refuses_before_it_writes_anything(v1, second, tmp_path, monkeypatch, capsys):
    main, run = v1
    before = T.listing(main)

    def refused(text, *more, **k):
        assert _call(v1, *more, **k) == 2
        assert text in capsys.readouterr().err
        assert T.differences(before, T.listing(main)) == [] and not (tmp_path / "vespasian-speed-trial").exists()
    for out in (main / "x", run / "x", run, main, main.parent, second / "x"):
        refused("lie in each other", "--out", out)
    other = tmp_path / "other-run"
    other.mkdir()
    (other / "league.json").write_text("{}")
    refused("run's folder", "--out", other / "x")
    first = _git(second, "rev-parse", "HEAD")
    (second / "new.txt").write_text("x")
    refused("changed or new file")
    _git(second, "add", "-A")
    _git(second, "commit", "-qm", "two")
    refused("not at", commit=first)
    refused("rev-parse", commit="f" * 40)
    with monkeypatch.context() as m:
        m.setattr(T, "live", lambda main, out, smoke=False: ["process 5: python -m vespasian.ops.run runs/final"])
        refused("process 5")
    (second / pin.ADDONS[0]).rename(second / "calc/target/away")
    refused("mac-prepare")
    (second / "calc/target/away").rename(second / pin.ADDONS[0])
    assert T.main(["--commit", "HEAD", "--main", str(main), "--smoke"]) == 2
    assert "production" in capsys.readouterr().err
    assert T.main(["--commit", "HEAD", "--main", str(tmp_path / "nowhere"), "--smoke", "--not-approved"]) == 2


def test_v1s_processes_are_seen_and_the_trials_own_are_not(monkeypatch, tmp_path):
    main, out = tmp_path / "vespasian", tmp_path / "vespasian-speed-trial"
    monkeypatch.setattr(T.chooser_trial, "ROOT", tmp_path / "none")
    run = f"{main}/runs/final/code/.venv/bin/python -P -m vespasian.ops.run {main}/runs/final"
    own = f"{out}/rehearsal/project/runs/final/code/.venv/bin/python -P -m vespasian.ops.run {out}/rehearsal/project/runs/final"
    other = "/x/.venv/bin/python -m vespasian.verify phase-3"
    for smoke, want in ((False, 2), (True, 1)):
        monkeypatch.setattr(T.chooser_trial, "_processes", lambda: [(os.getpid(), 1, "me"), (91, 1, run), (92, 1, own), (93, 1, other)])
        found = T.live(main, out, smoke)
        assert len(found) == want and "91" in found[0]


# ------------------------------------------------------------------------------------------------ all of it, with made-up steps
def test_a_trial_stops_goes_on_and_leaves_v1_alone(v1, second, tmp_path, monkeypatch, capsys):
    main, run = v1
    before, did, broken = T.listing(main), [], [True]
    rates = iter((100, 130, 100))

    def gpu(self, d):
        did.append("tests")
        if broken[0]:
            raise T.Failed("a test failed\nits log")
        return {"said": "9 passed", "skipped": []}

    def one_arm(self, d, tree, switches):
        did.append(tree.name)
        assert switches is None
        return {**loop_arm.summarise([{"counted": True, "seconds": 1.0, "decisions": next(rates), "updates": 1, "games": 1, "update_s": [1.0], "updates_at": [],
                                       "thermal": "fair", **BAD0}], True)}
    monkeypatch.setattr(T.Trial, "gpu_tests", gpu)
    monkeypatch.setattr(T.Trial, "arm", one_arm)
    monkeypatch.setattr(T.Trial, "save", lambda self, d: {"seq": 8, "device": "mps", "updates_before": 5, "updates_after": 8, "learning_rate": 1e-4})
    out = tmp_path / "vespasian-speed-trial"
    assert _call(v1, "--short") == 1
    page = (out / "REPORT.md").read_text()
    assert "It stopped before its end: a test failed" in page and "No verdict yet" in page and "its log" not in page
    broken[0] = False
    assert _call(v1, "--short") == 0
    assert did == ["tests", "tests", "old-code", "vespasian-speed", "old-code"]
    page = (out / "REPORT.md").read_text()
    assert "**FASTER.**" in page and "30.0% more decisions" in page and "unchanged" in page and "smoke run" in page and "flat_adam" not in page
    assert _call(v1, "--short") == 0 and len(did) == 5                       # all done: only the page again
    assert _call(v1) == 2 and "other settings" in capsys.readouterr().err
    assert T.differences(before, T.listing(main)) == []


def test_a_change_in_v1s_folder_is_told_first(v1, second, monkeypatch, capsys, tmp_path):
    _, run = v1
    monkeypatch.setattr(T.Trial, "plan", lambda self: [("one", 1, lambda d: (run / "league.json").write_text("{}") and {})])
    assert _call(v1) == 1
    assert "V1's folder changed" in (tmp_path / "vespasian-speed-trial/REPORT.md").read_text() and "league.json" in capsys.readouterr().err
