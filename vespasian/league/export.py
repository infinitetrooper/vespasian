"""One model file: a stored version as a single safetensors file that anyone can play against.

    python -m vespasian.league.export [--model latest|golden|N] [--league DIR | --version-file I<n>.pt] [--out PATH]
                                      [--settings models/<name>.json]
    python -m vespasian.league.export I<n>.pt PATH       the same as --version-file I<n>.pt --out PATH
        writes the file and prints JSON {"file", "version", "bytes", "tensors", "weights_sha256"}; by default the
        league's latest promoted version, to .cache/models/vespasian-I<n>.safetensors (git-ignored, and not in runs/,
        which clean-up wipes). A file that is already there is never overwritten.
    python showdown-live start --model-file PATH          plays it on Showdown; no training folder is needed

The file is written and read here by hand (the project has no safetensors package, and a new one would change the
run's fingerprint), in the published format: 8 bytes, the header's length (little-endian); the JSON header
{"__metadata__": {str: str}, name: {"dtype", "shape", "data_offsets"}}, padded with spaces to a multiple of 8; then
every tensor's bytes, one after the other. __metadata__ holds "format" (FORMAT) and "meta", the stored version's
metadata as JSON (versions.META_FIELDS and the rest, unchanged) and, when the model's settings are known, two more:
"input_profile" (models.profile: its name, its spread odds and set odds files with their sha256, how it plays closed
sheets) and "settings_sha256"; a model with a "look_ahead" block (docs/think-ahead-plan.md 4.1) has that too. An
iteration's file also holds its "name", such as "I8" (names.py). The settings are those of --settings, else the
settings.json of the run folder that the version lies in. A file without the two is V1's, which was made before them, if
it carries V1's own schema stamp (V1_STAMP, all of it and not only its number); any other is refused.

    FORMAT = "vespasian-model/1"; DTYPES; MAX_HEADER
    ModelFileError (a ValueError)              names the file and what is wrong with it
    export_version(version_path, dest, settings=None) -> {"file", "version", "bytes", "tensors", "weights_sha256",
        "input_profile" (its name)}
    load_model_file(path) -> (model, meta)     on the CPU, in eval mode. Nothing in the file is run (no pickle). In
        this order: the metadata against this build (versions.check_meta, VersionMismatch), the odds files it names
        (there, and with their sha256), then the tensors (known
        types, no gap, no overlap, no byte left over), every value finite, weights_sha256 recomputed, and the model
        built from it holding exactly those weights
    default_out(name) -> Path
    run_settings(version_path) -> the settings of the run folder it lies in, or None
    checked_profile(profile) -> a copy with every sha256; ModelFileError names a file that is missing or changed
    profile_of(meta, name) -> the checked input profile of a model's metadata, V1's when it has none
    schema_number(meta) -> the version of the input schema the weights read
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

import torch

from vespasian import models as model_settings
from vespasian.league import guard, model_api, names, versions

FORMAT = "vespasian-model/1"
MODELS = model_api.ROOT / ".cache" / "models"
DTYPES = {"F64": torch.float64, "F32": torch.float32, "F16": torch.float16, "BF16": torch.bfloat16,
          "I64": torch.int64, "I32": torch.int32, "I16": torch.int16, "I8": torch.int8, "U8": torch.uint8,
          "BOOL": torch.bool}
V1_STAMP = "phase4-schema1:83a519130095:wire1"       # the inputs of V1's own files (versions.py's schema_version)
MAX_HEADER = 100_000_000          # the official reader's limit
_NAMES = {t: n for n, t in DTYPES.items()}


class ModelFileError(ValueError):
    """The file is not a model file this build can play: damaged, altered or something else entirely."""


def default_out(name: str) -> Path:
    return MODELS / f"vespasian-{name}.safetensors"


# ------------------------------------------------------------------------------------------- the model's own inputs
def schema_number(meta: dict) -> int | None:
    m = re.match(r"phase4-schema(\d+):", str(meta.get("schema_version")))
    return int(m.group(1)) if m else None


def run_settings(version_path) -> dict | None:
    f = Path(version_path).resolve().parents[1] / "settings.json"      # RUN/iterations/I<n>.pt (ops/launch writes it)
    return model_settings.load(f) if f.is_file() else None


def checked_profile(profile: dict) -> dict:
    out = dict(profile)
    for k in ("buckets", "sets"):
        if out[k] is None:
            continue
        f = model_api.ROOT / out[k]
        if not f.is_file():
            raise ModelFileError(f"{f}: no such file; the inputs of {out['name']} need it (odds.{k})")
        with open(f, "rb") as fh:
            got = hashlib.file_digest(fh, "sha256").hexdigest()
        if out[f"{k}_sha256"] not in (None, got):
            raise ModelFileError(f"{f}: not the file that {out['name']} was made with (odds.{k}): its sha256 is {got}, "
                                 f"not {out[f'{k}_sha256']}")
        out[f"{k}_sha256"] = got
    return out


def _is_sha(x) -> bool:
    return isinstance(x, str) and re.fullmatch(r"[0-9a-f]{64}", x) is not None


def profile_of(meta: dict, name: str) -> dict:
    p = meta.get("input_profile")
    if p is None:
        if meta.get("schema_version") != V1_STAMP:
            raise ModelFileError(f"{name}: no input_profile, and it is not V1 (its inputs are {meta.get('schema_version')}): "
                                 f"export it again with --settings")
        return checked_profile(model_settings.profile(model_settings.load(model_api.ROOT / "models" / "md-v1.json")))
    ok = (isinstance(p, dict) and set(p) == {"name", "buckets", "buckets_sha256", "sets", "sets_sha256", "closed"}
          and all(isinstance(p[k], str) and p[k] for k in ("name", "buckets")) and _is_sha(p["buckets_sha256"])
          and p["closed"] in ("neutral", "believed")
          and ((isinstance(p["sets"], str) and _is_sha(p["sets_sha256"]))
               or (p["sets"] is None and p["sets_sha256"] is None and p["closed"] == "neutral")))
    if not ok:
        raise ModelFileError(f"{name}: input_profile can't be used: {str(p)[:300]}")
    if not _is_sha(meta.get("settings_sha256")):
        raise ModelFileError(f"{name}: an input_profile without the settings_sha256 it came with")
    try:
        return checked_profile(p)
    except ModelFileError as e:
        raise ModelFileError(f"{name}: {e}") from None


# ------------------------------------------------------------------------------------------------------- writing
def _bytes_of(t: torch.Tensor) -> bytes:
    t = t.detach().cpu().contiguous()
    return (t.view(torch.int16) if t.dtype == torch.bfloat16 else t).numpy().tobytes()


def _write(path: Path, weights: dict, meta: dict) -> None:
    """Flushed to disk under `path`. Tensors go in the official writer's order (larger types first, then by name),
    so each one starts at a multiple of its type's size."""
    header = {"__metadata__": {"format": FORMAT, "meta": json.dumps(meta, sort_keys=True, allow_nan=False)}}
    names, at = sorted(weights, key=lambda k: (-weights[k].element_size(), k)), 0
    for k in names:
        t = weights[k]
        end = at + t.numel() * t.element_size()
        header[k] = {"dtype": _NAMES[t.dtype], "shape": list(t.shape), "data_offsets": [at, end]}
        at = end
    head = json.dumps(header, separators=(",", ":")).encode()
    head += b" " * (-len(head) % 8)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<Q", len(head)) + head)
        for k in names:
            fh.write(_bytes_of(weights[k]))
        fh.flush()
        os.fsync(fh.fileno())


def export_version(version_path, dest, settings: dict | None = None) -> dict:
    """The stored version as a model file at `dest`: read back and compared before it gets its name."""
    version_path, dest = Path(version_path), Path(dest)
    if dest.exists():
        raise ModelFileError(f"{dest} is already there and was left as it is: move it away or choose another --out")
    model, meta = versions.load_version(version_path)
    weights = model.state_dict()
    _check_sha(weights, meta, version_path.name)
    settings = settings if settings is not None else run_settings(version_path)
    if settings is not None:
        if schema_number(meta) != settings["inputs"]["schema_version"]:
            raise ModelFileError(f"{version_path.name}: its inputs are {meta['schema_version']}, but the settings of "
                                 f"{settings['name']} say schema version {settings['inputs']['schema_version']}")
        meta = {**meta, "input_profile": checked_profile(model_settings.profile(settings)),
                "settings_sha256": model_settings.settings_sha256(settings)}
        if "look_ahead" in settings:
            meta["look_ahead"] = settings["look_ahead"]
    name = names.of_file(version_path)
    if name and name.startswith(names.ITERATIONS.letter):
        meta = {**meta, "name": name}
    profile = profile_of(meta, version_path.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.name}.tmp{os.getpid()}")
    try:
        _write(tmp, weights, meta)
        if load_model_file(tmp)[1] != meta:
            raise ModelFileError(f"{dest.name}: the written file's metadata is not the stored version's")
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return {"file": str(dest), "version": meta["version"], "bytes": dest.stat().st_size, "tensors": len(weights),
            "weights_sha256": meta["weights_sha256"], "input_profile": profile["name"]}


# ------------------------------------------------------------------------------------------------------- reading
def _check_sha(weights: dict, meta: dict, name: str) -> None:
    got = model_api.weights_sha256(weights)
    if got != meta.get("weights_sha256"):
        raise ModelFileError(f"{name}: the weights are not the ones it was made with: weights_sha256 is {got}, the "
                             f"metadata says {meta.get('weights_sha256')}")


def _once(pairs) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("a name appears twice")
    return out


def _read_header(fh, size: int, name: str) -> dict:
    first = fh.read(8)
    if first[:4] == b"PK\x03\x04":
        raise ModelFileError(f"{name}: this is a PyTorch file, not a model file; `python -m vespasian.league.export "
                             f"--version-file {name}` makes one from a stored version")
    if len(first) < 8:
        raise ModelFileError(f"{name}: the file is empty or cut off ({size} bytes)")
    n = struct.unpack("<Q", first)[0]
    if n > min(MAX_HEADER, size - 8):
        raise ModelFileError(f"{name}: cut off or not a model file: its header should be {n} bytes, the file "
                             f"has {size}")
    try:
        header = json.loads(fh.read(n).decode("utf-8"), object_pairs_hook=_once)
    except (ValueError, RecursionError) as e:
        raise ModelFileError(f"{name}: the header can't be read ({type(e).__name__}: {str(e)[:200]})") from None
    if not isinstance(header, dict):
        raise ModelFileError(f"{name}: the header is not a JSON object")
    return header


def _read_meta(header: dict, name: str) -> dict:
    md = header.get("__metadata__")
    fmt = md.get("format") if isinstance(md, dict) else None
    if fmt != FORMAT:
        raise ModelFileError(f"{name}: format is {fmt!r}, this build reads {FORMAT!r}")
    try:
        meta = json.loads(md["meta"])
    except (KeyError, TypeError, ValueError, RecursionError) as e:
        raise ModelFileError(f"{name}: the version's metadata can't be read ({type(e).__name__})") from None
    if not isinstance(meta, dict):
        raise ModelFileError(f"{name}: the version's metadata is not a JSON object")
    return meta


def _count(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def _layout(header: dict, data_size: int, name: str) -> list:
    """[(tensor name, dtype, shape, bytes)] in file order; every byte of the data belongs to exactly one tensor."""
    rows = []
    for k, d in header.items():
        if k == "__metadata__":
            continue
        ok = (isinstance(d, dict) and set(d) == {"dtype", "shape", "data_offsets"}
              and isinstance(d["dtype"], str) and d["dtype"] in DTYPES
              and isinstance(d["shape"], list) and all(map(_count, d["shape"]))
              and math.prod(max(x, 1) for x in d["shape"]) < 1 << 48        # an empty tensor may still claim any size
              and isinstance(d["data_offsets"], list) and len(d["data_offsets"]) == 2
              and all(map(_count, d["data_offsets"])))
        if not ok:
            raise ModelFileError(f"{name}: tensor {k!r} is not described correctly: {str(d)[:200]}")
        a, b = d["data_offsets"]
        if b - a != math.prod(d["shape"]) * DTYPES[d["dtype"]].itemsize:
            raise ModelFileError(f"{name}: tensor {k!r} has {b - a} bytes, not what its type and shape need")
        rows.append((a, b, k, DTYPES[d["dtype"]], d["shape"]))
    rows.sort(key=lambda r: r[:3])
    end = 0
    for a, b, k, _, _ in rows:
        if a != end:
            raise ModelFileError(f"{name}: tensor {k!r} starts at byte {a}, not at {end}: a gap or an overlap")
        end = b
    if end != data_size:
        raise ModelFileError(f"{name}: the tensors need {end} bytes, the file has {data_size}: cut off or added to")
    return [(k, dtype, shape, b - a) for a, b, k, dtype, shape in rows]


def _read_tensors(fh, rows: list, name: str) -> dict:
    out = {}
    for k, dtype, shape, size in rows:
        buf = bytearray(fh.read(size))
        if len(buf) != size:
            raise ModelFileError(f"{name}: the file is cut off inside tensor {k!r}")
        out[k] = (torch.frombuffer(buf, dtype=dtype) if size else torch.empty(0, dtype=dtype)).reshape(shape)
    return out


def _check_size(config, weights: dict, name: str) -> None:
    """The metadata is not trusted: a small file may not ask for a huge model. Every layer has more than one tensor
    and more than width x width numbers."""
    try:
        arch = model_api.arch_of(config)
    except (TypeError, ValueError) as e:
        raise ModelFileError(f"{name}: model_config can't be used ({str(e)[:300]})") from None
    if arch["layers"] > len(weights) or arch["layers"] * arch["width"] ** 2 > sum(t.numel() for t in weights.values()):
        raise ModelFileError(f"{name}: model_config describes a far larger model than the file holds ({arch})")


def load_model_file(path):
    path = Path(path)
    name = path.name
    with open(path, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        header = _read_header(fh, size, name)
        meta = _read_meta(header, name)
        versions.check_meta(meta, name)                # before any weight is read
        profile_of(meta, name)
        weights = _read_tensors(fh, _layout(header, size - fh.tell(), name), name)
    try:
        guard.assert_finite(weights, "weights")
    except guard.NonFinite as e:
        raise ModelFileError(f"{name}: {str(e).split(';')[0]}") from None
    _check_sha(weights, meta, name)
    _check_size(meta["model_config"], weights, name)
    try:
        model = model_api.build(meta["model_config"], seed=0)
        model.load_state_dict(weights)
    except (ValueError, TypeError, RuntimeError, MemoryError) as e:
        raise ModelFileError(f"{name}: the weights don't fit the model its model_config describes "
                             f"({str(e)[:300]})") from None
    _check_sha(model.state_dict(), meta, name)          # loading converted nothing (a type, for example)
    versions.mark(model, meta)                          # a V1 file plays open sheets only
    model.eval()
    return model, meta


def main(argv=None) -> int:
    from vespasian.league import sources

    ap = argparse.ArgumentParser(prog="python -m vespasian.league.export", description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*", metavar="I<n>.pt PATH", help="the same as --version-file I<n>.pt --out PATH")
    ap.add_argument("--model", default="latest", help="latest (default: the latest promoted version), golden or a "
                                                      "stored one: I8, V8 or 8")
    where = ap.add_mutually_exclusive_group()
    where.add_argument("--league", default=None, help="the training run's folder (default runs/final)")
    where.add_argument("--version-file", default=None, help="a stored version (I<n>.pt) to export, instead of --model")
    ap.add_argument("--out", default=None, help="the file to write (default .cache/models/vespasian-I<n>.safetensors)")
    ap.add_argument("--settings", default=None, help="the model's settings, models/<name>.json (default: the "
                                                     "settings.json of the version's run folder)")
    a = ap.parse_args(argv)
    if a.files:
        if len(a.files) != 2 or a.version_file or a.league or a.out or a.model != "latest":
            ap.error("give I<n>.pt and PATH alone, or use the options")
        a.version_file, a.out = a.files
    try:
        settings = model_settings.load(a.settings) if a.settings else None
        src = a.version_file or sources.load(a.model, a.league)[1]["file"]
        if src is None:
            raise ModelFileError(f"{a.model} is not a stored version: there is no file to export")
        out = export_version(src, a.out or default_out(names.of_meta({**versions.read_meta(src), "file": src})), settings)
    except (ValueError, OSError) as e:          # ModelSourceError, VersionMismatch and NonFinite are ValueErrors
        print(f"not exported: {e}", file=sys.stderr)
        return 1
    print(json.dumps(out, indent=1))
    return 0


__all__ = ["FORMAT", "DTYPES", "MAX_HEADER", "ModelFileError", "export_version", "load_model_file", "default_out",
           "run_settings", "checked_profile", "profile_of", "schema_number"]


if __name__ == "__main__":
    sys.exit(main())
