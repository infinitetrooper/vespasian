"""Rated games in vespasian/bot/results.py (phase 10, part D): Bo1 and Bo3 apart, open and closed sheets apart,
forfeits apart, the first and the last rating. Planted ladder.jsonl files; no server."""
import json

from vespasian.bot.results import format_ladder_summary, format_summary, ladder_summary, summarize


def _write(base, *rows):
    with (base / "ladder.jsonl").open("a") as f:
        for i, (is_set, sheets, won, ended, before, after) in enumerate(rows):
            f.write(json.dumps({"t": i, "format": "x", "set": is_set, "room": f"r{i}", "rooms": [f"r{i}"],
                                "opponent": "foe", "sheets": sheets, "off_training": sheets == "closed", "won": won,
                                "ended": ended, "rating_before": before, "rating_after": after,
                                "resumed": False}) + "\n")


def test_every_kind_is_counted_apart(tmp_path):
    _write(tmp_path,
           (False, "open", True, "win", 1000, 1040),
           (False, "open", False, "win", 1040, 1020),
           (True, "open", True, "win", 1000, 1050),
           (False, "closed", False, "win", 1020, 1000),
           (False, "open", None, "tie", 1000, 1000),
           (False, "unknown", True, "forfeit", 1000, 1030),
           (False, "open", False, "timeout", 1030, 1010),
           (True, "open", True, "forfeit", 1050, 1090),
           (False, "open", None, "dropped", None, None))
    s = ladder_summary(tmp_path)
    count = lambda g: (g["games"], g["won"], g["lost"], g["tied"])
    assert count(s["bo1"]["open"]) == (3, 1, 1, 1) and s["bo1"]["open"]["win_rate"] == 0.5
    assert count(s["bo1"]["closed"]) == (1, 0, 1, 0)
    assert count(s["bo1"]["forfeits"]) == (2, 1, 1, 0)
    assert s["bo1"]["unfinished"] == 1
    assert (s["bo1"]["first_rating"], s["bo1"]["last_rating"]) == (1000, 1010)
    assert count(s["bo3"]["open"]) == (1, 1, 0, 0) and count(s["bo3"]["forfeits"]) == (1, 1, 0, 0)
    assert (s["bo3"]["first_rating"], s["bo3"]["last_rating"]) == (1000, 1090)
    text = "\n".join(format_ladder_summary(s))
    assert "Rated Bo1: rating 1000 at the start, 1010 now" in text
    assert "open team sheets: 3 games, 1 won, 1 lost, 1 drawn (win rate 50.0%)" in text
    assert "Rated Bo3: rating 1000 at the start, 1090 now" in text and "1 sets" in text


def test_no_rating_seen_is_said_not_guessed(tmp_path):
    _write(tmp_path, (False, "open", True, "win", None, None))
    s = ladder_summary(tmp_path)
    assert s["bo1"]["first_rating"] is None and s["bo1"]["last_rating"] is None
    assert format_ladder_summary(s)[0] == "Rated Bo1: no rating seen"


def test_without_rated_games_the_summary_is_what_it_was(tmp_path):
    assert format_ladder_summary(ladder_summary(tmp_path)) == []
    before = format_summary(summarize(tmp_path))
    _write(tmp_path, (False, "open", True, "win", 1000, 1040))
    assert format_summary(summarize(tmp_path)) == before


def test_a_game_that_was_dropped_and_then_resumed_counts_once(tmp_path):
    _write(tmp_path, (False, "open", None, "dropped", None, None), (False, "open", True, "win", 1000, 1040))
    f = tmp_path / "ladder.jsonl"
    f.write_text(f.read_text().replace("r1", "r0"))
    s = ladder_summary(tmp_path)["bo1"]
    assert s["unfinished"] == 0 and s["open"]["won"] == 1 and s["first_rating"] == 1000
