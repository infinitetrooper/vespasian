"""Does the model learn more from a bigger pile of games per update? A few arms trained from nothing, one after the other, for
the same time, then played against each other. Started by hand on the Mac, while no training runs (tools/learn/mac-trial.sh is
this; docs/learn-trial.md is its owner's page).

    python -m vespasian.bench.learn_trial [--arms ABCD] [--hours H] [--pairs N] [--wait-cool S] [--seed N] [--out DIR]
        [--no-maxdamage] [--facts verify|production] [--dry-run] [--smoke | --rehearse]
    python -m vespasian.bench.learn_trial --resume DIR

The arms (V1's settings are config/final-run-config.json's, through ops.run.trainer_options):
    A   V1's settings: 8,192 decisions per update, target_kl 0.015, the adaptive learning rate from 3e-4
    B   A with 2,048 samples per optimizer step (V1: 512): 8 steady steps per update in place of 32 noisy ones
    C   B with 16,384 decisions per update
    D   A with target_kl 0.03
    T   A with the side quiz "turn": what this turn does (docs/side-quizzes.md)
    G   A with the side quiz "game": how the rest of the game goes
    H   A with the side quiz "hidden": what the opponent has not shown
Without --arms: A, B, C and D. The quiz arms are named by hand, such as --arms ATGH.
Passes (2) stay. A bigger step (the learner option "minibatch") means fewer, steadier steps per update. A letter may come
twice (--arms ABCDA): two equal arms show how far luck alone moves the result. A must be among them.

Training: league.trainer5.Trainer5, the real run's trainer, on the real run's device, from fresh weights. Every arm has the
same seed: the same first weights, teams and battle seeds by game number. No check and no promotion. The 1 game in 5 against a
past version needs past versions, so each arm plays its own as the full-pool check 5.10 does: the first weights, then a copy
of itself every 15 minutes of training, or every third of the arm's time when that is under an hour. (The pick among them is the league's, by struggle; 5.10's is even.) An arm's --hours
start with its first game. Its result is the last weights the learner had finished by then; an update under way is dropped.

Then, with nothing training, two matches per arm, on the league's fixed schedules (the same teams and seeds for every arm):
500 team-swapped pairs against max-damage (none with --no-maxdamage), and 500 against arm A's last weights. The verdict, fixed in advance:
    LEARNS MORE   at least 53% against A, and the 95% interval above 50%
    SAME          the interval holds 50%
    LEARNS LESS   the interval is below 50%
(MORE, UNDER 53% is what is left over. It cannot happen at 500 pairs.) The intervals cover the luck of the games, not the luck
of a training run. The table decides nothing: the settings of a real run are its owner's choice.

DIR (default .cache/learn-trial/DATE-TIME): plan.json, table.txt and summary.json (written again after every stage) and a
folder per arm: updates.jsonl (one row per update), train.json, final.pt, vs-maxdamage.json, vs-arm-a.json, past/ and the
trainer's own files (run/). --resume DIR goes on with the same plan: finished stages are skipped, a half-trained arm is put
aside (X.stopped-N) and starts over.
It refuses to start (exit 2) while anything of this project trains, checks or benches here, and stops when such a process
appears; it stops or changes no run itself, and neither reads a run's versions nor writes into a run's folder.
Exit 1: a stage failed or was stopped; the table says which. Ctrl-C ends the stage that runs and prints the table so far.

    --smoke      tiny model, CPU, seconds per arm, piles 64 times smaller, a few pairs: tests the tool, measures nothing
    --rehearse   tiny model, CPU, the real pool and games in flight, piles 4 times smaller: shows the arms' settings at work,
                 measures nothing

Memory: the learner holds a whole pile, spread out, while it learns from it. memory_gb estimates an arm's need, the plan warns
when it passes the project's mark for the Mac (12 of its 16 GB, check 5.3b), and the table says when the Mac had to swap: such
an arm is slowed by the machine and not by its settings.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import os
import re
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

from vespasian.bench import chooser_trial
from vespasian.bench.chooser_trial import CONFIG, EXIT_REFUSED, GB, ROOT, Refused

SEED = 90_419
# letter: (what it is, the PPO settings that differ from V1's, the learner options that differ). Piles of 32,768 and more are
# not arms: they do not fit the Mac's memory (memory_gb)
ARMS = {
    "A": ("V1's settings", {}, {}),
    "B": ("step 2,048", {}, {"minibatch": 2048}),
    "C": ("step 2,048, pile 16,384", {"batch_size": 16_384}, {"minibatch": 2048}),
    "D": ("KL 0.03", {"target_kl": 0.03}, {}),
    "T": ("quiz: this turn", {}, {}),
    "G": ("quiz: rest of the game", {}, {}),
    "H": ("quiz: what is hidden", {}, {}),
}
DEFAULT_ARMS = "ABCD"
QUIZZES = {"T": ["turn"], "G": ["game"], "H": ["hidden"]}       # the arms' side quizzes; every other arm has none
MODES = {"real": {"hours": 2.0, "pairs": 500, "wait_cool": 60.0, "past_every_s": 900.0},       # (past_every_s: 5.10's 15 minutes)
         "smoke": {"hours": 25 / 3600, "pairs": 3, "wait_cool": 0.0, "past_every_s": 8.0},
         "rehearse": {"hours": 0.1, "pairs": 5, "wait_cool": 0.0, "past_every_s": 900.0}}
DIVIDE = {"smoke": 64, "rehearse": 4}
# GB of all processes at a pile's peak: 5 without the pile (the soak's 7.0 on the Mac less V1's pile), and per 1,024 decisions 0.2
# in the learner (measured on real decisions, x86: 6.5 GB at 32,768) and 0.06 in the ring
MEMORY_BASE_GB, MEMORY_PER_1024_GB, MEMORY_MARK = 5.0, 0.26, 0.75
SWAP_GB = 1.0                                       # (9.3's mark for a run)
MORE = 0.53
MATCHES = ("maxdamage", "arm-a")
LOGGED = ("update", "training_s", "lr", "approx_kl", "entropy", "value_loss", "policy_loss", "pred_loss", "pred_acc",
          "decisions_per_s")
WATCH_S, MEMORY_S = 60.0, 15.0
START_S, DECISIONS_PER_S, GAME_S = 60, 230, 0.06    # guesses for the plan's time: V1's rate, and a minute per 1,000 games


def say(text: str = "") -> None:
    print(text, flush=True)


# ---------------------------------------------------------------------------------------------- the plan
def arms_of(text: str) -> list:
    """"ABA" or "A,B,A" -> [(folder name, letter)]: the second A's is "A2"."""
    out: list = []
    for x in re.sub(r"[\s,]", "", text).upper():
        if x not in ARMS:
            raise Refused(f"unknown arm {x!r} (known: {', '.join(ARMS)})")
        n = 1 + sum(y == x for _, y in out)
        out.append((x if n == 1 else f"{x}{n}", x))
    if ("A", "A") not in out:
        raise Refused("--arms must name A: every other arm is played against it")
    return out


def arm_options(letter: str, mode: str = "real") -> dict:
    """Trainer5's keyword arguments: the final configuration's, with the arm's PPO settings and nothing else changed."""
    from vespasian.league import model_api
    from vespasian.ops import run

    o = run.trainer_options(json.loads(CONFIG.read_text())["config"])
    o["ppo"] = dataclasses.replace(o["ppo"], **ARMS[letter][1])
    extra = dict(ARMS[letter][2])
    if mode != "real":
        o.update(model_config=model_api.tiny_config(), device="cpu",
                 ppo=dataclasses.replace(o["ppo"], batch_size=o["ppo"].batch_size // DIVIDE[mode]))
        if "minibatch" in extra:
            extra["minibatch"] = max(64, extra["minibatch"] // DIVIDE[mode])
    if extra:
        o["learner_options"] = {**(o.get("learner_options") or {}), **extra}
    if letter in QUIZZES:
        o["quizzes"] = list(QUIZZES[letter])
    if mode == "smoke":
        o.update(pool="top25", max_in_flight=16)
    return o


def _settings(letter: str, mode: str) -> dict:
    o = arm_options(letter, mode)
    return json.loads(json.dumps({**o, "ppo": dataclasses.asdict(o["ppo"])}))


def stages_of(arms: list, maxdamage: bool = True) -> list:
    names = [n for n, _ in arms]
    return ([("train", n) for n in names] + [("maxdamage", n) for n in names if maxdamage]
            + [("arm-a", n) for n in names if n != "A"])


def plan_stages(p: dict) -> list:
    return stages_of(p["arms"], p.get("maxdamage", True))


def games_of(match: str, seed: int, pairs: int) -> list:
    """The league's own fixed schedules: max-damage's yardstick, and a final evaluation for the games against arm A."""
    from vespasian.league import schedule

    kind, index = {"maxdamage": ("yardstick", 1), "arm-a": ("final", 0)}[match]
    return schedule.schedule(seed, kind, index, pairs=pairs)


def make_plan(a) -> dict:
    from vespasian.ops import runcfg

    arms, mode = arms_of(a.arms or DEFAULT_ARMS), "smoke" if a.smoke else "rehearse" if a.rehearse else "real"
    given = {k: getattr(a, k) for k in ("hours", "pairs", "wait_cool") if getattr(a, k) is not None}
    p = {**MODES[mode], **given, "mode": mode, "arms": [list(x) for x in arms], "seed": SEED if a.seed is None else a.seed,
         "facts": a.facts or "verify", "settings": {x: _settings(x, mode) for x in sorted({x for _, x in arms})},
         "builds": runcfg.live_builds(ROOT), "maxdamage": not a.no_maxdamage}
    if mode != "smoke" and p["hours"] < 1:                 # (a copy every 15 minutes would leave a short arm hardly any)
        p["past_every_s"] = 3600 * p["hours"] / 3
    if not p["hours"] > 0 or p["pairs"] < 1 or p["wait_cool"] < 0 or p["seed"] < 0:
        raise Refused("--hours must be above 0, --pairs 1 or more, --wait-cool and --seed 0 or more")
    return p


def check_plan(p: dict) -> None:
    """A resume goes on only with the code and settings the trial began with."""
    from vespasian.ops import runcfg

    changed = [x for x, s in p["settings"].items() if x not in ARMS or _settings(x, p["mode"]) != s]
    if changed or p["builds"] != runcfg.live_builds(ROOT):
        raise Refused("the " + (f"settings of arm {', '.join(changed)}" if changed else "calculator's or encoder's build")
                      + " changed since this trial began: its arms would no longer be comparable. Start a new one")


def check_machine(mode: str) -> None:
    from vespasian.league import model_api

    want = arm_options("A", mode)["device"]
    if mode == "real" and want != model_api.play_device():
        raise Refused(f"the final configuration trains on {want!r}, which this machine does not have (--smoke tests the tool "
                      f"on the CPU)")


def check_live() -> None:
    live = chooser_trial.live_runs()
    if live:
        raise Refused("something of this project is running on this machine; the trial would slow it down and compare "
                      "nothing:\n  " + "\n  ".join(live))


def memory_gb(pile: int) -> float:
    return MEMORY_BASE_GB + MEMORY_PER_1024_GB * pile / 1024


def machine_gb() -> float:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / GB


def _swap_gb() -> float | None:
    """GB swapped out on this Mac now (None elsewhere)."""
    from vespasian.ops.soakrun import parse_swapusage

    if sys.platform != "darwin":
        return None
    used = parse_swapusage(subprocess.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True).stdout)
    return None if used is None else used / GB


def seconds_of(p: dict) -> float:
    """What the whole plan takes, roughly: an update under way at the end of an arm is finished before the arm closes."""
    train = sum(3600 * p["hours"] + p["wait_cool"] + START_S + p["settings"][x]["ppo"]["batch_size"] / 2 / DECISIONS_PER_S
                for _, x in p["arms"])
    return train + (len(plan_stages(p)) - len(p["arms"])) * (START_S / 2 + 2 * p["pairs"] * GAME_S)


# ---------------------------------------------------------------------------------------------- the verdict and the table
def verdict(rate: float, ci) -> str:
    lo, hi = ci
    if hi < 0.5:
        return "LEARNS LESS"
    if lo <= 0.5:
        return "SAME"
    return "LEARNS MORE" if rate >= MORE else "MORE, UNDER 53%"


def _read(path: Path):
    return json.loads(path.read_text()) if path.is_file() else None


def results(out: Path, plan: dict) -> dict:
    """{arm: what is known of it}"""
    got = {}
    for n, x in plan["arms"]:
        r = {"letter": x, "what": ARMS[x][0], "train": _read(out / n / "train.json"), "verdict": None}
        for match, key in zip(MATCHES, ("vs_maxdamage", "vs_arm_a")):
            m = _read(out / n / f"vs-{match}.json")
            if m:
                r[key] = {k: v for k, v in m.items() if k != "scores"}
        if "vs_arm_a" in r:
            r["verdict"] = verdict(r["vs_arm_a"]["rate"], r["vs_arm_a"]["ci"])
        got[n] = r
    return got


def _done(out: Path, stage: tuple) -> bool:
    what, name = stage
    if what == "train":
        return bool((_read(out / name / "train.json") or {}).get("complete"))
    return (out / name / f"vs-{what}.json").is_file()


COLUMNS = (("updates", 9), ("decisions", 12), ("last lr", 10), ("value loss", 12), ("foe guess", 11), ("dec/s", 8), ("mem GB", 8),
           ("vs max-damage", 20), ("vs arm A", 20))
QUIZ_LEGEND = ("Side quizzes: how often the last update's answers were right, before learning from them. In brackets: what always\n"
               "giving that update's commonest answer would get. Only what is above it was learned.")
LEGEND = ("updates, decisions: learned from in the arm's time. last lr: the learning rate of the last update.\n"
          "value loss, foe guess (how often it guessed the opponent's move): means over the last tenth of the time.\n"
          "dec/s: decisions answered per second. mem GB: the most its processes held.\n"
          "Scores: 95% interval in brackets, for the luck of the games only.")


def quiz_line(row: dict) -> str:
    """"game: soon 71.0% (68.2), end ..." from a log row's quiz_* figures; "" without any."""
    from vespasian.model5 import quiz

    out = []
    for q, parts in quiz.QUIZZES.items():
        got = [(p, row.get(f"quiz_{q}_{p}_acc"), row.get(f"quiz_{q}_{p}_base")) for p, *_ in parts]
        if any(f"quiz_{q}_{p}_acc" in row for p, *_ in parts):
            out.append(f"{q}: " + ", ".join(f"{p} -" if a is None else f"{p} {100 * a:.1f}% ({100 * b:.1f})" for p, a, b in got))
    return "; ".join(out)


def table(out: Path, plan: dict) -> str:
    def num(v, f):
        return "-" if v is None else f(v)

    def score(m):
        return "-" if m is None else f"{100 * m['rate']:.1f}% ({100 * m['ci'][0]:.1f}-{100 * m['ci'][1]:.1f})"

    head = f"{'arm':<27}" + "".join(f"{c:>{w}}" for c, w in COLUMNS) + "  verdict"
    lines, notes, quizzes = [head, "-" * (len(head) + 6)], [], []
    for n, r in results(out, plan).items():
        label, t = f"{n:<3} {r['what']}", r["train"]
        if t is None:
            lines.append(f"{label:<27}  not run")
            continue
        if not t["complete"]:
            lines.append(f"{label:<27}  stopped before its end")
            notes.append(f"! {n} stopped before its end, after {t['updates']} updates: {t['error']}")
            continue
        cells = (f"{t['updates']}", f"{t['decisions_trained']:,}", num(t["final_lr"], lambda v: f"{v:.2e}"),
                 num(t["final_value_loss"], lambda v: f"{v:.4f}"), num(t["final_pred_acc"], lambda v: f"{100 * v:.1f}%"),
                 num(t["decisions_per_s"], lambda v: f"{v:.1f}"),
                 num(t.get("memory_gb_max"), lambda v: f"{v:.1f}"), score(r.get("vs_maxdamage")), score(r.get("vs_arm_a")))
        lines.append(f"{label:<27}" + "".join(f"{c:>{w}}" for c, (_, w) in zip(cells, COLUMNS)) + f"  {r['verdict'] or '-'}")
        if said := quiz_line(t.get("final_quiz") or {}):
            quizzes.append(f"{n:<3} {said}")
        if (t.get("swap_growth_gb") or 0) > SWAP_GB:
            notes.append(f"! {n} needed {t['swap_growth_gb']:.1f} GB more than the memory held: the Mac swapped, which slowed it")
        notes += [f"! {n}: {k} {v}" for k, v in (t.get("bad") or {}).items() if v]
    if len({x for _, x in plan["arms"]}) == len(plan["arms"]):
        notes.append("Each arm trained once. Two runs of one arm differ by luck too; repeat A (--arms A...A) to see by how much.")
    if plan["mode"] != "real":
        notes.append(f"! a {plan['mode']} run (tiny model, CPU, piles {DIVIDE[plan['mode']]} times smaller): it measures nothing")
    return "\n".join([*lines, *(["", *quizzes] if quizzes else []), "", LEGEND, *([QUIZ_LEGEND] if quizzes else []), *notes])


def write_table(out: Path, plan: dict) -> str:
    from vespasian.ops.procs import atomic_json

    text = table(out, plan)
    (out / "table.txt").write_text(text + "\n", encoding="utf-8")
    atomic_json(out / "summary.json", {"finished": all(_done(out, s) for s in plan_stages(plan)), "plan": plan,
                                       "arms": results(out, plan)})
    return text


# ---------------------------------------------------------------------------------------------- one arm's training
def final_numbers(rows: list, seconds: float) -> dict:
    """The arm's numbers from its log: the losses are means over the updates of the last tenth of the time (at least one)."""
    last = [r for r in rows if r["training_s"] >= 0.9 * seconds] or rows[-1:]

    def mean(k):
        v = [r[k] for r in last if isinstance(r[k], (int, float))]
        return sum(v) / len(v) if v else None

    return {"updates": len(rows), "decisions_trained": rows[-1]["decisions"] if rows else 0,
            "final_lr": rows[-1]["lr"] if rows else None, "final_value_loss": mean("value_loss"),
            "final_pred_acc": mean("pred_acc"),
            **({"final_quiz": quiz} if (quiz := {k: v for k, v in rows[-1].items() if k.startswith("quiz_")} if rows else {})
               else {})}


class ArmLog:
    """One row per update, the past versions, the watch for a run, and the end of the time: called at every turn of the
    trainer's loop."""

    def __init__(self, tr, d: Path, plan: dict, watch):
        self.tr, self.d, self.plan, self.watch = tr, d, plan, watch
        self.budget = 3600.0 * plan["hours"]
        self.metrics, self.pos = tr.tdir / "metrics.jsonl", 0
        self.rows: list = []
        self.past: list = []
        self.memory, self.swap0, self.swap = 0, _swap_gb(), 0.0
        self.seconds = 0.0
        self.fh = open(d / "updates.jsonl", "w", encoding="utf-8")
        (d / "past").mkdir()
        self.add_past(0.0)

    def start(self) -> None:
        self.t0 = time.monotonic()
        self.seen = (0.0, 0)                          # the last row's time, and the decisions answered by then
        self.next = {"watch": WATCH_S, "memory": 0.0}

    def _published(self) -> tuple:
        """(the learner's last finished version, its weights)"""
        from vespasian.selfplay.learner import load_weights

        while True:
            v = self.tr.learner.version()
            w = load_weights(self.tr.wpath)
            if v == self.tr.learner.version():
                return v, w

    def _save(self, path: Path, weights: dict, version: int, step: int) -> dict:
        from vespasian.league import model_api, versions

        m = model_api.build(self.tr.config, seed=0)
        m.load_state_dict(weights)
        return versions.save_version(path, m, version=version, training_step=step)

    def add_past(self, at: float) -> None:
        step, weights = self._published()
        k = len(self.past)
        path = self.d / "past" / f"P{k}.pt"
        meta = self._save(path, weights, k, step)
        self.tr.add_opponent(k, path)
        self.past.append({"version": k, "training_s": round(at, 1), "update": step, "sha256": meta["weights_sha256"]})

    def read(self, upto: int | None = None) -> None:
        """The learner's new rows, into the log (upto: none of a later version)."""
        if not self.metrics.exists():
            return
        with open(self.metrics, "rb") as fh:
            fh.seek(self.pos)
            data = fh.read()
        data = data[:data.rfind(b"\n") + 1]
        self.pos += len(data)
        for m in (json.loads(x) for x in data.splitlines() if x.strip()):
            if upto is not None and m["version"] > upto:
                break
            now, answered = time.monotonic() - self.t0, self.tr.decisions()
            t, n = self.seen
            self.seen = now, answered
            # (the trainer's own clock stands still in the league's loop: this one starts with the arm's first game)
            r = {**m, "training_s": round(now, 2), "decisions_per_s": round((answered - n) / max(1e-6, now - t), 1)}
            self.rows.append(r)
            self.fh.write(json.dumps(r) + "\n")
            self.fh.flush()
            if len(self.rows) % 10 == 1 or now - getattr(self, "said", -1e9) > 600:
                self.said = now
                say(f"{now / 60:7.1f} min: update {len(self.rows)}, lr {r['lr']:.2e}, KL {r['approx_kl']:.4f}, value loss "
                    f"{r['value_loss']:.4f}, {r['decisions_per_s']:.0f} decisions/s")

    def tick(self) -> None:
        now = time.monotonic() - self.t0
        self.read()
        if now >= self.budget and (self.rows or self.plan["mode"] != "smoke"):
            raise chooser_trial._TimeUp
        if now >= len(self.past) * self.plan["past_every_s"]:
            self.add_past(now)
        if now >= self.next["memory"]:
            self.next["memory"] = now + MEMORY_S
            use = chooser_trial._usage([os.getpid(), self.tr.learner.proc.pid, *self.tr.srv.worker_pids()])
            self.memory = max(self.memory, sum(r for _, r in use.values()))
            if self.swap0 is not None:
                self.swap = max(self.swap, (_swap_gb() or 0.0) - self.swap0)
        if now >= self.next["watch"]:
            self.next["watch"] = now + WATCH_S
            self.watch()

    def finish(self) -> dict:
        """At the end of the time: the last finished update's weights, kept as a version file; its row is the last."""
        self.seconds, self.answered = time.monotonic() - self.t0, self.tr.decisions()
        v, weights = self._published()
        until = time.monotonic() + 10
        while v > 0 and (not self.rows or self.rows[-1]["version"] < v) and time.monotonic() < until:
            self.read(upto=v)                         # (a version is there a moment before its row)
            time.sleep(0.005)
        return self._save(self.d / "final.pt", weights, v, v)


@contextlib.contextmanager
def _facts(mode: str):
    """How the workers load the calculator, as chooser_trial's --facts: the calculator is the same code either way."""
    from vespasian.league import model_api

    was = model_api.facts_option
    model_api.facts_option = lambda: {"mode": mode}
    try:
        yield
    finally:
        model_api.facts_option = was


def train_arm(out: Path, plan: dict, name: str, watch) -> dict:
    from vespasian.league import versions
    from vespasian.ops.procs import atomic_json
    from vespasian.selfplay.learner import learner_options

    letter, d = dict(plan["arms"])[name], out / name
    opts = arm_options(letter, plan["mode"])
    d.mkdir()
    s = {"arm": name, "letter": letter, "complete": False, "error": None, "updates": 0,
         "settings": {**_settings(letter, plan["mode"]), "seed": plan["seed"], "hours": plan["hours"],
                      "learner_switches": {**learner_options(), **opts.get("learner_options", {})}},
         "software": versions._software(), "started_at": time.time()}
    tr = log = None
    try:
        s["rest"] = chooser_trial._rest(plan["wait_cool"], say)
        watch()
        with _facts(plan["facts"]):
            tr = chooser_trial._trial_class()(d / "run", plan["seed"], **opts)
            log = ArmLog(tr, d, plan, watch)
            s["start_sha256"] = log.past[0]["sha256"]
            tr.resume()
            s["live"] = {k: v for k, v in tr.live_settings().items() if k in ("workers", "learner", "actor", "event_shortcut")}
            log.start()
            tr.tick = log.tick
            try:
                tr.train_updates(10 ** 9)
            except chooser_trial._TimeUp:
                tr.tick = None
                s["final_sha256"] = log.finish()["weights_sha256"]
                s.update(seconds=log.seconds, decisions_per_s=log.answered / log.seconds, complete=True)
    except BaseException as e:
        s["error"] = "stopped by hand" if isinstance(e, KeyboardInterrupt) else f"{type(e).__name__}: {e}"
        raise
    finally:
        if log is not None:
            log.fh.close()
            s.update(final_numbers(log.rows, 3600.0 * plan["hours"]), past_versions=log.past,
                     memory_gb_max=round(log.memory / GB, 2), swap_growth_gb=None if log.swap0 is None else round(log.swap, 2))
        if tr is not None:
            s.update(games=tr.games, past_games=tr.mix.past_games, draws=tr.draws, thermal=chooser_trial._thermal(),
                     bad={"updates_skipped": tr.skipped, "games_discarded": tr.discarded,
                          "worker_deaths": tr.srv.totals()["deaths"] if tr.srv is not None else 0})
        atomic_json(d / "train.json", s)              # (before the closing, which waits for an update under way)
        if tr is not None:
            tr.tick = None
            say("closing the arm: an update under way is finished first, and not counted")
            tr.close()
    return s


# ---------------------------------------------------------------------------------------------- one match
def play_match(out: Path, plan: dict, name: str, match: str, watch) -> dict:
    """An arm's last weights against max-damage or arm A's, with the league's own player."""
    from vespasian.eval.stats import summarize
    from vespasian.league import play, schedule, versions
    from vespasian.ops.procs import atomic_json

    opts = arm_options("A", plan["mode"])                    # (pool, games in flight and device are the same in every arm)
    model, meta = versions.load_version(out / name / "final.pt")
    foe, foe_meta = ("maxdamage", None) if match == "maxdamage" else versions.load_version(out / "A" / "final.pt")
    games = games_of(match, plan["seed"], plan["pairs"])

    def progress(done, of):
        say(f"  {done} of {of} games")
        watch()

    with _facts(plan["facts"]):
        r = play.play_games(model, foe, games, max_in_flight=opts["max_in_flight"], pool=opts["pool"], device=opts["device"],
                            progress=progress, log_dir=out / name / "workers")
    s = {**summarize(r["scores"]), "arm": name, "against": match, "pairs": plan["pairs"], "seconds": r["seconds"],
         "schedule": schedule.fingerprint(games), "weights_sha256": meta["weights_sha256"],
         "foe_sha256": foe_meta and foe_meta["weights_sha256"], "replays": r["replays"], "tainted": r["tainted"],
         "scores": r["scores"]}
    atomic_json(out / name / f"vs-{match}.json", s)
    return s


def stage(argv) -> int:
    """One stage in its own process (what run() starts)."""
    ap = argparse.ArgumentParser(prog="learn_trial stage")
    ap.add_argument("what", choices=("train", *MATCHES))
    ap.add_argument("name")
    ap.add_argument("--dir", required=True)
    a = ap.parse_args(argv)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    out, parent = Path(a.dir), os.getppid()

    def watch():
        if os.getppid() != parent:
            raise Refused("stopped: the trial's own main process has ended")
        check_live()

    try:
        check_live()
        plan = json.loads((out / "plan.json").read_text())
        if a.what == "train":
            train_arm(out, plan, a.name, watch)
        else:
            s = play_match(out, plan, a.name, a.what, watch)
            say(f"  {100 * s['rate']:.1f}% of {s['games']} games")
        return 0
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return EXIT_REFUSED
    except KeyboardInterrupt:
        return 1
    except Exception:
        traceback.print_exc()
        return 1


# ---------------------------------------------------------------------------------------------- the stages in turn
def _one(cmd: list) -> tuple:
    """-> (exit code, whether somebody asked to stop). The stage has a session of its own, so Ctrl-C reaches it once, from
    here, and not its workers and its learner; it is always waited for: it closes them."""
    p, stopped = subprocess.Popen(cmd, cwd=ROOT, start_new_session=True), False
    while True:
        try:
            return p.wait(), stopped
        except KeyboardInterrupt:
            if not stopped:
                say("stopping: waiting for this stage to close its processes (an update under way is finished first)")
                p.send_signal(signal.SIGINT)
            stopped = True


def _on_signal(*_):
    raise KeyboardInterrupt


def _put_aside(d: Path) -> None:
    """A half-trained arm's folder, moved to X.stopped-N (and its shared memory given back, if it was killed)."""
    if not d.exists():
        return
    from vespasian.league.trainer5 import _remove_stale_ring

    _remove_stale_ring(d / "run" / "trainer" / "ring.json")
    n = next(n for n in range(1, 10_000) if not d.with_name(f"{d.name}.stopped-{n}").exists())
    d.rename(d.with_name(f"{d.name}.stopped-{n}"))


def show_plan(out: Path, plan: dict) -> None:
    say(f"{len(plan['arms'])} arms, {3600 * plan['hours']:.0f} s each" if plan["mode"] == "smoke" else
        f"{len(plan['arms'])} arms, {plan['hours']:g} hours of training each")
    for n, x in plan["arms"]:
        p = plan["settings"][x]["ppo"]
        step = (plan["settings"][x].get("learner_options") or {}).get("minibatch", 512)
        say(f"  {n:<3} {ARMS[x][0]:<24} {p['batch_size']:>7,} decisions per update, {step:,} per step, target_kl "
            f"{p['target_kl']}, first learning rate {p['lr']}, {p['lr_schedule']}")
    say(f"then {2 * plan['pairs']:,} games per arm against " + ("max-damage, and as many against arm A" if plan.get(
        "maxdamage", True) else "arm A, and none against max-damage"))
    say(f"a rough guess: about {seconds_of(plan) / 3600:.1f} hours in all")
    say(f"results: {out}")
    have = machine_gb()
    for n, x in plan["arms"]:
        need = memory_gb(plan["settings"][x]["ppo"]["batch_size"])
        if plan["mode"] == "real" and need > MEMORY_MARK * have:
            say(f"! arm {n} needs about {need:.0f} GB of memory and this machine has {have:.0f}: it may swap, run slowly, or "
                f"fail")


def run(a) -> int:
    from vespasian.ops.procs import atomic_json

    if a.resume:
        out = Path(a.resume).resolve()
        if any(getattr(a, k) for k in ("arms", "out", "facts", "smoke", "rehearse", "no_maxdamage")) \
                or any(getattr(a, k) is not None for k in ("hours", "pairs", "wait_cool", "seed")):
            raise Refused("--resume goes on with the trial's own settings: give no others")
        plan = _read(out / "plan.json")
        if plan is None:
            raise Refused(f"{out} holds no plan.json: it is not a learning trial's folder")
        if chooser_trial._run_folder(out) is not None:
            raise Refused(f"{out} lies in a run's folder: the trial writes nowhere near a run")
        check_live()
        check_plan(plan)
    else:
        plan = make_plan(a)
        out = Path(a.out).resolve() if a.out else ROOT / ".cache" / "learn-trial" / time.strftime("%Y%m%d-%H%M%S")
        chooser_trial.refuse(out, [])
    show_plan(out, plan)
    todo = [s for s in plan_stages(plan) if not _done(out, s)]
    if a.resume:
        say(f"stages left: {len(todo)} of {len(plan_stages(plan))}")
    if a.dry_run:
        return 0
    check_machine(plan["mode"])
    if not a.resume:
        out.mkdir(parents=True, exist_ok=True)
        atomic_json(out / "plan.json", plan)
    code, stopped, was = 0, False, {}
    for s in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(s) != signal.SIG_IGN:                     # (nohup's wish stays)
            was[s] = signal.signal(s, _on_signal)
    try:
        for k, (what, n) in enumerate(todo):
            if what != "train" and not all(_done(out, ("train", x)) for x in {n, "A" if what == "arm-a" else n}):
                say(f"\n== {n} {what}: left out, a training it needs did not end")
                code = 1
                continue
            say(f"\n== {'training arm' if what == 'train' else 'games of arm'} {n} ({k + 1} of {len(todo)}): "
                + (ARMS[dict(plan["arms"])[n]][0] if what == "train" else "against " + ("max-damage" if what == "maxdamage"
                                                                                        else "arm A")))
            if what == "train":
                _put_aside(out / n)
            got, stopped = _one([sys.executable, "-m", "vespasian.bench.learn_trial", "stage", what, n, "--dir", str(out)])
            text = write_table(out, plan)
            if got:
                code = got if got == EXIT_REFUSED else code or 1
            if stopped or got == EXIT_REFUSED:
                break
            if k + 1 < len(todo):
                say(text)
    except KeyboardInterrupt:
        stopped = True
    finally:
        for s, h in was.items():
            signal.signal(s, h)
    say("\n" + write_table(out, plan))
    say(f"\nwritten to {out / 'table.txt'}")
    if code or stopped:
        say(f"to go on where it ended: tools/learn/mac-trial.sh --resume {out}")
    return code or int(stopped)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tools/learn/mac-trial.sh", formatter_class=argparse.RawDescriptionHelpFormatter,
                                 description="Trains a few arms from nothing for the same time each, then plays them against "
                                 "each other.\n\narms:\n" + "\n".join(f"  {k}  {v[0]}" for k, v in ARMS.items()))
    ap.add_argument("--arms", help=f"the arms and their order, A among them, such as AB or ATGH (default {DEFAULT_ARMS})")
    ap.add_argument("--hours", type=float, help="hours of training per arm, also a part of one, such as 0.3334 (default 2)")
    ap.add_argument("--pairs", type=int, help="team-swapped pairs per match (default 500, 1,000 games)")
    ap.add_argument("--no-maxdamage", action="store_true", help="play only the matches against arm A, not those against max-damage")
    ap.add_argument("--wait-cool", type=float, help="seconds of rest before each arm, and up to as long again while the Mac is "
                                                    "hot (default 60)")
    ap.add_argument("--seed", type=int, help=f"the trial's seed, the same for every arm (default {SEED})")
    ap.add_argument("--out", help="a new folder for the results (default .cache/learn-trial/DATE-TIME)")
    ap.add_argument("--resume", metavar="DIR", help="go on with the trial in DIR: finished stages are skipped")
    ap.add_argument("--facts", choices=("verify", "production"), help="how the workers load the calculator (default verify)")
    ap.add_argument("--dry-run", action="store_true", help="show the plan and its time")
    test = ap.add_mutually_exclusive_group()
    test.add_argument("--smoke", action="store_true", help="tiny model, CPU, seconds per arm: tests the tool")
    test.add_argument("--rehearse", action="store_true", help="tiny model, CPU, real pool: shows the settings at work")
    return ap


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ["stage"]:
        return stage(argv[1:])
    try:
        return run(parser().parse_args(argv))
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())
