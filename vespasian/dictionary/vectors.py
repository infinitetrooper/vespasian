"""The saved description-vector table (4.23). Reads two files and nothing else.

    load(data_dir=None) -> (array, meta)

array: read-only float32 (R, 1024); row i is meta["rows"][i] = {category, key, n, text}.
meta: model, model_id, ollama_version, dim, dtype, dictionary_sha256, npy_sha256, rows.
The checksums of both files and the link to the current dictionary are checked on every load.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import numpy as np

from . import DATA_DIR, DictionaryError, read_checked


class VectorError(ValueError):
    pass


def load(data_dir: Path | str | None = None) -> tuple[np.ndarray, dict]:
    d = Path(data_dir) if data_dir is not None else DATA_DIR
    sums = {}
    try:
        for line in (d / "desc-vectors.sha256").read_text().splitlines():
            h, _, name = line.partition("  ")
            sums[name] = h
    except FileNotFoundError as e:
        raise VectorError("desc-vectors.sha256 missing") from e
    blobs = {}
    for name in ("desc-vectors.npy", "desc-vectors.json"):
        blobs[name] = (d / name).read_bytes()
        if hashlib.sha256(blobs[name]).hexdigest() != sums.get(name):
            raise VectorError(f"{name}: checksum does not match")
    meta = json.loads(blobs["desc-vectors.json"])
    try:
        dic_body = read_checked(d, "dictionary.json")
    except DictionaryError as e:
        raise VectorError(str(e)) from e
    if meta["dictionary_sha256"] != hashlib.sha256(dic_body).hexdigest():
        raise VectorError("the vectors were built from a different dictionary")
    if meta["npy_sha256"] != sums["desc-vectors.npy"]:
        raise VectorError("npy_sha256 in the metadata does not match")
    arr = np.load(io.BytesIO(blobs["desc-vectors.npy"]), allow_pickle=False)
    if arr.dtype != np.float32 or arr.shape != (len(meta["rows"]), meta["dim"]):
        raise VectorError(f"unexpected table {arr.dtype} {arr.shape}")
    arr.setflags(write=False)
    return arr, meta
