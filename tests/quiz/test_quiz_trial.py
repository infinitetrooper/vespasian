"""The learning trial's side-quiz arms (T, G, H), its hours below one and --no-maxdamage. The stages are faked, as in
tests/phase5/test_learn_trial5.py; the real ones run with --smoke."""
from __future__ import annotations

import json

import pytest

from tests.phase5.test_learn_trial5 import Fake, _train, alone  # noqa: F401 - alone is a fixture
from vespasian.bench import learn_trial as L
from vespasian.model5 import quiz


def plan_of(*argv):
    return L.make_plan(L.parser().parse_args([str(x) for x in argv]))


@pytest.mark.parametrize("mode", ["real", "smoke", "rehearse"])
def test_a_quiz_arm_is_arm_a_and_its_quiz(mode):
    a = L.arm_options("A", mode)
    assert "quizzes" not in a and all("quizzes" not in L.arm_options(x, mode) for x in "BCD")
    for x, name in (("T", "turn"), ("G", "game"), ("H", "hidden")):
        o = L.arm_options(x, mode)
        assert o.pop("quizzes") == [name] and quiz.check([name]) and o == a
    assert L.arms_of("ATGH") == [(x, x) for x in "ATGH"] and L.arms_of("a,t,T") == [("A", "A"), ("T", "T"), ("T2", "T")]
    assert [x for _, x in plan_of()["arms"]] == list("ABCD")                        # a plain start has none
    json.dumps(plan_of("--arms", "ATGH")["settings"])


def test_a_part_of_an_hour_has_copies_of_itself_too():
    p = plan_of("--arms", "ATGH", "--hours", 0.3334, "--pairs", 500, "--no-maxdamage")
    assert p["hours"] == 0.3334 and p["past_every_s"] == pytest.approx(400, abs=0.1) and p["pairs"] == 500
    assert plan_of("--hours", 1)["past_every_s"] == plan_of()["past_every_s"] == 900
    assert L.seconds_of(p) < 1.75 * 3600


def test_without_the_max_damage_matches():
    assert L.stages_of(L.arms_of("ATG"), False) == [("train", "A"), ("train", "T"), ("train", "G"), ("arm-a", "T"), ("arm-a", "G")]
    p, q = plan_of("--arms", "AT", "--no-maxdamage"), plan_of("--arms", "AT")
    assert L.plan_stages(p) == [("train", "A"), ("train", "T"), ("arm-a", "T")] and L.seconds_of(p) < L.seconds_of(q)
    assert L.plan_stages(q) == L.stages_of(L.arms_of("AT")) == L.plan_stages({k: v for k, v in q.items() if k != "maxdamage"})


QUIZ = {"quiz_turn_loss": 0.8, "quiz_turn_hp_loss": 1.0, "quiz_turn_hp_acc": 0.812, "quiz_turn_hp_base": 0.75, "quiz_turn_hp_labels": 9,
        "quiz_turn_first_acc": 0.5, "quiz_turn_first_base": 0.3, "quiz_turn_field_acc": None, "quiz_turn_field_base": None}


def test_the_whole_trial_its_table_and_its_resume(alone, tmp_path, monkeypatch, capsys):  # noqa: F811
    out = tmp_path / "o"
    monkeypatch.setattr(L, "check_machine", lambda mode: None)

    class Quizzed(Fake):
        def __call__(self, cmd):
            got = super().__call__(cmd)
            if self.ran[-1] == ("train", "T") and got[0] == 0:
                _train(self.out, "T", final_quiz=QUIZ)
            return got

    first = Quizzed(out, stop_at=("train", "B"))
    monkeypatch.setattr(L, "_one", first)
    argv = ["--out", str(out), "--arms", "ATB", "--hours", "0.3334", "--no-maxdamage"]
    assert L.main(argv) == 1
    assert L.main(["--resume", str(out), "--no-maxdamage"]) == L.EXIT_REFUSED              # the plan has it already
    second = Quizzed(out)
    monkeypatch.setattr(L, "_one", second)
    assert L.main(["--resume", str(out)]) == 0
    assert first.ran + second.ran == [("train", "A"), ("train", "T"), ("train", "B"), ("train", "B"), ("arm-a", "T"), ("arm-a", "B")]
    text = (out / "table.txt").read_text()
    assert "T   turn: hp 81.2% (75.0), first 50.0% (30.0), field -" in text and "Side quizzes: " in text
    assert "none against max-damage" in capsys.readouterr().out and max(map(len, text.splitlines())) <= 170
    s = json.loads((out / "summary.json").read_text())
    assert s["finished"] and s["arms"]["T"]["train"]["final_quiz"] == QUIZ and "vs_maxdamage" not in s["arms"]["T"]


def test_the_last_updates_answers_are_kept():
    row = {"training_s": 1.0, "lr": 1e-4, "value_loss": 0.1, "pred_acc": 0.4, "decisions": 5}
    s = L.final_numbers([{**row, "quiz_turn_hp_acc": 0.1}, {**row, "quiz_turn_hp_acc": 0.9, "quiz_turn_hp_base": 0.8}], 1.0)
    assert s["final_quiz"] == {"quiz_turn_hp_acc": 0.9, "quiz_turn_hp_base": 0.8}
    assert "final_quiz" not in L.final_numbers([row], 1.0) and "final_quiz" not in L.final_numbers([], 1.0)


def test_a_table_without_quizzes_has_no_word_of_them(tmp_path):
    _train(tmp_path, "A")
    assert "quiz" not in L.table(tmp_path, {"arms": [["A", "A"]], "mode": "real"}).lower()
