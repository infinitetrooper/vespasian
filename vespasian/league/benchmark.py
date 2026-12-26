"""The benchmark match that decides whether a new model is published (docs/v2-plan.md 1.10 and 2.8).

    python -m vespasian.league.benchmark --pin-opponent --opponent B.pt --opponent-settings models/md-v1.json
        --settings models/md-v2.json [--opponent-run RUN]      once, when the opponent is chosen: writes
        benchmark.opponent_weights_sha256
    python -m vespasian.league.benchmark --model RUN/iterations/I<n>.pt --settings models/md-v2.json --opponent B.pt
        --opponent-settings models/md-v1.json --out DIR [--run RUN] [--opponent-run RUN] [--pairs N] [--seed S]
        [--also pack] [--in-flight N]
    python -m vespasian.league.benchmark --check DIR        judges a finished folder again from its saved games

Side A is the new model, side B the published one it must beat. Each plays with its own inputs, 500 team-swapped pairs, on
the opponent's own teams, both sampling trimmed, with open sheets (md-v2) or the kind its settings name. A and B are
version files (V<n>.pt) or model files.

Nobody chooses the games: the match's seed is worked out from both models' weights and the settings' benchmark block
(match_seed), so one version has one match. A seed given by hand makes it a rehearsal. The report names earlier results of
the same settings beside DIR, because every further version that is tried gets another chance.

A PASS needs all of: score / games >= the bar, exactly (550 of 1,000 passes, 549.5 fails); every scheduled game there once,
with the scheduled teams, seeds and seats, the sheets and inputs asked for, none tainted; and the agreed match itself (RULE
and SHEETS, the opponent the settings name by its weights, the best version of each side's own training run, the approved
calculator, committed code, both models' own settings files from models/, stamped). Anything else is NOT VALID, whatever
the score. FAIL is a valid match below the bar.

    run(model_path, opponent_path, settings, opponent_settings, *, out, seed=None, run_dir=None, opponent_run=None, pairs=None,
        also=None, player=None, in_flight=IN_FLIGHT, say=print) -> the result, also in DIR/benchmark.json and DIR/report.txt
        settings: the objects (models.load). run_dir, opponent_run: the training runs of A and B (default: the folder
        above each one's versions folder).
        pairs, seed: for a rehearsal, which is never valid. also="pack": a second,
        report-only match on the held-out teams of A's pack, half the pairs with closed sheets if both models play them
    pin_opponent(settings_path, opponent_path, opponent_settings, opponent_run=None) -> the settings, with the opponent's
        weights. Refused unless it is the best version of its own run, that run has ended, and it is the teams' judge when
        builder.judge names the same model. The pin a training run was launched with can't be changed after it either.
    match_seed(seats, benchmark block, pairs) -> int
    check(DIR) -> the result, computed again; Refused when the folder's files do not belong together
    report(result) -> text          interval(pairs) -> [low, high]          takes_profiles(player) -> bool

A training run also plays the published model at every gate check, with benchmark.gate_pairs pairs, for the record only:
    at_gate(model, profile, block, *, run_seed, check, player, max_in_flight, log_dir) -> {"opponent", "pairs", "games",
        "wins", "draws", "rate", "low", "high", "seconds"}. block: the run configuration's settings.gate_benchmark. Raises
        when the match can't be played; the league loop records why and goes on
    published(block, root=ROOT) -> (the opponent's file, its model, its input profile), its weights checked. Refused otherwise
        (names.published_line says the record in one line)

DIR holds one match for good: plan.json (what is played, written before the first game), <match>-games.json (every finished
game, tied to the plan by its sha256) and both settings. The same command again goes on where it stopped, or only prints a
finished result; anything different (seed, weights, settings, code, builds) is refused. benchmark.json is always
computed from those files and says NOT VALID until the last game is in.

Exit codes: 0 PASS, 1 FAIL, 2 refused, 3 NOT VALID. A rehearsal (--pairs, --seed) that played to its end exits 0; --check never
does so without a PASS, so use --check before publishing.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import inspect
import json
import math
import statistics
import subprocess
import sys
import time
from collections import Counter
from fractions import Fraction
from pathlib import Path

from vespasian import models
from vespasian.league import export, gate, model_api, names, play, schedule, versions

ROOT = model_api.ROOT
FORMAT = "vespasian-benchmark/1"
RULE = {"pairs": 500, "min_rate": 0.55}                       # what every model is held to
SHEETS = {"md-v2": "open"}                                    # decided for this model; a later one's settings choose
CHUNK = 50                                                    # pairs between two saves
IN_FLIGHT = 64
GATE_INDEX0 = 1000            # a gate check's games against the published model: "final" schedule 1000 + the check's number
Z95 = 1.959964
EXIT = {"PASS": 0, "FAIL": 1, "NOT VALID": 3}


class Refused(ValueError):
    """The match cannot be played, or the folder holds another one. Nothing was played or changed."""


# ------------------------------------------------------------------------------------------------------- the plan
def takes_profiles(player) -> bool:
    return {"rules", "inputs"} <= set(inspect.signature(player).parameters)


def _code() -> dict:
    from vespasian.ops import pin

    p = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True, text=True)
    return {"commit": pin.commit(ROOT), "clean": p.returncode == 0 and not p.stdout.strip()}


def _seat(path, settings: dict) -> tuple:
    """(the model, what the plan says of it)"""
    path = Path(path)
    try:
        if path.suffix == ".pt":
            model, meta = versions.load_version(path)
        else:
            model, meta = export.load_model_file(path)
        profile = export.checked_profile(models.profile(settings))
    except (ValueError, OSError) as e:
        raise Refused(str(e)) from None
    sha, settings_sha = model_api.weights_sha256(model), models.settings_sha256(settings)
    if sha != meta.get("weights_sha256"):
        raise Refused(f"{path.name}: the weights are not the ones it was saved with (weights_sha256)")
    if meta.get("settings_sha256", settings_sha) != settings_sha:
        raise Refused(f"{path.name} was made with other settings than {settings['name']}'s: its settings_sha256 is "
                      f"{meta['settings_sha256']}, not {settings_sha}")
    want = settings["inputs"]["schema_version"]
    if export.schema_number(meta) != want:
        raise Refused(f"{path.name} reads input schema {meta['schema_version']}, but the settings {settings['name']} say "
                      f"version {want}: is this the right pair of files?")
    return model, {"settings": settings["name"], "settings_sha256": settings_sha, "version": meta["version"],
                   "name": names.of_meta({**meta, "file": path}),
                   "weights_sha256": sha, "schema_version": meta["schema_version"], "model_config": meta["model_config"],
                   "profile": profile,
                   "depth": 0,              # look-ahead: none, the match is between the models alone
                   "open_only": bool(getattr(model, "open_only", False)) or settings["sheets"]["closed_share"] == 0}


def _committed(name: str) -> str | None:
    try:
        return models.settings_sha256(models.load(ROOT / "models" / f"{name}.json"))
    except models.SettingsError:
        return None


def _unpinned(settings: dict) -> dict:
    """The settings without the opponent's weights, which may be written into them after the training run has started."""
    b = settings["benchmark"]
    return settings if b is None else {**settings, "benchmark": {**b, "opponent_weights_sha256": None}}


def _best_of_run(path, run_dir, weights: str, option: str) -> tuple[dict, list[str]]:
    """(what the plan says of the model's training run, why it is not shown to be the run's best version)"""
    folder = Path(run_dir) if run_dir is not None else Path(path).resolve().parent.parent
    try:
        league = json.loads((folder / "league.json").read_text())
        best, mine = league["best"], [r["version"] for r in league["records"] if r["weights_sha256"] == weights]
    except (OSError, ValueError, KeyError, TypeError):
        return {"folder": None, "names": None, "version": None, "best": None}, [
            f"not shown to be the best version of its training run: no readable league.json (give the run folder, {option})"]
    out, name, called = [], folder.resolve().name, names.of_run(folder)
    if not mine:
        out.append(f"the weights are those of no {called.word} of the training run {name}")
    elif best not in mine:
        out.append(f"{called.name(mine[-1])} is not the current best {called.word} of the training run {name}, which is "
                   f"{called.name(best)}")
    return {"folder": name, "names": called.word, "version": best if best in mine else mine[-1] if mine else None, "best": best}, out


def _training_run(path, run_dir, weights: str, settings: dict) -> tuple[dict, list[str]]:
    """_best_of_run for side A, whose run must also have been made with these settings. Refused when the run was launched
    with another opponent pinned: a weaker one chosen after the training would make the match easier."""
    run, out = _best_of_run(path, run_dir, weights, "--run")
    if run["folder"] is None:
        return run, out
    folder = Path(run_dir) if run_dir is not None else Path(path).resolve().parent.parent
    try:
        given = models.load(folder / "settings.json")
    except models.SettingsError:
        given = None
    was, now = ((s and s["benchmark"] or {}).get("opponent_weights_sha256") for s in (given, settings))
    if was is not None and was != now:
        raise Refused(f"the training run {run['folder']} was launched with benchmark.opponent_weights_sha256 {was}, and the "
                      f"settings now say {now}. The opponent can't be changed after the launch")
    if given is None or _unpinned(given) != _unpinned(settings):
        out.append(f"the settings are not those the training run {run['folder']} was made with (its settings.json)")
    return run, out


def _opponent_run(path, run_dir, weights: str) -> tuple[dict, list[str]]:
    """_best_of_run for side B, whose run must have ended: its best version could still change."""
    from vespasian.ops import pin

    run, out = _best_of_run(path, run_dir, weights, "--opponent-run")
    if run["folder"] is not None and pin.running(
            run_dir if run_dir is not None else Path(path).resolve().parent.parent, bots=False):
        out.append(f"the training run {run['folder']} is still going")
    return run, [f"the opponent: {x}" for x in out]


def _judge_is_opponent(settings: dict, sha) -> str | None:
    """Why the opponent is not the model that judged the teams, when builder.judge and benchmark.opponent name one model."""
    builder, name = settings["builder"], settings["benchmark"]["opponent"]
    if builder is None or builder.get("judge") != name:             # an imported pack has no judge
        return None
    judge = builder["judge_weights_sha256"]
    if judge is None:
        return (f"builder.judge is {name} too, but builder.judge_weights_sha256 is null: write the judge's weights first "
                "(python -m vespasian.models stamp SETTINGS --judge FILE)")
    return None if judge == sha else (f"builder.judge and benchmark.opponent both name {name}, but the judge's weights are "
                                      f"{judge[:12]} and the opponent's {str(sha)[:12]}")


def match_seed(seats: dict, rule: dict, pairs: int) -> int:
    """The match's seed, from what is played and nothing else. A rehearsal with fewer pairs gets games of its own, so it
    shows nothing of the match."""
    return int(_sha({"what": "vespasian/benchmark/seed/1", "model": seats["A"]["weights_sha256"],
                     "opponent": seats["B"]["weights_sha256"], "benchmark": rule, "pairs": pairs})[:12], 16)


def _not_the_agreed_match(settings: dict, opponent_settings: dict, seats: dict, pairs: int, facts: str,
                          code: dict, seed) -> list[str]:
    """Why even a faultless match with this plan would decide nothing."""
    rule, out = settings["benchmark"], []
    if pairs != RULE["pairs"]:
        out.append(f"a rehearsal: {pairs} pairs, not the {RULE['pairs']} pairs of a benchmark")
    if seed is not None:
        out.append("a rehearsal: its seed was given by hand, not worked out from the two models")
    pinned, got = rule["opponent_weights_sha256"], seats["B"]["weights_sha256"]
    if pinned is None:
        out.append(f"the settings do not say which version of {rule['opponent']} is the opponent "
                   f"(benchmark.opponent_weights_sha256 is null; --pin-opponent writes it)")
    elif pinned != got:
        out.append(f"the opponent is not the one the settings name: its weights are {got[:12]}, "
                   f"benchmark.opponent_weights_sha256 is {pinned[:12]}")
    if pinned is not None and (why := _judge_is_opponent(settings, got)):
        out.append(why)
    wanted = {**RULE, "sheets": SHEETS.get(settings["name"], rule["sheets"]), "teams": models.team_source(opponent_settings)}
    for k, want in wanted.items():
        if rule[k] != want:
            out.append(f"the settings' benchmark.{k} is {rule[k]!r}; a model is published on {want!r}")
    if facts != "production":
        out.append(f"the calculator was loaded in {facts} mode: its build is not the approved one")
    if not code["clean"]:
        out.append("the code has uncommitted changes, so the commit does not say what was played")
    if seats["A"]["weights_sha256"] == seats["B"]["weights_sha256"]:
        out.append("both sides have the same weights")
    for s in (settings, opponent_settings):
        try:
            models.check_files(s, ROOT)
        except models.SettingsError as e:
            out.append(f"the settings of {s['name']}: {e}")
        if models.settings_sha256(s) != _committed(s["name"]):
            out.append(f"the settings given for {s['name']} are not those of models/{s['name']}.json")
    return out


def _matches(settings: dict, seats: dict, seed: int, pairs: int, also) -> dict:
    def match(index, teams, sheets):
        try:
            games = schedule.schedule(seed, "final", index, pairs)
        except ValueError as e:
            raise Refused(str(e)) from None
        return {"index": index, "teams": teams, "sheets": sheets, "schedule_sha256": schedule.fingerprint(games)}

    out = {"benchmark": match(0, settings["benchmark"]["teams"], settings["benchmark"]["sheets"])}
    if also == "pack":
        if settings["teams"]["source"] != "pack":
            raise Refused(f"{settings['name']} has no team pack: its teams come from the {settings['teams']['source']}")
        open_only = seats["A"]["open_only"] or seats["B"]["open_only"]
        out["pack"] = match(1, models.team_source(settings), "open" if open_only else "mixed")
    elif also is not None:
        raise Refused(f"the second match can only be 'pack', got {also!r}")
    return out


def sheets_of(game: dict, sheets: str) -> str:
    """A game's sheets. "mixed" is half of each: two pairs open, two closed, so that both games of a pair share them and
    each kind gets both seatings (mix_rules.schedule_rules at a share of 0.5, plan 2.7)."""
    return ("closed" if game["pair"] // 2 % 2 else "open") if sheets == "mixed" else sheets


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def _differences(a, b, at="") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for k in sorted({*a, *b}) for d in _differences(a.get(k), b.get(k), f"{at}.{k}" if at else k)]
    return [] if a == b else [f"{at} was {a!r}, now {b!r}"]


# ------------------------------------------------------------------------------------------------------ the games
def _row(g: dict, score) -> dict:
    return {**{k: g.get(k) for k in ("battle_seed", "team_seed", "seat_of", "reason", "turns", "replays", "teams_ok",
                                    "logged_seed", "rules", "inputs")}, "score": score}


def _pack_teams(settings_file: Path, source: str, games: list) -> dict:
    """{team seed: {"team", "tier", "split"}} of A's pack, drawn with A's own shares."""
    seeds = sorted({s for g in games for s in g["team_seed"].values()})
    p = subprocess.run(["node", str(play.TEAMSEEDS_JS), "--seeds", ",".join(map(str, seeds)), "--source", source,
                        "--settings", str(settings_file)], cwd=ROOT, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"teamseeds.js failed: {p.stderr[-2000:]}")
    out = json.loads(p.stdout.strip().splitlines()[-1])
    return {s: {"team": out["teams"][str(s)], **{k: out["meta"][str(s)][k] for k in ("tier", "split")}} for s in seeds}


def _chunk(got: dict, pack: dict | None) -> dict:
    """What is kept of one call of the player. Scores that do not match the games one to one belong to none of them."""
    games, scores = got["games"], got["scores"]
    gate.score(scores)                                              # only 1, 0.5 and 0
    rows = [_row(g, s) for g, s in zip(games, scores)] if len(games) == len(scores) else []
    if pack:
        for g, row in zip(games, rows):
            mine = {s: pack.get(t) for s, t in (row["team_seed"] or {}).items()}
            row["tiers"] = {s: t and t["tier"] for s, t in mine.items()}
            played = (g.get("replay") or {}).get("teams")
            row["from_pack"] = all(t and t["split"] == "heldout" for t in mine.values()) and (played is None or all(
                play.canonical_team(played[row["seat_of"][s]]) == play.canonical_team(t["team"]) for s, t in mine.items()))
    return {"rows": rows, "tainted": got["tainted"], "decisions": got.get("decisions"),
            "one_pass_share": got.get("one_pass_share"), "device": got.get("device"), "seconds": got.get("seconds", 0),
            "depth": got.get("depth")}


def _play(name: str, plan: dict, games: list, sides: dict, player, out: Path, in_flight: int, save, chunks: list, say):
    settings = json.loads((out / "settings.json").read_text())
    m, step = plan["matches"][name], 2 * CHUNK
    if len(chunks) * step >= len(games):
        return
    if chunks:
        say(f"{name}: going on after {len(chunks) * step} of {len(games)} games")
    pack = _pack_teams(out / "settings.json", m["teams"], games) if name == "pack" else None
    pool = play.pack_pool(settings["teams"], settings["odds"]) if name == "pack" else m["teams"]     # A's own shares
    rules = m["sheets"] if m["sheets"] != "mixed" else lambda g: sheets_of(g, "mixed")
    for at in range(len(chunks) * step, len(games), step):
        got = player(sides["A"], sides["B"], games[at:at + step], sampling_a="trimmed", sampling_b="trimmed",
                     max_in_flight=in_flight, pool=pool, record=True, log_dir=out / "workers", rules=rules,
                     inputs={s: plan["seats"][s]["profile"] for s in "AB"})
        chunks.append(_chunk(got, pack))
        r = save()
        r = r if name == "benchmark" else r[name]
        say(f"{name}: {min(at + step, len(games))} of {len(games)} games, score {r['score']:g} of {r['games']}")


# ------------------------------------------------------------------------------------ at every gate check of a run
def published(block: dict, root=ROOT) -> tuple:
    """Found by its weights among the versions of its own training run in the project folder: runs/<name>, for MD V1
    runs/final."""
    from vespasian.ops import pin

    name, want = block["opponent"], block["opponent_weights_sha256"]
    if want is None:
        raise Refused(f"the settings do not say which version of {name} it is (benchmark.opponent_weights_sha256 is null; "
                      f"--pin-opponent writes it)")
    run = pin.project_root(root) / "runs" / ("final" if name == "md-v1" else name)
    files = names.of_run(run).files(run)
    if not files:
        raise Refused(f"no version files of {name} in {run}")
    for _, path in sorted(files.items(), reverse=True):
        try:
            if versions.read_meta(path).get("weights_sha256") != want:
                continue
        except Exception:  # noqa: BLE001  a file that can't be read is not the one
            continue
        model, seat = _seat(path, models.load(Path(root) / "models" / f"{name}.json"))      # checks the weights themselves
        return path, model, seat["profile"]
    raise Refused(f"none of the {len(files)} version files in {run} has the weights {want[:12]} "
                  f"(benchmark.opponent_weights_sha256)")


def at_gate(model, profile: dict, block: dict, *, run_seed: int, check: int, player, max_in_flight: int, log_dir) -> dict:
    from vespasian.league import loop

    _, opponent, theirs = published(block)
    games = schedule.schedule(run_seed, "final", GATE_INDEX0 + check, block["pairs"])

    def rules(g):
        return sheets_of(g, block["sheets"])
    t0 = time.monotonic()
    got = player(model, opponent, games, sampling_a="trimmed", sampling_b="trimmed", max_in_flight=max_in_flight,
                 pool=block["teams"], record=True, label={"a": f"C{check}", "b": block["opponent"], "role": "published",
                                                          "purpose": "benchmark"},
                 log_dir=log_dir, rules=rules, inputs={"A": profile, "B": theirs})
    loop.check_games_against(games, got["games"], f"check {check} against {block['opponent']}", rules)
    if any((got.get("depth") or {}).values()):
        raise Refused("a side looked ahead: the benchmark is played without")
    if got.get("tainted"):
        raise Refused(f"{got['tainted']} games are tainted (a model could not judge a position)")
    xs = got["scores"]
    rate = gate.rate(gate.score(xs), len(xs))
    low, high = interval([xs[i:i + 2] for i in range(0, len(xs), 2)])
    return {"opponent": block["opponent"], "pairs": block["pairs"], "games": len(xs), "wins": xs.count(1), "draws": xs.count(0.5),
            "rate": rate, "low": low, "high": high, "seconds": round(time.monotonic() - t0, 1)}


# ------------------------------------------------------------------------------------------------------ the result
def interval(pairs) -> list | None:
    """The 95% interval of the rate, from the scores of each pair ([[1, 0.5], ...]): Wilson's, on as many games as the
    pairs are worth. Two games with the same teams swapped can agree more than two unrelated games do; they then count
    for less. They never count for more."""
    xs = [x for p in pairs for x in p]
    if not xs:
        return None
    rate = sum(xs) / len(xs)
    var, n = rate * (1 - rate), len(xs)
    if var > 0 and len(pairs) > 1:
        n /= max(1.0, statistics.variance(sum(p) / len(p) for p in pairs) / (var / 2))
    mid = (rate + Z95 ** 2 / (2 * n)) / (1 + Z95 ** 2 / n)
    half = Z95 * math.sqrt(var / n + Z95 ** 2 / (4 * n * n)) / (1 + Z95 ** 2 / n)
    return [round(max(0.0, mid - half), 4), round(min(1.0, mid + half), 4)]


def _tally(rows: list) -> dict:
    """rows: [(the scheduled game, its row)]"""
    pairs: dict = {}
    for g, r in rows:
        pairs.setdefault(g["pair"], []).append(r["score"])
    s = gate.score([r["score"] for _, r in rows])
    rate = Fraction(s) / len(rows) if rows else None
    return {"games": len(rows), "score": s, "rate": None if rate is None else str(rate),
            "rate_decimal": None if rate is None else float(rate), "interval_95": interval(list(pairs.values()))}


def _judge(name: str, plan: dict, games: list, chunks: list) -> dict:
    """The match's numbers and everything wrong with it, from the saved games alone."""
    m = plan["matches"][name]
    rows = [r for c in chunks for r in c["rows"]]
    seen = Counter(r["battle_seed"] for r in rows)
    want = {g["battle_seed"]: g for g in games}
    good = [(want[r["battle_seed"]], r) for r in rows if r["battle_seed"] in want and seen[r["battle_seed"]] == 1]
    names = {s: plan["seats"][s]["profile"]["name"] for s in "AB"}
    tainted = sum(c["tainted"] for c in chunks)
    counts = [
        (len(games) - len(good), "missing"),
        (len(rows) - len(good), "that the schedule does not hold, or holds once and that came twice"),
        (tainted, "tainted (a model could not judge a position)"),
        (sum(any(r[k] != g[k] for k in ("team_seed", "seat_of")) or r["teams_ok"] is not True
             or r["logged_seed"] != play.seed_string(g["battle_seed"]) for g, r in good),
         "not shown to be played with the scheduled teams, seats and seed"),
        (sum(r["rules"] != sheets_of(g, m["sheets"]) for g, r in good), "not shown to be played with the sheets asked for"),
        (sum(r["inputs"] != names for _, r in good), f"not shown to be played with the inputs {names['A']} and {names['B']}"),
        (sum(not r["from_pack"] for _, r in good if name == "pack"), "not with teams of the pack's held-out split"),
    ]
    problems = [f"{n} games {what}" for n, what in counts if n]
    if any(any((c.get("depth") or {}).values()) for c in chunks):
        problems.append("a side looked ahead: the benchmark is played without")
    if any(c["one_pass_share"] not in (None, 1) for c in chunks):
        problems.append("some decisions did not come from exactly one pass of the model")
    out = {**_tally(good), "of": len(games), "tainted": tainted, "replayed": sum(bool(r["replays"]) for _, r in good),
           "teams": m["teams"], "sheets": m["sheets"], "schedule_sha256": m["schedule_sha256"], "problems": problems,
           "decisions": sum(c["decisions"] or 0 for c in chunks), "devices": sorted({str(c["device"]) for c in chunks}),
           "seconds": round(sum(c["seconds"] for c in chunks), 1)}

    def by(key):
        groups: dict = {}
        for g, r in good:
            groups.setdefault(key(g, r), []).append((g, r))
        return {k: _tally(v) for k, v in sorted(groups.items())}
    out["by_sheets"] = by(lambda g, r: sheets_of(g, m["sheets"]))
    if name == "pack":
        out["by_teams"] = by(lambda g, r: "rare" if "rare" in r["tiers"].values() else "common")
    return out


def _result(plan: dict, played: dict) -> dict:
    def judged(name):
        return _judge(name, plan, schedule.schedule(plan["seed"], "final", plan["matches"][name]["index"], plan["pairs"]),
                      played[name])

    main = judged("benchmark")
    problems = plan["not_the_agreed_match"] + main.pop("problems")
    enough = main["games"] > 0 and not gate.below(main["score"], main["games"], plan["min_rate"])
    verdict = "NOT VALID" if problems else "PASS" if enough else "FAIL"
    return {"format": FORMAT, "verdict": verdict, "pass": verdict == "PASS", "valid": not problems, "problems": problems,
            "min_rate": plan["min_rate"], **main, "seed": plan["seed"], "seed_given": plan["seed_given"], "run": plan["run"],
            "opponent_run": plan["opponent_run"],
            "opponent_weights_sha256": plan["opponent_weights_sha256"], "seats": plan["seats"], "commit": plan["commit"],
            "calculator": plan["calculator"], "builds": plan["builds"], "plan_sha256": _sha(plan),
            "pack": judged("pack") if "pack" in played else None}


def earlier(out: Path, name: str) -> list:
    """The matches of settings `name` in the folders beside `out`, whatever version they tried."""
    rows = []
    for f in sorted(Path(out).resolve().parent.glob("*/benchmark.json")):
        if f.parent == Path(out).resolve():
            continue
        try:
            r = json.loads(f.read_text())
            a = r["seats"]["A"]
            if a["settings"] == name:
                rows.append({"folder": f.parent.name, "version": a["version"], "name": a["name"], "weights_sha256": a["weights_sha256"],
                             "rehearsal": r["of"] != 2 * RULE["pairs"] or r.get("seed_given", True),
                             **{k: r[k] for k in ("verdict", "score", "games", "of")}})
        except (OSError, ValueError, KeyError, TypeError):
            rows.append({"folder": f.parent.name, "verdict": "UNREADABLE"})
    return rows


def _earlier_line(e: dict) -> str:
    if e["verdict"] == "UNREADABLE":
        return f"  {e['folder']}: its benchmark.json can't be read"
    return (f"  {e['folder']}: {e['name']} (weights {e['weights_sha256'][:12]}), {e['verdict']}, {e['score']:g} of "
            f"{e['games']} played of {e['of']}" + (" (a rehearsal)" if e["rehearsal"] else ""))


def _line(what: str, t: dict) -> str:
    if not t["games"]:
        return f"  {what:<14} no games"
    lo, hi = t["interval_95"]
    return (f"  {what:<14} {t['score']:g} of {t['games']} = {100 * t['rate_decimal']:.2f}% "
            f"(95% interval {100 * lo:.1f}% to {100 * hi:.1f}%)")


def report(r: dict) -> str:
    a, b = r["seats"]["A"], r["seats"]["B"]

    def seat(s):
        return (f"{s['settings']} {s['name']} (weights {s['weights_sha256'][:12]}, settings {s['settings_sha256'][:12]}, "
                f"inputs {s['profile']['name']})")

    def match(m):
        return (f"  {m['games']} of {m['of']} games, {m['tainted']} tainted, {m['replayed']} replayed; teams {m['teams']}; "
                f"sheets {m['sheets']}; schedule {m['schedule_sha256'][:12]}")
    called = {n.word: n for n in (names.ITERATIONS, names.VERSIONS)}
    k = r["run"]
    where = "no training run was found for it" if k["folder"] is None else (
        f"from the training run {k['folder']}: " + (
            f"none of its {k['names']}s" if k["version"] is None else called[k["names"]].name(k["version"]))
        + (f", its current best {k['names']}" if k["version"] == k["best"]
           else f"; its current best {k['names']} is {called[k['names']].name(k['best'])}"))
    k = r["opponent_run"]
    theirs = "    no training run was found for it" if k["folder"] is None else (
        f"    from the training run {k['folder']}, whose best {k['names']} is {called[k['names']].name(k['best'])}")
    out = [f"VERDICT: {r['verdict']}", f"  {seat(a)}", f"    {where}", f"  against {seat(b)}", theirs,
           "    the opponent the settings name" if r["opponent_weights_sha256"] == b["weights_sha256"]
           else "    NOT shown to be the opponent the settings name", _line("score", r),
           f"  the bar        {100 * r['min_rate']:g}%",
           *([_line(f"{s} sheets", t) for s, t in r["by_sheets"].items()] if r["sheets"] == "mixed" else []), match(r),
           f"  seed {r['seed']} ({'given by hand' if r['seed_given'] else 'from both weights and the settings'}), "
           f"commit {r['commit']}"]
    out += [f"  ! {p}" for p in r["problems"]]
    if r["earlier"]:
        out += ["", f"Other results of {a['settings']} beside this folder ({len(r['earlier'])}). Each further version that is "
                    "tried is another chance to pass by luck:", *map(_earlier_line, r["earlier"])]
    if r["pack"]:
        k = r["pack"]
        out += ["", "Report only, on the new model's own held-out teams (it decides nothing):", _line("score", k),
                *(_line(f"{s} sheets", t) for s, t in k["by_sheets"].items()),
                *(_line(f"{s} teams", t) for s, t in k["by_teams"].items()),
                "  (rare: a pair of games in which a team holds a form few pack teams use)", match(k)]
        out += [f"  ! {p}" for p in k["problems"]]
    return "\n".join(out)


# ------------------------------------------------------------------------------------------------------ the folder
def _json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise Refused(f"{path}: cannot be read ({e})") from None


def _saved(out: Path, plan: dict) -> dict:
    """{match: its chunks}, once every file is known to belong to this plan."""
    played = {}
    for name in plan["matches"]:
        f = out / f"{name}-games.json"
        doc = _json(f) if f.exists() else {"plan_sha256": _sha(plan), "chunks": []}
        if doc.get("plan_sha256") != _sha(plan):
            raise Refused(f"{f} holds the games of another plan than {out / 'plan.json'}")
        played[name] = doc["chunks"]
    return played


@contextlib.contextmanager
def _alone(out: Path):
    with open(out / "lock", "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused(f"another benchmark is writing in {out}") from None
        yield


def check(out) -> dict:
    out = Path(out)
    plan = _json(out / "plan.json")
    r, saved = _result(plan, _saved(out, plan)), _json(out / "benchmark.json")
    if not isinstance(saved, dict) or {k: v for k, v in saved.items() if k != "earlier"} != r:
        raise Refused(f"{out / 'benchmark.json'} is not the result of the games saved beside it")
    return {**r, "earlier": earlier(out, plan["seats"]["A"]["settings"])}           # as the folders beside it are now


def _held_against(settings: dict, opponent_settings: dict) -> dict:
    """The settings' benchmark block."""
    rule = settings["benchmark"]
    if rule is None:
        raise Refused(f"the settings of {settings['name']} have no benchmark")
    if opponent_settings["name"] != rule["opponent"]:
        raise Refused(f"{settings['name']} is held against {rule['opponent']}, not {opponent_settings['name']}")
    return rule


def pin_opponent(settings_path, opponent_path, opponent_settings: dict, opponent_run=None) -> dict:
    """Writes the weights of the opponent, the best version of its own finished run, into the settings file. Once: another
    opponent is refused."""
    from vespasian.ops import runcfg

    settings = models.load(settings_path)
    rule = _held_against(settings, opponent_settings)
    sha, was = _seat(opponent_path, opponent_settings)[1]["weights_sha256"], rule["opponent_weights_sha256"]
    if was not in (None, sha):
        raise Refused(f"{settings['name']} already names its opponent: benchmark.opponent_weights_sha256 is {was}, and this "
                      f"file has {sha}. To change the opponent on purpose, set it back to null first, by hand")
    wrong = _opponent_run(opponent_path, opponent_run, sha)[1]
    if why := _judge_is_opponent(settings, sha):
        wrong.append(why)
    if wrong:
        raise Refused("; ".join(wrong))
    rule["opponent_weights_sha256"] = sha
    runcfg._atomic_text(Path(settings_path), models.dumps(models.check(settings)))
    return settings


def run(model_path, opponent_path, settings: dict, opponent_settings: dict, *, out, seed: int | None = None, run_dir=None,
        opponent_run=None, pairs: int | None = None, also: str | None = None, player=None, in_flight: int = IN_FLIGHT,
        say=print) -> dict:
    from vespasian.ops import runcfg
    from vespasian.ops.procs import atomic_json

    player, out = player or play.play_games, Path(out)
    if not takes_profiles(player):
        raise Refused("play_games takes no `rules` and `inputs`: both models would play with the same inputs "
                      "(docs/v2-plan.md 2.7, package W9)")
    for s in (settings, opponent_settings):
        models.check(s)
    rule = _held_against(settings, opponent_settings)
    sides, seats = {}, {}
    for s, path, given in (("A", model_path, settings), ("B", opponent_path, opponent_settings)):
        sides[s], seats[s] = _seat(path, given)
    profiles = seats["A"]["profile"], seats["B"]["profile"]
    if profiles[0]["name"] == profiles[1]["name"] and profiles[0] != profiles[1]:
        raise Refused(f"both models' inputs are called {profiles[0]['name']}, but they are not the same")
    if rule["sheets"] != "open":
        for s in seats.values():
            if s["open_only"]:
                raise Refused(f"benchmark.sheets is {rule['sheets']!r}, but {s['settings']} plays open sheets only")
    pairs = rule["pairs"] if pairs is None else pairs
    facts, code = model_api.facts_option()["mode"], _code()
    given = seed
    seed = match_seed(seats, rule, pairs) if given is None else given
    trained, not_best = _training_run(model_path, run_dir, seats["A"]["weights_sha256"], settings)
    theirs, not_theirs = _opponent_run(opponent_path, opponent_run, seats["B"]["weights_sha256"])
    plan = json.loads(json.dumps({
        "format": FORMAT, "seed": seed, "seed_given": given is not None, "run": trained, "opponent_run": theirs,
        "opponent_weights_sha256": rule["opponent_weights_sha256"], "pairs": pairs, "min_rate": rule["min_rate"], "seats": seats,
        "matches": _matches(settings, seats, seed, pairs, also), "calculator": facts, "commit": code["commit"],
        "builds": runcfg.live_builds(ROOT),
        "not_the_agreed_match": _not_the_agreed_match(settings, opponent_settings, seats, pairs, facts, code, given)
        + not_best + not_theirs}))

    if not (out / "plan.json").exists() and out.exists() and (not out.is_dir() or any(p.name != "lock" for p in out.iterdir())):
        raise Refused(f"{out} is not empty and holds no benchmark: give a new folder")
    out.mkdir(parents=True, exist_ok=True)
    with _alone(out):
        if (out / "plan.json").exists():
            changed = _differences(_json(out / "plan.json"), plan)
            if changed:
                raise Refused(f"{out} holds another match, and two are never mixed. Give a new folder. " + "; ".join(changed))
        else:
            (out / "settings.json").write_text(models.dumps(settings))
            (out / "opponent-settings.json").write_text(models.dumps(opponent_settings))
            atomic_json(out / "plan.json", plan)
        played = _saved(out, plan)

        def save():
            for name, chunks in played.items():
                atomic_json(out / f"{name}-games.json", {"plan_sha256": _sha(plan), "chunks": chunks})
            r = {**_result(plan, played), "earlier": earlier(out, settings["name"])}
            atomic_json(out / "benchmark.json", r)
            runcfg._atomic_text(out / "report.txt", report(r) + "\n")
            return r

        save()
        for name, m in plan["matches"].items():
            _play(name, plan, schedule.schedule(seed, "final", m["index"], pairs), sides, player, out, in_flight, save,
                  played[name], say)
        return save()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m vespasian.league.benchmark", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    needed = [ap.add_argument("--model", help="the new model: V<n>.pt or a model file"),
              ap.add_argument("--settings", help="its settings, models/<name>.json"),
              ap.add_argument("--opponent", help="the published model it must beat"),
              ap.add_argument("--opponent-settings", help="that model's settings"),
              ap.add_argument("--out", help="a new folder, or the one of the same match to go on with")]
    ap.add_argument("--run", help="the new model's training run (default: the run folder its version file lies in)")
    ap.add_argument("--opponent-run", help="the opponent's training run (default: the run folder its version file lies in)")
    ap.add_argument("--pairs", type=int, help="fewer pairs, for a rehearsal (never valid)")
    ap.add_argument("--seed", type=int, help="other games, for a rehearsal (never valid); a benchmark's seed is worked out "
                                             "from the two models")
    ap.add_argument("--also", choices=("pack",), help="then a report-only match on the new model's held-out teams")
    ap.add_argument("--in-flight", type=int, default=IN_FLIGHT, help=f"games at once (default {IN_FLIGHT})")
    ap.add_argument("--check", metavar="DIR", help="judge a finished folder again; plays nothing")
    ap.add_argument("--pin-opponent", action="store_true", help="write the opponent's weights into --settings; plays nothing")
    a = ap.parse_args(argv)
    if a.pin_opponent:
        needed = [x for x in needed if x.dest in ("settings", "opponent", "opponent_settings")]
    missing = [x.option_strings[0] for x in needed if getattr(a, x.dest) is None]
    if not a.check and missing:
        ap.error(f"missing: {', '.join(missing)}")
    try:
        if a.pin_opponent:
            s = pin_opponent(a.settings, a.opponent, models.load(a.opponent_settings), a.opponent_run)
            print(f"{a.settings}: benchmark.opponent_weights_sha256 is {s['benchmark']['opponent_weights_sha256']}. Commit it")
            return 0
        if a.check:
            r = check(a.check)
        else:
            r = run(a.model, a.opponent, models.load(a.settings), models.load(a.opponent_settings), seed=a.seed,
                    run_dir=a.run, opponent_run=a.opponent_run, out=a.out, pairs=a.pairs, also=a.also, in_flight=a.in_flight)
    except (Refused, models.SettingsError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    except play.UnplayableGame as e:
        print(f"stopped, NOT VALID: {e}. Record: {e.path}. The same command would stop there again; the cause needs a fix",
              file=sys.stderr)
        return EXIT["NOT VALID"]
    print(report(r))
    rehearsed = not a.check and (r["seed_given"] or a.pairs not in (None, RULE["pairs"])) and r["games"] == r["of"]
    return 0 if rehearsed else EXIT[r["verdict"]]


__all__ = ["FORMAT", "RULE", "SHEETS", "Refused", "run", "check", "pin_opponent", "match_seed", "earlier", "report", "interval", "sheets_of", "takes_profiles",
           "at_gate", "published"]


if __name__ == "__main__":
    sys.exit(main())
