"""Real games between given teams, and the real-game matrix (docs/team-builder-plan.md 5.1, 5.2).

    play_packed(model_a, model_b, schedule, teams, max_in_flight=64, device=None, watch=None, inputs=None) -> dict
        vespasian.league.play.play_games for teams of our own: teams is {index: packed team}, and a schedule entry is
        {"team_seed": {"A": index, "B": index}, "seat_of": {"A": "p1", "B": "p2"}, "battle_seed": n}. Trimmed sampling
        on both sides. watch(msgs, player) sees every batch of decisions before it is answered (check C12).
        A game the engine crashes in every time it is tried (the league's limit: 4) does not stop the others: its
        result is {"reason": UNPLAYABLE, "score": None, "turns": None, "teams_ok": None}.
        -> {"games": [the player's results, in order], "tainted", "discarded", "one_pass_share", "seconds"}
        inputs: both sides' input profile and sheets (judge.inputs_of); None: V1's, open sheets
        log_dir: a folder for what the engine's workers write to stderr (default: this process's stderr)
    pair_games(a, b, ks, seed, purpose) -> [{"a", "b", "a_seat", "battle_seed"}]    a pair's games number `ks`: seats
        take turns, and each battle seed comes from (seed, purpose, a, b, k)
    play(judge, games, roster) -> the same dicts with "score" (a's), "turns" and "reason": the judge plays both sides.
        An unplayable game has no score, and nothing below counts it
    tally(results, ids) -> (won, played)    two matrices: row a's score sum and games against column b
    matrix(won, played, prior=None) -> row a's win chance against column b, pulled a little towards `prior`
    real_games(run, judge, validate, per_pair=8, top_up=24, prior="auto", log=print) -> run/games/
        results.jsonl     one line a game, appended as they finish; games already there are not played again
        matrix_games.npy, scores.npy (score sums), counts.npy, elo_games.json     over the teams of final/top.jsonl, in that order
    applies(calibration, settings) -> (stratum, verdict) of the calibration that speaks for this run's final teams
"""
from __future__ import annotations

import io
import itertools
import json
import math
import time
from pathlib import Path

import numpy as np

from vespasian.teambuilder.elo import bt_fit
from vespasian.teambuilder.judge import SyntheticJudge, one_thread
from vespasian.teambuilder.evolve import jsonl, load_rows, read_rows, write
from vespasian.teambuilder.universe import rng_for

UNPLAYABLE = "unplayable"
MAX_IN_FLIGHT = 64
CHUNK = 1000                    # games for one start of the engine workers; results are saved after each
STALL_S = 900.0
WORST = 3                       # 5.2: this many of each team's lowest matchups are topped up
FLAT_WEIGHT, PREVIEW_WEIGHT = 2, 4      # 5.2: how many games the prior counts for


def _player_class():
    from vespasian.league.play import MAX_REPLAYS, LeaguePlayer

    class Player(LeaguePlayer):
        def on_end(self, msg) -> None:
            game = self.games.get(str(msg["g"]))
            if msg.get("result") is None and game is not None and self.replays[game.index] == MAX_REPLAYS:
                del self.games[game.g]
                self.last_end = time.monotonic()
                self.c["discarded"] += 1
                self.results[game.index] = {"reason": UNPLAYABLE, "score": None, "turns": None, "teams_ok": None}
                return
            super().on_end(msg)
    return Player


def play_packed(model_a, model_b, schedule: list[dict], teams: dict[int, str], *, max_in_flight: int = MAX_IN_FLIGHT,
                device=None, watch=None, log_dir=None, inputs: dict | None = None) -> dict:
    import torch

    from vespasian.bridge.server import BridgeServer
    from vespasian.config import run_config
    from vespasian.league import model_api
    from vespasian.league.play import ForwardCounter, bridge_profiles
    device = torch.device(device or model_api.play_device())
    models = {"A": model_a.to(device), "B": model_b.to(device)}
    counter = ForwardCounter()
    own, profiles = {}, {}
    if inputs:
        name = inputs["profile"]["name"]
        own = {"rules": [inputs["sheets"]] * len(schedule), "inputs": {"A": name, "B": name}}
        profiles = bridge_profiles(inputs["profile"])
    player = _player_class()(models, {"A": "trimmed", "B": "trimmed"}, None, schedule, teams, max_in_flight,
                             model_api.play_encoder(), counter, record=True, **own)

    def policy(msgs):
        if watch:
            watch(msgs, player)
        return player(msgs)

    cfg = run_config(seed=int(schedule[0]["battle_seed"]))
    t0 = time.monotonic()
    with one_thread(), BridgeServer(cfg, mode="match", batch_policy=policy, scheduler=player,
                                    games_per_worker=math.ceil(max_in_flight / cfg["workers"]), log_dir=log_dir,
                                    **model_api.bridge_options(), **profiles) as server:
        server.wait_ready()
        server.go()
        player.last_end = time.monotonic()
        while not player.done():
            server.pump(0.01)
            if time.monotonic() - player.last_end > STALL_S:
                raise RuntimeError(f"no game ended for {STALL_S:.0f} s ({len(player.results)} of {len(schedule)} done)")
    return {"games": [player.results[i] for i in range(len(schedule))], "tainted": player.c["tainted_games"],
            "discarded": player.c["discarded"], "one_pass_share": counter.summary()["share"],
            "seconds": round(time.monotonic() - t0, 1)}


def pair_games(a: str, b: str, ks, seed, purpose: str) -> list[dict]:
    return [{"a": a, "b": b, "a_seat": "p2" if k % 2 else "p1",
             "battle_seed": rng_for(seed, purpose, a, b, k).getrandbits(32)} for k in ks]


def play(judge, games: list[dict], roster: dict, log_dir=None) -> list[dict]:
    if isinstance(judge, SyntheticJudge):
        return [{**g, "score": judge.play(roster[g["a"]].team, roster[g["b"]].team, g["battle_seed"]), "turns": 0,
                 "reason": "win"} for g in games]
    index = {i: k for k, i in enumerate(sorted({x for g in games for x in (g["a"], g["b"])}))}
    schedule = [{"team_seed": {"A": index[g["a"]], "B": index[g["b"]]}, "battle_seed": g["battle_seed"],
                 "seat_of": {"A": g["a_seat"], "B": "p1" if g["a_seat"] == "p2" else "p2"}} for g in games]
    teams = {k: roster[i].packed for i, k in index.items()}
    out = []
    for at in range(0, len(games), CHUNK):
        r = play_packed(judge.model, judge.model, schedule[at:at + CHUNK], teams, log_dir=log_dir,
                        inputs=getattr(judge, "inputs", None))
        other_teams = sum(x["teams_ok"] is False for x in r["games"])
        if r["tainted"] or other_teams:
            raise RuntimeError(f"{r['tainted']} games held a position the model could not judge, and {other_teams} were "
                               f"played with other teams")
        out += [{**g, "score": x["score"], "turns": x["turns"], "reason": x["reason"]}
                for g, x in zip(games[at:at + CHUNK], r["games"], strict=True)]
    return out


# ---- the matrix ---------------------------------------------------------------------------------------------------

def tally(results: list[dict], ids: list[str]) -> tuple[np.ndarray, np.ndarray]:
    index = {i: k for k, i in enumerate(ids)}
    won, played = np.zeros((len(ids), len(ids))), np.zeros((len(ids), len(ids)), dtype=np.int64)
    for r in results:
        if r["score"] is None:
            continue
        a, b = index[r["a"]], index[r["b"]]
        won[a, b] += r["score"]
        won[b, a] += 1 - r["score"]
        played[a, b] += 1
        played[b, a] += 1
    return won, played


def matrix(won: np.ndarray, played: np.ndarray, prior: np.ndarray | None = None) -> np.ndarray:
    k, p = (FLAT_WEIGHT, 0.5) if prior is None else (PREVIEW_WEIGHT, prior)
    m = np.triu((won + k * p) / (played + k), 1)
    return m + np.tril(1 - m.T, -1) + np.eye(len(m)) / 2


def applies(calibration: dict, settings: dict) -> tuple[str, str | None]:
    strata = calibration["strata"]
    name = "finalists" if "finalists" in strata else "pool" if settings["pool"] == "judge" else "random"
    return name, strata.get(name, {}).get("verdict")


def _finished_games(path: Path) -> list[dict]:
    """The games on file; a last line cut short by a kill is dropped from it."""
    text = path.read_text() if path.exists() else ""
    whole = text[:text.rfind("\n") + 1]
    if whole != text:
        write(path, whole)
    return [json.loads(x) for x in whole.splitlines()]


def real_games(run, judge, validate, *, per_pair: int = 8, top_up: int = 24, prior: str = "auto", log=print) -> Path:
    run = Path(run)
    config = json.loads((run / "config.json").read_text())
    top = load_rows(read_rows(run / "final" / "top.jsonl"), validate)
    ids, roster = [r.id for r in top], {r.id: r for r in top}
    out = run / "games"
    out.mkdir(exist_ok=True)
    path = out / "results.jsonl"
    done = {(r["a"], r["b"], r["battle_seed"]): r for r in _finished_games(path)}

    def results_of(games: list[dict]) -> list[dict]:
        left = [g for g in games if (g["a"], g["b"], g["battle_seed"]) not in done]
        for at in range(0, len(left), CHUNK):
            t0 = time.monotonic()
            new = play(judge, left[at:at + CHUNK], roster, log_dir=out / "logs")
            with open(path, "a") as fh:
                fh.write(jsonl(new))
            done.update({(r["a"], r["b"], r["battle_seed"]): r for r in new})
            log(json.dumps({"games": len(done), "left": len(left) - at - len(new),
                            "games_per_s": round(len(new) / max(time.monotonic() - t0, 1e-9), 1)}))
        return [done[g["a"], g["b"], g["battle_seed"]] for g in games]

    results = results_of([g for a, b in itertools.combinations(ids, 2)
                          for g in pair_games(a, b, range(per_pair), config["seed"], "game")])
    if top_up:
        won, played = tally(results, ids)
        rates = matrix(won, played) + np.diag([np.inf] * len(ids))
        worst = sorted({tuple(sorted((a, int(b)))) for a in range(len(ids))
                        for b in np.argsort(rates[a], kind="stable")[:min(WORST, len(ids) - 1)]})
        results += results_of([g for a, b in worst for g in pair_games(ids[a], ids[b], range(per_pair, per_pair + top_up),
                                                                      config["seed"], "game")])
    won, played = tally(results, ids)
    if prior == "auto":
        file = run / "calibration.json"
        passed = file.exists() and applies(json.loads(file.read_text()), config["settings"])[1] == "PASS"
        prior = "preview" if passed and config["settings"]["matchups"] == "preview" else "flat"
    m = matrix(won, played, np.load(run / "final" / "matrix_preview.npy") if prior == "preview" else None)
    a, b = np.nonzero(np.triu(played, 1))
    scored = [r for r in results if r["score"] is not None]
    elo = bt_fit(len(ids), a, b, won[a, b] / played[a, b], played[a, b])
    order = sorted(range(len(ids)), key=lambda k: (-elo[k], ids[k]))
    for name, x in (("matrix_games", m), ("scores", won), ("counts", played)):
        data = io.BytesIO()
        np.save(data, x)
        write(out / f"{name}.npy", data.getvalue())
    write(out / "elo_games.json", json.dumps({
        "games": len(results), "per_pair": per_pair, "top_up": top_up, "prior": prior,
        "p1_score_rate": round(sum(r["score"] if r["a_seat"] == "p1" else 1 - r["score"] for r in scored) /
                               len(scored), 4),
        "mean_turns": round(sum(r["turns"] for r in scored) / len(scored), 2),
        "reasons": {x: sum(r["reason"] == x for r in results) for x in sorted({r["reason"] for r in results})},
        "unplayable_teams": sorted({x for r in results if r["score"] is None for x in (r["a"], r["b"])}),
        "ratings": [{"id": ids[k], "elo": round(float(elo[k]), 6), "rank": n} for n, k in enumerate(order, 1)]},
        indent=1) + "\n")
    return out
