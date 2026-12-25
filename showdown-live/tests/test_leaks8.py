"""The private-view search (written before the code; docs/verification/phase-8.md, Part C; checks 8.5b, 8.9a).

    showdown_live/chat.py
        WIN_CHANCE = "I think I win {x}%"; WARNING_PREFIX = "Outside my training or rarely seen in it: "
        win_chance_text(value); warning_text(entries) = WARNING_PREFIX + ", ".join(entries)
        matches_template(line) -> bool      a win-chance line or a warning line, exactly, and nothing else
    showdown_live/leaks.py
        scan(sent, *, team, odds) -> {"messages", "chat_lines", "leaks": [{"message", "what"}],
                                      "template_violations": [line], "passed"}
            sent: every raw message the bot sent on its connection ("<room>|<text>"); a chat line is text that is not
            a command (does not start with "/"). The bot's own team upload ("|/utm ...") is excluded [reading 7].
            team: the bot's packed team (Showdown's packed format); odds: the game's odds.jsonl lines.
            A leak is any of the team's natures (as a word on its own, not inside a move, item or ability name such
            as "Calm Mind"), its Stat Points or IVs as Showdown writes them, its exact stats, or any of its odds (an
            option's chance as a percent or a decimal) in any sent message.
"""
from __future__ import annotations

import pytest

TEAM = ("Incineroar||sitrusberry|intimidate|fakeout,flareblitz,partingshot,knockoff|Careful|32,,2,,32,|M||||]"
        "Whimsicott||focussash|prankster|tailwind,moonblast,encore,calmmind|Timid|2,,,,32,32|F||||")
ODDS = [{"q": 3, "n": 4, "kind": "turn", "turn": 1, "probs": [0.4213, 0.3307, 0.2, 0.048], "value": 0.625,
         "mode": "trimmed", "i": 0, "passes": 1}]
ROOM = "battle-gen9championsvgc2026regmd-7"


def clean():
    return [
        "|/trn Vespasian,0,",
        "|/utm " + TEAM,                       # the team upload: excluded
        "|/accept localhuman",
        f"{ROOM}|/acceptopenteamsheets",
        f"{ROOM}|I think I win 63%",
        f"{ROOM}|Outside my training or rarely seen in it: Calm Mind, Pikachu",
        f"{ROOM}|/choose team 12",
        f"{ROOM}|/choose move 1 2, move 2",
    ]


def test_templates():
    from showdown_live import chat

    assert chat.matches_template("I think I win 63%")
    assert chat.matches_template(chat.warning_text(["Calm Mind", "Pikachu"]))
    for bad in ("I think I win 63% (Fake Out 42%)", "I think I win 63.4%", "i think i win 63%", "gg",
                "I think you will use Protect", "I think I win 101%", ""):
        assert not chat.matches_template(bad), bad


def test_clean_transcript_passes():
    from showdown_live import leaks

    rep = leaks.scan(clean(), team=TEAM, odds=ODDS)
    assert rep["passed"], rep
    assert rep["leaks"] == [] and rep["template_violations"] == []
    assert rep["chat_lines"] == 2
    assert rep["messages"] == len(clean()) - 1   # the upload is not counted


@pytest.mark.parametrize("planted,what", [
    (f"{ROOM}|my Incineroar is Careful", "nature"),
    (f"{ROOM}|/choose move 1 2, move 2 Timid", "nature"),
    (f"{ROOM}|32 HP / 2 Def / 32 SpD", "stat points"),
    (f"{ROOM}|I think I win 63% (Fake Out 42%)", "odds"),
    (f"{ROOM}|0.4213", "odds"),
])
def test_planted_leaks_are_found(planted, what):
    from showdown_live import leaks

    rep = leaks.scan(clean() + [planted], team=TEAM, odds=ODDS)
    assert not rep["passed"]
    assert any(planted == x["message"] for x in rep["leaks"]) or planted.split("|", 1)[1] in rep["template_violations"]
    if rep["leaks"]:
        assert any(what in x["what"] for x in rep["leaks"]), rep


def test_a_move_named_like_a_nature_is_not_a_leak():
    from showdown_live import leaks

    rep = leaks.scan(clean() + [f"{ROOM}|Outside my training or rarely seen in it: Calm Mind"],
                     team=TEAM.replace("Timid", "Calm"), odds=ODDS)
    assert rep["passed"], rep


def test_chat_outside_the_templates_fails():
    from showdown_live import leaks

    rep = leaks.scan(clean() + [f"{ROOM}|good luck!"], team=TEAM, odds=ODDS)
    assert not rep["passed"] and rep["template_violations"] == ["good luck!"]
