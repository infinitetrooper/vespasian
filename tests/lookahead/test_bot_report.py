"""The report on the bot's rating with look-ahead (tools/look-ahead/bot_report.py), and the name such games are saved under."""
from __future__ import annotations

import importlib.util
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("bot_report", ROOT / "tools/look-ahead/bot_report.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)


def game(t, sha, rating, won=True, sheets="open", **more):
    return {"t": t, "set": False, "room": f"battle-{t}", "rooms": [f"battle-{t}"], "sheets": sheets, "won": won, "ended": "win", "rating_before": rating,
            "rating_after": rating, "model": "MD-V1 V8" + (" + 1 turn" if "+" in sha else ""), "model_sha": sha, **more}


def played(true, n, seed, start=1100.0):
    """Ratings of a player of a true strength who meets equals of the present rating (Elo, K 40)."""
    rng, r, out = random.Random(seed), start, []
    for _ in range(n):
        won = rng.random() < 1 / (1 + 10 ** ((r - true) / 400))
        r += 40 * (won - 0.5)
        out.append(r)
    return out


def words(gain, trials=300):
    got = [R.verdict([game(0, "a+la1", x) for x in played(1140 + gain, 250, 2 * k)], [game(0, "a", x) for x in played(1140, 550, 2 * k + 1)])[0]
           for k in range(trials)]
    return {w: got.count(w) / trials for w in ("HELPS", "HURTS", "NO DIFFERENCE SHOWN")}


def test_the_rule_is_rarely_fooled_and_finds_a_hundred_points():
    same = words(0)
    assert same["HELPS"] < 0.06 and same["HURTS"] < 0.06, same
    assert words(100)["HELPS"] > 0.85 and words(-100)["HURTS"] > 0.85


def test_too_few_games_say_nothing():
    plain = [game(k, "a", 1140) for k in range(300)]
    assert R.verdict([], plain)[0] == "TOO EARLY" and R.verdict([game(0, "a+la1", 1500)] * 249, plain)[0] == "TOO EARLY"
    assert R.verdict([game(0, "a+la1", 1500)] * 250, plain)[0] == "HELPS" and R.verdict([game(0, "a+la1", 1500)] * 250, [])[0] == "TOO EARLY"


def test_the_page(tmp_path):
    rows = [game(k, "a", 1140, won=k % 2 == 0) for k in range(60)] + [game(100 + k, "a+la1", 1240, sheets="closed" if k % 4 == 0 else "open") for k in range(60)]
    rows += [game(300, "a+la1", 9999, ended="stopped"), {**game(301, "a", 9999), "set": True}, game(302, "b", 9999)]
    (tmp_path / "ladder.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    (tmp_path / "battle-101").mkdir()
    looks = [{"i": 3, "look_ahead": {"raw": 1, "reason": None, "ms": 900}}, {"i": 1, "look_ahead": {"raw": 1, "reason": None, "ms": 400}},
             {"i": 1, "look_ahead": {"raw": 1, "reason": "unsupported:ability:illusion", "ms": None}}, {"i": 0}]
    (tmp_path / "battle-101/odds.jsonl").write_text("".join(json.dumps(x) + "\n" for x in looks))
    page = R.report(tmp_path)
    assert "MD-V1 V8 + 1 turn: TOO EARLY" in page and "+100" in page and "10 of the 200 games" in page and "9999" not in page
    assert "67% of its turns" in page and "on 50% of them" in page and "within 0.9 s" in page and "unsupported:ability:illusion 1" in page
    assert "No rated game" in R.report(tmp_path / "none")


def test_the_same_weights_with_look_ahead_are_reported_apart(tmp_path):
    sys.path.insert(0, str(ROOT / "showdown-live"))
    try:
        from showdown_live import results, run
    finally:
        sys.path.pop(0)
    assert run.named("MD-V1 V8", "0123456789ab", None) == ("MD-V1 V8", "0123456789ab")
    a, b = run.named("MD-V1 V8", "0123456789ab", {"depth": 1}), run.named("MD-V1 V8", "0123456789ab", {"depth": 2})
    assert a == ("MD-V1 V8 + 1 turn", "0123456789ab+la1") and b == ("MD-V1 V8 + 2 turns", "0123456789ab+la2")
    rows = [{**game(k, sha, 1100 + k), "model": m} for k, (m, sha) in enumerate((("V8", "0123456789ab"), ("MD-V1 V8", "0123456789ab"), a, b))]
    (tmp_path / "ladder.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    got = results.by_model(tmp_path)
    assert {k: v["rated"]["bo1"]["open"]["games"] for k, v in got.items()} == {
        "MD-V1 V8 (0123456789ab)": 2, "MD-V1 V8 + 1 turn (0123456789ab)": 1, "MD-V1 V8 + 2 turns (0123456789ab)": 1}
