"""The bot's brain (written before the code; docs/verification/phase-8.md, Part C; checks 8.4b, 8.5a, 8.6, 8.8b).

    Brain(model, *, mode="trimmed", games_dir, chat=True, seed=0)
        .decide(head, block) -> reply
            head  {"t": "decide", "g": room id, "q": decision number, "n": legal count, "kind": "preview" | "turn",
                   "turn": turn number (0 at preview)}; block = the Rust encoder's wire block (a VESB frame's body)
            reply {"t": "act", "g", "q", "i": chosen index (0 <= i < n), "value": the value output, "chat": text|None}
                  and no other key
        One forward pass of the model per decision with n > 1 (5.12's PassCounter, keys (g, "bot", q)); n == 1 is
        answered with i = 0 and no pass (the bot normally never asks; the brain stays correct if it does).
        .choose is vespasian.model.sampling.choose (the function 2.8 measured); mode "trimmed" by default, "top" =
        the favourite.
        .counter (the PassCounter), .played ([{"key", "n", "action", "mode"}], for one_pass_report)
        chat: "I think I win X%" (X = 100 x value rounded half up) at the preview decision and at the first decision
        of each turn of each game; None otherwise, and always None with chat=False.
        Writes one line per decision to <games_dir>/<g>/odds.jsonl: {"q", "n", "kind", "turn", "probs", "value",
        "mode", "i", "passes"}. The odds never go anywhere else.
    serve(brain, host="127.0.0.1", port=0) -> server with .port and .close(); answers VESB frames with VESP replies.
    win_chance_text(value) (showdown_live/chat.py)
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest
import torch

ROOT = Path(__file__).resolve().parents[2]


def _head(g, q, row, turn=None):
    kind = "preview" if row["obs4"].get("preview") else "turn"
    return {"t": "decide", "g": g, "q": q, "n": row["n"], "kind": kind,
            "turn": 0 if kind == "preview" else (turn if turn is not None else q)}


def _multi(rows):
    return [r for r in rows if r["n"] > 1]


def test_win_chance_text_rounds_half_up():
    from showdown_live.chat import win_chance_text

    assert win_chance_text(0.0) == "I think I win 0%"
    assert win_chance_text(1.0) == "I think I win 100%"
    assert win_chance_text(0.625) == "I think I win 63%"   # half up, not to even
    assert win_chance_text(0.645) == "I think I win 65%"
    assert win_chance_text(0.6449) == "I think I win 64%"
    assert win_chance_text(0.005) == "I think I win 1%"


def test_chooser_is_the_measured_function(tiny_model, tmp_path):
    from showdown_live.brain import Brain
    from vespasian.model import sampling

    b = Brain(tiny_model, games_dir=tmp_path)
    assert b.mode == "trimmed"
    assert b.choose is sampling.choose


def test_one_pass_per_decision_and_drawn_from_it(tiny_model, bot_rows, tmp_path):
    from showdown_live.brain import Brain
    from vespasian.model5.onepass import PassCounter, one_pass_report

    b = Brain(tiny_model, games_dir=tmp_path, seed=3)
    assert isinstance(b.counter, PassCounter)
    rows = _multi(bot_rows)[:40]
    for q, r in enumerate(rows):
        rep = b.decide(_head("battle-gen9championsvgc2026regmd-1", q, r), r["block"])
        assert 0 <= rep["i"] < r["n"]
    rep = one_pass_report(b.counter, b.played)
    assert rep["passed"], rep["failures"]
    assert rep["max_passes"] == rep["min_passes"] == 1 and rep["multi_option"] == len(rows)


def test_forced_decision_needs_no_pass(tiny_model, bot_rows, tmp_path):
    from showdown_live.brain import Brain

    b = Brain(tiny_model, games_dir=tmp_path)
    r = _multi(bot_rows)[0]
    rep = b.decide(dict(_head("battle-x-1", 0, r), n=1), r["block"])
    assert rep["i"] == 0 and rep["chat"] is None
    assert b.counter.passes_for(("battle-x-1", "bot", 0)) == 0


def test_top_choice_is_the_favourite_200_of_200(tiny_model, bot_rows, tmp_path):
    from showdown_live.brain import Brain

    b = Brain(tiny_model, mode="top", games_dir=tmp_path, seed=4)
    rows = _multi(bot_rows)
    hits = 0
    for q in range(200):
        r = rows[q % len(rows)]
        rep = b.decide(_head("battle-top-1", q, r), r["block"])
        line = json.loads((tmp_path / "battle-top-1" / "odds.jsonl").read_text().splitlines()[-1])
        probs = torch.tensor(line["probs"])
        assert len(line["probs"]) == r["n"] and line["mode"] == "top"
        hits += int(probs[rep["i"]] == probs.max())
    assert hits == 200


def test_trimmed_never_plays_a_trimmed_option(tiny_model, bot_rows, tmp_path):
    from showdown_live.brain import Brain
    from vespasian.model.sampling import TRIM_RATIO

    b = Brain(tiny_model, games_dir=tmp_path, seed=5)
    rows = _multi(bot_rows)
    for q in range(100):
        r = rows[q % len(rows)]
        rep = b.decide(_head("battle-trim-1", q, r), r["block"])
        line = json.loads((tmp_path / "battle-trim-1" / "odds.jsonl").read_text().splitlines()[-1])
        probs = torch.tensor(line["probs"])
        assert line["mode"] == "trimmed"
        assert probs[rep["i"]] >= TRIM_RATIO * probs.max() - 1e-7


def test_reply_carries_only_index_value_and_chat(tiny_model, bot_rows, tmp_path):
    from showdown_live.brain import Brain

    b = Brain(tiny_model, games_dir=tmp_path)
    r = _multi(bot_rows)[0]
    rep = b.decide(_head("battle-r-1", 0, r), r["block"])
    assert set(rep) == {"t", "g", "q", "i", "value", "chat"}
    assert rep["t"] == "act" and isinstance(rep["i"], int) and 0.0 <= rep["value"] <= 1.0


def test_win_chance_equals_the_value_output(tiny_model, bot_rows, tmp_path):
    """8.5a: the chat number is the value output for that position, at preview and at the first decision of a turn,
    and nowhere else."""
    from showdown_live.brain import Brain
    from showdown_live.chat import win_chance_text

    b = Brain(tiny_model, games_dir=tmp_path, seed=6)
    rows = _multi(bot_rows)
    pre = next(r for r in rows if r["obs4"].get("preview"))
    turns = [r for r in rows if not r["obs4"].get("preview")][:3]
    rep = b.decide(_head("battle-c-1", 0, pre), pre["block"])
    assert rep["chat"] == win_chance_text(rep["value"])
    rep1 = b.decide(_head("battle-c-1", 1, turns[0], turn=1), turns[0]["block"])
    assert rep1["chat"] == win_chance_text(rep1["value"])
    rep2 = b.decide(_head("battle-c-1", 2, turns[1], turn=1), turns[1]["block"])   # a second decision in turn 1
    assert rep2["chat"] is None
    rep3 = b.decide(_head("battle-c-1", 3, turns[2], turn=2), turns[2]["block"])
    assert rep3["chat"] == win_chance_text(rep3["value"])
    odds = [json.loads(x) for x in (tmp_path / "battle-c-1" / "odds.jsonl").read_text().splitlines()]
    assert [o["value"] for o in odds] == [rep["value"], rep1["value"], rep2["value"], rep3["value"]]


def test_chat_off(tiny_model, bot_rows, tmp_path):
    from showdown_live.brain import Brain

    b = Brain(tiny_model, games_dir=tmp_path, chat=False)
    r = _multi(bot_rows)[0]
    assert b.decide(_head("battle-q-1", 0, r), r["block"])["chat"] is None


def test_odds_go_only_to_the_games_log(tiny_model, bot_rows, tmp_path):
    from showdown_live.brain import Brain

    games = tmp_path / "games"
    b = Brain(tiny_model, games_dir=games, seed=7)
    r = _multi(bot_rows)[0]
    rep = b.decide(_head("battle-o-1", 0, r), r["block"])
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert files == [games / "battle-o-1" / "odds.jsonl"]
    line = json.loads(files[0].read_text())
    assert set(line) == {"q", "n", "kind", "turn", "probs", "value", "mode", "i", "passes", "rules", "off_training"}
    assert line["passes"] == 1 and line["i"] == rep["i"]
    assert line["rules"] == "open" and line["off_training"] is False   # no "rules" in the head: an open-sheet game
    assert abs(sum(line["probs"]) - 1.0) < 1e-5


def test_closed_sheet_decisions_are_flagged_off_training(tiny_model, bot_rows, tmp_path):
    """User decision 2026-12-18: a closed-sheet game is played and flagged off-training in its records."""
    from showdown_live.brain import Brain

    b = Brain(tiny_model, games_dir=tmp_path, seed=7)
    r = _multi(bot_rows)[0]
    b.decide(dict(_head("battle-c-1", 0, r), rules="closed"), r["block"])
    line = json.loads((tmp_path / "battle-c-1" / "odds.jsonl").read_text())
    assert line["rules"] == "closed" and line["off_training"] is True


def test_the_legal_lists_kinds_are_accepted_and_checked_against_the_block(tiny_model, bot_rows, tmp_path):
    """The client sends the legal list's kind ('move' / 'switch' inside a turn); the kind the model sees is read from
    the block, as the training actor reads it, and a head that disagrees with its block is refused."""
    from showdown_live.brain import Brain, BrainError

    b = Brain(tiny_model, games_dir=tmp_path, seed=7)
    turn = next(r for r in _multi(bot_rows) if not r["obs4"].get("preview"))
    rep = b.decide(dict(_head("battle-k-1", 0, turn), kind="move"), turn["block"])
    assert rep["t"] == "act"
    with pytest.raises(BrainError):
        b.decide(dict(_head("battle-k-1", 1, turn), kind="preview"), turn["block"])


def test_serve_answers_frames_on_loopback(tiny_model, bot_rows, tmp_path):
    from showdown_live.brain import Brain, serve
    from vespasian.bridge import protocol

    b = Brain(tiny_model, games_dir=tmp_path)
    srv = serve(b, host="127.0.0.1", port=0)
    try:
        assert srv.host == "127.0.0.1" and srv.port > 0
        r = _multi(bot_rows)[0]
        with socket.create_connection(("127.0.0.1", srv.port), timeout=10) as s:
            s.sendall(protocol.encode_with_block(_head("battle-s-1", 0, r), r["block"]))
            dec = protocol.FrameDecoder()
            got = []
            while not got:
                got = dec.feed(s.recv(65536))
        assert got[0]["t"] == "act" and got[0]["g"] == "battle-s-1" and 0 <= got[0]["i"] < r["n"]
    finally:
        srv.close()


def test_the_bot_loads_no_training_code():
    """8.8b: the bot's process never imports the trainer, the ring or the training stores."""
    code = (f"import sys; sys.path.append({str(ROOT / 'showdown-live')!r}); "
            "import showdown_live.brain, showdown_live.run, livetest.session, vespasian.league.sources; "
            "print('\\n'.join(sorted(m for m in sys.modules if m.startswith('vespasian.'))))")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    loaded = set(r.stdout.split())
    forbidden = {"vespasian.selfplay.learner", "vespasian.selfplay.ring", "vespasian.selfplay.run",
                 "vespasian.selfplay.run5", "vespasian.selfplay.actor", "vespasian.selfplay.trajectory",
                 "vespasian.train", "vespasian.selfplay.snapshots"}
    assert not (loaded & forbidden), loaded & forbidden
