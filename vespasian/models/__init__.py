"""One settings file per model (docs/v2-plan.md 1.11, 2.1): models/<name>.json holds everything that makes a model, and
render() turns it into the run configuration that ops/launch and ops/run use. A new model is a new settings file.

    load(path) -> settings                 checked; SettingsError names the first problem by its exact key
    check(settings) -> settings            the same checks on a settings object
    render(settings, *, run_seed, k_updates, dev=False, root=ROOT, dev_run=None) -> a vespasian-run-config/1
        a real render (dev False) refuses a file that is missing or does not match its sha256, and any setting the code
        would ignore. dev True allows files that are not there yet and uses run.DEV_TRAINER; dev_run holds the
        development options of ops/run (DEV_RUN_KEYS)
    profile(settings) -> {"name", "buckets", "buckets_sha256", "sets", "sets_sha256", "closed"}   the input profile
    team_source(settings) -> "full" (the V1 generator) or "pack:<path>"
    stamp(path, root=ROOT, judge=None) -> settings     fills every sha256 from its file and rewrites the settings file. A pack
        that was not made with the values of `builder` is refused (check_pack), and builder.judge_weights_sha256 (of an imported
        pack: builder.teams_sha256) is taken from it when it is null. judge: a judge's version file; then only that hash is written, before the search
    SHARES                                 the shares a pack is drawn with when nothing else is said (shares.json, read by
                                           engine/src/teamgen/pack.js too)
    search_settings(builder) -> evolve.Settings        the search that a `builder` block asks for
    pack_differences(builder, pack) -> [(key, why)]    where a pack is not what the block asks for
    sibling(settings_file, name) -> Path   the settings of another model: beside the file, else in models/
    settings_sha256(settings) -> hex       over the canonical JSON of the content, so layout and key order do not matter
    dumps(settings) -> str                 the form the committed files have

`builder` has two forms (BUILDER): a search that a judge rates, or {"origin": "import", ...}, a file of teams that nobody rated.
The optional block "look_ahead" is vespasian/lookahead/settings.py's; nothing of it is loaded without the block.
The optional block "speed" says how a run computes, not what it learns: {"actor_device": "cpu"} puts the whole move chooser on the
processor while the learner stays on the GPU, {"learner": {"flat_adam": true}} is the learner's switch of that name; so are
"fast_gpu", our own GPU kernels, and "scale_loss", which half precision needs to keep small gradients (docs/decisions.md). render()
puts all into the run's trainer block; without them it says nothing about them, and the code's defaults hold.
{"games_in_flight": 2048} is how many training games run at once: without actor_device the learner's GPU chooses the moves, and
the more games wait for one, the larger its batches. {"actor": {"rust": true}}, with actor_device "cpu": the model's pass for
choosing moves in Rust (chooser/); "half": true beside it, most of it in half precision (the user's tentative yes, 2026-12-31).
{"rust_game_threads": 2} has the training games played in Rust by that many threads (vespasian/rsbattles), in development runs only
for now. {"end_decided": 0.95} beside it ends most of those games once both players' win estimates agree on 95% (docs/battles.md), in
development runs only: it changes what is learned.
"mid_battle_share": 0.15 starts that share of the training games in the middle of earlier ones, and ppo.value_lambda gives what the win
estimate is trained towards a smoothing of its own beside gae_lambda; both need rust_game_threads (docs/battles.md) and are for
development runs only until their learning test has passed.
Other optional keys (absent = as MD V2): model.skip_empty (the transformer leaves empty tokens out: net.live_tokens), ppo.passes (1 or 2),
ppo.accumulate, ppo.value_weight (train/ppo.py), opponent_mix.floor, .half_life and
.redraw_every (league/mix.py), gate.min_gain (a stop rule: league/rating.gains).
The checks are the table SPEC below. A sha256 is always that of the file's bytes. Paths are relative to the project.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORMAT = "vespasian-model-settings/1"
# every file the settings name; the sha256 key of FILES[i] is f"{FILES[i]}_sha256"
FILES = ("pool.universe", "teams.pack", "odds.buckets", "odds.sets", "start_from")
SHARES = json.loads((ROOT / "engine" / "src" / "teamgen" / "shares.json").read_text())


class SettingsError(ValueError):
    """Settings that may not make a model. The message starts with the exact key ("sheets.closed_share: ...")."""


def _fail(key: str, why: str):
    raise SettingsError(f"{key}: {why}")


# ---- checks: each takes (value, key) and raises SettingsError ------------------------------------------------------

def _object(required: dict, optional: dict | None = None):
    known = {**required, **(optional or {})}

    def check_object(v, key):
        if not isinstance(v, dict):
            _fail(key or "settings", f"must be an object, got {v!r}")
        at = f"{key}." if key else ""
        for k in v:
            if k not in known:
                _fail(at + k, f"unknown key (known: {', '.join(known)})")
        for k in required:
            if k not in v:
                _fail(at + k, "missing")
        for k, checker in known.items():
            if k in v:
                checker(v[k], at + k)
    return check_object


def _or_null(checker):
    return lambda v, key: None if v is None else checker(v, key)


def _number(low, high=math.inf, *, above=False, below=False):
    span = f"{'above' if above else 'at least'} {low}" + (
        "" if high == math.inf else f" and {'below' if below else 'at most'} {high}")

    def check_number(v, key):
        ok = isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
        if not ok or not (v > low if above else v >= low) or not (v < high if below else v <= high):
            _fail(key, f"must be a number {span}, got {v!r}")
    return check_number


def _whole(low: int):
    def check_whole(v, key):
        if isinstance(v, bool) or not isinstance(v, int) or v < low:
            _fail(key, f"must be a whole number, at least {low}, got {v!r}")
    return check_whole


def _one_of(*allowed):
    def check_one_of(v, key):
        if not any(type(v) is type(a) and v == a for a in allowed):
            _fail(key, f"must be {' or '.join(map(repr, allowed))}, got {v!r}")
    return check_one_of


def _text(pattern: str, what: str):
    def check_text(v, key):
        if not isinstance(v, str) or not re.fullmatch(pattern, v):
            _fail(key, f"must be {what}, got {v!r}")
    return check_text


def _list_of(checker):
    def check_list(v, key):
        if not isinstance(v, list) or not v:
            _fail(key, f"must be a list with something in it, got {v!r}")
        for x in v:
            checker(x, key)
    return check_list


_versions = _list_of(_whole(0))


SHARE = _number(0, 1)
NAME = _text(r"[a-z0-9][a-z0-9.-]*", "a name in small letters, digits, dots and dashes")
WORDS = _text(r".*\S.*", "some text")
PATH = _text(r"\S.*", "the path of a file")
SHA256 = _text(r"[0-9a-f]{64}", "a sha256 (64 hex digits)")


def _shares(*names):
    parts = _object(dict.fromkeys(names, SHARE))

    def check_shares(v, key):
        parts(v, key)
        if abs(math.fsum(v.values()) - 1) > 1e-9:
            _fail(key, f"the shares must sum to 1, they sum to {math.fsum(v.values()):g}")
    return check_shares


# ---- the settings --------------------------------------------------------------------------------------------------

# teams.source -> what `teams` and `pool` hold for it
TEAMS = {
    "generator": _object({"source": _one_of("generator"), "random_share": SHARE, "archetype_share": SHARE}),
    "pack": _object({"source": _one_of("pack"), "pack": PATH, "pack_sha256": _or_null(SHA256),
                     "mix": _shares("top", "mutant", "legal"), "spreads": _shares("own", "species", "unusual")}),
}
POOL = {
    "generator": _object({"rule": _one_of("top100"), "species": _whole(1)}),
    "pack": _object({"rule": _one_of("all-legal"), "universe": PATH, "universe_sha256": _or_null(SHA256)}),
}


def _teams(v, key):
    if not isinstance(v, dict):
        _fail(key, f"must be an object, got {v!r}")
    if "source" not in v:
        _fail(f"{key}.source", "missing")
    _one_of(*TEAMS)(v["source"], f"{key}.source")
    TEAMS[v["source"]](v, key)


def _look_ahead(v, key):
    from vespasian.lookahead import settings as look_ahead

    look_ahead.check(v, key)


SHEETS = _object({"closed_share": SHARE, "closed_facts": _one_of("neutral", "believed")})
SLICE_FLOOR = _object({"open": SHARE, "closed": SHARE})
# only what the owner has decided a real run may use (docs/decisions.md, "MD V2 runs the whole move chooser on the processor")
LEARNER_SPEED = _object({}, {k: _one_of(True, False) for k in ("flat_adam", "fast_gpu", "scale_loss")})
SPEED = _object({}, {"actor_device": _one_of("cpu"), "actor": _object({}, {"rust": _one_of(True, False), "half": _one_of(True, False)}),
                     "games_in_flight": _whole(8), "learner": LEARNER_SPEED, "rust_game_threads": _whole(1), "end_decided": _number(0.5, 1, above=True, below=True)})

MID_BATTLE = _number(0, 0.5, above=True)
_updates = _list_of(_whole(1))
_PUBLISHED = {"opponent": NAME, "opponent_weights_sha256": _or_null(SHA256), "teams": WORDS, "sheets": _one_of("open", "closed", "mixed")}
_opponents = _list_of(_object(_PUBLISHED))
GATE_BENCHMARK = _object({**_PUBLISHED, "pairs": _whole(1)})
MIN_GAIN = _object({"points": _number(0, above=True), "doublings": _whole(1), "first_games": _whole(1), "checks": _whole(1)})

PACK_SIZES = {"mutants": _whole(0), "legal": _whole(0), "heldout_share": _number(0, 1, above=True, below=True),
              "form_cap": _number(0, 1, above=True)}
# how the pack's best teams come about: "import" is a file of teams (teambuilder pack --teams); without `origin`, a search
BUILDER = {
    "import": _object({"origin": _one_of("import"), "teams_sha256": _or_null(SHA256), "seed": _whole(0), "pack": _object(PACK_SIZES)}),
    "search": _object({
        "judge": WORDS, "judge_weights_sha256": _or_null(SHA256), "judge_pool": _one_of("default", "all"),
        "judge_sheets": _one_of("open", "closed"), "uncounted": _one_of(True, False), "seed": _whole(0),
        "generations": _whole(1), "niche_keep": _whole(0), "niche_children": _whole(0),
        "niche_screen": _whole(0), "niche_pass": _whole(0), "six_keep": _whole(0),
        "pack": _object({"top": _whole(1), "coverage": _whole(1), **PACK_SIZES})},
        {"matchups": _one_of("preview", "games"), "dedup": _one_of("stats", "items", "moves", "six"),
         **dict.fromkeys(("survivors", "children", "immigrants", "opponents", "refresh", "panel", "shuffles"), _whole(1))}),
}


def is_import(builder) -> bool:
    return isinstance(builder, dict) and "origin" in builder


def _builder(v, key):
    BUILDER["import" if is_import(v) else "search"](v, key)


SPEC = _object({
    "format": _one_of(FORMAT),
    "name": NAME,
    "release": WORDS,
    "run_config_layout": _one_of("v1", "v2"),
    "regulation": _object({"format_id": WORDS, "showdown_commit": WORDS}),
    "teams": _teams,
    "pool": lambda v, key: None,                        # by teams.source, in check()
    "sheets": SHEETS,
    "odds": _object({"buckets": PATH, "buckets_sha256": _or_null(SHA256),
                     "sets": _or_null(PATH), "sets_sha256": _or_null(SHA256)}),
    "inputs": _object({"schema_version": _whole(1), "names_hidden_share": SHARE}),
    "model": _object({"config": _one_of("standard", "tiny"), "kind": WORDS, "params_min": _whole(1),
                      "params_max": _whole(1)},
                     {"width": _or_null(_whole(1)), "layers": _or_null(_whole(1)), "skip_empty": _one_of(True, False)}),
    "ppo": _object({"lr": _number(0, above=True), "clip": _number(0, above=True), "discount": SHARE,
                    "entropy_coef": _number(0), "gae_lambda": SHARE, "batch_size": _whole(1),
                    "lr_schedule": _one_of("adaptive", "fixed"), "target_kl": _or_null(_number(0, above=True)),
                    "lr_min": _or_null(_number(0, above=True)), "lr_max": _or_null(_number(0, above=True)),
                    "opp_pred_weight": _number(0)}, {"passes": _one_of(1, 2), "accumulate": _whole(1), "keep": _number(0.25, 1), "side_share": SHARE,
                                              "minibatch": _one_of(512, 1024), "value_lambda": SHARE,
                                              "value_weight": _number(0, above=True)}),
    "opponent_mix": _object({"past_share": SHARE, "weighting": _one_of("struggle", "uniform"), "max_loaded": _whole(1)},
                            {"floor": _number(0, 1, above=True), "half_life": _whole(1), "redraw_every": _whole(1)}),
    "start_from": _or_null(PATH),
    "gate": _object({"pairs": _whole(1), "eval_pairs": _whole(1), "rating_pairs": _whole(1), "references": _versions,
                     "slice_floor": _or_null(SLICE_FLOOR)},
                    {"round_robin_pairs": _whole(0), "top_choice": _one_of(True, False), "plateau": _whole(1), "min_gain": MIN_GAIN,
                     "first_updates": _updates, "record_every": _whole(1), "misses_join": _one_of(True, False)}),
    "benchmark": _or_null(_object({"opponent": NAME, "opponent_weights_sha256": _or_null(SHA256), "pairs": _whole(1), "min_rate": _number(0, 1, above=True),
                                   "teams": _text(r"full|pack:\S.*", "'full' or 'pack:<path>'"),
                                   "sheets": _one_of("open", "closed", "mixed")},
                                  {"gate_pairs": _whole(0),          # pairs at the checks of gate.record_every too, for the record only
                                   "gate_also": _opponents})),       # and more published models, as many pairs each
    "builder": _or_null(_builder),
}, {"start_from_sha256": _or_null(SHA256), "look_ahead": _look_ahead, "speed": SPEED, "mid_battle_share": MID_BATTLE})

# Layout "v1" is the live run's configuration: it has no place for these, so they must have the value V1 ran with.
LAYOUT_V1 = {"teams.source": "generator", "sheets.closed_share": 0, "sheets.closed_facts": "neutral",
             "odds.buckets": "data/bucket-table.json.gz", "odds.sets": None, "inputs.schema_version": 1,
             "start_from": None, "gate.slice_floor": None, "gate.plateau": None, "gate.min_gain": None, "gate.first_updates": None, "gate.record_every": None, "gate.misses_join": None, "benchmark.gate_pairs": None,
             "benchmark.gate_also": None, "look_ahead": None,
             "speed": None, "mid_battle_share": None}

# settings key -> where the run configuration's template holds the value the code uses. ops/run does not pass these on
# (or refuses another value), so another value would only look as if it did something.
FIXED = {
    "gate.references": "gate.references",
    "inputs.names_hidden_share": "pool.names_hidden_share", "model.kind": "model.kind", "ppo.clip": "ppo.clip",
    "ppo.discount": "ppo.discount", "ppo.opp_pred_weight": "ppo.opp_pred_weight",
    "teams.random_share": "pool.random_share", "teams.archetype_share": "pool.archetype_share",
    "pool.species": "pool.species",
}


def _get(d: dict, key: str):
    for k in key.split("."):
        d = d.get(k) if isinstance(d, dict) else None
    return d


def _put(d: dict, key: str, value) -> None:
    *path, last = key.split(".")
    for k in path:
        d = d[k]
    d[last] = value


def _files(settings: dict) -> list[str]:
    return [k for k in FILES if _get(settings, k) is not None]


def check(settings: dict) -> dict:
    from vespasian.config import FROZEN

    SPEC(settings, "")
    POOL[settings["teams"]["source"]](settings["pool"], "pool")
    for k in ("format_id", "showdown_commit"):
        if settings["regulation"][k] != FROZEN[k]:
            _fail(f"regulation.{k}", f"this code plays {FROZEN[k]!r} (config.FROZEN), got {settings['regulation'][k]!r}")
    if settings["run_config_layout"] == "v1":
        for k, want in LAYOUT_V1.items():
            if _get(settings, k) != want:
                _fail(k, f"run_config_layout 'v1' has no place for it, so it must be {want!r}, got {_get(settings, k)!r}")
    if settings["sheets"]["closed_facts"] == "believed" and settings["odds"]["sets"] is None:
        _fail("odds.sets", "sheets.closed_facts 'believed' needs a set-odds file, got null")
    if _get(settings, "speed.rust_game_threads") is not None and settings["sheets"]["closed_facts"] != "believed":
        _fail("speed.rust_game_threads", "games in Rust fill in the likeliest hidden sets, so sheets.closed_facts must be 'believed'")
    if _get(settings, "speed.end_decided") is not None and _get(settings, "speed.rust_game_threads") is None:
        _fail("speed.end_decided", "only the games in Rust can end early, so speed.rust_game_threads must be set")
    for k in ("mid_battle_share", "ppo.value_lambda"):
        if _get(settings, k) is not None and _get(settings, "speed.rust_game_threads") is None:
            _fail(k, "only the games in Rust have it, so speed.rust_game_threads must be set")
    for k in ("odds.sets", "start_from"):
        if _get(settings, k) is None and _get(settings, f"{k}_sha256") is not None:
            _fail(f"{k}_sha256", f"must be null while {k} is null")
    if settings["builder"] is not None and not is_import(settings["builder"]):       # an import has no search and no judge
        b = settings["builder"]
        try:
            search = search_settings(b)
        except ValueError as e:
            _fail("builder", str(e))
        if b["pack"]["coverage"] > b["niche_keep"]:
            _fail("builder.pack.coverage", f"is {b['pack']['coverage']}, but the search keeps only {b['niche_keep']} teams of a "
                                           "form (builder.niche_keep)")
        if b["pack"]["top"] > search.survivors:
            _fail("builder.pack.top", f"is {b['pack']['top']}, but the search keeps only {search.survivors} of the global best")
        rule, judge = settings["benchmark"], b["judge_weights_sha256"]
        pinned = rule and rule["opponent_weights_sha256"]
        if pinned and judge and rule["opponent"] == b["judge"] and pinned != judge:
            _fail("benchmark.opponent_weights_sha256", f"is {pinned}, but builder.judge_weights_sha256 is {judge}, and both are "
                                                       f"{b['judge']}")
    if settings["benchmark"] and settings["benchmark"]["sheets"] != "open" and not settings["sheets"]["closed_share"]:
        _fail("benchmark.sheets", f"is {settings['benchmark']['sheets']!r}, but sheets.closed_share is 0: this model plays "
                                  f"open sheets only")
    m = settings["model"]
    if m["params_min"] > m["params_max"]:
        _fail("model.params_min", f"is above model.params_max ({m['params_min']} > {m['params_max']})")
    return settings


def _no_twins(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            _fail(k, "given twice")
        out[k] = v
    return out


def load(path) -> dict:
    try:
        return check(json.loads(Path(path).read_text(), object_pairs_hook=_no_twins))
    except SettingsError as e:
        raise SettingsError(f"{path}: {e}") from None
    except (OSError, ValueError) as e:
        raise SettingsError(f"{path}: cannot be read ({e})") from None


def dumps(settings: dict) -> str:
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"


def settings_sha256(settings: dict) -> str:
    from vespasian.ops.runcfg import canonical

    return hashlib.sha256(canonical(settings).encode()).hexdigest()


# ---- the files the settings name -----------------------------------------------------------------------------------

def _hash_file(settings: dict, key: str, root) -> str:
    p = Path(root) / _get(settings, key)
    if not p.is_file():
        _fail(key, f"no such file: {p}")
    with p.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def check_files(settings: dict, root=ROOT) -> None:
    """Every file is there and has the sha256 the settings give."""
    for key in _files(settings):
        want, got = _get(settings, f"{key}_sha256"), _hash_file(settings, key, root)
        if want is None:
            _fail(f"{key}_sha256", "is null: run `python -m vespasian.models stamp` on the settings file")
        if want != got:
            _fail(f"{key}_sha256", f"is {want}, but {_get(settings, key)} has {got}")
    check_pack(settings, root)


def stamped(settings: dict, root=ROOT) -> dict:
    """A copy with every sha256 taken from its file."""
    out = copy.deepcopy(settings)
    for key in _files(out):
        _put(out, f"{key}_sha256", _hash_file(out, key, root))
    return out


def stamp(path, root=ROOT, judge=None) -> dict:
    from vespasian.ops.runcfg import _atomic_text

    out = load(path)
    if judge is not None:
        _stamp_judge(out, path, judge)
    else:
        out = stamped(out, root)
        if out["teams"]["source"] == "pack":
            if is_import(out["builder"]):
                if out["builder"]["teams_sha256"] is None:
                    out["builder"]["teams_sha256"] = _pack(out, root)["builder"].get("teams_sha256")
            elif out["builder"] is not None and out["builder"]["judge_weights_sha256"] is None:
                out["builder"]["judge_weights_sha256"] = _pack(out, root)["judge"].get("weights_sha256")
            check_pack(out, root)
    _atomic_text(Path(path), dumps(out))
    return out


# ---- the pack against the settings it was made for -----------------------------------------------------------------

def sibling(settings_file, name: str) -> Path:
    beside = Path(settings_file).resolve().parent / f"{name}.json"
    found = beside if beside.is_file() else ROOT / "models" / f"{name}.json"
    if not found.is_file():
        _fail("builder.judge", f"there are no settings models/{name}.json, so nothing says what this judge reads")
    return found


def search_settings(builder: dict, matchups: str | None = None):
    from dataclasses import fields

    from vespasian.teambuilder.evolve import Settings

    known = {f.name for f in fields(Settings)} - {"matchups"}
    return Settings.for_mode(matchups or builder.get("matchups", "preview"), **{k: v for k, v in builder.items() if k in known})


def pack_differences(builder: dict, pack: dict) -> list[tuple[str, str]]:
    from dataclasses import asdict

    judge, made = pack["judge"], pack["builder"]
    out = []

    def same(key, want, got):
        if want != got:
            out.append((f"builder.{key}", f"is {want!r}, but the pack was made with {got!r}"))

    if judge.get("stand_in") is not False:
        out.append(("teams.pack", f"a stand-in judge ({judge.get('spec')}) rated its teams, so it is good for tests only"))
    if made["pack"].get("test") is not False:
        out.append(("teams.pack", "it is marked as a test pack"))
    asked = {**builder["pack"], "seed": builder["seed"]}
    sizes = [(f"builder.pack.{key}" if key != "seed" else "builder.seed",
              f"is {want!r}, but `pack` was run with {made['pack'].get(key)!r}")
             for key, want in asked.items() if made["pack"].get(key) != want]
    if is_import(builder) or "origin" in made:
        same("origin", builder.get("origin"), made.get("origin"))
        if out and out[-1][0] == "builder.origin":
            return out                  # one is a search and the other a file: there is nothing more to compare
        if builder["teams_sha256"] is None:
            out.append(("builder.teams_sha256", "is null: run `python -m vespasian.models stamp` on the settings file"))
        else:
            same("teams_sha256", builder["teams_sha256"], made.get("teams_sha256"))
        return out + sizes
    same("judge", builder["judge"], judge.get("name"))
    if builder["judge_weights_sha256"] is None:
        out.append(("builder.judge_weights_sha256", "is null: run `python -m vespasian.models stamp` on the settings file"))
    else:
        same("judge_weights_sha256", builder["judge_weights_sha256"], judge.get("weights_sha256"))
    inputs = judge.get("inputs")
    same("judge_sheets", builder["judge_sheets"], inputs["sheets"] if inputs else "open")
    if inputs and inputs["profile"] != judge.get("name"):
        out.append(("builder.judge", f"the judge was shown the inputs of {inputs['profile']}, not its own"))
    for key, want in asdict(search_settings(builder)).items():
        same(key, want, made["settings"].get(key))
    if made["generation"] != builder["generations"]:
        out.append(("builder.generations", f"is {builder['generations']}, but the pack was made after generation {made['generation']}"))
    same("seed", builder["seed"], made["seed"])
    return out + sizes


def _gz(settings: dict, key: str, root) -> dict:
    import gzip

    file = Path(root) / _get(settings, key)
    try:
        data = json.loads(gzip.decompress(file.read_bytes()))
    except (OSError, EOFError, ValueError) as e:
        _fail(key, f"{file} cannot be read ({type(e).__name__}: {e})")
    if not isinstance(data, dict):
        _fail(key, f"{file} does not hold an object")
    return data


def _pack(settings: dict, root) -> dict:
    pack = _gz(settings, "teams.pack", root)
    if any(not isinstance(pack.get(k), dict) for k in ("judge", "builder")) or \
            any(k not in pack["builder"] for k in (("teams_sha256", "pack", "seed") if is_import(pack["builder"]) else
                                                   ("settings", "pack", "seed", "generation"))):
        _fail("teams.pack", "it does not say how it was made; build it again with `python -m vespasian.teambuilder pack`")
    return pack


def check_pack(settings: dict, root=ROOT) -> None:
    """The pack was made with the values of `builder` by the judge named there, and both odds files were made from this pack
    with teams.mix. A pack from a stand-in judge or marked as a test pack is refused."""
    if settings["teams"]["source"] != "pack":
        return
    if settings["builder"] is None:
        _fail("builder", "is null, so nothing says how the pack should have been made")
    for key, why in pack_differences(settings["builder"], _pack(settings, root)):
        _fail(key, why)
    sha, mix = _hash_file(settings, "teams.pack", root), settings["teams"]["mix"]
    for key, named, used in (("odds.buckets", lambda d: d.get("stats_table_sha256"), lambda d: (d.get("method") or {}).get("mix")),
                             ("odds.sets", lambda d: f"pack:{d.get('pack_sha256')}", lambda d: d.get("mix"))):
        if _get(settings, key) is None:
            continue
        data = _gz(settings, key, root)
        if named(data) != f"pack:{sha}":
            _fail(key, f"it was made from {named(data)}, not from {settings['teams']['pack']} (pack:{sha})")
        if used(data) != mix:
            _fail(key, f"it was made with the shares {used(data)}, but teams.mix is {mix}")


def _stamp_judge(settings: dict, path, judge) -> None:
    from vespasian.teambuilder.judge import fits, load_judge
    from vespasian.teambuilder.pack import judge_of

    if settings["builder"] is None:
        _fail("builder", "is null, so it has no judge")
    if is_import(settings["builder"]):
        _fail("builder", "says that the teams are imported, so it has no judge")
    loaded = load_judge(str(judge))
    if judge_of(loaded.describe())["stand_in"]:
        _fail("builder.judge", f"{judge} has random weights: it is a stand-in, not {settings['builder']['judge']}")
    try:
        fits(loaded, sibling(path, settings["builder"]["judge"]))
    except SettingsError:
        raise
    except ValueError as e:
        _fail("builder.judge", str(e))
    before = settings["builder"]["judge_weights_sha256"]
    if before not in (None, loaded.weights_sha256):
        _fail("builder.judge_weights_sha256", f"already names another judge ({before}); set it to null to change the judge")
    settings["builder"]["judge_weights_sha256"] = loaded.weights_sha256


# ---- the run configuration -----------------------------------------------------------------------------------------

def profile(settings: dict) -> dict:
    return {"name": settings["name"], **{k: settings["odds"][k] for k in ("buckets", "buckets_sha256", "sets",
                                                                       "sets_sha256")},
            "closed": settings["sheets"]["closed_facts"]}


def team_source(settings: dict) -> str:
    t = settings["teams"]
    return f"pack:{t['pack']}" if t["source"] == "pack" else "full"


def _species(settings: dict, root, dev: bool) -> int | None:
    """How many Pokémon the pool holds: a pack's from its universe file (None in development while that is missing)."""
    if settings["teams"]["source"] != "pack":
        return settings["pool"]["species"]
    p = Path(root) / settings["pool"]["universe"]
    if dev and not p.is_file():
        return None
    try:
        return len(json.loads(p.read_text())["species"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        _fail("pool.universe", f"{p} is not a legal list ({type(e).__name__}: {e})")


def _run_block(settings: dict) -> dict:
    out = {"name": settings["name"], "sha256": settings_sha256(settings), "profile": profile(settings),
           "sheets": settings["sheets"], "teams": settings["teams"], "start_from": settings["start_from"],
           "slice_floor": settings["gate"]["slice_floor"]}
    if settings["start_from"] is not None:
        out["start_from_sha256"] = settings.get("start_from_sha256")
    if "look_ahead" in settings:
        from vespasian.lookahead.settings import filled

        out["look_ahead"] = filled(settings["look_ahead"])
    if "speed" in settings:
        out["speed"] = settings["speed"]
    if "mid_battle_share" in settings:
        out["mid_battle_share"] = settings["mid_battle_share"]
    out.update({k: settings["gate"][k] for k in ("plateau", "min_gain", "first_updates", "record_every", "misses_join") if k in settings["gate"]})
    b = settings["benchmark"]
    if b is not None and b.get("gate_pairs"):
        out["gate_benchmark"] = {**{k: b[k] for k in ("opponent", "opponent_weights_sha256", "teams", "sheets")},
                                 "pairs": b["gate_pairs"]}
        if b.get("gate_also"):
            out["gate_benchmark_also"] = [{**x, "pairs": b["gate_pairs"]} for x in b["gate_also"]]
    return copy.deepcopy(out)


def _trainer_speed(speed: dict) -> dict:
    """The keys of the run's trainer block that a "speed" block sets."""
    out = {}
    if "actor_device" in speed:
        out["actor_device"] = speed["actor_device"]
    if speed.get("actor"):
        out["actor"] = dict(speed["actor"])
    if "games_in_flight" in speed:
        out["games_in_flight"] = speed["games_in_flight"]
    if "rust_game_threads" in speed:
        out["rust_game_threads"] = speed["rust_game_threads"]
    if "end_decided" in speed:
        out["end_decided"] = speed["end_decided"]
    if speed.get("learner"):
        out["learner_options"] = dict(speed["learner"])
    return out


def check_run_block(cfg: dict) -> None:
    """The optional "settings" key of a run configuration (runcfg.validate)."""
    b = cfg["settings"]
    _object({"name": NAME, "sha256": SHA256,
             "profile": _object({"name": NAME, "buckets": PATH, "buckets_sha256": _or_null(SHA256),
                                 "sets": _or_null(PATH), "sets_sha256": _or_null(SHA256),
                                 "closed": _one_of("neutral", "believed")}),
             "sheets": SHEETS, "teams": _teams, "start_from": _or_null(PATH), "slice_floor": _or_null(SLICE_FLOOR)},
            {"start_from_sha256": _or_null(SHA256), "look_ahead": _look_ahead, "plateau": _whole(1), "min_gain": MIN_GAIN, "speed": SPEED,
             "mid_battle_share": MID_BATTLE,
             "first_updates": _updates, "record_every": _whole(1), "misses_join": _one_of(True, False), "gate_benchmark": GATE_BENCHMARK,
             "gate_benchmark_also": _list_of(GATE_BENCHMARK)})(b, "settings")
    if b["profile"]["closed"] != b["sheets"]["closed_facts"]:
        _fail("settings.profile.closed", f"is {b['profile']['closed']!r}, but settings.sheets.closed_facts is "
                                         f"{b['sheets']['closed_facts']!r}")
    if cfg["pool"].get("name") != team_source(b):
        _fail("pool.name", f"is {cfg['pool'].get('name')!r}, but settings.teams says {team_source(b)!r}")
    for key, want in _trainer_speed(b.get("speed") or {}).items():
        got = (cfg.get("trainer") or {}).get(key)
        if got != want:
            _fail(f"trainer.{key}", f"is {got!r}, but settings.speed asks for {want!r}")
    for key in ("games_in_flight", "rust_game_threads", "end_decided"):
        if key in (cfg.get("trainer") or {}) and key not in (b.get("speed") or {}):
            _fail(f"trainer.{key}", "is set, but settings.speed does not ask for it")
    if not cfg["dev"]:
        for key in ("profile.buckets", "profile.sets", "teams.pack", "start_from"):
            if _get(b, key) is not None and _get(b, f"{key}_sha256") is None:
                _fail(f"settings.{key}_sha256", "is null; only a configuration marked \"dev\": true may leave it open")


def render(settings: dict, *, run_seed: int, k_updates: int, dev: bool = False, root=ROOT,
           dev_run: dict | None = None) -> dict:
    from vespasian.encoder import schema
    from vespasian.ops import run, runcfg

    check(settings)
    if dev_run is not None and not dev:
        _fail("dev_run", "only a development render takes development options")
    v2 = settings["run_config_layout"] == "v2"
    if not dev:
        check_files(settings, root)
        asked = settings["inputs"]["schema_version"]
        if v2 and asked != schema.SCHEMA_VERSION:
            _fail("inputs.schema_version", f"is {asked}, but this build's encoder writes version {schema.SCHEMA_VERSION}")
    cfg = runcfg.template(run_seed=run_seed, k_updates=k_updates, dev=dev, **runcfg.live_builds(root))
    for key, where in FIXED.items():
        got, want = _get(settings, key), _get(cfg, where)
        if got is not None and got != want:
            _fail(key, f"is {got!r}, but the code fixes it at {want!r}; a settings file cannot change it")
    cfg["model"] = {"width": None, "layers": None, **settings["model"]}
    cfg["ppo"] = dict(settings["ppo"])
    cfg["opponent_mix"] = dict(settings["opponent_mix"])
    cfg["gate"] = {k: copy.copy(v) for k, v in settings["gate"].items() if k not in ("slice_floor", "plateau", "min_gain")}
    cfg["pool"] = {"name": team_source(settings), "species": _species(settings, root, dev),
                   "names_hidden_share": settings["inputs"]["names_hidden_share"]}
    if v2:
        cfg["settings"] = _run_block(settings)
    else:
        cfg["pool"].update({k: settings["teams"][k] for k in ("random_share", "archetype_share")})
    if dev:
        cfg["trainer"] = dict(run.DEV_TRAINER)
        cfg["dev_run"] = {"trainer": "phase5", **(dev_run or {})}
        try:
            run._dev_options(cfg)
        except run.Refused as e:
            _fail("dev_run", str(e))
    cfg["trainer"].update(_trainer_speed(settings.get("speed") or {}))
    try:
        return runcfg.validate(cfg)
    except runcfg.ConfigError as e:
        raise SettingsError(str(e)) from None
