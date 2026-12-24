"""The switch trial (vespasian/bench/switch_trial.py, loop_arm.py): what it calls faster, that it goes on after a stop, what it
refuses, that its copy of V1 names V1 nowhere, and that V1's folder stays as it was. No test here measures speed; the whole
trial on real code is `--smoke`, by hand.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shlex
import signal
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
    (111, 100, 100, "FASTER"),
    (110, 100, 100, "UNCLEAR"),              # exactly 10% is not over 10%
    (104, 100, 100, "UNCLEAR"),              # was FASTER until 2026-12-24; noise alone gives 4%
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


@pytest.mark.parametrize("new, old1, old2, said, not_said", [
    (104, 100, 100, ["not over 10%"], ["both old runs", "differ from"]),
    (112, 110, 90, ["not more than the two old runs differ"], ["over 10%", "above both"]),
    (105, 110, 90, ["not above both old runs", "not over 10%", "not more than the two old runs differ"], []),
])
def test_unclear_says_which_condition_failed(new, old1, old2, said, not_said):
    why = T.verdict(arm(new), arm(old1), arm(old2))["why"]
    assert all(x in why for x in said) and not any(x in why for x in not_said), why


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
    (110, "something went wrong", "UNCLEAR"), (106, "faster", "FASTER"), (105, "faster", "UNCLEAR"), (102, "faster", "UNCLEAR"), (100, "faster", "NOT FASTER"), (95, "faster", "NOT FASTER")])
def test_flat_adam_is_read_against_the_new_code_and_the_learner_alone(flat, alone, word):
    assert T.flat_verdict(arm(flat), arm(100), arm(80), arm(80), alone)["word"] == word


def test_flat_adam_must_beat_the_old_arms_spread_too():
    r = T.flat_verdict(arm(110), arm(100), arm(90), arm(70), "faster")
    assert r["word"] == "UNCLEAR" and "two old runs differ" in r["why"] and "5%" not in r["why"]
    assert "not over 5%" in T.flat_verdict(arm(103), arm(100), arm(90), arm(90), "faster")["why"]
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


def _gone(pid: int) -> bool:
    for _ in range(50):
        st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        if not st or st.startswith("Z"):
            return True
        time.sleep(0.1)
    return False


# a process that starts a stand-in game worker in a session of its own, prints its pid, and goes on
WORKER = ("import subprocess, sys, time; p = subprocess.Popen(['node %s/engine/src/worker.js', '60'], executable='/bin/sleep', "
          "start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); print(p.pid, flush=True); time.sleep(%s)")


def _seen(found, pid) -> list:
    return [x for x in found if re.match(rf"process {pid}:", x)]


def test_the_trials_own_workers_are_not_a_foreign_run_also_when_their_parent_died(tmp_path):
    """They run from the second folder and name nothing of the trial's; in a session of their own, and after their parent."""
    main, out = tmp_path / "main", tmp_path / "out"
    p = subprocess.Popen([sys.executable, "-c", WORKER % (T.ROOT, 60)], stdout=subprocess.PIPE, text=True, start_new_session=True)
    worker = int(p.stdout.readline())
    try:
        own = T.Own()
        assert not _seen(T.live(main, out), worker) and not _seen(T.live(main, out, False, own), worker)
        p.kill()
        p.wait()
        assert not _seen(T.live(main, out, False, own), worker)
        assert _seen(T.live(main, out), worker)                 # one that this trial did not start is a stranger's
    finally:
        os.kill(worker, signal.SIGKILL)


def test_an_orphan_that_was_never_seen_below_the_trial_is_known_by_its_group(monkeypatch):
    me, own = os.getpid(), T.Own()
    above = [(me, 1, me, "trial")]
    own.look([*above, (50, me, 50, "arm")])
    assert own.look([*above, (51, 1, 50, "node /x/engine/src/worker.js")]) == {51}
    assert own.look([*above, (60, 1, 60, "other")]) == set()
    assert own.look([*above, (61, 1, 50, "another, much later, with the old number")]) == set()


def test_what_a_command_left_behind_is_ended_with_it_and_a_reader_of_the_log_is_not(tmp_path):
    reader = subprocess.Popen(["tail", "-f", "/dev/null", f"{tmp_path}/log"], stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        said = T.Runner(lambda: None, note=0.2)([sys.executable, "-c", WORKER % (T.ROOT, 1.5)], tmp_path / "log", tree=_here())
        assert _gone(int(said)) and reader.poll() is None
    finally:
        reader.kill()
        reader.wait()


def test_a_command_that_is_gone_a_moment_later_does_not_stop_the_trial(monkeypatch):
    """./status.sh, say."""
    trial = object.__new__(T.Trial)
    trial.a, trial.own = type("A", (), {"main": 1, "out": 2, "smoke": False}), None
    monkeypatch.setattr(T, "AGAIN_S", 0)
    answers = [["process 5: status"], [], ["process 5: status"], ["process 7: status"],
               ["run folder x: its process 6 is alive (phase start)"], ["run folder x: its process 6 is alive (phase train)"]]
    monkeypatch.setattr(T, "live", lambda *a: answers.pop(0))
    trial.watch()
    trial.watch()
    with pytest.raises(T.Failed, match="process 6"):
        trial.watch()


def test_a_run_that_starts_meanwhile_ends_the_command_and_all_it_started(tmp_path):
    code = ("import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            "print(p.pid, flush=True); time.sleep(60)")

    def watch():
        if (tmp_path / "log").read_text():
            raise T.Failed("stopped: V1 started")
    with pytest.raises(T.Failed, match="V1 started"):
        T.Runner(watch, every=0.1)([sys.executable, "-c", code], tmp_path / "log", tree=_here())
    assert _gone(int((tmp_path / "log").read_text())), "what the command had started still runs"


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


def test_the_finders_files_are_no_change_of_the_code(v1, tmp_path):
    main, run = v1
    (run / pin.CODE / ".DS_Store").write_text("x")
    (run / pin.CODE / "vespasian/.DS_Store").write_text("x")
    assert not pin.changed(run)
    T.copy_run(run, main, tmp_path / "p")
    assert pin.finder_note(run) == ""                                # its own pin.py is not there to ask
    (run / pin.CODE / "vespasian/ops").mkdir()
    own = run / pin.CODE / "vespasian/ops/pin.py"
    own.write_text("def _tree_sha256(code): ...")                    # V1's: it counts them
    note = pin.finder_note(run)
    assert "2 .DS_Store" in note and "refuses to start" in note
    subprocess.run(shlex.split(note.split("remove them:")[1]), check=True)
    assert pin.finder_note(run) == "" and not list(run.rglob(".DS_Store"))
    (run / ".DS_Store").write_text("x")
    (run / pin.CODE / ".DS_Store").write_text("x")
    own.write_text(Path(pin.__file__).read_text())                   # this one does not
    assert pin.finder_note(run) == ""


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
    (root / "engine/src/calc/mode.js").write_text((T.ROOT / "engine/src/calc/mode.js").read_text())
    (root / "engine/src/calc/manifest.js").write_text("exports.MANIFEST_PATH = __filename;")       # mode.js asks if it exists
    (root / "engine/src/encoder4/index.js").write_text("exports.load = () => 1;")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "one")
    monkeypatch.delenv("VESPASIAN_CALC_VERIFY", raising=False)          # as on the Mac: the add-on is asked for in production mode
    monkeypatch.setattr(T, "ROOT", root)
    monkeypatch.setattr(T, "live", lambda main, out, smoke=False, own=None: [])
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
        m.setattr(T, "live", lambda main, out, smoke=False, own=None: ["process 5: python -m vespasian.ops.run runs/final"])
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
        monkeypatch.setattr(T, "_table", lambda: [(os.getpid(), 1, 1, "me"), (91, 1, 91, run), (92, 1, 92, own), (93, 1, 93, other)])
        found = T.live(main, out, smoke)
        assert len(found) == want and "91" in found[0]


@pytest.mark.parametrize("how", ["names --out", "names the second folder", "names neither"])
def test_what_a_killed_trial_left_going_refuses_a_start_and_the_line_given_ends_it(v1, second, tmp_path, capsys, how):
    """An arm, or what it started, goes on after a kill -9 of the trial, in sessions of its own."""
    out = tmp_path / "vespasian-speed-trial"
    out.mkdir()
    tree = second if how != "names --out" else out
    args = [f"{out}/arm-1-old/out"] if how == "names --out" else [f"{second}/engine/src/worker.js"] if "second" in how else \
        ["from multiprocessing.spawn import spawn_main"]                                     # a learner: only its folder says it
    code = ("import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(90)'], "
            "start_new_session=True); print(p.pid, flush=True); time.sleep(90)")
    # started by a process that is gone, as after the kill
    trial = ("import subprocess, sys; p = subprocess.Popen(sys.argv[1:], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, "
             "text=True, start_new_session=True); print(p.pid, p.stdout.readline())")
    said = subprocess.run([sys.executable, "-c", trial, sys.executable, "-c", code, *args], cwd=tree, capture_output=True, text=True).stdout
    arm_pid, child = map(int, said.split())
    editor = subprocess.Popen(["tail", "-f", "/dev/null", f"{out}/REPORT.md"], cwd=second, stderr=subprocess.DEVNULL)
    try:
        assert _call(v1) == 2
        said = capsys.readouterr().err
        line = next(x.strip() for x in said.splitlines() if x.strip().startswith("kill "))
        assert f"process {arm_pid}:" in said and f"process {child}:" in said and str(editor.pid) not in said
        assert line == f"kill {arm_pid}; sleep 20; kill -9 {arm_pid} {child} 2>/dev/null" and list(out.iterdir()) == []
        subprocess.run(["bash", "-c", line.replace("sleep 20", "sleep 0.2")])
        assert _gone(arm_pid) and _gone(child) and T.leftovers(out) == ([], "") and editor.poll() is None
    finally:
        editor.kill()
        editor.wait()
        subprocess.run(["kill", "-9", str(arm_pid), str(child)], capture_output=True)


def test_the_alone_step_asks_for_positions_as_the_tool_takes_them(monkeypatch):
    """`--facts production` is no flag of engine/tools/positions4.js: the approved build is what it loads without one."""
    from vespasian.bench import learner5

    asked = []

    def run(cmd, **k):
        asked.append(cmd)
        raise InterruptedError
    monkeypatch.setattr(subprocess, "run", run)
    for facts, flag in ((None, []), ("production", []), ("verify", ["--facts", "verify"])):
        with pytest.raises(InterruptedError):
            learner5.real_pool(1, 1, facts=facts)
        cmd = asked.pop()
        assert cmd[-2:] == flag if flag else "--facts" not in cmd
    with pytest.raises(ValueError, match="approved"):
        learner5.real_pool(1, 1, facts="approved")


def test_without_the_approval_mac_prepare_leaves_out_every_test_that_loads_the_approved_calculator():
    text = (T.ROOT / "tools/switch/mac-prepare.sh").read_text()
    block = text[text.index("\nTESTS="):text.index('\n"$PY" -m pytest')]
    picked = {m: subprocess.run(["bash", "-c", f"MODE={m}\n{block}\necho $TESTS"], capture_output=True, text=True, check=True).stdout.splitlines()[-1].split()
              for m in ("verify", "production")}
    assert picked["verify"] == ["tests/phase3/test_buildhash.py"]
    assert set(picked["production"]) > {"tests/phase3/test_buildhash.py", "tests/phase5/test_actor_tape5.py", *T.TESTS}
    assert all((T.ROOT / x).is_file() for x in picked["production"])


def test_the_small_trial_of_the_tests_keeps_the_real_rules(v1, second, monkeypatch):
    seen = []
    monkeypatch.setattr(T, "live", lambda main, out, smoke=False, own=None: seen.append(smoke) or [])
    monkeypatch.setattr(T.Trial, "plan", lambda self: [("one", 1, lambda d: {"small": self.a.small, "times": self.t is T.SMOKE})])
    monkeypatch.setenv(T.SMALL_ENV, "1")
    monkeypatch.setattr(T, "FREE_BYTES", 0)
    out = second.with_name("vespasian-speed-trial")
    assert T.main(["--commit", "HEAD", "--main", str(v1[0]), "--not-approved"]) == 0
    assert json.loads((out / "steps.json").read_text())["steps"]["one"]["result"] == {"small": True, "times": True}
    assert seen and not any(seen) and "A smoke run" in (out / "REPORT.md").read_text()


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
    assert "not made in one go" not in page
    assert _call(v1, "--short") == 0 and len(did) == 5                       # all done: only the page again
    s = json.loads((out / "steps.json").read_text())
    assert {k: v["call"] for k, v in s["steps"].items() if k.startswith("arm")} == {"arm-1-old": 2, "arm-2-new": 2, "arm-3-old-again": 2}
    s["steps"]["arm-3-old-again"].update(call=3, started=s["steps"]["arm-1-old"]["started"] + 90_000)
    (out / "steps.json").write_text(json.dumps(s))
    assert _call(v1, "--short") == 0
    said = next(x for x in (out / "REPORT.md").read_text().splitlines() if "not made in one go" in x)
    assert re.search(r"old, new \(from [\d: -]+\); then old again \(from ", said)
    assert _call(v1) == 2 and "other settings" in capsys.readouterr().err
    assert T.differences(before, T.listing(main)) == []


def test_a_change_in_v1s_folder_is_told_first(v1, second, monkeypatch, capsys, tmp_path):
    _, run = v1
    monkeypatch.setattr(T.Trial, "plan", lambda self: [("one", 1, lambda d: (run / "league.json").write_text("{}") and {})])
    assert _call(v1) == 1
    assert "V1's folder changed" in (tmp_path / "vespasian-speed-trial/REPORT.md").read_text() and "league.json" in capsys.readouterr().err
