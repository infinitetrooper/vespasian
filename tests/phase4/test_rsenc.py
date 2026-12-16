"""Check 4.28b: the Rust encoder, group by group, against the Python answer key on the existing Phase 4 positions
(written before the code; design in docs/verification/phase-4.md, "Rust encoder"). Every position goes through the
Rust path as a worker runs it (obs4, opts and facts as JSON text into the napi-rs add-on, engine/tools/encoder_rs.js)
and is decoded as the bridge decodes it (vespasian.rsenc.wire); it must equal vespasian.encoder.Encoder4's arrays
byte for byte (every tensor and mask), and the scripted expectations of 4.8, 4.13 and 4.25a must hold on the Rust
arrays (read with the Python encoder's explain names). Leak pairs (4.14b, 4.15a, 4.25b) and masked games (4.24b) are
repeated through the Rust path. The full-count identity run is 4.28a (engine/tools/encoder_identity.js).
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from vespasian.encoder.history import is_history_name

from . import scripted

ROOT = scripted.ROOT
POS = scripted.POSITIONS
FOLDERS = {"values": 50, "revealed": 15, "history": 30}  # 4.8, 4.13 and 4.25a's minimum counts
# Fixed seeds (named so 4.0b's scan of the fast tests finds them)
SEED_SAMPLE_OPEN = 42801
SEED_SAMPLE_CLOSED = 42802
SEED_MASKED = 42803
SEED_LEAK_PAIRS = 42804
SEED_SPREAD_OPEN = 42805
SEED_SPREAD_CLOSED = 42806
SEED_UNOBSERVED = 42807
SEED_REFUSALS = 42808
SEED_SPREAD_OPEN_PREVIEW = 42830
SEED_SPREAD_OPEN_AFTER5 = 42831
SEED_SPREAD_CLOSED_TURN1 = 42832
SEED_SPREAD_CLOSED_AFTER5 = 42833
SEED_SPREAD_OBSERVED = 42834
SEED_CLOSED_UNKNOWN = 42835
GROUP_TENSORS = {
    "mon": ("mon_cat", "mon_num"), "move": ("move_cat", "move_num", "move_mask"), "field": ("field_cat", "field_num"),
    "fact": ("fact_cat", "fact_num", "fact_mask"),
    "option": ("sopt_cat", "sopt_num", "sopt_mask", "joint", "joint_mask"), "preview": ("preview_opt", "preview_mask"),
    "history": ("hist_turn_cat", "hist_turn_num", "hist_act_cat", "hist_act_num", "hist_mon_cat", "hist_mon_num",
                "hist_field_num"),
}


@pytest.fixture(scope="module")
def encoder():
    from vespasian.encoder import Encoder4

    return Encoder4()


@pytest.fixture(scope="module")
def schema():
    from vespasian.encoder import schema

    return schema.build()


@pytest.fixture(scope="module")
def client():
    from vespasian.rsenc import client

    return client


@pytest.fixture(scope="module")
def scenario_rows(client):
    rows = client.scenario_rows([POS / f for f in FOLDERS])
    return {r["file"]: r for r in rows}


def _rs_position(client, encoder, obj):
    """(Encoder4's position, the decoded Rust arrays as a Position4 carrying Encoder4's explain names)."""
    from vespasian.encoder import Position4

    py = encoder.encode(obj["obs4"], obj["opts"])
    rs = Position4(client.arrays(obj))
    rs.meta = py.meta
    return py, rs


# ------------------------------------------------------------------------------------------------ schema and tables
def test_rust_encoder_reports_the_python_schema(client):
    from vespasian.encoder import schema

    info = client.info()
    body = (ROOT / "vespasian" / "encoder" / "schema.json").read_bytes()
    assert info["schemaSha256"] == hashlib.sha256(body).hexdigest()
    assert info["schemaVersion"] == schema.SCHEMA_VERSION
    assert schema.load() == schema.build(), "schema.json is stale"
    from vespasian import dictionary

    assert info["dictionarySha256"] == dictionary.load().sha256
    assert info["wireVersion"] == 1 and info["buildHash"]


def _copy_tables(tmp_path: Path, rel: str, edit) -> Path:
    for f in ("vespasian/encoder/schema.json", "data/dictionary.json", "data/dictionary.json.sha256",
              "data/desc-vectors.json", "data/desc-vectors.npy", "data/desc-vectors.sha256"):
        dst = tmp_path / f
        dst.parent.mkdir(parents=True, exist_ok=True)
        if f == rel:
            dst.write_text(edit((ROOT / f).read_text()))
        else:
            shutil.copyfile(ROOT / f, dst)
    return tmp_path


@pytest.mark.parametrize("what,rel,edit", [
    ("schema version", "vespasian/encoder/schema.json", lambda s: s.replace('"schema_version": 1', '"schema_version": 2')),
    ("a field it does not write", "vespasian/encoder/schema.json",
     lambda s: s.replace('"name": "hp_frac"', '"name": "hp_frac_new"', 1)),
    ("a tampered dictionary", "data/dictionary.json", lambda s: s.replace('"aerialace"', '"aerialacf"', 1)),
])
def test_rust_encoder_refuses_other_tables(client, tmp_path, what, rel, edit):
    reason = client.load_refusal(_copy_tables(tmp_path, rel, edit))
    assert reason, f"{what}: the Rust encoder loaded"
    assert "not built" not in reason, f"{what}: refused only because the encoder is not built: {reason}"


# ------------------------------------------------------------------------------------------------ scripted positions
@pytest.mark.parametrize("folder", list(FOLDERS))
def test_every_scripted_position_is_identical_through_rust(folder, scenario_rows, encoder, schema, client):
    """4.8 (values), 4.13 (revealed), 4.25a (history): Rust arrays == Encoder4's, every tensor and mask."""
    rows = [r for f, r in scenario_rows.items() if f.startswith(f"tests/phase4/positions/{folder}/")]
    assert len(rows) >= FOLDERS[folder], f"{len(rows)} {folder} scenarios through Rust"
    bad = {}
    for r in rows:
        py = encoder.encode(r["obs4"], r["opts"])
        n, diffs = client.compare(py, client.arrays(r), schema)
        if n:
            bad[r["file"]] = diffs
    assert bad == {}


@pytest.mark.parametrize("group", list(GROUP_TENSORS))
def test_each_encoder_group_is_identical_through_rust(group, scenario_rows, encoder, schema, client):
    """The same comparison, reported per encoder group (mon, move, field, fact, option, preview, history)."""
    bad = []
    for f, r in scenario_rows.items():
        py = encoder.encode(r["obs4"], r["opts"])
        rs = client.arrays(r)
        for t in GROUP_TENSORS[group]:
            if not (py[t].dtype == rs[t].dtype and py[t].shape == rs[t].shape and py[t].tobytes() == rs[t].tobytes()):
                bad.append((f, t))
    assert bad == []


@pytest.mark.parametrize("folder", list(FOLDERS))
def test_scripted_expectations_hold_on_the_rust_arrays(folder, scenario_rows, encoder, client):
    """The hand-written values of 4.8, 4.13 and 4.25a, read from the Rust arrays (explain names from Encoder4)."""
    bad = {}
    for f, r in scenario_rows.items():
        if not f.startswith(f"tests/phase4/positions/{folder}/"):
            continue
        sc = scripted.read(ROOT / f)
        _, rs = _rs_position(client, encoder, r)
        got = encoder.explain(rs)
        miss = [f"{k}: got {got.get(k)!r}, expected {v!r}" for k, v in sc["expect"].items()
                if k not in got or not scripted.same(got[k], v)]
        if miss:
            bad[f] = miss
    assert bad == {}


def test_history_names_are_read_from_the_rust_history_tensors(scenario_rows, encoder, client):
    """The history expectations really come from the history tensors (not from Python's copy)."""
    checked = 0
    for f, r in scenario_rows.items():
        if "/history/" not in f:
            continue
        py, rs = _rs_position(client, encoder, r)
        for t in GROUP_TENSORS["history"]:
            assert rs[t] is not py[t]
        checked += sum(1 for k in scripted.read(ROOT / f)["expect"] if is_history_name(k))
    assert checked > 0


# ------------------------------------------------------------------------------------------------ sampled games
def _sample(args):
    return scripted.node_lines(*args)


@pytest.mark.parametrize("rules", ["open", "closed"])
def test_sampled_decisions_identical_through_rust(rules, encoder, schema, client):
    """Every decision of a few random games, open and closed sheets (4.7b, 4.9, 4.12, 4.14a's positions)."""
    rows = client.filter_rows(_sample(["sample", "--games", 2, "--seed", SEED_SAMPLE_OPEN if rules == "open" else SEED_SAMPLE_CLOSED,
                                       "--rules", rules]))
    assert len(rows) >= 40
    bad = []
    for r in rows:
        n, diffs = client.compare(encoder.encode(r["obs4"], r["opts"]), client.arrays(r), schema)
        if n:
            bad.append((r["meta"], diffs))
    assert bad == []


def test_masked_games_identical_through_rust(encoder, schema, client):
    """4.24b through Rust: names hidden in every position; equal to Encoder4.encode(..., hide_names=True)."""
    rows = client.filter_rows(_sample(["sample", "--games", 1, "--seed", SEED_MASKED, "--rules", "closed"]), hide=True)
    assert rows
    bad = []
    for r in rows:
        n, diffs = client.compare(encoder.encode(r["obs4"], r["opts"], hide_names=True), client.arrays(r), schema)
        if n:
            bad.append((r["meta"], diffs))
    assert bad == []


def test_name_hiding_draw_equals_python(client):
    """The per-game draw is the same function of the game seed on both sides (4.24a's draw)."""
    from vespasian.encoder import names

    seeds = list(range(240000, 242000)) + [0, 1, 2**31, 2**32 - 1, 2**53 + 1, 2**63 - 1, 2**64 - 1, -1, -(2**63)]
    got = client.hides(seeds)
    assert set(got) == set(seeds)
    for s in seeds:
        assert got[s] == (names.hides_names(s, "training"), False), s
    assert sum(got[s][0] for s in seeds) > 300


@pytest.mark.parametrize("kind", ["item", "move", "ability"])
def test_leak_pairs_through_rust(kind, encoder, schema, client):
    """4.14b through Rust: pairs differing only in an unrevealed opponent detail encode identically, and each side
    equals Encoder4."""
    pairs = client.filter_rows(_sample(["pairs", "--kind", kind, "--pairs", 4, "--seed", SEED_LEAK_PAIRS, "--rules", "closed"]))
    assert len(pairs) >= 4
    for p in pairs:
        a, b = client.arrays(p["a"]), client.arrays(p["b"])
        assert [k for k in a if not np.array_equal(a[k], b[k])] == [], p["meta"]
        for side in ("a", "b"):
            n, diffs = client.compare(encoder.encode(p[side]["obs4"], p[side]["opts"]), client.arrays(p[side]), schema)
            assert n == 0, (p["meta"], side, diffs)


@pytest.mark.parametrize("args", [
    ["pairs", "--kind", "spread", "--pairs", 2, "--seed", SEED_SPREAD_OPEN_PREVIEW, "--rules", "open", "--at", "preview"],
    ["pairs", "--kind", "spread", "--pairs", 2, "--seed", SEED_SPREAD_OPEN, "--rules", "open", "--at", "turn1"],
    ["pairs", "--kind", "spread", "--pairs", 2, "--seed", SEED_SPREAD_OPEN_AFTER5, "--rules", "open", "--at", "after5"],
    ["pairs", "--kind", "spread", "--pairs", 2, "--seed", SEED_SPREAD_CLOSED, "--rules", "closed", "--at", "preview"],
    ["pairs", "--kind", "spread", "--pairs", 2, "--seed", SEED_SPREAD_CLOSED_TURN1, "--rules", "closed", "--at", "turn1"],
    ["pairs", "--kind", "spread", "--pairs", 2, "--seed", SEED_SPREAD_CLOSED_AFTER5, "--rules", "closed", "--at",
     "after5"],
    ["pairs", "--kind", "unobserved", "--pairs", 3, "--seed", SEED_UNOBSERVED],
], ids=["4.15a-open-preview", "4.15a-open-turn1", "4.15a-open-after5", "4.15a-closed-preview", "4.15a-closed-turn1",
        "4.15a-closed-after5", "4.25b"])
def test_hidden_information_pairs_through_rust(args, encoder, schema, client):
    """4.15a (every sheet x timing case) and 4.25b through Rust: hidden spreads / unobserved differences encode
    identically, and each side of each pair equals Encoder4."""
    want = args[args.index("--pairs") + 1]
    pairs = client.filter_rows(_sample(args))
    assert len(pairs) >= want
    for p in pairs:
        a, b = client.arrays(p["a"]), client.arrays(p["b"])
        assert [k for k in a if not np.array_equal(a[k], b[k])] == [], p["meta"]
        for side, arr in (("a", a), ("b", b)):
            n, diffs = client.compare(encoder.encode(p[side]["obs4"], p[side]["opts"]), arr, schema)
            assert n == 0, (p["meta"], side, diffs)


def test_spread_observed_pairs_differ_only_in_observed_fields_through_rust(encoder, schema, client):
    """4.15b through Rust: where two spreads produced different observations, the Rust arrays differ only in fields
    the schema lists as observed values or narrowed odds; each side equals Encoder4."""
    observed = {(f["tensor"], f["column"]) for f in schema["fields"] if f["observed"]}
    pairs = client.filter_rows(_sample(["pairs", "--kind", "spread-observed", "--pairs", 3, "--seed",
                                        SEED_SPREAD_OBSERVED]))
    assert len(pairs) >= 3
    for p in pairs:
        arr = {}
        for side in ("a", "b"):
            arr[side] = client.arrays(p[side])
            n, diffs = client.compare(encoder.encode(p[side]["obs4"], p[side]["opts"]), arr[side], schema)
            assert n == 0, (p["meta"], side, diffs)
        bad = [f["name"] for f in schema["fields"] if (f["tensor"], f["column"]) not in observed
               and not np.array_equal(arr["a"][f["tensor"]][..., f["column"]], arr["b"][f["tensor"]][..., f["column"]])]
        assert bad == [], p["meta"]


def test_closed_unknown_details_carry_the_unknown_value_on_the_rust_arrays(encoder, client):
    """4.14a through Rust: with closed sheets every opponent detail marked unknown carries the unknown value, read from
    the decoded Rust arrays (Encoder4's explain names), and the rules flag reads closed."""
    from vespasian.encoder import Position4

    rows = client.filter_rows(_sample(["sample", "--games", 1, "--seed", SEED_CLOSED_UNKNOWN, "--rules", "closed"]))
    assert len(rows) >= 20
    checked, leaks = 0, []
    for r in rows:
        py = encoder.encode(r["obs4"], r["opts"])
        rs = Position4(client.arrays(r))
        rs.meta = py.meta
        ex = encoder.explain(rs)
        assert ex["field.rules"] == "closed"
        for k, v in ex.items():
            if k.startswith("opp:") and k.endswith("_known") and v is False:
                det = k[: -len("_known")]
                checked += 1
                if ex.get(det) not in ("<unknown>", 0, 0.0, None):
                    leaks.append((det, ex.get(det)))
    assert checked > 0 and leaks == []


def test_refusals_agree(encoder, client):
    """A position the answer key refuses is refused by the Rust encoder too (and a good one by neither)."""
    from vespasian.encoder import EncodeError

    row = _sample(["sample", "--games", 1, "--seed", SEED_REFUSALS])[5]
    bad_rows = []
    for edit in (lambda o: o.update(v=2), lambda o: o.update(side="p3"), lambda o: o.update(rules="half"),
                 lambda o: o["own"].append(dict(o["own"][0]))):
        r = json.loads(json.dumps(row))
        edit(r["obs4"])
        with pytest.raises(EncodeError):
            encoder.encode(r["obs4"], r["opts"])
        bad_rows.append(r)
    out = client.filter_rows([row, *bad_rows])
    assert "rs" in out[0] and "rs_error" not in out[0]
    assert all("rs_error" in r and "rs" not in r for r in out[1:])
