"""W2: one settings file per model (vespasian/models, docs/v2-plan.md 1.11 and 2.1). Written before the code.

    models.load(path) -> settings            SettingsError names the first problem by its exact key ("sheets.closed_share")
    models.render(settings, *, run_seed, k_updates, dev=False, root=ROOT, dev_run=None) -> a vespasian-run-config/1
    models.profile / team_source / stamp / settings_sha256
    python -m vespasian.models check | stamp | render
    python -m vespasian.ops.launch --model FILE [--finalize --k K] [--dry-run]
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

from tests.v2 import packs

ROOT = Path(__file__).resolve().parents[2]
V1, V2 = ROOT / "models/md-v1.json", ROOT / "models/md-v2.json"
SEED = 8695908059507238781
FILES = {"pool.universe": "universe.json", "teams.pack": "pack.json.gz", "odds.buckets": "buckets.json.gz",
         "odds.sets": "sets.json.gz"}


def put(d: dict, key: str, value) -> dict:
    *path, last = key.split(".")
    for k in path:
        d = d[k]
    d[last] = value
    return d


def get(d: dict, key: str):
    for k in key.split("."):
        d = d[k]
    return d


def raw(path=V2) -> dict:
    """The file's settings; md-v2's with a judged search in `builder` (an imported pack: test_import_pack.py)."""
    return packs.judged_v2() if path == V2 else json.loads(path.read_text())


def save(path: Path, s) -> Path:
    path.write_text(s if isinstance(s, str) else json.dumps(s))
    return path


@pytest.fixture
def stamped(tmp_path, monkeypatch) -> Path:
    """md-v2's settings on stand-in files, stamped, in a build whose input schema is the one it asks for."""
    from vespasian import models
    from vespasian.encoder import schema

    monkeypatch.setattr(schema, "SCHEMA_VERSION", 2)
    s = raw()
    for key, name in FILES.items():
        put(s, key, str(tmp_path / name))
    save(tmp_path / "universe.json", {"species": [{"id": f"s{i}"} for i in range(289)]})
    packs.write_empty(s)
    p = save(tmp_path / "md-v2.json", s)
    models.stamp(p)
    return p


# ---------------------------------------------------------------------------------------------- V1 is unchanged
def test_v1_settings_render_the_live_runs_configuration():
    from vespasian import models
    from vespasian.ops import runcfg

    want = raw(ROOT / "config/final-run-config.json")["config"]
    cfg = models.render(models.load(V1), run_seed=SEED, k_updates=196)
    assert {k: cfg[k] for k in ("calculator_build_hash", "encoder_build_hash")} == runcfg.live_builds(ROOT)
    cfg.update({k: want[k] for k in ("calculator_build_hash", "encoder_build_hash")})
    assert runcfg.canonical(cfg) == runcfg.canonical(want)
    assert runcfg.config_hash(cfg, ROOT) == raw(ROOT / "config/final-run-config.hash.json")["config_hash"]


@pytest.mark.parametrize("key, value", [
    ("sheets.closed_share", 0.5), ("start_from", "runs/x/V1.pt"), ("gate.slice_floor", {"open": 0.5, "closed": 0.5}),
    ("odds.buckets", "data/other.json.gz"), ("inputs.schema_version", 2), ("gate.plateau", 20), ("speed", {"actor_device": "cpu"})])
def test_layout_v1_refuses_what_it_would_silently_drop(tmp_path, key, value):
    from vespasian import models

    s = raw(V1)
    put(s, key, value)
    with pytest.raises(models.SettingsError, match=rf"{key}: .*layout"):
        models.load(save(tmp_path / "s.json", s))


# ---------------------------------------------------------------------------------------------- V2
def test_v2_renders_the_plans_shape(stamped):
    from vespasian import models
    from vespasian.ops import runcfg

    s = models.load(stamped)
    cfg = models.render(s, run_seed=5, k_updates=7)
    pack = s["teams"]["pack"]
    assert models.team_source(s) == f"pack:{pack}" and models.team_source(models.load(V1)) == "full"
    assert cfg["pool"] == {"name": f"pack:{pack}", "species": 289, "names_hidden_share": 0.25}
    assert cfg["gate"] == {"pairs": 500, "eval_pairs": 500, "rating_pairs": 500, "references": [0, 5, 15]}
    assert cfg["settings"] == {
        "name": "md-v2", "sha256": models.settings_sha256(s), "profile": models.profile(s), "sheets": s["sheets"],
        "teams": s["teams"], "start_from": None, "slice_floor": {"open": 0.45, "closed": 0.45}, "plateau": 20,
        "gate_benchmark": {"opponent": "md-v1", "opponent_weights_sha256": s["benchmark"]["opponent_weights_sha256"],
                           "teams": "full", "sheets": "open", "pairs": 250},
        "speed": {"actor_device": "cpu", "learner": {"flat_adam": True}}}
    assert models.profile(s) == {
        "name": "md-v2", "buckets": s["odds"]["buckets"], "buckets_sha256": s["odds"]["buckets_sha256"],
        "sets": s["odds"]["sets"], "sets_sha256": s["odds"]["sets_sha256"], "closed": "believed"}
    assert models.profile(models.load(V1)) == {
        "name": "md-v1", "buckets": "data/bucket-table.json.gz",
        "buckets_sha256": hashlib.sha256((ROOT / "data/bucket-table.json.gz").read_bytes()).hexdigest(),
        "sets": None, "sets_sha256": None, "closed": "neutral"}
    # everything else is the plan's real run, as V1's, but for the two speed settings
    base = runcfg.template(run_seed=5, k_updates=7, **runcfg.live_builds(ROOT))
    base["trainer"].update(actor_device="cpu", learner_options={"flat_adam": True})
    assert {k: v for k, v in cfg.items() if k not in ("pool", "settings")} == \
        {k: v for k, v in base.items() if k != "pool"}


@pytest.mark.parametrize("key", FILES)
def test_a_missing_or_wrong_sha256_or_file_is_refused_unless_dev(stamped, key):
    from vespasian import models

    s = models.load(stamped)
    ok = lambda x, **kw: models.render(x, run_seed=1, k_updates=1, **kw)  # noqa: E731
    ok(s)
    for bad in (None, "0" * 64):
        t = copy.deepcopy(s)
        put(t, f"{key}_sha256", bad)
        with pytest.raises(models.SettingsError, match=f"{key}_sha256: "):
            ok(t)
        assert ok(t, dev=True)["dev"] is True
    Path(get(s, key)).unlink()
    with pytest.raises(models.SettingsError, match=f"{key}: .*no such file"):
        ok(s)
    ok(s, dev=True)


def test_start_from_is_hashed_too(stamped, tmp_path):
    from vespasian import models

    s = raw(stamped)
    s["start_from"] = str(save(tmp_path / "V9.pt", "weights"))
    save(stamped, s)
    with pytest.raises(models.SettingsError, match="start_from_sha256: "):
        models.render(models.load(stamped), run_seed=1, k_updates=1)
    s = models.stamp(stamped)
    assert s["start_from_sha256"] == hashlib.sha256(b"weights").hexdigest()
    block = models.render(s, run_seed=1, k_updates=1)["settings"]
    assert (block["start_from"], block["start_from_sha256"]) == (s["start_from"], s["start_from_sha256"])


def test_a_real_run_needs_the_builds_input_schema(stamped, monkeypatch):
    from vespasian import models
    from vespasian.encoder import schema

    monkeypatch.setattr(schema, "SCHEMA_VERSION", 1)
    with pytest.raises(models.SettingsError, match="inputs.schema_version: .*2.*1"):
        models.render(models.load(stamped), run_seed=1, k_updates=1)
    models.render(models.load(stamped), run_seed=1, k_updates=1, dev=True)


# ---------------------------------------------------------------------------------------------- refusals name the key
@pytest.mark.parametrize("key, value", [
    ("teams.mix", {"top": 0.7, "mutant": 0.2, "legal": 0.2}), ("teams.spreads", {"own": 0.7, "species": 0.2, "unusual": 0}),
    ("teams.mix.top", "0.7"), ("sheets.closed_share", 1.5), ("sheets.closed_share", -0.1),
    ("sheets.closed_share", True), ("sheets.closed_share", float("nan")), ("sheets.closed_facts", "guess"),
    ("sheets.closd_share", 0.5), ("surprise", 1), ("odds.extra", None), ("teams.source", "showdown"),
    ("teams.random_share", 0.7), ("pool.rule", "top100"), ("pool.rule", "best"), ("odds.sets", None),
    ("odds.buckets_sha256", "abc"), ("odds.buckets", 3), ("format", "vespasian-model-settings/2"), ("name", "MD V2"),
    ("run_config_layout", "v3"), ("regulation.format_id", "gen9ou"), ("regulation.showdown_commit", "0" * 40),
    ("inputs.schema_version", 0), ("model.config", "huge"), ("model.params_min", 6000000), ("model.width", 0),
    ("ppo.lr", 0), ("ppo.batch_size", 81.5), ("gate.pairs", 0), ("gate.slice_floor.open", 2), ("gate.plateau", 0), ("benchmark.gate_pairs", -1),
    ("gate.references", [0, -1]), ("benchmark.min_rate", 0), ("benchmark.sheets", "both"),
    ("benchmark.opponent_weights_sha256", "V37"), ("benchmark.teams", "good"),
    ("builder.pack.heldout_share", 1), ("builder.niche_keep", -1), ("start_from", 4), ("opponent_mix", []),
    ("speed", None), ("speed.actor_device", "mps"), ("speed.actor_device", None), ("speed.past_device", "cpu"),
    ("speed.learner.flat_adam", 1), ("speed.learner.joint_gather", True)])
def test_each_bad_value_is_refused_naming_its_key(tmp_path, key, value):
    from vespasian import models

    s = raw()
    put(s, key, value)
    with pytest.raises(models.SettingsError) as e:
        models.load(save(tmp_path / "s.json", s))
    assert f": {key}: " in str(e.value) and "s.json" in str(e.value)


@pytest.mark.parametrize("sheets", ["closed", "mixed"])
def test_a_benchmark_with_closed_sheets_needs_a_model_that_plays_them(sheets):
    from vespasian import models

    s = raw()
    put(s, "benchmark.sheets", sheets)
    assert models.check(s) is s
    put(s, "sheets.closed_share", 0)
    with pytest.raises(models.SettingsError, match="^benchmark.sheets: .*open sheets only"):
        models.check(s)


def test_each_missing_key_is_refused_naming_it(tmp_path):
    from vespasian import models

    def keys(d, prefix=""):
        for k, v in d.items():
            yield prefix + k
            if isinstance(v, dict):
                yield from keys(v, f"{prefix}{k}.")

    for path in (V1, V2):
        for key in keys(raw(path)):
            if key in ("gate.plateau", "benchmark.gate_pairs") or key.split(".")[0] == "speed":     # may be left out
                continue
            s = raw(path)
            *parent, last = key.split(".")
            del (get(s, ".".join(parent)) if parent else s)[last]
            with pytest.raises(models.SettingsError, match=f": {key}: missing"):
                models.load(save(tmp_path / "s.json", s))


def test_a_key_given_twice_and_a_broken_file_are_refused(tmp_path):
    from vespasian import models

    with pytest.raises(models.SettingsError, match="name: .*twice"):
        models.load(save(tmp_path / "s.json", '{"name": "a", "name": "b"}'))
    for text in ("{", "[]"):
        with pytest.raises(models.SettingsError, match="s.json"):
            models.load(save(tmp_path / "s.json", text))
    with pytest.raises(models.SettingsError, match="none.json"):
        models.load(tmp_path / "none.json")


@pytest.mark.parametrize("key, value", [
    ("ppo.clip", 0.3), ("ppo.discount", 0.99), ("ppo.opp_pred_weight", 0.2), ("model.kind", "thin"),
    ("gate.references", [0, 5]), ("inputs.names_hidden_share", 0.5)])
def test_a_value_the_code_would_ignore_is_refused_naming_it(stamped, key, value):
    from vespasian import models

    s = raw(stamped)
    put(s, key, value)
    with pytest.raises(models.SettingsError, match=f"{key}: .*the code fixes"):
        models.render(models.load(save(stamped, s)), run_seed=1, k_updates=1, dev=True)


# ---------------------------------------------------------------------------------------------- the hash
def test_changing_any_settings_value_changes_the_hash(stamped):
    from vespasian import models
    from vespasian.ops import runcfg

    s = models.load(stamped)
    cfg = models.render(s, run_seed=1, k_updates=1)
    seen = {runcfg.config_hash(cfg, ROOT)}
    for path, v in runcfg._leaves(s):
        t = copy.deepcopy(s)
        put(t, ".".join(path), v + 1 if isinstance(v, (int, float)) else f"{v}x")
        c = copy.deepcopy(cfg)
        c["settings"]["sha256"] = models.settings_sha256(t)
        seen.add(runcfg.config_hash(c, ROOT))
    assert len(seen) == 1 + len(list(runcfg._leaves(s)))
    t = copy.deepcopy(s)
    t["release"] = "another"                         # a value that appears nowhere else in the configuration
    assert runcfg.config_hash(models.render(t, run_seed=1, k_updates=1), ROOT) not in {runcfg.config_hash(cfg, ROOT)}


# ---------------------------------------------------------------------------------------------- the run configuration
def test_validate_accepts_a_configuration_with_and_without_settings(stamped):
    from vespasian import models
    from vespasian.ops import runcfg

    plain = runcfg.template(run_seed=1)
    assert "settings" not in plain and runcfg.validate(plain) is plain
    good = models.render(models.load(stamped), run_seed=1, k_updates=1)
    assert runcfg.validate(good) is good
    for key, value in (("settings", None), ("settings.sheets.closed_share", 2), ("settings.extra", 1),
                       ("settings.sha256", None), ("settings.profile.closed", "neutral"),
                       ("settings.profile.sets_sha256", None), ("settings.teams.pack_sha256", None),
                       ("settings.teams.mix.top", 0.6), ("settings.slice_floor", {"open": 0.5}),
                       ("pool.name", "full")):
        bad = copy.deepcopy(good)
        put(bad, key, value)
        named = "settings.teams.mix" if key.endswith("mix.top") else key
        named = "settings.slice_floor.closed" if key.endswith("slice_floor") else named
        with pytest.raises(runcfg.ConfigError, match=f"{named}: "):
            runcfg.validate(bad)
    s = models.load(stamped)
    s["teams"]["pack_sha256"] = None
    dev = models.render(s, run_seed=1, k_updates=1, dev=True)                    # unstamped is fine only in development
    runcfg.validate(dev)
    with pytest.raises(runcfg.ConfigError, match="sha256: "):
        runcfg.validate(dict(dev, dev=False))


def test_a_dev_render_is_one_the_run_command_takes(stamped):
    from vespasian import models
    from vespasian.ops import run

    s = models.load(stamped)
    cfg = models.render(s, run_seed=1, k_updates=2, dev=True, dev_run={"max_in_flight": 4, "batch": 512})
    run.check_settings(cfg)
    assert run.max_in_flight_of(cfg) == 4 and run.trainer_options(cfg)["ppo"].batch_size == 512
    s["teams"]["mix"] = {"top": 0.9, "mutant": 0.1, "legal": 0.0}
    pool = run.pool_of(models.render(s, run_seed=1, k_updates=2, dev=True))
    assert pool["source"] == models.team_source(s) and pool["settings"]["teams"]["mix"] == s["teams"]["mix"]
    with pytest.raises(models.SettingsError, match="dev_run.*nope"):
        models.render(s, run_seed=1, k_updates=2, dev=True, dev_run={"nope": 1})
    with pytest.raises(models.SettingsError, match="dev_run"):
        models.render(s, run_seed=1, k_updates=2, dev_run={"batch": 512})


# ---------------------------------------------------------------------------------------------- stamp and the CLI
def test_stamp_fills_from_the_files_and_changes_nothing_else(stamped, tmp_path):
    from vespasian import models

    before, text = raw(stamped), stamped.read_text()
    for key in FILES:
        assert get(before, f"{key}_sha256") == hashlib.sha256(Path(get(before, key)).read_bytes()).hexdigest()
    assert models.stamp(stamped) == before and stamped.read_text() == text
    packs.write_empty(before, note="a new pack")
    after = models.stamp(stamped)
    for block, key in (("teams", "pack"), ("odds", "buckets"), ("odds", "sets")):
        assert after[block].pop(f"{key}_sha256") != before[block].pop(f"{key}_sha256")
    assert after == before
    Path(before["odds"]["sets"]).unlink()
    text = stamped.read_text()
    with pytest.raises(models.SettingsError, match="odds.sets: .*no such file"):
        models.stamp(stamped)
    assert stamped.read_text() == text


# ---------------------------------------------------------------------------------------------- the pack and `builder`
@pytest.mark.parametrize("key, value", [
    ("judge", "md-v2"), ("judge_weights_sha256", "0" * 64), ("judge_pool", "all"), ("judge_sheets", "closed"), ("seed", 2),
    ("generations", 50), ("niche_keep", 9), ("niche_children", 25), ("niche_screen", 3), ("niche_pass", 3), ("six_keep", 5),
    ("survivors", 600), ("shuffles", 2), ("pack.top", 400), ("pack.coverage", 6), ("pack.form_cap", 0.4), ("pack.mutants", 1),
    ("pack.legal", 1), ("pack.heldout_share", 0.2)])
def test_settings_the_pack_was_not_made_with_are_refused_naming_the_key(stamped, key, value):
    from vespasian import models

    models.render(models.load(stamped), run_seed=1, k_updates=1)
    s = raw(stamped)
    put(s["builder"], key, value)
    save(stamped, s)
    for refused in (lambda: models.render(models.load(stamped), run_seed=1, k_updates=1), lambda: models.stamp(stamped)):
        with pytest.raises(models.SettingsError, match=f"^builder.{key}: "):
            refused()
    models.render(models.load(stamped), run_seed=1, k_updates=1, dev=True)


@pytest.mark.parametrize("change, words", [
    (lambda p: p["judge"].update(stand_in=True, spec="synthetic:1"), "teams.pack: a stand-in judge .synthetic:1."),
    (lambda p: p["judge"].pop("stand_in"), "stand-in"), (lambda p: p["builder"]["pack"].update(test=True), "test pack"),
    (lambda p: p["judge"].update(name=None), "builder.judge: "), (lambda p: p["builder"].update(generation=39), "generation 39"),
    (lambda p: p["judge"].update(inputs={"profile": "other", "buckets_sha256": "0", "sheets": "open"}), "inputs of other"),
    (lambda p: p.pop("builder"), "does not say how it was made")])
def test_a_pack_that_no_real_judge_made_is_refused(stamped, change, words):
    from vespasian import models

    s = raw(stamped)
    pack = packs.made_for(s["builder"])
    change(pack)
    packs.write_empty(s)
    packs.gz(Path(s["teams"]["pack"]), pack)
    with pytest.raises(models.SettingsError, match=words):
        models.stamp(stamped)
    s["teams"]["pack_sha256"] = hashlib.sha256(Path(s["teams"]["pack"]).read_bytes()).hexdigest()
    s["odds"].update({f"{k}_sha256": hashlib.sha256(Path(s["odds"][k]).read_bytes()).hexdigest() for k in ("buckets", "sets")})
    save(stamped, s)
    with pytest.raises(models.SettingsError, match=words):
        models.render(models.load(stamped), run_seed=1, k_updates=1)


def test_odds_of_another_pack_or_other_shares_are_refused(stamped):
    from vespasian import models

    s = raw(stamped)
    sha, mix = s["teams"]["pack_sha256"], s["teams"]["mix"]
    other = {**mix, "top": 0.6, "mutant": 0.3}
    good = {"buckets": {"stats_table_sha256": f"pack:{sha}", "method": {"mix": mix}}, "sets": {"pack_sha256": sha, "mix": mix}}
    bad = {"buckets": ({"stats_table_sha256": "pack:0", "method": {"mix": mix}}, {**good["buckets"], "method": {"mix": other}}),
           "sets": ({"pack_sha256": "0", "mix": mix}, {**good["sets"], "mix": other})}
    for name, (from_other, shares) in bad.items():
        file = Path(s["odds"][name])
        for data, words in ((from_other, "made from pack:0"), (shares, "teams.mix")):
            packs.gz(file, data)
            with pytest.raises(models.SettingsError, match=f"^odds.{name}: .*{words}"):
                models.stamp(stamped)
        packs.gz(file, good[name])
    models.stamp(stamped)


def test_the_builder_block_cannot_contradict_itself(tmp_path):
    from vespasian import models

    for key, value in (("pack.coverage", 9), ("pack.top", 501)):
        s = raw()
        put(s["builder"], key, value)
        with pytest.raises(models.SettingsError, match=f"builder.{key}: is {value}, but the search keeps only"):
            models.load(save(tmp_path / "s.json", s))
    s = raw()
    s["builder"]["niche_pass"] = 0
    with pytest.raises(models.SettingsError, match="builder: niche_screen and niche_pass"):
        models.load(save(tmp_path / "s.json", s))


def test_stamp_writes_the_judge_before_the_search(tmp_path, capsys):
    from vespasian import models
    from vespasian.league import versions
    from vespasian.models.__main__ import main
    from vespasian.v2 import standin

    def judge(name, seed, schema, step):
        meta = standin.make(tmp_path / name, seed, schema=schema)
        raw_file = versions._raw(tmp_path / name)
        raw_file["meta"]["training_step"] = step
        versions.guard.atomic_torch_save(raw_file, tmp_path / name)
        return str(tmp_path / name), meta["weights_sha256"]

    (good, sha), (other, _), (untrained, _), (wrong, _) = (judge("a.pt", 1, "v1", 5), judge("b.pt", 2, "v1", 5),
                                                          judge("c.pt", 3, "v1", 0), judge("d.pt", 4, None, 5))
    f = save(tmp_path / "s.json", raw())
    text = f.read_text()
    assert main(["stamp", str(f), "--judge", untrained]) == 2 and "stand-in" in capsys.readouterr().err
    assert main(["stamp", str(f), "--judge", wrong]) == 2 and "schema 2" in capsys.readouterr().err
    assert f.read_text() == text
    assert main(["stamp", str(f), "--judge", good]) == 0 and sha in capsys.readouterr().out
    want = raw()
    want["builder"]["judge_weights_sha256"] = sha
    assert raw(f) == want, "and nothing else, though the pack does not exist yet"
    assert main(["stamp", str(f), "--judge", good]) == 0
    assert main(["stamp", str(f), "--judge", other]) == 2 and "already names another judge" in capsys.readouterr().err
    assert models.load(f)["builder"]["judge_weights_sha256"] == sha


def test_the_committed_files_are_in_the_form_stamp_writes(tmp_path):
    from vespasian import models

    for p in (V1, V2):
        assert p.read_text() == models.dumps(models.load(p))
    copy_ = save(tmp_path / "md-v1.json", V1.read_text())
    models.stamp(copy_)
    assert copy_.read_text() == V1.read_text()


def test_cli_render_dev_with_paths(stamped, tmp_path, capsys):
    from vespasian import models
    from vespasian.models.__main__ import main
    from vespasian.ops import runcfg

    out = tmp_path / "run/run-config.json"
    argv = ["render", str(V2), "--dev", "--paths", str(tmp_path), "--model", "tiny", "--k", "2", "--gate-pairs", "4",
            "--out", str(out)]
    assert main(argv) == 0, capsys.readouterr().err
    cfg, s = runcfg.load(out), models.load(out.parent / "settings.json")
    assert cfg["settings"]["sha256"] == models.settings_sha256(s) and cfg["settings"]["profile"] == models.profile(s)
    assert cfg["dev"] is True and cfg["k_updates"] == 2 and cfg["model"]["config"] == "tiny"
    assert cfg["pool"] == {"name": f"pack:{tmp_path}/pack.json.gz", "species": 289, "names_hidden_share": 0.25}
    assert [cfg["gate"][k] for k in ("pairs", "eval_pairs", "rating_pairs")] == [4, 4, 4]
    assert cfg["gate"]["round_robin_pairs"] == 0 and cfg["gate"]["top_choice"] is False
    assert s["odds"]["sets_sha256"] == hashlib.sha256((tmp_path / "sets.json.gz").read_bytes()).hexdigest()
    first = out.read_bytes()
    assert main(argv) == 0 and out.read_bytes() == first             # the same command gives the same run
    # the development switches are refused in a real render, and nothing is written
    real = ["render", str(stamped), "--k", "2", "--out", str(tmp_path / "real/run-config.json")]
    assert main([*real, "--gate-pairs", "4"]) == 2 and "--gate-pairs" in capsys.readouterr().err
    assert not (tmp_path / "real").exists()
    assert main([*real, "--seed", "9"]) == 0 and runcfg.load(real[-1])["dev"] is False
    (tmp_path / "pack.json.gz").unlink()
    assert main(argv) == 2 and "teams.pack: " in capsys.readouterr().err


def test_cli_check_and_stamp(stamped, tmp_path, capsys):
    from vespasian.models.__main__ import main

    s = raw(stamped)
    s["teams"]["pack_sha256"] = None
    assert main(["check", str(save(tmp_path / "unstamped.json", s))]) == 0
    assert "teams.pack" in capsys.readouterr().out                   # says what still has to be stamped
    assert main(["check", str(stamped)]) == 0 and "ready" in capsys.readouterr().out
    assert main(["stamp", str(stamped)]) == 0
    save(stamped, dict(raw(stamped), surprise=1))
    assert main(["check", str(stamped)]) == 2 and "surprise: unknown key" in capsys.readouterr().err


def test_the_next_model_is_only_a_settings_file(stamped, tmp_path):
    """V3 as the plan describes it: md-v2.json copied, with another name, judge, pack mix and benchmark opponent, a
    fine-tune start and a bigger network. No code changes."""
    from vespasian import models
    from vespasian.ops import run

    s = raw(stamped)
    s.update(name="md-v3", release="Vespasian MD V3", start_from=str(save(tmp_path / "V40.pt", "w")))
    s["builder"].update(judge="md-v2", matchups="games")
    s["benchmark"].update(opponent="md-v2", teams=f"pack:{s['teams']['pack']}")
    s["teams"]["mix"] = {"top": 0.5, "mutant": 0.3, "legal": 0.2}
    s["sheets"]["closed_share"] = 0.7
    s["model"].update(width=256, layers=3)
    s["builder"]["judge_weights_sha256"] = None
    s["builder"]["pack"]["top"] = 150               # what a search by real games keeps
    packs.write_empty(s)
    cfg = models.render(models.stamp(save(tmp_path / "md-v3.json", s)), run_seed=1, k_updates=1)
    assert cfg["settings"]["name"] == "md-v3" and cfg["settings"]["teams"]["mix"]["top"] == 0.5
    assert run.model_config_of(cfg)["width"] == 256 and run.model_config_of(cfg)["layers"] == 3


# ---------------------------------------------------------------------------------------------- the speed settings
def test_a_real_run_takes_the_speed_settings_only_from_the_settings_file(stamped, tmp_path, monkeypatch):
    """The chooser on the processor and flat_adam (docs/decisions.md): a finalized V2 has them, the run's own checks take
    them, the trainer gets them, and without the settings asking they stay refused."""
    from vespasian import models
    from vespasian.league import model_api
    from vespasian.ops import launch as mod
    from vespasian.ops import run, runcfg

    monkeypatch.delenv("VESPASIAN_CALC_VERIFY", raising=False)
    monkeypatch.setattr(model_api, "play_device", lambda: "mps")
    path = tmp_path / "c.json"
    mod.finalize_model(stamped, path, run_seed=5, k_updates=7)
    cfg = json.loads(path.read_text())["config"]
    assert (cfg["dev"], cfg["trainer"]["device"], cfg["trainer"]["actor_device"]) == (False, "mps", "cpu")
    assert cfg["trainer"]["learner_options"] == {"flat_adam": True} and "actor" not in cfg["trainer"]
    assert mod.load_final(path)[0] == cfg                   # what launch checks
    mod.check_model(stamped, cfg)
    back = runcfg.load(runcfg.write(tmp_path / "run-config.json", cfg))
    run.check_settings(back)                                # what every start and resume checks
    o = run.trainer_options(back)
    assert (o["device"], o["actor_device"], o["learner_options"]) == ("mps", "cpu", {"flat_adam": True})
    assert "actor_options" not in o

    def with_(c, **trainer):
        return dict(c, trainer=dict(c["trainer"], **trainer))

    s = models.load(stamped)
    s["speed"]["actor"] = {"rust": True}
    rust = models.render(s, run_seed=5, k_updates=7)
    run.check_settings(rust)
    assert run.trainer_options(rust)["actor_options"] == {"rust": True}
    with pytest.raises(run.Refused, match="processor"):
        run.check_settings(models.render({**s, "speed": {"actor": {"rust": True}}}, run_seed=5, k_updates=7))
    with pytest.raises(run.Refused, match="half"):          # half precision for choosing: only when the settings ask for it
        run.check_settings(with_(rust, actor={"rust": True, "half": True}))
    s["speed"]["actor"]["half"] = True
    half = models.render(s, run_seed=5, k_updates=7)
    run.check_settings(half)
    assert run.trainer_options(half)["actor_options"] == {"rust": True, "half": True}
    with pytest.raises(run.Refused, match="amp"):           # and never for learning
        run.check_settings(with_(half, amp=True))
    with pytest.raises(run.Refused, match="rust"):          # nobody asked for it
        run.check_settings(with_(cfg, actor={"rust": True}))
    with pytest.raises(runcfg.ConfigError, match="trainer.actor: "):
        runcfg.validate(with_(rust, actor={"rust": False}))
    del s["speed"]
    plain = models.render(s, run_seed=5, k_updates=7)
    assert not {"actor_device", "learner_options"} & set(plain["trainer"]) and "speed" not in plain["settings"]
    run.check_settings(plain)
    v1 = models.render(models.load(V1), run_seed=5, k_updates=7)
    for c in (plain, v1):
        with pytest.raises(run.Refused, match="actor_device"):
            run.check_settings(with_(c, actor_device="cpu"))
        with pytest.raises(run.Refused, match="flat_adam"):
            run.check_settings(with_(c, learner_options={"flat_adam": True}))
    # what the settings do not ask for stays refused beside what they do
    for kw, match in (({"actor": {"past_device": "cpu"}}, "past_device"), ({"actor": {"hold_rows": 4, "hold_ms": 20}}, "hold_rows")):
        with pytest.raises(run.Refused, match=match):
            run.check_settings(with_(cfg, **kw))
    # and a configuration that does not do what its settings say is no configuration
    for kw, match in (({"actor_device": "mps"}, "trainer.actor_device: "), ({"actor_device": None}, "trainer.actor_device: "),
                      ({"learner_options": {"flat_adam": False}}, "trainer.learner_options: "),
                      ({"learner_options": {"flat_adam": True, "joint_gather": True}}, "trainer.learner_options: ")):
        with pytest.raises(runcfg.ConfigError, match=match):
            runcfg.validate(with_(cfg, **kw))
    assert len({runcfg.config_hash(c, ROOT) for c in (cfg, plain, with_(cfg, actor_device="mps"),
                                                      with_(cfg, learner_options={}))}) == 4


# ---------------------------------------------------------------------------------------------- launch
@pytest.fixture
def launch(monkeypatch):
    from vespasian.ops import launch as mod

    from vespasian.ops import pin

    monkeypatch.setattr(mod, "_settings", lambda cfg, root: None)    # the Mac's GPU and the approved calculator build
    monkeypatch.setattr(pin, "problems", lambda root: [])            # pinning has its own tests (phase 9)
    mod.pinned = []
    monkeypatch.setattr(pin, "create", lambda root, run_dir: mod.pinned.append(run_dir) or {"commit": "0" * 40})
    monkeypatch.setattr(pin, "check", lambda run_dir, code, h: None)
    monkeypatch.setattr(pin, "command", lambda code, module, args: [sys.executable, "-m", module, *map(str, args)])
    mod.started = []
    real = mod.subprocess.Popen

    def popen(cmd, *args, **kw):
        if "vespasian.ops.supervisor" not in cmd:
            return real(cmd, *args, **kw)                            # node, for the build hashes
        mod.started.append(cmd)
        return type("P", (), {"pid": 1})

    monkeypatch.setattr(mod.subprocess, "Popen", popen)
    yield mod
    del mod.started, mod.pinned


def test_launch_model_finalizes_dry_runs_and_starts(stamped, tmp_path, launch, capsys):
    from vespasian import models
    from vespasian.ops import runcfg

    config, rd = tmp_path / "config/md-v2-run-config.json", tmp_path / "runs/md-v2"
    base = ["--model", str(stamped), "--config", str(config), "--run-dir", str(rd)]
    assert launch.main([*base, "--dry-run"]) == 2 and "--finalize" in capsys.readouterr().err
    assert launch.main([*base, "--finalize"]) == 2 and "--k" in capsys.readouterr().err
    assert launch.main([*base, "--finalize", "--k", "0"]) == 2 and not config.exists()
    assert launch.main([*base, "--finalize", "--k", "150", "--seed", "77"]) == 0
    cfg = json.loads(config.read_text())["config"]
    assert cfg == models.render(models.load(stamped), run_seed=77, k_updates=150)
    assert launch.main([*base, "--dry-run"]) == 0 and launch.started == [] and not rd.exists()
    assert launch.main(base) == 0 and launch.started[0][-1] == str(rd)
    assert launch.pinned == [rd.resolve()]
    assert runcfg.load(rd / "run-config.json") == cfg
    assert models.settings_sha256(models.load(rd / "settings.json")) == cfg["settings"]["sha256"]


def test_launch_model_refuses_settings_or_files_changed_after_finalize(stamped, tmp_path, launch, capsys):
    from vespasian import models

    base = ["--model", str(stamped), "--config", str(tmp_path / "c.json"), "--run-dir", str(tmp_path / "r")]
    assert launch.main([*base, "--finalize", "--k", "150"]) == 0
    s = raw(stamped)
    s["sheets"]["closed_share"] = 0.4
    save(stamped, s)
    assert launch.main(base) == 2 and "settings.sheets.closed_share" in capsys.readouterr().err
    s["sheets"]["closed_share"] = 0.5
    save(stamped, s)
    assert launch.main([*base, "--dry-run"]) == 0
    packs.write_empty(s, note="changed")
    assert launch.main(base) == 2 and "teams.pack_sha256" in capsys.readouterr().err
    models.stamp(stamped)
    assert launch.main(base) == 2 and "settings.teams.pack_sha256" in capsys.readouterr().err
    assert launch.started == [] and not (tmp_path / "r").exists()


def test_launch_model_defaults_never_touch_v1s_files(launch):
    a = launch.places(V2, None, None)
    assert a == (ROOT / "config/md-v2-run-config.json", ROOT / "runs/md-v2")
    assert launch.places(V1, None, None)[0] != launch.DEFAULT
    assert launch.places(None, None, None) == (launch.DEFAULT, ROOT / "runs/final")


def test_the_learners_new_switches_can_be_asked_for(stamped, tmp_path):
    """fast_gpu and scale_loss (docs/decisions.md, "Our own GPU kernels for the learner"): from the settings file to the trainer."""
    from vespasian import models
    from vespasian.ops import run

    s, asked = models.load(stamped), {"flat_adam": True, "fast_gpu": True, "scale_loss": True}
    s["speed"] = {"actor_device": "cpu", "learner": asked}
    cfg = models.render(models.load(save(tmp_path / "s.json", s)), run_seed=5, k_updates=7)
    assert run.trainer_options(cfg)["learner_options"] == asked
    run.check_learner_settings(cfg)
    del s["speed"]
    plain = models.render(s, run_seed=5, k_updates=7)
    for k in ("fast_gpu", "scale_loss"):                    # never without the settings asking
        with pytest.raises(run.Refused, match=k):
            run.check_learner_settings(dict(plain, trainer=dict(plain["trainer"], learner_options={k: True})))


def test_the_adam_kernel_is_a_setting_of_development_runs(stamped):
    """docs/decisions.md, "The clip and Adam's step as three GPU kernels": not for a real run until it is timed in the learner."""
    from vespasian import models
    from vespasian.ops import run

    s, asked = models.load(stamped), {"flat_adam": True, "adam_kernel": True}
    s["speed"] = {"learner": asked}
    dev = models.render(s, run_seed=5, k_updates=7, dev=True)
    assert run.trainer_options(dev)["learner_options"] == asked
    run.check_learner_settings(dev)
    with pytest.raises(run.Refused, match="adam_kernel"):   # even though the settings ask
        run.check_learner_settings(models.render(s, run_seed=5, k_updates=7))
    for other in ({"adam_kernel": True}, {"flat_adam": False, "adam_kernel": True}):
        s["speed"] = {"learner": other}
        with pytest.raises(models.SettingsError, match="speed.learner.adam_kernel"):
            models.check(s)


def test_the_scorer_kernel_is_a_setting_of_development_runs(stamped):
    """docs/decisions.md, "The option scorers' input as GPU kernels": not for a real run until it is timed in the learner."""
    from vespasian import models
    from vespasian.ops import run

    s, asked = models.load(stamped), {"fast_gpu": True, "scorer_kernel": True}
    s["speed"] = {"learner": asked}
    dev = models.render(s, run_seed=5, k_updates=7, dev=True)
    assert run.trainer_options(dev)["learner_options"] == asked
    run.check_learner_settings(dev)
    with pytest.raises(run.Refused, match="scorer_kernel"):   # even though the settings ask
        run.check_learner_settings(models.render(s, run_seed=5, k_updates=7))
    for other in ({"scorer_kernel": True}, {"fast_gpu": False, "scorer_kernel": True}):
        s["speed"] = {"learner": other}
        with pytest.raises(models.SettingsError, match="speed.learner.scorer_kernel"):
            models.check(s)


def test_a_real_run_learns_in_half_precision_only_when_the_settings_ask(stamped, monkeypatch):
    from vespasian import models
    from vespasian.league import model_api
    from vespasian.ops import run

    monkeypatch.delenv("VESPASIAN_CALC_VERIFY", raising=False)
    monkeypatch.setattr(model_api, "play_device", lambda: "mps")
    s = models.load(stamped)
    plain = models.render(s, run_seed=5, k_updates=7)
    assert plain["trainer"]["amp"] is False
    with pytest.raises(run.Refused, match="amp"):
        run.check_settings(dict(plain, trainer=dict(plain["trainer"], amp=True)))
    s["speed"] = {"learn_half": True}
    with pytest.raises(models.SettingsError, match="scale_loss"):               # without it small gradients are lost
        models.check(s)
    s["speed"]["learner"] = {"scale_loss": True}
    cfg = models.render(s, run_seed=5, k_updates=7)
    assert run.trainer_options(cfg)["amp"] is True
    run.check_settings(cfg)
    with pytest.raises(run.Refused, match="amp"):
        run.check_settings(dict(cfg, trainer=dict(cfg["trainer"], amp=False)))
