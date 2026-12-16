"""Check 4.24 [C5, C15a]: names can be hidden, and 4.23e for the encoder (nothing calls Ollama). Written before the
code; small counts on fixed seeds (formal: 10,000 games).

Contract (vespasian/encoder/names.py, track E2):
    NAME_HIDDEN_SHARE = 0.25
    hides_names(game_seed, purpose) -> bool     purpose 'training': a seeded draw (pure in the seed) at the share;
                                                'evaluation': always False; anything else raises ValueError
    mask_names(pos, schema) -> pos              every name-ID column (schema field name_id) set to the dictionary's
                                                reserved 2 ("name hidden"); every other column unchanged
    check_purpose(purpose, hide_names)          raises if names would be hidden in an evaluation game (4.24c)
Encoder4.encode(obs4, opts, hide_names=True) applies mask_names.
"""
from __future__ import annotations

import ast
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_share_constant():
    from vespasian.encoder import names

    assert names.NAME_HIDDEN_SHARE == 0.25


def test_training_draw_is_pure_and_near_the_share():
    """4.24a (sanity band; the formal 25% ± 1 point runs over 10,000 games)."""
    from vespasian.encoder import names

    n = 4000
    draws = [names.hides_names(240000 + s, "training") for s in range(n)]
    assert draws == [names.hides_names(240000 + s, "training") for s in range(n)]
    share = sum(draws) / n
    assert abs(share - 0.25) <= 5 * math.sqrt(0.25 * 0.75 / n), share


def test_evaluation_games_never_hide_names():
    """4.24c: evaluation games never hide names; asking for it raises."""
    from vespasian.encoder import names

    assert not any(names.hides_names(s, "evaluation") for s in range(10_000))
    with pytest.raises(ValueError):
        names.check_purpose("evaluation", hide_names=True)
    names.check_purpose("training", hide_names=True)
    with pytest.raises(ValueError):
        names.hides_names(1, "something else")


def test_mask_names_on_a_synthetic_schema():
    """4.24b (unit): only name-ID columns change, to the reserved 2."""
    from vespasian.encoder import names

    schema = {"fields": [
        {"name": "species", "group": "mon", "tensor": "mon_cat", "column": 0, "name_id": True},
        {"name": "type1", "group": "mon", "tensor": "mon_cat", "column": 1, "name_id": False},
        {"name": "move", "group": "move", "tensor": "move_cat", "column": 0, "name_id": True},
        {"name": "power", "group": "move", "tensor": "move_num", "column": 0, "name_id": False},
    ]}
    pos = {"mon_cat": np.array([[17, 5], [0, 0]], dtype=np.int64),
           "move_cat": np.array([[[33], [0]]], dtype=np.int64),
           "move_num": np.array([[[0.5], [0.0]]], dtype=np.float32)}
    out = names.mask_names({k: v.copy() for k, v in pos.items()}, schema)
    assert out["mon_cat"][0, 0] == 2 and out["mon_cat"][0, 1] == 5
    assert out["move_cat"][0, 0, 0] == 2
    assert np.array_equal(out["move_num"], pos["move_num"])
    # padding (0 = none) stays 0: only real names are hidden
    assert out["mon_cat"][1, 0] == 0 and out["move_cat"][0, 1, 0] == 0


def test_encoder_hides_every_name_and_keeps_properties():
    """4.24b (needs the merged encoder): with hide_names every name-ID column reads 2; nothing else changes."""
    from vespasian.encoder import Encoder4, schema
    from . import scripted

    enc = Encoder4()
    sch = schema.build()
    rows = scripted.node_lines("sample", "--games", 1, "--seed", 4241, "--rules", "open")
    for row in rows:
        a = enc.encode(row["obs4"], row["opts"])
        b = enc.encode(row["obs4"], row["opts"], hide_names=True)
        for f in sch["fields"]:
            ca = a[f["tensor"]][..., f["column"]]
            cb = b[f["tensor"]][..., f["column"]]
            if f["name_id"]:
                assert ((cb == 2) | (ca == 0)).all() and (cb[ca == 0] == 0).all(), f["name"]
            else:
                assert np.array_equal(ca, cb), f["name"]


def test_encoder_package_has_no_network_code():
    """4.23e: vespasian/encoder/ imports no network module and never the vector builder."""
    banned = {"socket", "urllib", "http", "requests", "httpx", "ollama"}
    for p in (ROOT / "vespasian" / "encoder").glob("*.py"):
        tree = ast.parse(p.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mods = [node.module or ""]
            else:
                continue
            for m in mods:
                assert m.split(".")[0] not in banned, f"{p.name} imports {m}"
                assert "build_desc_vectors" not in m, f"{p.name} imports the vector builder"


def test_encoder_loads_with_every_network_connection_refused():
    """4.23e: the encoder (dictionary, vectors, schema) loads with sockets refused and OLLAMA_HOST dead."""
    code = (
        "import socket\n"
        "def no(*a, **k): raise OSError('network refused by the test')\n"
        "socket.socket.connect = no\nsocket.create_connection = no\n"
        "import sys; sys.path.insert(0, '.')\n"
        "from vespasian.encoder import Encoder4\n"
        "from vespasian.dictionary import vectors\n"
        "e = Encoder4(); v, meta = vectors.load()\n"
        "print('ok', v.shape)\n"
    )
    env = dict(os.environ, OLLAMA_HOST="127.0.0.1:9")
    r = subprocess.run([sys.executable, "-I", "-c", code], cwd=ROOT, capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr[-2000:]
    assert r.stdout.startswith("ok")
