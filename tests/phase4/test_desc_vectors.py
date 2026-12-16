"""4.23: description vectors. Development run; the formal check repeats it with Ollama stopped."""
from __future__ import annotations

import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from vespasian import dictionary as dmod
from vespasian.dictionary import vectors

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
sys.path.insert(0, str(ROOT / "tools" / "phase4"))
import build_desc_vectors as bdv  # noqa: E402  (the only module that talks to Ollama)

GOOD = (
    "NAME                      ID              SIZE      MODIFIED\n"
    "other:latest              fc53b2f75ed4    7.0 GB    7 days ago\n"
    "qwen3-embedding:8b        64b933495768    4.7 GB    1 hour ago\n"
    "qwen3-embedding:0.6b      ac6da0dfba84    639 MB    3 weeks ago\n"
)
WRONG_ID = GOOD.replace("64b933495768", "000000000000")
OLD_ONLY = GOOD.replace("qwen3-embedding:8b        64b933495768    4.7 GB    1 hour ago\n", "")
MISSING = "NAME   ID   SIZE   MODIFIED\nother:latest    fc53b2f75ed4    7.0 GB    7 days ago\n"


def test_ollama_list_parser():
    bdv.check_model(GOOD)  # passes
    with pytest.raises(bdv.StopAndAsk):
        bdv.check_model(WRONG_ID)
    with pytest.raises(bdv.StopAndAsk):
        bdv.check_model(MISSING)
    with pytest.raises(bdv.StopAndAsk):  # the 0.6B model alone is not enough
        bdv.check_model(OLD_ONLY)
    with pytest.raises(bdv.StopAndAsk):
        bdv.check_model("")


def test_builder_embeds_nothing_when_the_model_check_fails(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(bdv, "ollama_list", lambda: WRONG_ID)
    monkeypatch.setattr(bdv, "embed_batch", lambda *a, **k: calls.append(a))
    with pytest.raises(bdv.StopAndAsk):
        bdv.build(out_dir=tmp_path)
    assert calls == [] and list(tmp_path.iterdir()) == []


def test_embed_request_asks_for_1024_numbers_and_unloads(monkeypatch):
    sent = []
    monkeypatch.setattr(bdv, "_post", lambda path, body: sent.append((path, body)) or {"embeddings": [[0.0]] * 2})
    bdv.embed_batch(["a", "b"])
    assert sent == [("/api/embed", {"model": "qwen3-embedding:8b", "input": ["a", "b"], "truncate": False,
                                    "dimensions": 1024, "keep_alive": 0})]


@pytest.fixture(scope="module")
def table():
    return vectors.load()


@pytest.fixture(scope="module")
def dic():
    return dmod.load()


def live(dic, cat):
    return [e for e in dic.entries(cat) if not e.get("retired")]


def test_one_row_per_live_move_item_ability(table, dic):
    arr, meta = table
    want = [(c, e["key"], e["n"]) for c in ("moves", "items", "abilities") for e in live(dic, c)]
    got = [(r["category"], r["key"], r["n"]) for r in meta["rows"]]
    assert got == want  # 0 missing, 0 extra, in dictionary order
    assert arr.shape == (len(want), 1024) and arr.dtype == np.float32
    assert meta["dim"] == 1024 and meta["dtype"] == "float32"


def test_all_finite_none_zero(table):
    arr, _ = table
    assert int((~np.isfinite(arr)).sum()) == 0
    assert int((np.abs(arr).sum(axis=1) == 0).sum()) == 0


def test_unit_length(table):
    # Ollama's "dimensions" option keeps the first 1,024 of 4,096 numbers and L2-normalises them again
    arr, _ = table
    norms = np.linalg.norm(arr.astype(np.float64), axis=1)
    assert float(np.abs(norms - 1.0).max()) < 1e-5


def row(table, cat, key):
    arr, meta = table
    for i, r in enumerate(meta["rows"]):
        if r["category"] == cat and r["key"] == key:
            return arr[i].astype(np.float64)
    raise KeyError(key)


def cos(a, b):
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))


def test_choice_band_closer_to_choice_specs_than_leftovers(table):
    band, specs, left = (row(table, "items", k) for k in ("choiceband", "choicespecs", "leftovers"))
    assert cos(band, specs) > cos(band, left)


def test_metadata_model_and_id_exact(table):
    _, meta = table
    assert meta["model"] == "qwen3-embedding:8b"
    assert meta["model_id"] == "64b933495768"
    assert isinstance(meta["ollama_version"], str) and meta["ollama_version"]


def test_text_is_the_composed_text_and_mega_stones_name_their_forms(table, dic):
    _, meta = table
    by = {(r["category"], r["key"]): r["text"] for r in meta["rows"]}
    for cat in ("moves", "items", "abilities"):
        for e in live(dic, cat):
            want = e["desc"]
            for f in e.get("mega_forms") or []:
                t = "/".join(f["types"])
                s = f["baseStats"]
                want += (f" Mega Evolves {f['from']} into {f['species']}: {t} type, ability {f['ability']}, base stats "
                         f"{s['hp']}/{s['atk']}/{s['def']}/{s['spa']}/{s['spd']}/{s['spe']}.")
            assert by[(cat, e["key"])] == want, (cat, e["key"])
    stones = [e for e in live(dic, "items") if e.get("mega_forms")]
    assert len(stones) == 85
    for e in stones:
        for f in e["mega_forms"]:
            assert f["species"] in by[("items", e["key"])]


def test_checksums_and_dictionary_link(table, dic):
    _, meta = table
    assert meta["dictionary_sha256"] == hashlib.sha256((DATA / "dictionary.json").read_bytes()).hexdigest()
    lines = (DATA / "desc-vectors.sha256").read_text().splitlines()
    assert len(lines) == 2
    for ln in lines:
        h, name = ln.split("  ")
        assert hashlib.sha256((DATA / name).read_bytes()).hexdigest() == h
    assert {ln.split("  ")[1] for ln in lines} == {"desc-vectors.npy", "desc-vectors.json"}
    assert meta["npy_sha256"] == hashlib.sha256((DATA / "desc-vectors.npy").read_bytes()).hexdigest()


def test_tampered_table_refused(tmp_path):
    for n in ("desc-vectors.npy", "desc-vectors.json", "desc-vectors.sha256", "dictionary.json", "dictionary.json.sha256"):
        (tmp_path / n).write_bytes((DATA / n).read_bytes())
    vectors.load(tmp_path)
    p = tmp_path / "desc-vectors.json"
    p.write_text(p.read_text().replace("qwen3", "qwen4", 1))
    with pytest.raises(vectors.VectorError):
        vectors.load(tmp_path)


def test_loading_twice_is_byte_identical():
    a, ma = vectors.load()
    b, mb = vectors.load()
    assert a.tobytes() == b.tobytes()
    assert json.dumps(ma, sort_keys=True) == json.dumps(mb, sort_keys=True)
    assert not a.flags.writeable


def test_loader_never_calls_ollama():
    # the loader, run in an isolated interpreter with sockets blocked and OLLAMA_HOST at a dead port
    code = (
        "import socket\n"
        "def boom(*a, **k): raise RuntimeError('network used')\n"
        "socket.socket.connect = boom; socket.socket.connect_ex = boom; socket.create_connection = boom\n"
        "import sys; sys.path.insert(0, %r)\n"
        "from vespasian.dictionary import vectors\n"
        "a, m = vectors.load()\n"
        "assert a.shape[1] == 1024 and m['model'] == 'qwen3-embedding:8b'\n"
        "assert 'build_desc_vectors' not in sys.modules\n"
        "print('ok')\n"
    ) % str(ROOT)
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True,
                         env={"OLLAMA_HOST": "127.0.0.1:1", "PATH": "/usr/bin"}, cwd="/", timeout=120)
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stderr


def test_static_no_network_code_in_the_loader_package():
    # the loader modules import no network, process or builder module, and use no such name
    import ast

    root = ROOT / "vespasian" / "dictionary"
    files = list(root.glob("*.py"))
    assert {f.name for f in files} >= {"__init__.py", "vectors.py"}
    banned = ("ollama", "urllib", "http", "socket", "subprocess", "requests", "build_desc_vectors", "urlopen")
    for f in files:
        for node in ast.walk(ast.parse(f.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            elif isinstance(node, ast.Name):
                names = [node.id]
            elif isinstance(node, ast.Attribute):
                names = [node.attr]
            for n in names:
                assert not any(b in n.lower() for b in banned), f"{f.name} uses {n}"
