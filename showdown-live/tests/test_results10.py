"""Rated games in showdown_live/results.py (phase 10, part D): Bo1 and Bo3 apart, open and closed sheets apart,
forfeits apart, the first and the last rating. Planted ladder.jsonl files; no server."""
import json

from showdown_live.results import format_ladder_summary, format_summary, ladder_summary, summarize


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


# ------------------------------------------------------------------------------------------------- per model
def _lines(f, *rows):
    with f.open("a") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def _rated(room, model, won, *, sheets="closed", ended="win", before=1000, after=1010, bo3=False, resumed=False):
    return {"set": bo3, "room": room, "sheets": sheets, "won": won, "ended": ended, "rating_before": before,
            "rating_after": after, "resumed": resumed, "model": model, "model_sha": f"{model}abcdef012345"}


def _played(room, model, won, *, sheets="open", rated=False, folder=None):
    return {"room": room, "sheets": sheets, "won": won, "ended": "win", "rated": rated, "folder": folder or room,
            "model": model, "model_sha": f"{model}abcdef012345"}


def test_each_model_has_its_own_results_and_challenges_are_apart(tmp_path):
    from showdown_live.results import by_model, format_by_model

    _lines(tmp_path / "ladder.jsonl", _rated("a", "V5", True, after=1040), _rated("b", "V6", False, before=1040, after=1020),
           _rated("c", "V6", True, sheets="open", before=1020, after=1061),
           _rated("d", "V6", True, ended="forfeit", before=1061, after=1070),
           _rated("s", "V6", True, bo3=True, before=1000, after=1030))
    _lines(tmp_path / "results.jsonl", {"room": "old", "sheets": "open", "won": True, "ended": "win"},
           _played("a", "V5", True, rated=True), _played("b", "V6", False, rated=True, sheets="closed"),
           _played("x", "V6", True), _played("y", "V6", False, sheets="closed"))
    m = by_model(tmp_path)
    assert list(m) == ["unknown", "V5 (V5abcdef0123)", "V6 (V6abcdef0123)"]          # newest last
    v6 = m["V6 (V6abcdef0123)"]
    assert (v6["challenges"]["open"]["games"], v6["challenges"]["closed"]["games"]) == (1, 1)
    assert v6["rated"]["bo1"]["open"]["won"] == 1 and v6["rated"]["bo1"]["forfeits"]["won"] == 1
    assert m["unknown"]["challenges"]["open"]["won"] == 1
    assert m["V5 (V5abcdef0123)"]["challenges"]["open"]["games"] == 0
    text = "\n".join(format_by_model(tmp_path))
    assert "Model V6 (V6abcdef0123)\n  Rated bo1: 3 games, 2 won, 1 lost (67%); open sheets 1, closed sheets 1 " \
           "(off-training), ended by a forfeit or the timer 1; rating 1040 -> 1070\n" in text
    assert "  Rated bo3: 1 set, 1 won, 0 lost (100%); closed sheets 1 (off-training); rating 1000 -> 1030" in text
    assert "  Challenges: 2 games, 1 won, 1 lost (50%); open sheets 1, closed sheets 1 (off-training)" in text
    assert text.endswith("Account rating now (last seen): bo1 1070, bo3 1030")


def test_closed_games_are_called_off_training_only_where_they_were(tmp_path):
    """MD V2: a model that trained on closed sheets has "off_training" false in its closed games."""
    from showdown_live.results import format_by_model

    on, off = {"off_training": False}, {"off_training": True}
    _lines(tmp_path / "ladder.jsonl", {**_rated("a", "V2", True), **on}, {**_rated("b", "V2", False), **off},
           {**_rated("s", "V2", True, bo3=True), **on})
    _lines(tmp_path / "results.jsonl", {**_played("x", "V2", True, sheets="closed"), **on},
           {**_played("y", "V1", True, sheets="closed"), **off})
    text = "\n".join(format_by_model(tmp_path))
    assert "Rated bo1: 2 games, 1 won, 1 lost (50%); closed sheets 2 (1 off-training); rating" in text
    assert "Rated bo3: 1 set, 1 won, 0 lost (100%); closed sheets 1; rating" in text
    assert "Challenges: 1 game, 1 won, 0 lost (100%); closed sheets 1\n" in text
    assert "Challenges: 1 game, 1 won, 0 lost (100%); closed sheets 1 (off-training)\n" in text
    rated = "\n".join(format_ladder_summary(ladder_summary(tmp_path)))
    assert "  closed team sheets (1 off-training): 2 games" in rated and "  closed team sheets: 1 sets" in rated
    one = format_summary(summarize(tmp_path, lambda x: x["model"] == "V2"))[1]
    assert one == "Closed team sheets: 1 games, 1 won, 0 lost, 0 drawn (win rate 100.0%)"


def test_a_game_dropped_under_one_model_and_finished_under_another_counts_once(tmp_path):
    from showdown_live.results import by_model

    _lines(tmp_path / "ladder.jsonl", _rated("a", "V5", None, ended="dropped", before=None, after=None),
           _rated("a", "V6", True, resumed=True))
    m = by_model(tmp_path)
    assert m["V5 (V5abcdef0123)"]["rated"]["bo1"]["unfinished"] == 0
    assert m["V6 (V6abcdef0123)"]["rated"]["bo1"]["closed"]["won"] == 1


def test_a_game_finished_by_another_model_is_marked_where_it_counts(tmp_path):
    from showdown_live.results import format_by_model

    by = {"resumed_by": {"model": "V6", "model_sha": "x"}}
    _lines(tmp_path / "ladder.jsonl", _rated("a", "V5", None, ended="dropped", before=None, after=None),
           {**_rated("a", "V5", None, ended="dropped", resumed=True, before=None, after=None), **by},
           {**_rated("a", "V5", True, resumed=True), **by}, _rated("b", "V5", True))
    _lines(tmp_path / "results.jsonl", {**_played("a", "V5", True, rated=True), **by}, {**_played("c", "V5", True), **by})
    text = "\n".join(format_by_model(tmp_path))
    assert "V6" not in text and "Rated bo1: 2 games, 2 won" in text
    assert "rating 1000 -> 1010; finished by another model 1\n" in text
    assert "Challenges: 1 game, 1 won, 0 lost (100%); open sheets 1; finished by another model 1\n" in text


def test_a_game_in_a_second_folder_is_not_called_uncounted(tmp_path):
    for d in ("a", "a-r2"):
        (tmp_path / d).mkdir()
    (tmp_path / "a-r2" / "result.json").write_text(json.dumps({"room": "a", "ended": "win", "rated": False}))
    _lines(tmp_path / "results.jsonl", _played("a", "V6", True, folder="a-r2"))
    assert summarize(tmp_path)["not_counted"] == 0


def test_no_games_at_all_is_said(tmp_path):
    from showdown_live.results import format_by_model

    assert format_by_model(tmp_path) == [f"no saved games in {tmp_path}"]
    assert format_by_model(tmp_path / "none") == [f"no saved games in {tmp_path / 'none'}"]
