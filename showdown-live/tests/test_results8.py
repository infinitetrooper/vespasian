"""showdown_live/results.py: open-sheet and closed-sheet games are counted apart (user decision 2026-12-18) and every
number is read, never guessed. Planted games folders; no server."""
import json

from showdown_live.results import format_summary, summarize


def _game(base, room, *, sheets, winner, won=None, ended="win", counted=True, line_has=True):
    d = base / room
    d.mkdir(parents=True)
    (d / "result.json").write_text(json.dumps({"room": room, "bot": "Vespasian", "winner": winner, "ended": ended,
                                               "sheets": sheets, "off_training": sheets == "closed",
                                               "counted": counted}))
    if counted:
        line = {"room": room, "winner": winner, "ended": ended}
        if line_has:
            line.update(sheets=sheets, off_training=sheets == "closed", won=won)
        with (base / "results.jsonl").open("a") as f:
            f.write(json.dumps(line) + "\n")


def test_open_and_closed_are_counted_apart(tmp_path):
    _game(tmp_path, "r1", sheets="open", winner="Vespasian", won=True)
    _game(tmp_path, "r2", sheets="open", winner="Someone", won=False)
    _game(tmp_path, "r3", sheets="open", winner="Vespasian", won=True)
    _game(tmp_path, "r4", sheets="closed", winner="Someone", won=False)
    _game(tmp_path, "r5", sheets="closed", winner="", ended="tie")
    _game(tmp_path, "r6", sheets="open", winner="Someone", ended="forfeit", counted=False)
    s = summarize(tmp_path)
    assert (s["open"]["games"], s["open"]["won"], s["open"]["lost"], s["open"]["tied"]) == (3, 2, 1, 0)
    assert abs(s["open"]["win_rate"] - 2 / 3) < 1e-12
    assert (s["closed"]["games"], s["closed"]["won"], s["closed"]["lost"], s["closed"]["tied"]) == (2, 0, 1, 1)
    assert s["closed"]["win_rate"] == 0.25
    assert sorted(s["open"]["rooms"]) == ["r1", "r2", "r3"] and sorted(s["closed"]["rooms"]) == ["r4", "r5"]
    assert s["not_counted"] == 1
    text = "\n".join(format_summary(s))
    assert "Open team sheets: 3 games, 2 won, 1 lost, 0 drawn (win rate 66.7%)" in text
    assert "Closed team sheets (off-training" in text and "win rate 25.0%" in text


def test_old_lines_are_read_from_the_game_folder(tmp_path):
    # a results line without sheets / won: both come from the game's own result.json
    _game(tmp_path, "r1", sheets="closed", winner="Vespasian", line_has=False)
    _game(tmp_path, "r2", sheets="open", winner="Other", line_has=False)
    s = summarize(tmp_path)
    assert s["closed"]["won"] == 1 and s["closed"]["rooms"] == ["r1"]
    assert s["open"]["lost"] == 1 and s["open"]["rooms"] == ["r2"]


def test_a_result_that_cannot_be_read_is_unknown_not_a_draw(tmp_path):
    _game(tmp_path, "r1", sheets="open", winner="Vespasian", line_has=False)
    (tmp_path / "r1" / "result.json").write_text("{not json")
    s = summarize(tmp_path)
    assert s["open"]["unknown"] == 1 and s["open"]["tied"] == 0 and s["open"]["win_rate"] is None
    assert "1 with no result recorded" in "\n".join(format_summary(s))


def test_no_games(tmp_path):
    s = summarize(tmp_path)
    assert s["open"]["games"] == 0 and s["closed"]["games"] == 0 and s["not_counted"] == 0
    assert format_summary(s)[0] == "Open team sheets: no games yet"
