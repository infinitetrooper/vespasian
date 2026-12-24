"""One model file (written before the code; phase 10, part C).

    python -m vespasian.league.export [--model latest|golden|N] [--league DIR] [--version-file V<n>.pt] [--out PATH]
    python -m vespasian.bot play|live --model-file PATH

The file is safetensors (8-byte little-endian header length, a JSON header, the raw tensor bytes), written and read by
hand: no new dependency, and no pickle when it is read. Every refusal happens before a model is handed back.
"""
from __future__ import annotations

import json
import pickle
import struct
import subprocess
import sys
from pathlib import Path

import pytest
import torch

from tests.phase10.conftest import SEED_LOCAL_GAME, SEED_MODEL_FILE

ROOT = Path(__file__).resolve().parents[2]
TEAMS = ROOT / "engine" / "test" / "fixtures" / "bot-teams" / "legal.txt"


def split(path) -> tuple[dict, bytearray]:
    raw = Path(path).read_bytes()
    n = struct.unpack("<Q", raw[:8])[0]
    return json.loads(raw[8:8 + n]), bytearray(raw[8 + n:])


def join(path, header, body) -> Path:
    head = header if isinstance(header, bytes) else json.dumps(header).encode()
    Path(path).write_bytes(struct.pack("<Q", len(head)) + head + bytes(body))
    return Path(path)


def edit_meta(golden_file, dest, change) -> Path:
    header, body = split(golden_file)
    meta = json.loads(header["__metadata__"]["meta"])
    change(meta)
    header["__metadata__"]["meta"] = json.dumps(meta)
    return join(dest, header, body)


def first(header) -> str:
    return min((k for k in header if k != "__metadata__"), key=lambda k: header[k]["data_offsets"])


# ------------------------------------------------------------------------------------------------- the same model
def test_outputs_are_bit_identical_to_the_stored_version(golden_file):
    from vespasian.league import export, golden, model_api, versions

    a, meta_a = versions.load_version(golden.GOLDEN)
    b, meta_b = export.load_model_file(golden_file)
    assert meta_a == meta_b                                   # the header holds the version's metadata, all of it
    sa, sb = a.state_dict(), b.state_dict()
    assert list(sa) == list(sb)
    assert all(sa[k].dtype == sb[k].dtype and torch.equal(sa[k], sb[k]) for k in sa)
    assert model_api.weights_sha256(b) == meta_b["weights_sha256"]
    pos = model_api.fixed_positions(8, SEED_MODEL_FILE)
    with torch.no_grad():
        for x, y in zip(model_api.forward(a, pos), model_api.forward(b, pos)):
            assert torch.equal(x, y)


def test_the_file_is_safetensors_as_its_format_says(golden_file):
    header, body = split(golden_file)
    raw = Path(golden_file).read_bytes()
    assert len(raw) - len(body) == 8 + struct.unpack("<Q", raw[:8])[0]
    assert (len(raw) - len(body)) % 8 == 0        # the tensor bytes start aligned
    assert all(isinstance(v, str) for v in header["__metadata__"].values())
    end = 0
    for k in sorted((k for k in header if k != "__metadata__"), key=lambda k: header[k]["data_offsets"]):
        a, b = header[k]["data_offsets"]
        assert a == end and header[k]["dtype"] == "F32"
        end = b
    assert end == len(body)


def test_the_official_library_reads_the_same_tensors_and_we_read_its_files(golden_file, tmp_path):
    """safetensors is not one of the project's packages: this runs where it is importable.
    `PYTHONPATH=<a venv with safetensors>/site-packages pytest tests/phase10`."""
    st = pytest.importorskip("safetensors.torch")
    from safetensors import safe_open

    from vespasian.league import export, golden, versions

    want = versions.load_version(golden.GOLDEN)[0].state_dict()
    got = st.load_file(golden_file)
    assert set(got) == set(want) and all(torch.equal(got[k], want[k]) and got[k].dtype == want[k].dtype for k in want)
    with safe_open(golden_file, "pt") as f:
        metadata = f.metadata()
    st.save_file(got, tmp_path / "theirs.safetensors", metadata=metadata)
    back = export.load_model_file(tmp_path / "theirs.safetensors")[0].state_dict()
    assert all(torch.equal(back[k], want[k]) for k in want)


def test_pickle_is_never_used(golden_file, monkeypatch):
    from vespasian.bot import models

    def no(*a, **k):
        raise AssertionError("pickle was used")

    for where, name in ((torch, "load"), (pickle, "load"), (pickle, "loads"), (pickle, "Unpickler")):
        monkeypatch.setattr(where, name, no)
    models.from_file(golden_file)


# ------------------------------------------------------------------------------------------------------- refusals
@pytest.mark.parametrize("field", ["schema_version", "dictionary_sha256", "description_sha256", "showdown_commit",
                                   "model_config.kind"])
def test_each_must_match_field_is_refused_before_the_weights_are_read(golden_file, tmp_path, monkeypatch, field):
    from vespasian.bot import models
    from vespasian.league import export, versions

    def change(meta):
        if field == "model_config.kind":
            meta["model_config"]["kind"] = "another"
        else:
            meta[field] = "another"

    bad = edit_meta(golden_file, tmp_path / "bad.safetensors", change)
    monkeypatch.setattr(export, "_read_tensors", lambda *a: pytest.fail("the weights were read first"))
    with pytest.raises(versions.VersionMismatch, match=field):
        export.load_model_file(bad)
    with pytest.raises(models.ModelSourceError, match=field):
        models.from_file(bad)


def refused(path, match):
    from vespasian.bot import models
    from vespasian.league import export

    with pytest.raises(export.ModelFileError, match=match) as e:
        export.load_model_file(path)
    assert Path(path).name in str(e.value)                    # every refusal names the file
    with pytest.raises(models.ModelSourceError, match=match):
        models.from_file(path)


@pytest.mark.parametrize("keep", [0, 7, 8, 500, -1])
def test_a_cut_off_file_is_refused(golden_file, tmp_path, keep):
    p = tmp_path / "cut.safetensors"
    p.write_bytes(Path(golden_file).read_bytes()[:keep])
    refused(p, "cut off|bytes|empty")


def test_extra_bytes_at_the_end_are_refused(golden_file, tmp_path):
    p = tmp_path / "long.safetensors"
    p.write_bytes(Path(golden_file).read_bytes() + b"\0")
    refused(p, "bytes")


@pytest.mark.parametrize("head", [b"not json", b"[1]", b'{"a": 1}', b'{"__metadata__": {"format": "other"}}',
                                  b'{"__metadata__": {"format": "vespasian-model/1", "meta": "3"}}',
                                  b'{"__metadata__": {"format": "vespasian-model/1", "meta": "{"}}', b"\xff\xfe",
                                  b'{"a": {}, "a": {}}', b"[" * 100_000])
def test_a_damaged_header_is_refused(tmp_path, head):
    refused(join(tmp_path / "head.safetensors", head, b""), "header|format|metadata")


def test_a_huge_header_length_is_refused_without_reading_it(tmp_path):
    p = tmp_path / "huge.safetensors"
    p.write_bytes(struct.pack("<Q", 1 << 62) + b"{}")
    refused(p, "header")


def _offsets(change):
    def fn(header, k):
        header[k]["data_offsets"] = change(*header[k]["data_offsets"])
    return fn


@pytest.mark.parametrize("change", [
    _offsets(lambda a, b: [a + 4, b + 4]), _offsets(lambda a, b: [a, b - 4]), _offsets(lambda a, b: [b, a]),
    _offsets(lambda a, b: [-4, b]), _offsets(lambda a, b: [a, 1 << 50]), _offsets(lambda a, b: [a]),
    _offsets(lambda a, b: ["0", b]), _offsets(lambda a, b: [float(a), b]),
    lambda h, k: h[k].update(shape=[1 << 40]), lambda h, k: h[k].update(shape=[-1, -1]),
    lambda h, k: h[k].update(shape=3),
    lambda h, k: h.update(empty={"dtype": "F32", "shape": [0, 1 << 70], "data_offsets": [0, 0]}),
    lambda h, k: h.update(empty={"dtype": "F32", "shape": [0, 1 << 62, 1 << 62], "data_offsets": [0, 0]}),
    lambda h, k: h[k].update(dtype="F99"), lambda h, k: h[k].update(dtype=[]), lambda h, k: h[k].pop("shape"),
    lambda h, k: h.update({k: 5}), lambda h, k: h[k].update(extra=1)])
def test_bad_offsets_shapes_and_types_are_refused(golden_file, tmp_path, change):
    header, body = split(golden_file)
    k = first(header)
    change(header, k)
    refused(join(tmp_path / "bad.safetensors", header, body), "tensor")


def test_overlapping_tensors_are_refused(golden_file, tmp_path):
    header, body = split(golden_file)
    k = first(header)
    header["another"] = dict(header[k])
    refused(join(tmp_path / "bad.safetensors", header, body), "tensor")


def test_altered_weights_are_refused(golden_file, tmp_path):
    header, body = split(golden_file)
    body[1] ^= 1                                              # one bit of one weight: still a finite number
    refused(join(tmp_path / "bad.safetensors", header, body), "weights_sha256")


def test_a_missing_weights_checksum_is_refused(golden_file, tmp_path):
    refused(edit_meta(golden_file, tmp_path / "bad.safetensors", lambda m: m.pop("weights_sha256")), "weights_sha256")


@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_values_that_are_not_finite_are_refused_even_with_a_matching_checksum(golden_file, tmp_path, value):
    from vespasian.league import golden, model_api, versions

    header, body = split(golden_file)
    k = first(header)
    a = header[k]["data_offsets"][0]
    body[a:a + 4] = struct.pack("<f", value)
    state = versions.load_version(golden.GOLDEN)[0].state_dict()
    state = {n: t.clone() for n, t in state.items()}
    state[k].view(-1)[0] = value
    meta = json.loads(header["__metadata__"]["meta"])
    meta["weights_sha256"] = model_api.weights_sha256(state)
    header["__metadata__"]["meta"] = json.dumps(meta)
    refused(join(tmp_path / "bad.safetensors", header, body), "finite")


def test_weights_of_another_shape_of_model_are_refused(golden_file, tmp_path):
    refused(edit_meta(golden_file, tmp_path / "bad.safetensors", lambda m: m["model_config"].update(layers=2)),
            "model_config")


@pytest.mark.parametrize("size", [{"width": 40_000, "layers": 4}, {"layers": 3000}, {"width": 1, "layers": 10**9}])
def test_a_model_far_larger_than_the_file_is_refused_before_it_is_built(golden_file, tmp_path, monkeypatch, size):
    from vespasian.league import model_api

    bad = edit_meta(golden_file, tmp_path / "bad.safetensors", lambda m: m["model_config"].update(size))
    monkeypatch.setattr(model_api, "build", lambda *a, **k: pytest.fail("built"))
    refused(bad, "model_config")


def test_other_files_are_refused(tmp_path):
    from vespasian.bot import models
    from vespasian.league import golden

    refused(golden.GOLDEN, "vespasian.league.export")         # a stored version (.pt): says how to turn it into one
    with pytest.raises(models.ModelSourceError, match="no such"):
        models.from_file(tmp_path / "nothing.safetensors")
    with pytest.raises(models.ModelSourceError, match="no such"):
        models.from_file(tmp_path)


# ------------------------------------------------------------------------------------------------------ exporting
def _league(tmp_path) -> Path:
    """A run folder as ops/launch leaves it: its versions and the settings they were trained with."""
    from tests.v2.test_benchmark import v2_settings
    from vespasian import models as settings
    from vespasian.league import model_api, versions

    d = tmp_path / "league"
    for n in (1, 2):
        model = model_api.build(model_api.tiny_config(), seed=SEED_MODEL_FILE + n)
        versions.save_version(d / "versions" / f"V{n}.pt", model, version=n, training_step=n)
    (d / "league.json").write_text(json.dumps({"best": 1}))
    (d / "settings.json").write_text(settings.dumps(v2_settings()))
    return d


def test_the_command_exports_the_best_version_of_a_league(tmp_path, capsys):
    from vespasian.bot import models
    from vespasian.league import export

    d, out = _league(tmp_path), tmp_path / "new" / "model.safetensors"
    assert export.main(["--league", str(d), "--out", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == 1
    model, meta = models.from_file(out)
    want, _ = models.version(d, 1)
    assert meta["version"] == 1 and all(torch.equal(a, b) for a, b in zip(model.state_dict().values(),
                                                                          want.state_dict().values()))
    assert [p.name for p in out.parent.iterdir()] == ["model.safetensors"]
    assert export.main(["--league", str(d), "--model", "2", "--out", str(tmp_path / "two.safetensors")]) == 0
    assert models.from_file(tmp_path / "two.safetensors")[1]["version"] == 2
    assert export.main(["--version-file", str(d / "versions" / "V2.pt"), "--out", str(tmp_path / "f.safetensors")]) == 0


def test_the_command_refuses_plainly(tmp_path, capsys):
    from vespasian.league import export

    d, out = _league(tmp_path), tmp_path / "model.safetensors"
    out.write_text("mine")
    assert export.main(["--league", str(d), "--out", str(out)]) == 1          # a file that is there stays
    assert out.read_text() == "mine" and "already" in capsys.readouterr().err
    assert export.main(["--league", str(tmp_path / "none"), "--out", str(tmp_path / "x")]) == 1
    assert export.main(["--model", "v0", "--out", str(tmp_path / "x")]) == 1
    assert not (tmp_path / "x").exists()


def test_a_stored_version_whose_weights_do_not_match_its_checksum_is_not_exported(tmp_path):
    from vespasian.league import export, golden

    raw = torch.load(golden.GOLDEN, map_location="cpu", weights_only=True)
    next(iter(raw["weights"].values())).view(-1)[0] += 1
    torch.save(raw, tmp_path / "V0.pt")
    with pytest.raises(export.ModelFileError, match="weights_sha256"):
        export.export_version(tmp_path / "V0.pt", tmp_path / "x.safetensors")
    assert not (tmp_path / "x.safetensors").exists()


def test_the_default_place_is_not_one_that_clean_up_wipes():
    from vespasian.league import export

    assert export.default_out(4) == ROOT / ".cache" / "models" / "vespasian-V4.safetensors"


# -------------------------------------------------------------------------------------------------- play and live
def test_from_file_is_ready_to_play(golden_file):
    from vespasian.bot import models

    model, meta = models.from_file(golden_file)
    assert meta["file"] == str(golden_file) and meta["source"] == "file" and not model.training
    assert all(p.device.type == "cpu" and not p.requires_grad for p in model.parameters())


def test_the_flag_is_on_play_and_live_and_excludes_model():
    from vespasian.bot import __main__ as cli

    for cmd in ("play", "live"):
        assert cli.parser().parse_args([cmd]).model_file is None
        assert cli.parser().parse_args([cmd, "--model-file", "a.safetensors"]).model_file == "a.safetensors"
        with pytest.raises(SystemExit):
            cli.parser().parse_args([cmd, "--model-file", "a", "--model", "v0"])


def test_play_refuses_a_bad_file_in_words(tmp_path):
    r = subprocess.run([sys.executable, "-m", "vespasian.bot", "play", "--no-page", "--runtime", str(tmp_path / "rt"),
                        "--model-file", str(tmp_path / "none.safetensors")], cwd=ROOT, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 1 and "none.safetensors" in r.stderr and "Traceback" not in r.stderr


def test_live_refuses_a_bad_file_before_it_connects(tmp_path, monkeypatch, capsys):
    from vespasian.bot import __main__ as cli
    from vespasian.bot import live

    monkeypatch.setenv(live.PASSWORD_ENV, "test-only")
    monkeypatch.setattr(live, "server_facts", lambda *a, **k: pytest.fail("it connected first"))
    args = ["live", "--confirm-live", "--account", "vbot", "--server", "ws://127.0.0.1:9/showdown/websocket",
            "--login-server", "http://127.0.0.1:9/action.php", "--runtime", str(tmp_path / "rt")]
    assert cli.main([*args, "--model-file", str(tmp_path / "none.safetensors")]) == 2
    err = capsys.readouterr().err
    assert "none.safetensors" in err and "test-only" not in err


def test_live_plays_the_model_in_the_file(golden_file, tmp_path, monkeypatch):
    """live.run up to the bot's start (the brain's server is where this test stops it; nothing connects)."""
    from vespasian.bot import brain, live

    seen = {}

    class Stop(Exception):
        pass

    def fake_brain(model, **k):
        seen["model"] = model
        raise Stop

    monkeypatch.setattr(live, "server_facts", lambda *a, **k: {})
    monkeypatch.setattr(live, "local_facts", lambda: {})
    monkeypatch.setattr(brain, "Brain", fake_brain)
    cfg = live.LiveConfig("ws://127.0.0.1:9/showdown/websocket", "http://127.0.0.1:9/action.php", "vbot")
    with pytest.raises(Stop):
        live.run(cfg, password="test-only", model_file=golden_file, league=tmp_path / "none",
                 games_dir=tmp_path / "games", runtime=tmp_path / "rt")
    from vespasian.league import golden, model_api, versions

    assert model_api.weights_sha256(seen["model"]) == versions.read_meta(golden.GOLDEN)["weights_sha256"]


def test_one_local_game_plays_to_its_end_from_the_file(golden_file, tmp_path):
    """No training folder: the league given does not exist."""
    from vespasian.bot.session import LocalSession

    s = LocalSession(tmp_path / "rt", model_file=golden_file, league=tmp_path / "no-league", seed=SEED_LOCAL_GAME,
                     page=False)
    try:
        info = s.start(timeout=60)
        assert info["model"]["file"] == str(golden_file) and info["model"]["source"] == "file"
        r = subprocess.run(["node", "engine/tools/bot_standin.js", "--port", str(info["server_port"]), "--bot",
                            "Vespasian", "--games", "1", "--seed", str(SEED_LOCAL_GAME), "--teams", str(TEAMS)],
                           cwd=ROOT, capture_output=True, text=True, timeout=600)
        assert r.returncode == 0, r.stderr[-3000:]
        game, done = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
        assert done["done"] is True and game["ended"] in ("win", "tie")
        assert game["errors"] == 0 and game["invalid"] == 0
    finally:
        assert s.stop()["left"] == []


def test_one_local_game_with_the_odds_the_model_file_names(tmp_path):
    """MD V2, W10: the brain names the model's inputs and the bot plays with that model's odds. (Closed sheets by guesses
    are engine/test/v2_bot_profile.test.js.)"""
    from tests.v2.test_benchmark import TINY, v2_settings
    from vespasian.bot.session import LocalSession
    from vespasian.league import export
    from vespasian.v2 import standin

    settings = v2_settings(sets=None)
    settings["sheets"]["closed_facts"] = "neutral"
    standin.make(tmp_path / "V0.pt", SEED_MODEL_FILE)
    export.export_version(tmp_path / "V0.pt", tmp_path / "v2.safetensors", settings=settings)
    s = LocalSession(tmp_path / "rt", model_file=tmp_path / "v2.safetensors", seed=SEED_LOCAL_GAME, page=False)
    try:
        info = s.start(timeout=60)
        assert info["model"]["input_profile"]["buckets"] == f"{TINY}/buckets.json.gz"
        r = subprocess.run(["node", "engine/tools/bot_standin.js", "--port", str(info["server_port"]), "--bot",
                            "Vespasian", "--games", "1", "--seed", str(SEED_LOCAL_GAME), "--teams", str(TEAMS)],
                           cwd=ROOT, capture_output=True, text=True, timeout=600)
        assert r.returncode == 0, r.stderr[-3000:]
        game, done = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
        assert done["done"] is True and game["ended"] in ("win", "tie") and game["errors"] == 0
    finally:
        assert s.stop()["left"] == []
