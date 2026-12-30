"""LA0: the look_ahead block of a model settings file (vespasian/lookahead/settings.py, docs/think-ahead-plan.md 4.1).
Written before the code.

    settings.check(block, key="look_ahead") -> block     SettingsError names the first problem by its exact key
    settings.filled(block) -> {"play", "train"}          every key present, the missing ones at their default
    settings.play(block, depth=None) / train(block)      the settings to use, None when off
    settings.seats({"A": block or None, ...}) -> the play settings of each seat, None when every seat is off
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from vespasian import models
from vespasian.lookahead import settings as la

ROOT = Path(__file__).resolve().parents[2]
V1, V2 = ROOT / "models/md-v1.json", ROOT / "models/md-v2.json"
PLAY = {"depth": 0, "my_width": 6, "opp_width": 3, "worlds": 1, "rule": "reweight", "temperature": 0.03,
        "opp_model": "seat", "skip_top_prob": 1.0, "max_leaves": 150, "budget_ms": 0, "preview": 0, "preview_worlds": 0,
        "replies": "top", "switches": "random", "opp_temperature": 0.1}
TRAIN = {"depth": 0, "share": 0.05, "weight": 0.3, "my_width": 6, "opp_width": 1, "worlds": 1, "temperature": 0.2,
         "skip_top_prob": 1.0, "max_leaves": 150}   # opp_width, temperature and weight differ from play's: LA6b.md
# key -> (values inside the limits, values outside), the table of the plan
SHARED = {
    "depth": ([0, 1, 2, 3], [-1, 4, 1.0, True, "1", None]),
    "my_width": ([2, 12], [1, 13, 6.0]),
    "opp_width": ([1, 6], [0, 7]),
    "worlds": ([1, 4], [0, 5]),
    "temperature": ([0.005, 1, 0.1], [0.0049, 1.01, 0, "0.03", float("nan")]),
    "skip_top_prob": ([0.5, 1], [0.49, 1.01]),
    "max_leaves": ([1, 400], [0, 401]),
}
LIMITS = {
    "play": {**SHARED, "rule": (["reweight", "best_reply", "equilibrium", "anchored"], ["best", None]),
             "opp_model": (["seat", "predict"], ["head", 1]), "budget_ms": ([0, 60000], [-1, 60001, 0.5]),
             "preview": ([0, 1, 3], [-1, 4, True, 1.0]), "preview_worlds": ([0, 4, 16], [-1, 17]),
             "replies": (["top", "cover"], ["all", None]), "switches": (["random", "model"], ["best", 1]),
             "opp_temperature": ([0.005, 0.1, 1], [0.0049, 1.01, True])},
    "train": {**SHARED, "share": ([0, 1], [-0.01, 1.01, True]), "weight": ([0, 10], [-0.1, 10.1])},
}
CASES = [(part, key, *values) for part, table in LIMITS.items() for key, values in table.items()]


def test_the_defaults_are_the_plans_and_the_tables_cover_every_key():
    assert la.filled({}) == {"play": PLAY, "train": TRAIN}
    assert set(LIMITS["play"]) == set(PLAY) and set(LIMITS["train"]) == set(TRAIN)


@pytest.mark.parametrize("part, key, inside, outside", CASES)
def test_every_limit(part, key, inside, outside):
    for v in inside:
        block = {part: {key: v}}
        assert la.check(block) is block and la.filled(block)[part][key] == v
    for v in outside:
        with pytest.raises(models.SettingsError, match=rf"^look_ahead\.{part}\.{key}: must be "):
            la.check({part: {key: v}})


def test_a_key_that_is_not_known_is_refused():
    for bad, key in (({"plays": {}}, "plays"), ({"play": {"share": 0.1}}, r"play\.share"),
                     ({"train": {"rule": "reweight"}}, r"train\.rule"), ({"train": {"budget_ms": 0}}, r"train\.budget_ms")):
        with pytest.raises(models.SettingsError, match=rf"^look_ahead\.{key}: unknown key"):
            la.check(bad)
    for bad, key in ((None, ""), ([], ""), ({"play": None}, r"\.play")):
        with pytest.raises(models.SettingsError, match=rf"^look_ahead{key}: must be an object"):
            la.check(bad)


def test_filled_gives_a_new_block_each_time():
    block = {"play": {"depth": 1}}
    out = la.filled(block)
    out["play"]["depth"] = out["train"]["depth"] = 3
    assert block == {"play": {"depth": 1}} and la.filled({})["train"]["depth"] == 0
    assert la.filled(la.filled(block)) == la.filled(block)


# ---------------------------------------------------------------------------------------------- what a caller uses
def test_play_and_train_are_none_when_off():
    for block in (None, {}, {"play": {"depth": 0}, "train": {"depth": 0}}):
        assert la.play(block) is None and la.train(block) is None
    block = {"play": {"depth": 2, "my_width": 4}, "train": {"depth": 1}}
    assert la.play(block) == {**PLAY, "depth": 2, "my_width": 4}
    assert la.train(block) == {**TRAIN, "depth": 1}
    assert la.train({"train": {"depth": 1, "share": 0}}) is None                    # no decision would get advice


def test_a_caller_can_name_the_play_depth():
    block = {"play": {"depth": 2, "my_width": 4}}
    assert la.play(block, depth=0) is None
    assert la.play(block, depth=1) == {**PLAY, "depth": 1, "my_width": 4}
    assert la.play(None, depth=3) == {**PLAY, "depth": 3}                           # a model without a block (V1)
    with pytest.raises(models.SettingsError, match=r"look_ahead\.play\.depth: "):
        la.play(None, depth=4)


def test_each_seat_has_its_own_settings():
    assert la.seats(None) is None and la.seats({"A": None, "B": {"play": {"depth": 0}}}) is None
    got = la.seats({"A": {"play": {"depth": 2}}, "B": None})
    assert got == {"A": {**PLAY, "depth": 2}, "B": None}
    with pytest.raises(models.SettingsError, match=r"^look_ahead\.B\.play\.worlds: "):
        la.seats({"A": None, "B": {"play": {"worlds": 9}}})


# ---------------------------------------------------------------------------------------------- in the settings file
def raw(path=V2) -> dict:
    return json.loads(path.read_text())


def save(path: Path, s: dict) -> Path:
    path.write_text(json.dumps(s))
    return path


def render(s: dict) -> dict:
    return models.render(s, run_seed=5, k_updates=7, dev=True)


def test_a_file_without_the_block_renders_as_before():
    """The hash and the run configuration hold nothing new (test_models.py pins V1's to the live run's)."""
    from vespasian.ops.runcfg import canonical

    for path in (V1, V2):
        s = models.load(path)
        assert "look_ahead" not in s and "look_ahead" not in canonical(render(s))
    assert set(render(models.load(V2))["settings"]) == {"name", "sha256", "profile", "sheets", "teams", "start_from",
                                                        "slice_floor", "plateau", "gate_benchmark", "speed"}


def test_the_block_is_loaded_rendered_and_hashed(tmp_path):
    from vespasian.ops import runcfg

    plain = models.load(V2)
    s = models.load(save(tmp_path / "s.json", {**raw(), "look_ahead": {"play": {"depth": 2}}}))
    cfg = render(s)
    assert cfg["settings"]["look_ahead"] == {"play": {**PLAY, "depth": 2}, "train": TRAIN}
    rest = copy.deepcopy(cfg)
    del rest["settings"]["look_ahead"]
    rest["settings"]["sha256"] = models.settings_sha256(plain)
    assert rest == render(plain)
    hashes = {models.settings_sha256(plain)}
    for part, table in LIMITS.items():
        for key, (inside, _) in table.items():
            default = (PLAY if part == "play" else TRAIN)[key]
            other = next(v for v in inside if v != default)
            hashes.add(models.settings_sha256({**s, "look_ahead": {part: {key: other}}}))
    assert len(hashes) == 1 + len(PLAY) + len(TRAIN)
    assert runcfg.config_hash(cfg, ROOT) != runcfg.config_hash(render(plain), ROOT)


def test_a_bad_block_is_refused_naming_file_and_key(tmp_path):
    from vespasian.ops import runcfg

    with pytest.raises(models.SettingsError, match=r"s\.json: look_ahead\.play\.depth: "):
        models.load(save(tmp_path / "s.json", {**raw(), "look_ahead": {"play": {"depth": 4}}}))
    cfg = render(models.check({**raw(), "look_ahead": {"train": {"depth": 1}}}))
    assert runcfg.validate(cfg) is cfg
    cfg["settings"]["look_ahead"]["train"]["share"] = 2
    with pytest.raises(runcfg.ConfigError, match=r"^settings\.look_ahead\.train\.share: "):
        runcfg.validate(cfg)


def test_layout_v1_has_no_place_for_the_block():
    with pytest.raises(models.SettingsError, match="^look_ahead: .*layout"):
        models.check({**raw(V1), "look_ahead": {}})


# ---------------------------------------------------------------------------------------------- nothing extra is loaded
def loaded(code: str) -> set[str]:
    """The modules a fresh Python has loaded after `code`."""
    p = subprocess.run([sys.executable, "-c", f"{code}\nimport sys; print(*sys.modules)"], cwd=ROOT, capture_output=True,
                       text=True, timeout=300)
    assert p.returncode == 0, p.stderr
    return set(p.stdout.split())


def test_without_a_block_no_look_ahead_module_is_loaded():
    code = """from vespasian import models
for name in ("md-v1", "md-v2"):
    models.render(models.load(f"models/{name}.json"), run_seed=1, k_updates=1, dev=True)"""
    assert not {m for m in loaded(code) if m.startswith("vespasian.lookahead")}
    block = """
models.check({**models.load("models/md-v2.json"), "look_ahead": {"play": {"depth": 0}}})"""
    assert {m for m in loaded(code + block) if m.startswith("vespasian.lookahead")} == \
        {"vespasian.lookahead", "vespasian.lookahead.settings"}


def test_the_settings_and_the_selection_load_no_model_code():
    assert not {"torch", "numpy"} & loaded("import vespasian.lookahead.settings")
    got = loaded("import vespasian.lookahead.select")
    assert "numpy" in got and "torch" not in got
    assert {m for m in got if m.startswith("vespasian")} == {"vespasian", "vespasian.lookahead",
                                                            "vespasian.lookahead.select"}


def test_the_owners_page_names_every_setting_with_its_default():
    page = (ROOT / "docs/look-ahead.md").read_text()
    rows = {}
    for line in page.splitlines():
        if line.startswith("| `"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            rows[cells[0]] = cells[1].strip("`")
    # a default that is another one in training is written "3 (train: 1)"
    want = {f"`{k}`": (v[0] if la.TRAIN[k][0] == v[0] else f"{v[0]} (train: {la.TRAIN[k][0]})", v[1]) for k, v in la.BOTH.items()}
    want |= {f"`{k}` ({part})": v for part, table in la.PARTS.items() for k, v in table.items() if k not in la.BOTH}
    assert rows == {k: str(default) for k, (default, _) in want.items()}


def test_the_fewer_workers_of_these_tests_stay_out_of_the_configuration():
    """conftest.py starts 2 workers; a module first imported in one of these tests must still read the real 8."""
    from vespasian import config
    from vespasian.bridge import server

    assert server.FROZEN["workers"] == 2 and config.FROZEN["workers"] == 8 and config.run_config(seed=1)["workers"] == 8
