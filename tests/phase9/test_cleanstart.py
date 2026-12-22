"""9.10 (clean start for the real run) and the launch command, written before vespasian/ops/cleanstart.py and
vespasian/ops/launch.py. Everything runs on a planted project folder in tmp_path: the real cleanup is never run here.

    cleanstart.leftovers(root) -> {"runs": [...], "models": [...], "kept_user_games": bool}
    cleanstart.cleanup(root, *, confirm=False) -> {"would_remove"| "removed": [...]}  only runs/'s contents; a dry list
        unless confirm=True
    cleanstart.kept_tables(root) -> {"ok", "mismatched", "missing", "unlisted"}       data/kept-tables.sha256
    cleanstart.write_kept_checksums(root) -> path                                    (once, committed in Phase 9)
    cleanstart.check(root, *, dry_run=callable) -> {"ok", "failed", ...}             9.10's whole row
    launch.load_final(path, root) -> (cfg, wrapper)    refuses a draft (final false, unconfirmed values), a hash file
        that does not match, a configuration runcfg/run refuse
    launch.finalize(path, root, *, run_seed, k_updates, ppo=None, encoder_build_hash=None) -> wrapper
    launch.main(["--dry-run"]) -> 0 valid, 2 refused; nothing started, nothing written
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

KEPT = ("data/stats-table.json.gz", "data/bucket-table.json.gz", "data/archetype-teams.json",
        "data/desc-vectors.json", "data/desc-vectors.npy", "data/dictionary.json", "data/exposure-table.json")


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    for i, rel in enumerate(KEPT):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(f"table {i}".encode())
    return root


def test_the_kept_table_checksums_cover_the_plans_tables(tmp_path):
    from vespasian.ops import cleanstart

    root = _project(tmp_path)
    path = cleanstart.write_kept_checksums(root)
    lines = path.read_text().splitlines()
    assert sorted(x.split("  ")[1] for x in lines) == sorted(KEPT)
    for x in lines:
        sha, rel = x.split("  ")
        assert sha == hashlib.sha256((root / rel).read_bytes()).hexdigest()
    assert cleanstart.kept_tables(root)["ok"]
    (root / "data/dictionary.json").write_bytes(b"changed")
    r = cleanstart.kept_tables(root)
    assert not r["ok"] and r["mismatched"] == ["data/dictionary.json"]
    (root / "data/exposure-table.json").unlink()
    assert cleanstart.kept_tables(root)["missing"] == ["data/exposure-table.json"]


def test_the_repositorys_kept_tables_match():
    from vespasian.ops import cleanstart

    root = Path(__file__).resolve().parents[2]
    r = cleanstart.kept_tables(root)
    assert r["ok"], r


def test_leftovers_find_run_folders_and_model_files_but_not_fixtures_or_user_games(tmp_path):
    from vespasian.ops import cleanstart

    root = _project(tmp_path)
    assert cleanstart.leftovers(root) == {"runs": [], "models": [], "kept_user_games": False}
    (root / "runs/phase-9/soak/run/rolling").mkdir(parents=True)
    (root / "runs/phase-9/soak/run/rolling/ck-00000001.pt").write_bytes(b"x")
    (root / "runs/hunt").mkdir(parents=True)
    (root / "models").mkdir()
    (root / "models/preview.pt").write_bytes(b"x")
    (root / "tests/phase6/fixtures").mkdir(parents=True)
    (root / "tests/phase6/fixtures/golden-version.pt").write_bytes(b"x")
    (root / ".venv/lib").mkdir(parents=True)
    (root / ".venv/lib/some.pt").write_bytes(b"x")
    (root / "games/battle-1").mkdir(parents=True)
    (root / "games/results.jsonl").write_text("{}\n")
    got = cleanstart.leftovers(root)
    assert got["runs"] == ["runs/hunt", "runs/phase-9"]
    assert got["models"] == ["models/preview.pt"]
    assert got["kept_user_games"] is True


def test_cleanup_lists_by_default_and_removes_only_runs_contents_when_confirmed(tmp_path):
    from vespasian.ops import cleanstart

    root = _project(tmp_path)
    (root / "runs/a").mkdir(parents=True)
    (root / "runs/a/x.json").write_text("1")
    (root / "runs/b.txt").write_text("1")
    (root / "models").mkdir()
    (root / "models/preview.pt").write_bytes(b"x")
    r = cleanstart.cleanup(root)
    assert r == {"would_remove": ["runs/a", "runs/b.txt"]}
    assert (root / "runs/a/x.json").exists()
    r = cleanstart.cleanup(root, confirm=True)
    assert r == {"removed": ["runs/a", "runs/b.txt"]}
    assert (root / "runs").is_dir() and not any((root / "runs").iterdir())
    assert (root / "models/preview.pt").exists()            # never deleted by the cleanup: 9.10 fails on it instead
    assert all((root / rel).exists() for rel in KEPT)


def _git(root: Path, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _committed_final(root: Path, monkeypatch, *, final=True):
    from vespasian.ops import launch, runcfg

    monkeypatch.setattr(runcfg, "lock_hashes", lambda r: {"uv.lock": "0" * 64})
    cfg = runcfg.template(run_seed=11, k_updates=40, calculator_build_hash="c" * 64, encoder_build_hash="e" * 64)
    w = launch.draft(cfg, unconfirmed={} if final else {"k_updates": "5.11"})
    if final:
        w["final"] = True
    launch.write_final(root / "config/final-run-config.json", w, root)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "x")
    return w


def test_9_10_on_a_clean_planted_project(tmp_path, monkeypatch):
    from vespasian.ops import cleanstart

    root = _project(tmp_path)
    cleanstart.write_kept_checksums(root)
    _committed_final(root, monkeypatch)
    r = cleanstart.check(root, dry_run=lambda: (0, "valid"))
    assert r["ok"], r
    # each failure is named
    (root / "runs/x").mkdir(parents=True)
    assert "runs_not_empty" in cleanstart.check(root, dry_run=lambda: (0, ""))["failed"]
    (root / "runs/x").rmdir()
    assert "launch_dry_run_refused" in cleanstart.check(root, dry_run=lambda: (2, "refused: x"))["failed"]
    (root / "config/final-run-config.json").write_text((root / "config/final-run-config.json").read_text() + " ")
    assert "final_configuration_not_committed" in cleanstart.check(root, dry_run=lambda: (0, ""))["failed"]


def test_9_10_fails_on_a_draft_configuration(tmp_path, monkeypatch):
    from vespasian.ops import cleanstart

    root = _project(tmp_path)
    cleanstart.write_kept_checksums(root)
    _committed_final(root, monkeypatch, final=False)
    r = cleanstart.check(root, dry_run=lambda: (0, ""))
    assert not r["ok"] and "final_configuration_is_a_draft" in r["failed"]


# ---------------------------------------------------------------------------------------------- the launch command
def test_load_final_refuses_drafts_changed_files_and_bad_values(tmp_path, monkeypatch):
    from vespasian.ops import launch, runcfg

    monkeypatch.setattr(runcfg, "lock_hashes", lambda r: {"uv.lock": "0" * 64})
    monkeypatch.setattr(launch, "_settings", lambda cfg, root: None)
    root = tmp_path
    p = root / "config/final-run-config.json"
    cfg = runcfg.template(run_seed=11, k_updates=40, calculator_build_hash="c" * 64, encoder_build_hash="e" * 64)
    launch.write_final(p, launch.draft(cfg, unconfirmed={"k_updates": "5.11 not run"}), root)
    with pytest.raises(launch.Refused, match="draft"):
        launch.load_final(p, root)
    w = launch.finalize(p, root, run_seed=12, k_updates=41)
    assert w["final"] is True and w["unconfirmed"] == {} and w["config"]["run_seed"] == 12
    got, _ = launch.load_final(p, root)
    assert got["k_updates"] == 41
    h = json.loads((root / "config/final-run-config.hash.json").read_text())
    assert h["config_hash"] == runcfg.config_hash(got, root) and h["final"] is True
    # an edit after the hash was taken
    w2 = json.loads(p.read_text())
    w2["config"]["gate"]["pairs"] = 499
    p.write_text(json.dumps(w2))
    with pytest.raises(launch.Refused, match="hash"):
        launch.load_final(p, root)
    # finalize refuses a K that is not a positive integer and a seed that is not one
    launch.write_final(p, launch.draft(cfg, unconfirmed={"k_updates": "x"}), root)
    with pytest.raises(ValueError):
        launch.finalize(p, root, run_seed=12, k_updates=0)


def test_the_committed_draft_final_configuration():
    """The repository's config/final-run-config.json: the final run's settings from the plan's table, with the values
    not yet fixed listed as unconfirmed, and its hash file matching it."""
    from vespasian.config import FROZEN
    from vespasian.ops import launch, runcfg

    root = Path(__file__).resolve().parents[2]
    w = json.loads((root / "config/final-run-config.json").read_text())
    assert w["format"] == launch.FORMAT
    cfg = w["config"]
    assert cfg["frozen"] == dict(FROZEN)
    assert cfg["frozen"]["format_id"] == "gen9championsvgc2026regmd" and cfg["frozen"]["workers"] == 8
    assert cfg["frozen"]["transport"] == "tcp-loopback" and cfg["frozen"]["operating_point"] == "full-load"
    assert cfg["frozen"]["ppo_passes"] == 2 and cfg["trainer"]["compile"] is False
    assert cfg["calculator_build_hash"] == "731bab52526f0878004727fddd8c8a77d878ce0e50b171031b3cfc013de8e9da"
    assert cfg["pool"]["name"] == "full" and cfg["opponent_mix"]["past_share"] == 0.2 and cfg["caching"] == "off"
    assert cfg["dev"] is False
    if not w["final"]:
        # the run seed is drawn at the launch; K and the PPO set are either still open or taken from the formal results
        assert "run_seed" in w["unconfirmed"] and cfg["run_seed"] is None
        if "k_updates" not in w["unconfirmed"]:
            assert cfg["k_updates"] == 196 and "5.11" in w["sources"]["k_updates"]      # 98 updates in 5.10's hour x 2
        else:
            assert cfg["k_updates"] is None
        if "ppo" not in w["unconfirmed"]:                       # the one set that passed 5.5 (attempt 3) and 5.10
            assert {k: cfg["ppo"][k] for k in ("lr", "entropy_coef", "batch_size", "gae_lambda", "lr_schedule",
                                               "target_kl", "lr_min", "lr_max")} == \
                {"lr": 3e-4, "entropy_coef": 0.01, "batch_size": 8192, "gae_lambda": 0.95, "lr_schedule": "adaptive",
                 "target_kl": 0.015, "lr_min": 1e-5, "lr_max": 1e-3}
    h = json.loads((root / "config/final-run-config.hash.json").read_text())
    assert h["config_hash"] == launch.wrapper_hash(w, root)
    assert h["final"] == w["final"]
    _ = runcfg


def test_dry_run_starts_nothing_and_refuses_the_draft(tmp_path, monkeypatch, capsys):
    from vespasian.ops import launch

    started = []
    monkeypatch.setattr(launch, "_start", lambda *a, **k: started.append(a) or 0)
    root = Path(__file__).resolve().parents[2]
    w = json.loads((root / "config/final-run-config.json").read_text())
    code = launch.main(["--dry-run", "--run-dir", str(tmp_path / "final")])
    assert started == [] and not (tmp_path / "final").exists()
    if not w["final"]:
        assert code == 2 and "draft" in capsys.readouterr().err
