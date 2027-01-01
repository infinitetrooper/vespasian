"""The final run's configuration file and the launch command (Phase 9: 9.10, 9.11; plan, "Final run configuration").

config/final-run-config.json is a wrapper around one run configuration (ops/runcfg.py):
    {"format": FORMAT, "final": bool, "unconfirmed": {key: why}, "sources": {key: where the value comes from},
     "config": the run configuration (run-config.json of runs/final/)}
While any value is not fixed yet (the run seed, drawn at 9.10; K from 5.11; the PPO set that passed 5.5 and 5.10; the
encoder build after the last bug-hunt fix), the file is a draft: "final": false and those keys in "unconfirmed", with
null (or the current candidate) in the configuration. config/final-run-config.hash.json holds
{"config_hash": runcfg.config_hash(config) or null while run_seed is null, "final", "locks"}.

    python -m vespasian.ops.launch --dry-run [--config PATH] [--run-dir DIR]
        load_final (refuses a draft, a hash that does not match, a configuration the run would refuse), refuse a
        project folder that cannot be pinned (ops/pin.py: uncommitted changes, a missing build), print what would start, exit 0; nothing is started or written. 2 = refused.
    python -m vespasian.ops.launch [--config PATH] [--run-dir runs/final]
        the same checks; RUN_DIR must not exist yet (a stopped final run is resumed with the supervisor command
        itself); writes RUN_DIR/run-config.json, copies the present commit's code to RUN_DIR/code and starts
        `python -m vespasian.ops.supervisor RUN_DIR` from that copy: the project folder may change from then on.
    python -m vespasian.ops.launch --finalize --k N [--seed S]
        fills the unconfirmed values (a fresh run seed unless given; K), stamps the live build hashes, marks it final
        and writes the hash file. PPO values are confirmed by editing the file before (finalize refuses while "ppo" is
        still listed unless --ppo-confirmed is given).

A model with a settings file (models/<name>.json, vespasian/models) is started the same way, with its own files:
    python -m vespasian.ops.launch --model models/md-v2.json --finalize --k N [--seed S]
        renders the settings (refused while a file they name is missing or does not match its sha256) and writes
        config/<name>-run-config.json and its hash file
    python -m vespasian.ops.launch --model models/md-v2.json [--dry-run] [--run-dir runs/<name>]
        the checks above, and the settings must still render exactly that configuration (nothing changed since
        --finalize); RUN_DIR also gets the settings as settings.json
"""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORMAT = "vespasian-final-run-config/1"
DEFAULT = ROOT / "config" / "final-run-config.json"


class Refused(RuntimeError):
    pass


def hash_path(path) -> Path:
    p = Path(path)
    return p.with_name(p.name.replace(".json", ".hash.json"))


def draft(cfg: dict, *, unconfirmed: dict, sources: dict | None = None) -> dict:
    return {"format": FORMAT, "final": False, "unconfirmed": dict(unconfirmed), "sources": dict(sources or {}),
            "config": copy.deepcopy(cfg)}


def wrapper_hash(w: dict, root=ROOT) -> str | None:
    from vespasian.ops import runcfg

    cfg = w["config"]
    if cfg.get("run_seed") is None:
        return None
    return runcfg.config_hash(cfg, root)


def write_final(path, w: dict, root=ROOT) -> Path:
    from vespasian.ops import runcfg

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(w, indent=1, sort_keys=True) + "\n")
    h = {"config_hash": wrapper_hash(w, root), "final": bool(w["final"]), "locks": runcfg.lock_hashes(root),
         "note": "sha256 of the canonical JSON of {config, locks} (ops/runcfg.config_hash); null while the run seed "
                 "is not drawn"}
    hash_path(p).write_text(json.dumps(h, indent=1, sort_keys=True) + "\n")
    return p


def _settings(cfg: dict, root) -> None:
    """What the run command itself refuses (ops/run.py): Phase 5's trainer and formal profile, the model size, the
    live builds, caching off with no cache code loaded."""
    from vespasian.ops import audit, run

    try:
        run.check_early_ending(cfg, 0)
        run.check_settings(cfg, root)
        audit.assert_no_cache(cfg, root)
    except Exception as e:  # noqa: BLE001  every refusal of the run's own checks is a refusal here
        raise Refused(f"the run would refuse this configuration: {e}") from None


def load_final(path=DEFAULT, root=ROOT) -> tuple:
    from vespasian.ops import runcfg

    p = Path(path)
    try:
        w = json.loads(p.read_text())
    except (OSError, ValueError) as e:
        raise Refused(f"{p}: unreadable ({e})") from None
    if w.get("format") != FORMAT:
        raise Refused(f"{p}: not a final run configuration (format {w.get('format')!r})")
    if not w.get("final") or w.get("unconfirmed"):
        raise Refused(f"{p} is a draft: not fixed yet: {sorted((w.get('unconfirmed') or {}))}")
    cfg = w["config"]
    try:
        runcfg.validate(cfg)
    except runcfg.ConfigError as e:
        raise Refused(f"{p}: {e}") from None
    if cfg.get("dev") is not False:
        raise Refused("the final run's configuration must be a real one (dev false)")
    if cfg.get("k_updates") is None:
        raise Refused("k_updates is null: K is fixed by 5.11")
    try:
        h = json.loads(hash_path(p).read_text())
    except (OSError, ValueError) as e:
        raise Refused(f"{hash_path(p)}: unreadable ({e})") from None
    now = runcfg.config_hash(cfg, root)
    if h.get("config_hash") != now or not h.get("final"):
        raise Refused(f"the hash file says {h.get('config_hash')} (final {h.get('final')}), the configuration and lock "
                      f"files now hash to {now}: changed after it was fixed")
    _settings(cfg, root)
    return cfg, w


def finalize(path=DEFAULT, root=ROOT, *, run_seed: int | None, k_updates: int, ppo_confirmed: bool = True,
             stamp_builds: bool = False) -> dict:
    from vespasian.calc import seeds as seedlib
    from vespasian.ops import runcfg

    if isinstance(k_updates, bool) or not isinstance(k_updates, int) or k_updates < 1:
        raise ValueError(f"K must be a positive integer (5.11), got {k_updates!r}")
    p = Path(path)
    w = json.loads(p.read_text())
    if "ppo" in (w.get("unconfirmed") or {}) and not ppo_confirmed:
        raise Refused("the PPO values are not confirmed (the set that passed 5.5 and 5.10)")
    cfg = w["config"]
    cfg["run_seed"] = int(seedlib.fresh_run_seed() if run_seed is None else run_seed)
    cfg["k_updates"] = int(k_updates)
    if stamp_builds:
        cfg.update(runcfg.live_builds(Path(root).resolve()))
    runcfg.validate(cfg)
    w["final"] = True
    w["unconfirmed"] = {}
    write_final(p, w, root)
    return w


def places(model, config, run_dir, root=ROOT) -> tuple[Path, Path]:
    """Where the run configuration and the run go: V1's own files without a model, config/<name>-run-config.json and
    runs/<name> with one."""
    if model is None:
        cfg, rd = DEFAULT, Path(root) / "runs" / "final"
    else:
        from vespasian import models

        name = models.load(model)["name"]
        cfg, rd = Path(root) / "config" / f"{name}-run-config.json", Path(root) / "runs" / name
    return Path(config or cfg), Path(run_dir or rd)


def finalize_model(model, path, root=ROOT, *, run_seed: int | None, k_updates: int) -> dict:
    """Render a model's settings into a final run configuration at `path`."""
    from vespasian import models
    from vespasian.calc import seeds as seedlib

    if k_updates < 1:
        raise ValueError(f"K must be a positive integer, got {k_updates!r}")
    s = models.load(model)
    cfg = models.render(s, run_seed=seedlib.fresh_run_seed() if run_seed is None else run_seed, k_updates=k_updates,
                        root=root)
    w = draft(cfg, unconfirmed={}, sources={"settings": f"{s['name']}, sha256 {models.settings_sha256(s)}"})
    w["final"] = True
    write_final(path, w, root)
    return w


def check_model(model, cfg: dict, root=ROOT) -> dict:
    """The model's settings, refused unless they still render exactly the configuration that was made final."""
    from vespasian import models
    from vespasian.ops import runcfg

    try:
        s = models.load(model)
        now = models.render(s, run_seed=cfg["run_seed"], k_updates=cfg["k_updates"], root=root)
    except models.SettingsError as e:
        raise Refused(str(e)) from None
    a, b = dict(runcfg._leaves(cfg)), dict(runcfg._leaves(now))
    changed = [".".join(k) for k in sorted({*a, *b}) if k not in a or k not in b or a[k] != b[k]]
    if changed:
        raise Refused(f"{model} no longer gives the configuration that was made final; different: "
                      f"{', '.join(changed)}. Run --finalize again")
    return s


def published_line(cfg: dict, root=ROOT) -> str | None:
    """Whether the published model that every self-test also plays is there; None for a run without one. Not a refusal: the
    match is for the record only, and a run without the file trains the same."""
    s = cfg.get("settings") or {}
    blocks = [b for b in (s.get("gate_benchmark"), *s.get("gate_benchmark_also", [])) if b is not None]
    return "\n".join(_published_line(b, root, s.get("record_every", 1)) for b in blocks) or None


def _published_line(block: dict, root, every: int) -> str:
    from vespasian.league import benchmark

    when = "every self-test" if every == 1 else f"one self-test in {every}"
    try:
        path = benchmark.published(block, root)[0]
    except Exception as e:  # noqa: BLE001
        return f"WARNING: {when} will skip its games against {block['opponent']}: {e}"
    return f"{when} also plays {2 * block['pairs']} games against {block['opponent']}, for the record only: {path}"


def _start(run_dir: Path, cfg: dict, settings: dict | None = None) -> int:
    from vespasian.ops import pin, runcfg

    run_dir = Path(run_dir).resolve()
    run_dir.mkdir(parents=True)
    code = run_dir / pin.CODE
    try:
        runcfg.write(run_dir / "run-config.json", cfg)
        if settings is not None:
            from vespasian import models

            (run_dir / "settings.json").write_text(models.dumps(settings))
        rec = pin.create(ROOT, run_dir)
        pin.check(run_dir, code, runcfg.config_hash(cfg, ROOT))
    except BaseException as e:
        shutil.rmtree(run_dir)                      # made above; nothing has run in it
        if not isinstance(e, pin.PinError):
            raise
        print(f"refused: {e}", file=sys.stderr)
        return 2
    p = subprocess.Popen(pin.command(code, "vespasian.ops.supervisor", [run_dir]), cwd=code,
                         env=pin.environment(code), start_new_session=True,
                         stdout=open(run_dir / "supervisor.stdout.log", "w"),
                         stderr=open(run_dir / "supervisor.stderr.log", "w"))
    print(f"started the final run: supervisor pid {p.pid}, {run_dir}, pinned to commit {rec['commit'][:12]}")
    return 0


def main(argv=None) -> int:
    import argparse

    from vespasian.ops import pin

    ap = argparse.ArgumentParser(prog="python -m vespasian.ops.launch", description="start the final run")
    ap.add_argument("--model", metavar="SETTINGS", help="start the model of this settings file (models/<name>.json)")
    ap.add_argument("--config", help="the run configuration (default: config/final-run-config.json, or with --model "
                                     "config/<name>-run-config.json)")
    ap.add_argument("--run-dir", help="default: runs/final, or with --model runs/<name>")
    ap.add_argument("--dry-run", action="store_true", help="validate the configuration and exit without training")
    ap.add_argument("--finalize", action="store_true")
    ap.add_argument("--k", type=int)
    ap.add_argument("--seed", type=int)
    ap.add_argument("--ppo-confirmed", action="store_true")
    a = ap.parse_args(argv)
    try:
        config, rd = places(a.model, a.config, a.run_dir)
    except ValueError as e:                                             # the settings file is not right
        print(f"refused: {e}", file=sys.stderr)
        return 2
    if a.finalize:
        if a.k is None:
            print("refused: --finalize needs --k (5.11's K)", file=sys.stderr)
            return 2
        try:
            if a.model:
                w = finalize_model(a.model, config, ROOT, run_seed=a.seed, k_updates=a.k)
            else:
                w = finalize(config, ROOT, run_seed=a.seed, k_updates=a.k, ppo_confirmed=a.ppo_confirmed,
                             stamp_builds=True)
        except (Refused, ValueError) as e:
            print(f"refused: {e}", file=sys.stderr)
            return 2
        print(f"final: run seed {w['config']['run_seed']}, K {w['config']['k_updates']}")
        return 0
    try:
        if a.model and not config.exists():
            raise Refused(f"{config} does not exist: run --model {a.model} --finalize --k K first")
        cfg, _ = load_final(config, ROOT)
        settings = check_model(a.model, cfg) if a.model else None
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    try:
        why = pin.problems(ROOT)
    except pin.PinError as e:
        why = [str(e)]
    if why:
        print(f"refused: the run cannot be pinned to a commit: {'; '.join(why)}", file=sys.stderr)
        return 2
    if line := published_line(cfg):
        print(line)
    if a.dry_run:
        print(f"valid: would start the supervisor on {rd} with run seed {cfg['run_seed']}, K {cfg['k_updates']}; "
              "nothing started")
        return 0
    if rd.exists():
        print(f"refused: {rd} exists; a stopped final run resumes with `python -m vespasian.ops.supervisor {rd}`",
              file=sys.stderr)
        return 2
    return _start(rd, cfg, settings) if a.model else _start(rd, cfg)


if __name__ == "__main__":
    sys.exit(main())
