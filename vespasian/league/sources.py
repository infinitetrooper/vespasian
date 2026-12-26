"""Where a player's model comes from: Phase 6's version store (docs/verification/phase-8.md, "Integration step 3").

It loads every stored version, for the Showdown bot (showdown-live) and vespasian/league/export.py, through Phase 6's own
loader, vespasian/league/versions.py load_version, which refuses a file of another format, model kind, input schema,
dictionary, description table or Showdown commit before any weight is used.

    SOURCE = "league"; STORE (a plain-English name of the store); VERSION_FORMAT = versions.FORMAT; KIND = "full5"
    DEFAULT_LEAGUE                         <project>/runs/final (the final run's folder, plan "Rules for every
                                           phase"; a Phase 7 run keeps its league in its run folder: pass --league)
    latest(league_dir) -> (model, meta)    the latest promoted version. A league folder holding league.json: its
                                           "best" (the loop's newest promoted version; a V<n>.pt written by a
                                           promotion whose check never committed is not played). A folder of version
                                           files only: the highest V<n>.pt. ModelSourceError when there is none
    newest(league_dir) -> its file, not loaded (the bot asks between games whether it changed)
    version(league_dir, n) -> (model, meta)    V<n>.pt; ModelSourceError naming the file when it is missing
    v0(seed) -> (model, meta)              fresh random Phase 5 weights from the seed (meta["version"] == 0), the
                                           standard size (model_api.standard_config()), built by model_api.build
    golden() -> (model, meta)              Phase 6's golden fixture (vespasian/league/golden.py GOLDEN)
    load(spec, league_dir=None, seed=0)    spec "latest" | "v0" | "golden" | a version number (the `--model` flag)
    from_file(path) -> (model, meta)       one model file (`--model-file`; vespasian/league/export.py), which needs no
                                           league folder; meta["source"] is "file"
    model.input_profile (and meta["input_profile"]): which spread odds and set odds the model reads and how it plays
        closed sheets (vespasian.models.profile), its files checked: from the model file, or from the settings.json of the
        run folder; md-v1's for V1's versions, which have neither. None when it cannot be known (a version of a newer
        input schema outside a run folder: development only): the bot then plays with V1's odds, as it always did
    Every model comes back on the CPU, in eval mode, with requires_grad off; meta is the stored meta plus "file" and
    "source" ("league"). Anything the store refuses comes back as ModelSourceError naming the file and the field.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = "league"
STORE = "Phase 6's version store (vespasian/league/versions.py load_version)"
VERSION_FORMAT = "vespasian-version/1"
KIND = "full5"
DEFAULT_LEAGUE = ROOT / "runs" / "final"
_VFILE = re.compile(r"^V(\d+)\.pt$")


class ModelSourceError(ValueError):
    """A model could not be loaded: missing, refused by the version store, or not available from this source."""


def _ready(model, profile: dict):
    model = model.to("cpu").eval()
    model.input_profile = profile             # the brain hands it to the bot client
    for p in model.parameters():
        p.requires_grad_(False)
    return model


def _profile(path, meta: dict) -> dict | None:
    from vespasian import models
    from vespasian.league import export

    settings = export.run_settings(path) if path is not None else None
    if settings is not None:
        return export.checked_profile(models.profile(settings))
    return export.profile_of(meta, "V1") if meta.get("schema_version") == export.V1_STAMP else None


def _load_file(path) -> tuple:
    from vespasian.league import versions

    path = Path(path)
    if not path.is_file():
        raise ModelSourceError(f"{path.name}: no such version file ({path})")
    try:
        model, meta = versions.load_version(path)
    except versions.VersionMismatch as e:          # names the file and the field
        raise ModelSourceError(str(e)) from None
    except Exception as e:  # noqa: BLE001 - an unreadable or ill-formed file is refused the same way, named
        raise ModelSourceError(f"{path.name}: not a loadable version file ({type(e).__name__}: {str(e)[:300]})") \
            from None
    try:
        profile = _profile(path, meta)
    except ValueError as e:                        # the run's settings or an odds file: names it
        raise ModelSourceError(f"{path.name}: {e}") from None
    return _ready(model, profile), dict(meta, file=str(path), source=SOURCE, input_profile=profile)


def _versions(league_dir) -> dict[int, Path]:
    d = Path(league_dir) / "versions"
    if not d.is_dir():
        return {}
    return {int(m.group(1)): p for p in d.iterdir() if (m := _VFILE.match(p.name))}


def _dir(league_dir) -> Path:
    return Path(league_dir) if league_dir is not None else DEFAULT_LEAGUE


def newest(league_dir=None) -> Path:
    d = _dir(league_dir)
    lj = d / "league.json"
    if lj.is_file():
        try:
            best = json.loads(lj.read_text())["best"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise ModelSourceError(f"{lj}: no readable 'best' ({type(e).__name__}: {e})") from None
        if isinstance(best, bool) or not isinstance(best, int):
            raise ModelSourceError(f"{lj}: field best is {best!r}, not a version number")
        return d / "versions" / f"V{best}.pt"
    vs = _versions(d)
    if not vs:
        raise ModelSourceError(f"no promoted version in {d / 'versions'} (no league.json and no V<n>.pt file)")
    return vs[max(vs)]


def latest(league_dir=None):
    return _load_file(newest(league_dir))


def version(league_dir, n: int):
    return _load_file(_dir(league_dir) / "versions" / f"V{int(n)}.pt")


def v0(seed: int = 0):
    from vespasian.config import FROZEN
    from vespasian.league import model_api

    cfg = model_api.standard_config()
    model = model_api.build(cfg, seed=int(seed))
    meta = {"version": 0, "training_step": 0, "showdown_commit": FROZEN["showdown_commit"], "model_config": cfg,
            **model_api.schema_stamp(), "seed": int(seed), "source": SOURCE, "file": None,
            "note": "V0: random weights from the seed"}
    meta["input_profile"] = _profile(None, meta)
    return _ready(model, meta["input_profile"]), meta


def golden():
    from vespasian.league import golden as golden_mod

    return _load_file(golden_mod.GOLDEN)


def from_file(path):
    """The `--model-file` flag: a model file written by vespasian/league/export.py, checked before it is used."""
    from vespasian.league import export, versions

    path = Path(path)
    if not path.is_file():
        raise ModelSourceError(f"{path.name}: no such model file ({path})")
    try:
        model, meta = export.load_model_file(path)
        profile = export.profile_of(meta, path.name)
    except (export.ModelFileError, versions.VersionMismatch, OSError) as e:      # each names the file
        raise ModelSourceError(str(e)) from None
    return _ready(model, profile), dict(meta, file=str(path), source="file", input_profile=profile)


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


__all__ = ["SOURCE", "STORE", "VERSION_FORMAT", "KIND", "DEFAULT_LEAGUE", "ModelSourceError", "latest", "newest", "version",
           "v0", "golden", "load", "from_file"]
