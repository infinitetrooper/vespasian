"""Does look-ahead help V1? Two answers on copies of V1, by one command, run by hand while V1 is stopped, from a second folder
that holds this code (tools/look-ahead/mac-prepare.sh makes it ready; tools/look-ahead/mac-test.sh is this).

    python -m vespasian.bench.look_ahead_trial [--only play|learn] [--hours 4] [--version N] [--main FOLDER]
        [--run FOLDER/runs/final] [--out DIR] [--smoke]

play    V1's best version (or --version) against itself, one side looking ahead: is it stronger, with which setting, and what
        does a move cost?
learn   V1's newest save trained on twice, from the same save and seed: as always ("normal"), and with a look-ahead's advice
        on a quarter of the decisions ("advised"). --hours for each, in 1-hour blocks that take turns, so that heat and time
        of day fall on both. Then the two play each other, both without looking ahead.

Each step is recorded in DIR/steps.json. DIR/REPORT.md, one page, is written after every step, so it can be read meanwhile.
Ctrl-C stops it; the same command goes on after the last finished step (at most one block of an hour, or 200 games, is done
again). More --hours later goes on training from where both copies stopped, and plays new matches. --only does not end the
other half: leave it out later.

The rules, fixed 2026-12-25 before any number of V1 was seen (docs/look-ahead-mac-test.md; chances of each word there):
    depth 1 against off, at most 500 pairs in lots of 100. From 200 pairs on it stops when the interval lies above 55%
        (WORTH IT) or under it. At the end WORTH IT needs 55% and an interval above 50%.
    only then: one answer of the opponent against three, 500 pairs; then, last of all steps, 2 turns against 1, and 3 turns
        only if 2 won.
    LEARNS MORE needs 53% after equal time over 1,000 pairs and an interval above 50%, LEARNS LESS the mirror image. The 3
        points are there because one run an arm is made, and two equal runs also differ a little.

Nothing here writes into V1's folder: its files are compared before and after. It refuses to start while anything of this
project runs, and stops when a run starts meanwhile (vespasian/bench/switch_trial.py, whose copying, steps and guards it uses).
    --smoke     a tiny run on the CPU, seconds per block and few games: tests the tool, says nothing about V1
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from pathlib import Path

from vespasian.bench import switch_trial as base
from vespasian.bench.switch_trial import Failed, Refused, _python, _write, say
from vespasian.league.compare import score
from vespasian.ops import pin

ROOT = Path(__file__).resolve().parents[2]
WORTH, MORE = 0.55, 0.53
TRAIN = {"depth": 1, "share": 0.25}                     # the rest: vespasian.lookahead.settings' train defaults
D1, D1_NARROW, D2, D3 = "depth=1", "depth=1,opp_width=1", "depth=2", "depth=3"
NAMES = {"": "off", D1: "1 turn, 3 answers", D1_NARROW: "1 turn, 1 answer", D2: "2 turns", D3: "3 turns"}
ORDER = ("normal", "advised", "advised", "normal")      # the blocks, again and again
SEEDS = {"first": 71_000, "narrow": 72_000, "two": 73_000, "three": 74_000, "time": 75_000, "bot": 76_000,
         "equal-time": 1_000_000, "equal-updates": 2_000_000, "advised-start": 3_000_000, "normal-start": 4_000_000}    # + 100 an hour
FULL = {"lot": 100, "look": 5, "least": 2, "verdict": 10, "context": 5, "bot": 50, "time_pairs": 10, "block_s": 3600.0,
        "keep_every": 10, "updates": 3, "wait_s": 1800, "match_s": 6 * 3600}
SMOKE = {"lot": 2, "look": 3, "least": 2, "verdict": 2, "context": 1, "bot": 1, "time_pairs": 1, "block_s": 20.0,
         "keep_every": 1, "updates": 2, "wait_s": 600, "match_s": 1200}


# ---------------------------------------------------------------------------------------------- the rules
def play_stop(s: dict, lots: int, t: dict) -> bool:
    """Whether depth 1 against off may stop after this many lots."""
    return lots >= t["look"] or lots >= t["least"] and (s["low"] > WORTH or s["high"] < WORTH)


def deeper_stop(s: dict, lots: int, t: dict) -> bool:
    return lots >= t["look"] or lots >= t["least"] and s["score"] < 0.5


def play_word(s: dict) -> str:
    if s["score"] >= WORTH and s["low"] > 0.5:
        return "WORTH IT"
    return "SMALL GAIN" if s["low"] > 0.5 else "WORSE" if s["high"] < 0.5 else "NO GAIN SHOWN"


def learn_word(s: dict) -> str:
    if s["score"] >= MORE and s["low"] > 0.5:
        return "LEARNS MORE"
    if s["score"] <= round(1 - MORE, 9) and s["high"] < 0.5:
        return "LEARNS LESS"
    return "NO DIFFERENCE SHOWN"


def pooled(lots) -> dict:
    """The score over lots of a match, each {game index: score}."""
    out, at = {}, 0
    for lot in lots:
        out.update({at + i: v for i, v in lot.items()})
        at += 2 * (max(lot, default=0) // 2 + 1)
    return score(out)


def blocks(hours: int) -> list:
    """[(step name, arm)] of --hours for each arm."""
    seen, out = {"normal": 0, "advised": 0}, []
    for i in range(2 * hours):
        arm = ORDER[i % 4]
        seen[arm] += 1
        out.append((f"train-{seen[arm]:02d}-{arm}", arm))
    return out


def chunk(left_s: float, per_update_s: float | None, every: int) -> int:
    """How many updates to train before the clock is read again: the last one ends as near to the end as it can."""
    return 1 if per_update_s is None else max(1, min(every, int(left_s / per_update_s + 0.5)))


# ---------------------------------------------------------------------------------------------- one block of training
def train_block(run: Path, out: Path, arm: str, before: Path | None, seconds: float, every: int, facts: str) -> dict:
    """`arm` goes on for `seconds` of training from the end of its block `before` (None: the run's newest save), with the run's
    own settings. `out` gets end.pt (all that the next block needs), end.version.pt, and for the normal arm the weights every
    `every` updates (kept/). The clock runs only while it trains, not while it loads or saves."""
    import torch

    from vespasian.league import guard, model_api, versions
    from vespasian.league.trainer5 import Trainer5
    from vespasian.lookahead import settings
    from vespasian.ops import ckpt, run as ops_run, runcfg

    model_api.facts_option = lambda: {"mode": facts}
    cfg = runcfg.load(run / "run-config.json")
    opts = ops_run.trainer_options(cfg)
    opts.pop("look_ahead", None)                        # only the advised arm has it, whatever the run did
    if arm == "advised":
        opts["look_ahead"] = settings.train({"train": TRAIN})
    if before is None:
        t = ckpt.RollingStore(run / "rolling").latest()[1]["trainer"]
    else:
        t = torch.load(before / "end.pt", map_location="cpu", weights_only=True)
    tr = Trainer5(out / "run", cfg["run_seed"], **opts)
    try:
        tr.load(t["weights"], t["optimizer"], t.get("shuffle"))
        if t["state"]:
            tr.restore(t["state"])
        at, skipped, decided, games = tr.updates, tr.skipped, tr.decisions(), tr.games

        def version(path: Path) -> None:
            versions.save_version(path, tr.model, version=0, training_step=tr.updates)
        if before is None:
            version(out / "start.version.pt")
        tr.resume()
        spent, shown = 0.0, time.monotonic()
        while True:
            left = seconds - spent
            each = spent / (tr.updates - at) if tr.updates > at else None
            if left <= 0 or each is not None and left < each / 2:
                break
            n = chunk(left, each, every - tr.updates % every if arm == "normal" else every)
            t0 = time.monotonic()
            tr.train_updates(n)
            spent += time.monotonic() - t0
            if arm == "normal" and tr.updates % every == 0:
                version(out / "kept" / f"{tr.updates:08d}.pt")
            if time.monotonic() - shown > 60:
                shown = time.monotonic()
                say(f"  {spent / 60:5.0f} of {seconds / 60:.0f} minutes, update {tr.updates}, "
                    f"{(tr.decisions() - decided) / spent:.0f} decisions/s")
        made = {"decisions": tr.decisions() - decided, "games": tr.games - games}
        snap = tr.snapshot()
        guard.assert_finite(snap["weights"], "the weights after training")
        tr.model.load_state_dict(snap["weights"])
        version(out / "end.version.pt")
        guard.atomic_torch_save({**{k: guard._cpu(snap[k]) if k != "shuffle" else snap[k] for k in ("weights", "optimizer", "shuffle")},
                                 "state": tr.state()}, out / "end.pt")
        rows = [json.loads(x) for x in (tr.tdir / "metrics.jsonl").read_text().splitlines()]
        c = tr.actor.c
        d = {"arm": arm, "seconds": spent, "from": at, "to": tr.updates, "skipped": tr.skipped - skipped, **made,
             "decisions_per_s": made["decisions"] / spent, "entropy": [rows[0].get("train_entropy"), rows[-1].get("train_entropy")],
             "lr": rows[-1]["lr_next"], "bad": int(c["rows_nonfinite"] + c["encode_errors"]), "device": tr.device,
             "advice": tr.advice and tr.advice.summary()}
    finally:
        tr.close()
    _write(out / "block.json", d)
    return d


# ---------------------------------------------------------------------------------------------- the steps
class Trial(base.Trial):
    """switch_trial's copying, its check of the save, its guard against other runs; the steps are this file's."""

    def copies(self, d: Path) -> dict:
        rd = base.copy_run(self.a.run, self.a.main, self.project)
        n = self.a.version if self.a.version is not None else json.loads((rd / "league.json").read_text())["best"]
        if not (rd / f"versions/V{n}.pt").exists():
            raise Failed(f"{self.a.run} has no version V{n}")
        return {"commit": pin.record(rd)["commit"], "version": n}

    def step(self, name: str, f) -> dict:
        new = not self.steps.done(name)
        if new:
            self.watch()
        got = self.steps.run(name, f)
        if new:
            self.page(None)
        return got

    def page(self, stopped: str | None, changed: list | None = None) -> str:
        text = report(self.steps, self.t, stopped, changed)
        (self.a.out / "REPORT.md").write_text(text)
        return text

    # ---- matches ------------------------------------------------------------------------------------------------
    def lot(self, name: str, a: Path, b, look_a: str, look_b: str, pairs: int, seed: int, *more) -> dict:
        """One lot of a match -> {"games": {index: A's score}, ...}"""
        def f(d: Path) -> dict:
            self.run([*_python(ROOT), "-m", "vespasian.league.compare", "--a", a, "--b", b, "--look-ahead-a", look_a, "--look-ahead-b",
                      look_b, "--pairs", pairs, "--seed", seed, "--out", d / "out", *more], d / "log.txt", tree=ROOT, cwd=ROOT,
                     cap_s=self.t["match_s"])
            r = json.loads((d / "out/result.json").read_text())
            games = {str(g["index"]): g["score"] for g in map(json.loads, (d / "out/games.jsonl").read_text().splitlines())}
            if len(games) != 2 * pairs:
                raise Failed(f"{name}: {len(games)} of {2 * pairs} games ended (log: {d / 'log.txt'})")
            look = r["look_ahead"] or {}
            return {"games": games, "seconds": r["seconds"], "look": {k: look.get(k) for k in ("looked", "decisions", "ms_mean", "ms_p90")}}
        return self.step(name, f)

    def match(self, name: str, a, b, look_a: str, look_b: str, lots: int, seed: int, stop=None) -> dict:
        for i in range(lots):
            self.lot(f"{name}-{i + 1:02d}", a, b, look_a, look_b, self.t["lot"], seed + i)
            s = match_score(self.steps, name)
            say(f"  {name}: {_score(s)} after {s['pairs']} pairs")
            if stop and stop(s, i + 1, self.t):
                break
        return s

    def play(self) -> str | None:
        """-> the setting chosen, None when looking ahead is not worth it"""
        v, t = self.v1 / f"versions/V{self.steps.result('copies')['version']}.pt", self.t
        chosen = None
        if play_word(self.match("first", v, v, D1, "", t["look"], SEEDS["first"], play_stop)) == "WORTH IT":
            s = self.match("narrow", v, v, D1_NARROW, D1, t["look"], SEEDS["narrow"])
            chosen = D1_NARROW if s["high"] >= 0.5 else D1
        for i, (key, look) in enumerate((("one-narrow", D1_NARROW), ("one", D1), ("two", D2), ("three", D3))):
            self.lot(f"time-{key}", v, v, look, "", t["time_pairs"], SEEDS["time"], "--in-flight", 1)
        for key, look in (("off", ""), ("on", chosen or D1)):
            self.lot(f"bot-{key}", v, "maxdamage", look, "", t["bot"], SEEDS["bot"])
        return chosen

    def deeper(self, chosen: str | None) -> None:
        """Last of all: it is the slowest and the least likely to change anything."""
        if chosen is None:
            return
        v, t = self.v1 / f"versions/V{self.steps.result('copies')['version']}.pt", self.t
        if self.match("two", v, v, D2, chosen, t["look"], SEEDS["two"], deeper_stop)["low"] > 0.5:
            self.match("three", v, v, D3, D2, t["look"], SEEDS["three"], deeper_stop)

    # ---- training -----------------------------------------------------------------------------------------------
    def learn(self, hours: int) -> None:
        t, last = self.t, {"normal": None, "advised": None}
        for name, arm in blocks(hours):
            before = last[arm]
            # what the arm's blocks before this one trained too long or too short is evened out here
            owed = sum(t["block_s"] - b["seconds"] for b in arm_blocks(self.steps, arm, name))

            def f(d: Path, before=before, arm=arm, owed=owed) -> dict:
                self.run([*_python(ROOT), "-m", "vespasian.bench.look_ahead_trial", "_block", self.v1, d / "out", arm, before or "-",
                          t["block_s"] + owed, t["keep_every"], self.facts], d / "log.txt", tree=ROOT, cwd=self.project,
                         cap_s=3 * t["block_s"] + t["wait_s"])
                r = json.loads((d / "out/block.json").read_text())
                if r["bad"]:
                    raise Failed(f"{r['bad']} decisions went wrong in {d.name}")
                return r
            self.step(name, f)
            last[arm] = self.a.out / name / "out"
        normal, advised = (last[k] / "end.version.pt" for k in ("normal", "advised"))
        start, tag = self.a.out / "train-01-normal/out/start.version.pt", f"{hours}h"
        self.match(f"{tag}-equal-time", advised, normal, "", "", t["verdict"], SEEDS["equal-time"] + 100 * hours)
        same, near = self.at_updates(hours)
        self.step(f"{tag}-same", lambda d: {"updates": near})
        self.match(f"{tag}-equal-updates", advised, same, "", "", t["context"], SEEDS["equal-updates"] + 100 * hours)
        self.match(f"{tag}-advised-start", advised, start, "", "", t["context"], SEEDS["advised-start"] + 100 * hours)
        self.match(f"{tag}-normal-start", normal, start, "", "", t["context"], SEEDS["normal-start"] + 100 * hours)
        for arm, p in (("normal", normal), ("advised", advised)):
            self.lot(f"{tag}-bot-{arm}", p, "maxdamage", "", "", t["bot"], SEEDS["bot"])

    def at_updates(self, hours: int) -> tuple:
        """The normal arm's weights nearest to the advised arm's last update -> (file, update)."""
        names = blocks(hours)
        want = arm_blocks(self.steps, "advised")[hours - 1]["to"]
        found = {int(p.stem): p for n, arm in names if arm == "normal" for p in (self.a.out / n / "out/kept").glob("*.pt")}
        for (n, arm), b in zip([x for x in names if x[1] == "normal"], arm_blocks(self.steps, "normal")):
            found.setdefault(b["to"], self.a.out / n / "out/end.version.pt")
        near = min(found, key=lambda u: (abs(u - want), u))
        return found[near], near

    def everything(self) -> None:
        self.step("copies", self.copies)
        chosen = None
        if self.a.only != "learn":
            chosen = self.play()
        if self.a.only != "play":
            self.step("save", self.save)
            self.learn(self.a.hours)
        if self.a.only != "learn":
            self.deeper(chosen)


# ---------------------------------------------------------------------------------------------- the report
def lots_of(steps, name: str) -> list:
    out = []
    while steps.done(f"{name}-{len(out) + 1:02d}"):
        out.append(steps.result(f"{name}-{len(out) + 1:02d}"))
    return out


def match_score(steps, name: str) -> dict:
    return pooled([{int(k): v for k, v in x["games"].items()} for x in lots_of(steps, name)])


def arm_blocks(steps, arm: str, until: str | None = None) -> list:
    """The finished blocks of an arm in order, only those before the step `until`."""
    names = sorted(n for n in steps.d["steps"] if n.startswith("train-") and n.endswith(f"-{arm}") and steps.done(n))
    return [steps.result(n) for n in names if until is None or n < until]


def _score(s: dict) -> str:
    if s["score"] is None:
        return "nothing yet"
    return f"{100 * s['score']:.1f}%" + ("" if s["low"] is None else f" ({max(0.0, 100 * s['low']):.1f} to {min(100.0, 100 * s['high']):.1f})")


def _play_part(steps, t: dict) -> list:
    first = match_score(steps, "first")
    lots = len(lots_of(steps, "first"))
    out = ["## Playing: does V1 play better when it looks ahead?", ""]
    if not first["pairs"]:
        return [*out, "Not done yet.", ""]
    done = play_stop(first, lots, t)
    word = play_word(first)
    if not done:
        out += [f"**No verdict yet.** After {first['pairs']} pairs, looking 1 turn ahead scores {_score(first)}.", ""]
    elif word == "WORTH IT":
        out += [f"**WORTH IT.** Looking 1 turn ahead scored {_score(first)} against the same V1 without it. V1 played itself here, so its "
                "guess of the opponent's answers was as good as it can be: against other players expect less.", ""]
    else:
        out += [f"**{word}.** Looking 1 turn ahead scored {_score(first)} against the same V1 without it. That does not reach the "
                f"{WORTH:.0%} asked for: leave it off.", ""]
    narrow = match_score(steps, "narrow")
    if done and len(lots_of(steps, "narrow")) >= t["look"]:
        out += [f"**Use {'1 answer' if narrow['high'] >= 0.5 else '3 answers'} of the opponent** (`opp_width` {1 if narrow['high'] >= 0.5 else 3}). "
                f"One answer scored {_score(narrow)} against three"
                + (". It is not shown to be weaker, and it is faster." + (f" A loss of up to about {50 - 100 * narrow['low']:.0f} points is not ruled out."
                                                                          if narrow["low"] < 0.495 else "")
                   if narrow["high"] >= 0.5 else ": it is weaker."), ""]
    two, three = match_score(steps, "two"), match_score(steps, "three")
    if two["pairs"]:
        over = deeper_stop(two, len(lots_of(steps, "two")), t)
        out += [("**2 turns are stronger than 1.** " if two["low"] > 0.5 else "**2 turns are not shown to be stronger than 1.** ") if over
                else "2 turns against 1, not finished: ", f"2 turns scored {_score(two)} against 1 turn, over {two['pairs']} pairs.", ""]
    if three["pairs"]:
        out += [f"3 turns scored {_score(three)} against 2 turns, over {three['pairs']} pairs.", ""]
    rows = [("first", D1, "off", first), ("narrow", D1_NARROW, NAMES[D1], narrow), ("two", D2, "the chosen 1 turn", two), ("three", D3, NAMES[D2], three)]
    out += ["| Look-ahead | Against | Score (95% interval) | Pairs |", "|---|---|---|---|"]
    out += [f"| {NAMES[look]} | {b} | {_score(s)} | {s['pairs']} |" for _, look, b, s in rows if s["pairs"]]
    out += [""]
    times = [(look, steps.result(f"time-{k}")["look"]) for k, look in (("one-narrow", D1_NARROW), ("one", D1), ("two", D2), ("three", D3))
             if steps.done(f"time-{k}")]
    if times:
        out += ["| Time for a move, one game at a time | Average | Slowest tenth from |", "|---|---|---|"]
        out += [f"| {NAMES[look]} | {x['ms_mean'] / 1000:.2f} s | {x['ms_p90'] / 1000:.2f} s{' (**over 2 s: too slow**)' if x['ms_p90'] > 2000 else ''} |"
                if x["looked"] else f"| {NAMES[look]} | it never looked ahead | |" for look, x in times]
        out += [""]
    lot = lots_of(steps, "first")
    looked, all_ = (sum(x["look"][k] or 0 for x in lot) for k in ("looked", "decisions"))
    if all_:
        out += [f"It looked ahead on {looked / all_:.0%} of its turns."
                + (" On the others the position could not be rebuilt safely, and it played as without." if looked < all_ else ""), ""]
    bots = [(n, steps.result(f"bot-{k}")) for k, n in (("off", "without"), ("on", "with")) if steps.done(f"bot-{k}")]
    if bots:
        out += ["Against max-damage: " + ", ".join(f"{_score(pooled([{int(i): v for i, v in r['games'].items()}]))} {n} looking ahead" for n, r in bots)
                + f", over {len(bots[0][1]['games'])} games each. Too few to judge by.", ""]
    return out


def _tags(steps) -> list:
    return sorted({int(n.split("h-")[0]) for n in steps.d["steps"] if n.split("h-")[0].isdigit() and steps.done(n)})


def _learn_part(steps, t: dict) -> list:
    out = ["## Learning: does V1 learn more when it is trained with look-ahead?", ""]
    arms = {k: arm_blocks(steps, k) for k in ("normal", "advised")}
    if not any(arms.values()):
        return [*out, "Not done yet.", ""]
    tags = _tags(steps)
    last = tags[-1] if tags else None
    s = match_score(steps, f"{last}h-equal-time") if last else {"pairs": 0}
    if last and len(lots_of(steps, f"{last}h-equal-time")) >= t["verdict"]:
        word = learn_word(s)
        spent = f"{last} hours" if t["block_s"] == 3600 else f"{last} short blocks"
        out += [f"**{word}.** After {spent} of training each, the copy trained with look-ahead scored {_score(s)} against the copy trained as always. "
                "Neither looked ahead while playing.", ""]
        out += [{"LEARNS MORE": "This is one run of each. Repeat it with a new `--out` folder, from a later save, before you change how a model is trained.",
                 "LEARNS LESS": "Leave look-ahead out of training.",
                 "NO DIFFERENCE SHOWN": "Leave look-ahead out of training. This test finds a gain of 5 points about nine times in ten, and one of 3 points only about "
                                        "half the time. A smaller gain, or one that needs more hours, is not ruled out."}[word], ""]
        if len(tags) > 1:
            out += [f"(Training was made longer after a first look, at {', '.join(map(str, tags[:-1]))} hours. Looking twice makes a lucky result a little more likely.)", ""]
    else:
        out += ["**No verdict yet.**", ""]
    rows = []
    for k in tags:
        near = steps.result(f"{k}h-same").get("updates")
        for name, text in (("equal-time", "with look-ahead against normal, after equal time" + (" (**the verdict**)" if k == last else "")),
                           ("equal-updates", f"with look-ahead against normal at the same number of updates ({near})"),
                           ("advised-start", "with look-ahead against V1 before the test"), ("normal-start", "normal against V1 before the test")):
            m = match_score(steps, f"{k}h-{name}")
            rows += [f"| {k} | {text} | {_score(m)} | {m['pairs']} |"] if m["pairs"] else []
    if rows:
        out += ["| Hours each | Match | Score (95% interval) | Pairs |" if t["block_s"] == 3600 else "| Blocks each | Match | Score (95% interval) | Pairs |",
                "|---|---|---|---|", *rows, "",
                "If both copies are near 50% against V1 before the test, these hours taught V1 nothing either way.", ""]
    out += ["| Copy | Trained | Updates | Decisions/s | Policy entropy, first and last update |", "|---|---|---|---|---|"]
    num = lambda x: "-" if x is None else f"{x:.2f}"                                                        # noqa: E731
    rate = {}
    for k, bs in arms.items():
        if bs:
            secs = sum(b["seconds"] for b in bs)
            rate[k] = sum(b["decisions"] for b in bs) / secs
            out.append(f"| {'with look-ahead' if k == 'advised' else 'normal'} | {secs / 3600:.2f} h | {bs[-1]['to'] - bs[0]['from']} | {rate[k]:.0f} | "
                       f"{num(bs[0]['entropy'][0])}, {num(bs[-1]['entropy'][1])} |")
    out += [""]
    if len(rate) == 2 and rate["advised"]:
        out += [f"Training with look-ahead on {TRAIN['share']:.0%} of the decisions was {rate['normal'] / rate['advised']:.2f} times slower.", ""]
    if last and all(steps.done(f"{last}h-bot-{k}") for k in arms):
        out += ["Against max-damage: " + ", ".join(
            f"{_score(pooled([{int(i): v for i, v in steps.result(f'{last}h-bot-{k}')['games'].items()}]))} {n}"
            for k, n in (("normal", "normal"), ("advised", "with look-ahead"))) + ".", ""]
    return out


def report(steps, t: dict, stopped: str | None, changed: list | None = None) -> str:
    st, v1 = steps.d["settings"], steps.result("copies")
    out = ["# Does look-ahead help V1?", ""]
    if st["smoke"]:
        out += ["**A smoke run: it tests the tool. Its numbers and words mean nothing.**", ""]
    if changed:
        out += [f"**V1's folder changed while this ran** ({len(changed)} entries, such as `{changed[0]}`). This test only reads it: find out "
                "what else wrote there.", ""]
    if stopped:
        out += [f"It stopped before its end: {stopped.splitlines()[0]}. The same command goes on after the last finished step.", ""]
    out += [*_play_part(steps, t), *_learn_part(steps, t), "## What this does not say", "",
            "- Only open team sheets were played, because V1 knows no others.",
            "- Every game was V1 against V1 or a copy of it, except those against max-damage.",
            *([] if changed or changed is None else ["- Nothing was changed in V1. All of it ran on copies."]), "", "## The steps", ""]
    for name, s in sorted(steps.d["steps"].items(), key=lambda x: x[1]["started"]):
        why = f": {s['why'].splitlines()[0]}" if s.get("why") and s["status"] != "done" else ""
        out.append(f"- {name}: {s['status']}, {s.get('minutes', 0)} min{why}")
    out += ["", f"V1's best version V{v1.get('version', '?')}, code {v1.get('commit', '?')[:12]}; this code: {st['commit'][:12]}."]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------------------------- the command
def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="tools/look-ahead/mac-test.sh", description="Does look-ahead help V1, in play and in training?")
    ap.add_argument("--only", choices=("play", "learn"), help="one half (default: both)")
    ap.add_argument("--hours", type=int, default=4, help="training time for each of the two copies, an even number (default 4)")
    ap.add_argument("--version", type=int, help="the version that plays (default: V1's best)")
    ap.add_argument("--main", type=Path, default=base.MAIN, help="the folder V1 was launched from")
    ap.add_argument("--run", type=Path, help="V1's run folder (default: runs/final in the main folder)")
    ap.add_argument("--out", type=Path, help="where everything goes (default: this folder's name with -results)")
    ap.add_argument("--smoke", action="store_true", help="tiny, on the CPU: tests the tool")
    return ap


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_block"]:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit("stopped"))       # so that the trainer is closed on the way out
        run, out, arm, before, seconds, every, facts = argv[1:]
        train_block(Path(run), Path(out), arm, None if before == "-" else Path(before), float(seconds), int(every), facts)
        return 0
    ap = parser()
    a = ap.parse_args(argv)
    if a.hours < 2 or a.hours % 2:
        ap.error("--hours must be 2, 4, 6, ...: each copy trains as often first as second")
    a.main = a.main.expanduser().resolve()
    a.run = (a.run or a.main / "runs/final").expanduser().resolve()
    a.out = (a.out or ROOT.with_name(ROOT.name + "-results")).expanduser().resolve()
    a.small, a.commit, a.not_approved, a.times = a.smoke, "HEAD", False, SMOKE if a.smoke else FULL
    try:
        if missing := [x for x in (*pin.PACKAGES, *pin.ADDONS) if not (ROOT / x).exists()]:
            raise Refused(f"{', '.join(missing)} missing here: run tools/look-ahead/mac-prepare.sh first")
        ok = base.preflight(a)
        steps = base.Steps(a.out, {**ok, "main": str(a.main), "run": str(a.run), "version": a.version, "smoke": a.smoke, "times": a.times,
                                   "train": TRAIN, "kind": "look-ahead"})
    except (Refused, pin.PinError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2

    def ended(*_):
        raise KeyboardInterrupt
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, ended)
    trial = Trial(a, ok["facts"], steps)
    say(f"V1 must stay stopped while this runs. Everything goes to {a.out}; REPORT.md there is written after every step.\n"
        "Ctrl-C stops it; the same command goes on from there.")
    before, stopped, code = base.listing(a.run), None, 0
    try:
        trial.everything()
    except KeyboardInterrupt:
        stopped, code = "stopped by hand", 130
    except Exception as e:                                  # noqa: BLE001  any reason ends the trial, and is told
        stopped, code = (str(e) if isinstance(e, Failed) else f"{type(e).__name__}: {e}"), 1
    changed = base.differences(before, base.listing(a.run))
    say("\n" + trial.page(stopped, changed))
    if stopped:
        print(f"STOPPED: {stopped}", file=sys.stderr)
    say(f"The report: {a.out / 'REPORT.md'}")
    return code or (1 if changed else 0)


if __name__ == "__main__":
    raise SystemExit(main())
