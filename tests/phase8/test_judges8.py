"""The judges `verify phase-8` applies to saved game folders (Part C; checks 8.0c, 8.4b, 8.5a, 8.5b, 8.8b, 8.9a).

The saved folders here are made by the real brain on real positions (Phase 4's tools), one game per side, written the
way the bot client writes them (reading 8); the parts of a folder the client adds (sent messages, decisions,
result.json) are written by the test. Each judge is shown to pass on a clean folder and to catch a planted fault.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

TEAM = ("Incineroar||sitrusberry|intimidate|fakeout,flareblitz,partingshot,knockoff|Careful|32,,2,,32,|M||||]"
        "Whimsicott||focussash|prankster|tailwind,moonblast,encore,calmmind|Timid|2,,,,32,32|F||||")


def _game(brain, rows, room, games: Path) -> Path:
    """One saved game: the brain's odds.jsonl, plus the client's sent.jsonl, decisions.jsonl, result.json."""
    sent, decisions = [f"|/utm {TEAM}", f"{room}|/acceptopenteamsheets"], []
    for q, r in enumerate(rows):
        kind = "preview" if r["obs4"].get("preview") else "turn"
        head = {"t": "decide", "g": room, "q": q, "n": r["n"], "kind": kind,
                "turn": 0 if kind == "preview" else int(r["obs4"].get("turn") or 0)}
        rep = brain.decide(head, r["block"])
        if rep["chat"]:
            sent.append(f"{room}|{rep['chat']}")
        sent.append(f"{room}|/choose default")
        decisions.append({"q": q, "kind": kind, "n": r["n"], "natureFiltered": True, "unmarked_facts": 0,
                          "reply_s": 0.01})
    d = games / room
    (d / "sent.jsonl").write_text("".join(json.dumps(x) + "\n" for x in sent))
    (d / "decisions.jsonl").write_text("".join(json.dumps(x) + "\n" for x in decisions))
    (d / "battle.log").write_text("|init|battle\n")
    (d / "result.json").write_text(json.dumps({"room": room, "format": "gen9championsvgc2026regmd", "winner": "x",
                                               "ended": "win", "sheets": "open", "counted": True, "team": TEAM}))
    return d


@pytest.fixture(scope="module")
def saved(tmp_path_factory, bot_rows, tiny_model):
    from vespasian.bot.brain import Brain

    games = tmp_path_factory.mktemp("games")
    b = Brain(tiny_model, games_dir=games, seed=11)
    multi = [r for r in bot_rows if r["n"] > 1 and r["meta"]["game"] == 0 and r["meta"]["side"] == "p1"]
    return _game(b, multi, "battle-gen9championsvgc2026regmd-1", games)


def test_read_game_and_missing_files(saved, tmp_path):
    from vespasian.verify.phase8 import read_game

    g = read_game(saved)
    assert g["missing"] == [] and g["team"] == TEAM and g["odds"] and g["decisions"]
    (tmp_path / "battle-x-1").mkdir()
    assert read_game(tmp_path / "battle-x-1")["missing"] == ["battle.log", "odds.jsonl", "decisions.jsonl",
                                                            "sent.jsonl", "result.json"]


def test_one_pass_judge(saved):
    from vespasian.verify.phase8 import one_pass_from_odds, read_game

    g = read_game(saved)
    r = one_pass_from_odds([g])
    assert r["passed"] and r["multi_option"] == len(g["decisions"]) and r["passes"] == {1: r["multi_option"]}
    two = dict(g, odds=[dict(g["odds"][0], passes=2)] + g["odds"][1:])
    assert not one_pass_from_odds([two])["passed"]
    o = g["odds"][0]
    worst = min(range(len(o["probs"])), key=lambda i: o["probs"][i])
    trimmed_out = dict(o, i=worst) if o["probs"][worst] * 20 < max(o["probs"]) else None
    if trimmed_out:
        assert not one_pass_from_odds([dict(g, odds=[trimmed_out] + g["odds"][1:])])["passed"]
    fewer = dict(g, odds=g["odds"][1:])   # a decision the bot asked about with no recorded answer
    assert not one_pass_from_odds([fewer])["passed"]


def test_win_chance_judge(saved):
    from vespasian.bot.chat import is_win_chance
    from vespasian.verify.phase8 import chat_lines, expected_win_lines, read_game

    g = read_game(saved)
    sent_lines = [c for c in chat_lines(g["sent"]) if is_win_chance(c)]
    want = expected_win_lines(g["odds"])
    assert want and sent_lines == want
    assert len(want) == len({(o["kind"], o["turn"]) for o in g["odds"] if o["n"] > 1})
    assert "/choose default" not in chat_lines(g["sent"])


def test_leak_judge_on_a_saved_game(saved):
    from vespasian.bot import leaks
    from vespasian.verify.phase8 import read_game

    g = read_game(saved)
    rep = leaks.scan(g["sent"], team=g["team"], odds=g["odds"])
    assert rep["passed"], rep
    p = max(g["odds"][0]["probs"])
    for planted in (f"{g['room']}|{100 * p:.1f}%", f"{g['room']}|/choose move 1 Careful",
                    f"{g['room']}|/msg someone, hello"):
        assert not leaks.scan(g["sent"] + [planted], team=g["team"], odds=g["odds"])["passed"], planted


def test_find_rooms_matches_whole_ids_only(tmp_path):
    from vespasian.verify.phase8 import find_rooms

    (tmp_path / "a.jsonl").write_text('{"g": "battle-gen9championsvgc2026regmd-12"}\n')
    assert find_rooms(["battle-gen9championsvgc2026regmd-1"], [tmp_path]) == []
    assert find_rooms(["battle-gen9championsvgc2026regmd-12"], [tmp_path]) == [str(tmp_path / "a.jsonl")]


def test_find_rooms_leaves_out_the_calls_own_output(tmp_path):
    """8.8b searches every runs/ folder but Phase 8's; a call whose --out sits in another runs/ folder (the combined
    hunt writes to runs/hunt/...) must not find its own saved games there. Other folders are still searched."""
    from vespasian.verify.phase8 import find_rooms

    room = "battle-gen9championsvgc2026regmd-3"
    own = tmp_path / "hunt" / "r01-8" / "games" / "main" / room
    own.mkdir(parents=True)
    (own / "sent.jsonl").write_text(f'{{"room": "{room}"}}\n')
    other = tmp_path / "hunt" / "r01-5"
    other.mkdir(parents=True)
    (other / "store.jsonl").write_text(f'{{"room": "{room}"}}\n')
    roots = [tmp_path / "hunt"]
    assert find_rooms([room], roots, exclude=[tmp_path / "hunt" / "r01-8"]) == [str(other / "store.jsonl")]
    assert len(find_rooms([room], roots)) == 2


def test_bot_output_folders_are_not_training_stores(tmp_path):
    """Local room ids restart at 1 for every server, so another Phase 8 call's saved bot games (a hunt round's output
    outside runs/phase-8, with its verify.json or, if it was stopped early, only its start marker) hold the same ids.
    Those folders are bot output, not training stores; any other folder is still searched."""
    import json as _json

    from vespasian.verify.phase8 import CALL_MARKER, bot_output_dirs, find_rooms

    room = "battle-gen9championsvgc2026regmd-1"
    runs = tmp_path / "runs"
    for name, marker in (("hunt/a-8", "verify"), ("hunt/b-8", "marker"), ("hunt/c-5", None)):
        d = runs / name
        (d / "games" / "main" / room).mkdir(parents=True)
        (d / "games" / "main" / room / "sent.jsonl").write_text(f'{{"room": "{room}"}}\n')
        if marker == "verify":
            (d / "verify.json").write_text(_json.dumps({"phase": 8, "checks": {}}))
        elif marker == "marker":
            (d / CALL_MARKER).write_text("{}")
        else:
            (d / "verify.json").write_text(_json.dumps({"phase": 5, "checks": {}}))
    skip = bot_output_dirs([runs / "hunt"])
    assert {p.name for p in skip} == {"a-8", "b-8"}
    hits = find_rooms([room], [runs / "hunt"], exclude=skip)
    assert hits == [str(runs / "hunt/c-5/games/main" / room / "sent.jsonl")]


def test_formal_guard_refusals(tmp_path):
    from vespasian.calc.seeds import SeedRegister
    from vespasian.verify import phase8

    man = tmp_path / "manifest.json"
    man.write_text("{}")
    reg = SeedRegister(tmp_path / "r.jsonl")
    reg.add(919191919, "t")
    (tmp_path / "QUIET-x").write_text("")
    with pytest.raises(phase8.Refused, match="stand-in"):
        phase8.formal_guard(source="standin", manifest=man, run_seed=None)
    with pytest.raises(phase8.Refused, match="manifest"):
        phase8.formal_guard(source="league", manifest=tmp_path / "none", run_seed=None)
    with pytest.raises(phase8.Refused, match="seed"):
        phase8.formal_guard(source="league", manifest=man, run_seed=919191919, registers=(reg.path,))
    with pytest.raises(phase8.Refused, match="quiet"):
        phase8.formal_guard(source="league", manifest=man, run_seed=None, todo=("8.7a",),
                            quiet_glob=str(tmp_path / "QUIET-*"))
    phase8.formal_guard(source="league", manifest=man, run_seed=None, todo=("8.6b",),
                        quiet_glob=str(tmp_path / "none-*"))
