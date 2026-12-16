"""Build the description-vector table (4.23). The only code in the project that talks to Ollama; it runs once.

    uv run python tools/phase4/build_desc_vectors.py

1. `ollama list` must show qwen3-embedding:8b with ID 64b933495768. If not: StopAndAsk, nothing is embedded.
2. Embeds the exact text of every live dictionary move, item and ability (vespasian.dictionary.compose_text)
   through POST /api/embed, truncate false, batches of 32, no instruction prefix, dimensions 1024, keep_alive 0.
   The model's native size is 4,096; Ollama's "dimensions" option returns the first 1,024 numbers L2-normalised
   again (Matryoshka truncation, which Qwen3-Embedding is trained for; checked against doing it by hand: equal to
   1e-8). keep_alive 0 unloads the model after each request, so it holds no memory once the build ends.
3. Checks the model again and that every vector has unit length, then writes data/desc-vectors.npy,
   desc-vectors.json and desc-vectors.sha256.
A log (versions, timings) goes to runs/phase-4-early/vectors/.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from vespasian import dictionary as dmod  # noqa: E402

MODEL = "qwen3-embedding:8b"
MODEL_ID = "64b933495768"
DIM = 1024
BATCH = 32
HOST = "http://127.0.0.1:11434"
CATS = ("moves", "items", "abilities")


class StopAndAsk(RuntimeError):
    """The embedding model is missing or has a different ID: the workflow stops and asks the user."""


def check_model(list_output: str) -> None:
    for line in list_output.splitlines():
        cols = line.split()
        if cols and cols[0] == MODEL:
            if len(cols) > 1 and cols[1] == MODEL_ID:
                return
            raise StopAndAsk(f"stop and ask: {MODEL} has ID {cols[1] if len(cols) > 1 else '?'}, expected {MODEL_ID}")
    raise StopAndAsk(f"stop and ask: {MODEL} is not in `ollama list`")


def ollama_list() -> str:
    return subprocess.run(["ollama", "list"], capture_output=True, text=True, check=True, timeout=60).stdout


def _post(path: str, body: dict | None):
    req = urllib.request.Request(HOST + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read())


def ollama_version() -> str:
    return _post("/api/version", None)["version"]


def embed_batch(texts: list[str]) -> list[list[float]]:
    out = _post("/api/embed", {"model": MODEL, "input": texts, "truncate": False, "dimensions": DIM,
                               "keep_alive": 0})["embeddings"]
    if len(out) != len(texts):
        raise RuntimeError(f"asked for {len(texts)} vectors, got {len(out)}")
    return out


def rows_and_texts(dic: dmod.Dictionary) -> list[dict]:
    rows = []
    for cat in CATS:
        for e in dic.entries(cat):
            if not e.get("retired"):
                rows.append({"category": cat, "key": e["key"], "n": e["n"], "text": dmod.compose_text(e)})
    return rows


def build(out_dir: Path | str | None = None, data_dir: Path | str | None = None, log_dir: Path | str | None = None) -> dict:
    out = Path(out_dir) if out_dir is not None else ROOT / "data"
    data = Path(data_dir) if data_dir is not None else ROOT / "data"
    check_model(ollama_list())  # before anything else; nothing is embedded or written if this raises
    dic = dmod.load(data)
    rows = rows_and_texts(dic)
    version = ollama_version()
    t0 = time.time()
    vecs: list[list[float]] = []
    for i in range(0, len(rows), BATCH):
        vecs.extend(embed_batch([r["text"] for r in rows[i:i + BATCH]]))
    secs = time.time() - t0
    check_model(ollama_list())  # unchanged after the run
    arr = np.asarray(vecs, dtype=np.float32)
    if arr.shape != (len(rows), DIM):
        raise RuntimeError(f"table shape {arr.shape}, expected {(len(rows), DIM)}")
    if not np.isfinite(arr).all() or (np.abs(arr).sum(axis=1) == 0).any():
        raise RuntimeError("non-finite value or all-zero vector")
    norms = np.linalg.norm(arr.astype(np.float64), axis=1)
    if np.abs(norms - 1.0).max() > 1e-5:
        raise RuntimeError(f"vectors are not unit length (norms {norms.min():.6f}..{norms.max():.6f})")
    out.mkdir(parents=True, exist_ok=True)
    npy = out / "desc-vectors.npy"
    np.save(npy, arr, allow_pickle=False)
    npy_sha = hashlib.sha256(npy.read_bytes()).hexdigest()
    meta = {
        "kind": "vespasian-desc-vectors", "model": MODEL, "model_id": MODEL_ID, "ollama_version": version,
        "dim": DIM, "dtype": "float32", "dictionary_sha256": dic.sha256, "npy_sha256": npy_sha, "rows": rows,
    }
    body = (json.dumps(meta, sort_keys=True, ensure_ascii=False) + "\n").encode()
    (out / "desc-vectors.json").write_bytes(body)
    (out / "desc-vectors.sha256").write_text(
        f"{npy_sha}  desc-vectors.npy\n{hashlib.sha256(body).hexdigest()}  desc-vectors.json\n")
    logd = Path(log_dir) if log_dir is not None else ROOT / "runs" / "phase-4-early" / "vectors"
    logd.mkdir(parents=True, exist_ok=True)
    (logd / "build.json").write_text(json.dumps(
        {"ollama_version": version, "model": MODEL, "model_id": MODEL_ID, "dimensions": DIM, "rows": len(rows),
         "seconds": round(secs, 1), "batch": BATCH}, indent=1) + "\n")
    return meta


if __name__ == "__main__":
    try:
        m = build()
    except StopAndAsk as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    print(f"{len(m['rows'])} vectors, model {m['model']} {m['model_id']}, ollama {m['ollama_version']}")
