"""Where the bot's model comes from (docs/verification/phase-8.md, "Built ahead: the stand-in model source").

STAND-IN until Phase 6's version store is merged. Phase 6 (wip/phase-6, built at the same time) stores each promoted
version as one torch file <league>/versions/V<n>.pt = {"format": "vespasian-version/1", "meta": {...},
"weights": state_dict}. This module reads exactly that format, holding Phase 5 weights (meta.model_config =
{"kind": "full5", "width", "layers"}). The integration step re-points latest / version / golden to Phase 6's
vespasian/league/versions.py load_version (which also checks the schema, dictionary and description checksums) and
its golden fixture, and sets SOURCE = "league". A formal `verify phase-8` call refuses to run while SOURCE is
"standin".

    SOURCE = "standin"; VERSION_FORMAT = "vespasian-version/1"; KIND = "full5"
    DEFAULT_LEAGUE                         <project>/runs/league (the `play` command's default league folder)
    save_standin(path, model, *, version, training_step) -> meta
        writes one file in Phase 6's format (tests and development runs only); meta = {"version", "training_step",
        "showdown_commit", "model_config": {"kind": "full5", "width", "layers"}, "dictionary_sha256", "saved_at"}
    latest(league_dir) -> (model, meta)    the highest V<n>.pt of <league_dir>/versions; ModelSourceError when none
    version(league_dir, n) -> (model, meta)    V<n>.pt; ModelSourceError naming the file when it is missing
    v0(seed) -> (model, meta)              fresh random Phase 5 weights from the seed (meta["version"] == 0); the
                                           standard size (vespasian.model5.net.DEFAULT_ARCH)
    golden() -> (model, meta)              Phase 6's golden fixture: the stand-in refuses (ModelSourceError naming
                                           Phase 6) until the integration step
    load(spec, league_dir=None, seed=0)    spec "latest" | "v0" | "golden" | a version number (the `--model` flag)
    Every model comes back on the CPU, in eval mode, with requires_grad off. A file of another format, another model
    kind or another Showdown commit is refused with ModelSourceError naming the file and the field.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import torch

from vespasian.config import FROZEN

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "standin"
VERSION_FORMAT = "vespasian-version/1"
KIND = "full5"
DEFAULT_LEAGUE = ROOT / "runs" / "league"
_DICT_SHA = ROOT / "data" / "dictionary.json.sha256"
_VFILE = re.compile(r"^V(\d+)\.pt$")


class ModelSourceError(ValueError):
    """A model could not be loaded: missing, of another format or kind, or not available from this source."""


def _dictionary_sha() -> str | None:
    try:
        return _DICT_SHA.read_text().split()[0]
    except (OSError, IndexError):
        return None


def _ready(model):
    model = model.to("cpu").eval()
    for p in model.parameters():
        p.requires_grad_(False)
    return model


def save_standin(path, model, *, version: int, training_step: int) -> dict:
    path = Path(path)
    meta = {"version": int(version), "training_step": int(training_step),
            "showdown_commit": FROZEN["showdown_commit"],
            "model_config": {"kind": KIND, "width": int(model.width), "layers": int(model.layers)},
            "dictionary_sha256": _dictionary_sha(), "saved_at": time.time(), "source": "phase-8 stand-in"}
    weights = {k: t.detach().to("cpu", copy=True).contiguous() for k, t in model.state_dict().items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    torch.save({"format": VERSION_FORMAT, "meta": meta, "weights": weights}, tmp)
    tmp.replace(path)
    return meta


def _load_file(path: Path):
    from vespasian.model5.net import make_model5

    if not path.is_file():
        raise ModelSourceError(f"{path.name}: no such version file ({path})")
    try:
        raw = torch.load(path, map_location="cpu", weights_only=False)
    except Exception as e:  # noqa: BLE001 - any unreadable file is refused the same way
        raise ModelSourceError(f"{path.name}: not a readable version file ({type(e).__name__}: {e})") from None
    if not isinstance(raw, dict):
        raise ModelSourceError(f"{path.name}: field format: not a version file (a {type(raw).__name__})")
    if raw.get("format") != VERSION_FORMAT:
        raise ModelSourceError(f"{path.name}: field format is {raw.get('format')!r}, expected {VERSION_FORMAT!r}")
    meta = raw.get("meta")
    if not isinstance(meta, dict):
        raise ModelSourceError(f"{path.name}: field meta is missing")
    cfg = meta.get("model_config")
    kind = cfg.get("kind") if isinstance(cfg, dict) else None
    if kind != KIND:
        raise ModelSourceError(f"{path.name}: field model_config.kind is {kind!r}, expected {KIND!r} (Phase 5's model)")
    if meta.get("showdown_commit") != FROZEN["showdown_commit"]:
        raise ModelSourceError(f"{path.name}: field showdown_commit is {meta.get('showdown_commit')!r}, expected "
                               f"{FROZEN['showdown_commit']!r}")
    for f in ("width", "layers"):
        if not isinstance(cfg.get(f), int):
            raise ModelSourceError(f"{path.name}: field model_config.{f} is {cfg.get(f)!r}")
    if not isinstance(meta.get("version"), int):
        raise ModelSourceError(f"{path.name}: field version is {meta.get('version')!r}")
    model = make_model5(0, {"width": cfg["width"], "layers": cfg["layers"]}, any_size=True)
    try:
        model.load_state_dict(raw.get("weights") or {}, strict=True)
    except RuntimeError as e:
        raise ModelSourceError(f"{path.name}: field weights does not fit the model: {str(e)[:300]}") from None
    return _ready(model), dict(meta, file=str(path), source=SOURCE)


def _versions(league_dir) -> dict[int, Path]:
    d = Path(league_dir) / "versions"
    if not d.is_dir():
        return {}
    return {int(m.group(1)): p for p in d.iterdir() if (m := _VFILE.match(p.name))}


def latest(league_dir=None):
    league_dir = Path(league_dir) if league_dir is not None else DEFAULT_LEAGUE
    vs = _versions(league_dir)
    if not vs:
        raise ModelSourceError(f"no promoted version in {Path(league_dir) / 'versions'} (no V<n>.pt file)")
    return _load_file(vs[max(vs)])


def version(league_dir, n: int):
    league_dir = Path(league_dir) if league_dir is not None else DEFAULT_LEAGUE
    return _load_file(Path(league_dir) / "versions" / f"V{int(n)}.pt")


def v0(seed: int = 0):
    from vespasian.model5.net import DEFAULT_ARCH, make_model5

    model = make_model5(int(seed))
    meta = {"version": 0, "training_step": 0, "showdown_commit": FROZEN["showdown_commit"],
            "model_config": {"kind": KIND, **DEFAULT_ARCH}, "seed": int(seed), "source": SOURCE,
            "note": "V0: random weights from the seed"}
    return _ready(model), meta


def golden():
    raise ModelSourceError("the golden fixture is Phase 6's (vespasian/league/golden); the stand-in model source has "
                           "none. It becomes available when Phase 6's version store is joined (SOURCE = 'league')")


def load(spec="latest", league_dir=None, seed: int = 0):
    """The `--model` flag: "latest" (default), "v0", "golden" or a version number."""
    s = str(spec).strip().lower()
    if s == "latest":
        return latest(league_dir)
    if s == "v0" or s == "0":
        return v0(seed)
    if s == "golden":
        return golden()
    if s.lstrip("v").isdigit():
        return version(league_dir, int(s.lstrip("v")))
    raise ModelSourceError(f"unknown model {spec!r} (latest, v0, golden or a version number)")


__all__ = ["SOURCE", "VERSION_FORMAT", "KIND", "DEFAULT_LEAGUE", "ModelSourceError", "save_standin", "latest",
           "version", "v0", "golden", "load"]
