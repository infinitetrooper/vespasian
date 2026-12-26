"""The trial of look-ahead on a copy of V1 (vespasian/bench/look_ahead_trial.py): its rules, the order of its training, what it
goes on with after a stop, and its page. The whole trial on real code is `--smoke`, by hand (docs/look-ahead-mac-test.md).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from vespasian.bench import look_ahead_trial as T
from vespasian.bench import switch_trial as base

F = T.FULL


def s(mid, half):
    return {"score": mid / 100, "low": (mid - half) / 100, "high": (mid + half) / 100, "pairs": 500, "games": 1000}


@pytest.mark.parametrize("score, word", [
    (s(69, 3), "WORTH IT"), (s(55, 3), "WORTH IT"), (s(54.9, 3), "SMALL GAIN"), (s(55, 5), "NO GAIN SHOWN"), (s(50, 3), "NO GAIN SHOWN"), (s(45, 3), "WORSE")])
def test_the_word_for_play(score, word):
    assert T.play_word(score) == word


@pytest.mark.parametrize("score, word", [
    (s(56, 2), "LEARNS MORE"), (s(53, 2), "LEARNS MORE"), (s(52.9, 2), "NO DIFFERENCE SHOWN"), (s(53, 3), "NO DIFFERENCE SHOWN"),
    (s(50, 2), "NO DIFFERENCE SHOWN"), (s(47.1, 2), "NO DIFFERENCE SHOWN"), (s(47, 2), "LEARNS LESS"), (s(40, 2), "LEARNS LESS")])
def test_the_word_for_training_is_the_same_both_ways(score, word):
    assert T.learn_word(score) == word


def test_when_a_match_stops_early():
    assert not T.play_stop(s(69, 6), 1, F) and T.play_stop(s(69, 6), 2, F)                      # clearly above
    assert T.play_stop(s(50, 4.3), 2, F) and not T.play_stop(s(52, 4.3), 2, F)                  # can hardly reach 55% any more
    assert not T.play_stop(s(57, 3), 4, F) and T.play_stop(s(57, 3), 5, F)
    assert not T.deeper_stop(s(49, 4), 1, F) and T.deeper_stop(s(49, 4), 2, F) and not T.deeper_stop(s(51, 4), 4, F) and T.deeper_stop(s(51, 4), 5, F)


def test_lots_are_pooled_by_pair_not_mixed():
    r = T.pooled([{0: 1.0, 1: 0.0, 2: 1.0, 3: 1.0}, {0: 0.0, 1: 0.0}])
    assert r["pairs"] == 3 and r["score"] == 0.5
    assert T.pooled([])["score"] is None


def test_both_copies_train_as_long_and_a_longer_test_goes_on_from_the_shorter():
    two, four, eight = (T.blocks(h) for h in (2, 4, 8))
    assert [a for _, a in four] == ["normal", "advised", "advised", "normal"] * 2
    assert eight[:8] == four and four[:4] == two and len({n for n, _ in eight}) == 16
    assert two == [("train-01-normal", "normal"), ("train-01-advised", "advised"), ("train-02-advised", "advised"), ("train-02-normal", "normal")]


def test_a_block_ends_as_near_to_its_time_as_whole_updates_allow():
    assert T.chunk(3600, None, 10) == 1 and T.chunk(3600, 28, 10) == 10 and T.chunk(100, 28, 10) == 4 and T.chunk(15, 28, 10) == 1


# ------------------------------------------------------------------------------------------------ the steps, with made-up games
class Made(T.Trial):
    """The real order of the steps; no game is played and nothing is trained."""

    def __init__(self, out: Path, steps, scores: dict, hours=2, only=None, broken=()):
        self.a = type("A", (), {"out": out, "hours": hours, "only": only, "version": None})
        self.steps, self.t, self.v1, self.scores, self.broken, self.did = steps, F, out / "copy", scores, set(broken), []
        self.facts, self.project = "production", out

    def watch(self):
        pass

    def copies(self, d):
        return {"commit": "c" * 40, "version": 7}

    def save(self, d):
        return {}

    def lot(self, name, a, b, look_a, look_b, pairs, seed, *more):
        def f(d):
            self.did.append((name, str(a), str(b), look_a, look_b, seed))
            wins = round(pairs * self.scores.get(name.rpartition("-")[0], 0.5))
            return {"games": {str(i): float(i // 2 < wins) for i in range(2 * pairs)}, "seconds": 1.0,
                    "look": {"looked": 90, "decisions": 100, "ms_mean": 300.0, "ms_p90": 2500.0 if "three" in name else 500.0}}
        return self.step(name, f)

    def run(self, cmd, log, **k):
        _, run, out, arm, before, seconds, every, facts = cmd[cmd.index("vespasian.bench.look_ahead_trial") + 1:]
        name = log.parent.name
        if name in self.broken:
            self.broken.remove(name)
            raise T.Failed("the Mac was needed\nmore")
        self.did.append((name, before if before == "-" else before.parent.name, round(seconds)))
        at = 4000 if before == "-" else json.loads((before / "block.json").read_text())["to"]
        to = at + (128 if arm == "normal" else 60)
        (out / "kept").mkdir(parents=True)
        for u in range(at + 1, to + 1):
            if arm == "normal" and u % 10 == 0:
                (out / f"kept/{u:08d}.pt").write_text("")
        T._write(out / "block.json", {"arm": arm, "seconds": 3610.0, "from": at, "to": to, "decisions": 361_000 * (2 if arm == "normal" else 1), "bad": 0,
                                      "entropy": [1.0, 1.1]})


def steps_at(out, smoke=False):
    return base.Steps(out, {"commit": "d" * 40, "smoke": smoke})


def names(trial, *starts):
    return [x[0] for x in trial.did if x[0].startswith(starts)]


def test_v1_that_gains_nothing_gets_a_short_test_and_a_plain_page(tmp_path):
    t = Made(tmp_path / "t", steps_at(tmp_path / "t"), {"first": 0.45})
    t.everything()
    assert names(t, "first") == ["first-01", "first-02"] and not names(t, "narrow", "two", "three")
    page = (tmp_path / "t/REPORT.md").read_text()
    assert "**NO GAIN SHOWN.**" in page and "**NO DIFFERENCE SHOWN.**" in page and "2.00 times slower" in page and "2.50 s (**over 2 s" in page
    assert "looked ahead on 90% of its turns" in page and "Against max-damage" in page
    for word in ("battery", "plug", "awake"):
        assert word not in page.lower()


def test_v1_that_gains_goes_deeper_only_as_far_as_it_pays(tmp_path):
    t = Made(tmp_path / "a", steps_at(tmp_path / "a"), {"first": 0.69, "narrow": 0.5, "two": 0.45}, only="play")
    t.everything()
    assert len(names(t, "first")) == 2 and len(names(t, "narrow")) == 5 and len(names(t, "two")) == 2 and not names(t, "three", "train")
    assert {x[3:5] for x in t.did if x[0].startswith("two")} == {(T.D2, T.D1_NARROW)}
    page = (tmp_path / "a/REPORT.md").read_text()
    assert "**WORTH IT.**" in page and "**Use 1 answer" in page and "2 turns are not shown to be stronger" in page
    t = Made(tmp_path / "b", steps_at(tmp_path / "b"), {"first": 0.69, "narrow": 0.4, "two": 0.6, "three": 0.6}, only="play")
    t.everything()
    assert len(names(t, "three")) == 5 and {x[3:5] for x in t.did if x[0].startswith("two")} == {(T.D2, T.D1)}
    page = (tmp_path / "b/REPORT.md").read_text()
    assert "**Use 3 answers" in page and "**2 turns are stronger than 1.**" in page and "3 turns scored" in page


def test_training_goes_on_after_a_stop_and_can_be_made_longer(tmp_path):
    out = tmp_path / "t"
    t = Made(out, steps_at(out), {"2h-equal-time": 0.6, "4h-equal-time": 0.4}, only="learn", broken=["train-02-advised"])
    with pytest.raises(T.Failed):
        t.everything()
    assert "**No verdict yet.**" in t.page("the Mac was needed") and names(t, "train") == ["train-01-normal", "train-01-advised"]
    t = Made(out, steps_at(out), t.scores, only="learn")
    t.everything()
    assert [x for x in t.did if x[0].startswith("train")] == [("train-02-advised", "train-01-advised", 3590), ("train-02-normal", "train-01-normal", 3590)]
    page = (out / "REPORT.md").read_text()
    assert "**LEARNS MORE.**" in page and "After 2 hours" in page and "Not done yet" in page
    same = next(x for x in t.did if x[0].startswith("2h-equal-updates"))
    assert same[2].endswith("train-01-normal/out/kept/00004120.pt")                 # the advised copy is at 4000 + 2 * 60
    t = Made(out, steps_at(out), t.scores, hours=4, only="learn")
    t.everything()
    assert names(t, "train") == ["train-03-normal", "train-03-advised", "train-04-advised", "train-04-normal"]
    assert len(names(t, "4h-equal-time")) == 10 and not names(t, "2h")
    page = (out / "REPORT.md").read_text()
    assert page.count("**the verdict**") == 1 and page.index("- copies:") < page.index("- train-01-normal:") < page.index("- 2h-equal-time-01:") < page.index("- 4h-equal-time-01:")
    assert "Nothing was changed" not in page and "Nothing was changed" in t.page(None, [])
    assert "**LEARNS LESS.**" in page and "after a first look, at 2 hours" in page and "**LEARNS MORE.**" not in page


def test_no_two_matches_share_a_seed(tmp_path):
    out = tmp_path / "t"
    t = Made(out, steps_at(out), {"first": 0.56, "narrow": 0.5, "two": 0.6, "three": 0.6})
    t.everything()
    for h in (4, 12):
        t.a.hours = h
        t.everything()
    seeds = [x[5] for x in t.did if len(x) == 6 and not x[0].startswith("time") and "bot" not in x[0]]
    assert len(seeds) == len(set(seeds))


def test_wrong_hours_and_a_folder_that_is_not_ready_are_refused(tmp_path, monkeypatch, capsys):
    for h in ("3", "0"):
        with pytest.raises(SystemExit):
            T.main(["--hours", h])
    monkeypatch.setattr(T, "ROOT", tmp_path)
    assert T.main(["--main", str(tmp_path / "m"), "--out", str(tmp_path / "o")]) == 2
    assert "mac-prepare" in capsys.readouterr().err and not (tmp_path / "o").exists()
