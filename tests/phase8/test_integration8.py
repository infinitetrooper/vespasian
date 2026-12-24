"""Integration step 3 (written before the code; docs/verification/phase-8.md, "Integration step 3"): Phase 8 on top
of Phases 5, 6 and 7. The bot's model now comes from Phase 6's version store, and the checks that read it name it.

    - vespasian/league/sources.py reads Phase 6's store (SOURCE "league"); the stand-in writer save_standin is gone.
    - verify phase-8 --dev builds its development league with Phase 6's own writer (versions.save_version), so its
      "latest" goes through the same load as a real run's, and 8.1c's development count covers latest, V0 and the
      golden fixture (the note "latest and golden at the after steps" is done).
    - 8.1c's result names the store, the league folder it read and the golden file.
    - Phase 8's formal seeds also avoid Phases 6's and 7's development seeds (both phases are on this branch now).
    - The league's plateau summary names the real play command for the best version.
"""
from __future__ import annotations

from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[2]


def test_dev_league_is_written_by_phase6s_store(tmp_path):
    from vespasian.league import sources
    from vespasian.league import versions
    from vespasian.verify import phase8

    p8 = phase8.Phase8(tmp_path / "out", 123456, formal=False)
    d = p8._league()
    f = d / "versions" / "V1.pt"
    model, meta = versions.load_version(f)           # Phase 6's own loader (its schema/dictionary/commit checks)
    assert meta["version"] == 1
    m2, meta2 = sources.latest(d)
    assert meta2["version"] == 1 and meta2["source"] == "league"
    assert all(torch.equal(a, b) for a, b in zip(model.state_dict().values(), m2.state_dict().values()))
    assert p8._league() == d                         # built once per call


def test_formal_league_is_the_default_one(tmp_path):
    from vespasian.league import sources
    from vespasian.verify import phase8

    p8 = phase8.Phase8(tmp_path / "out", 123457, formal=True)
    assert p8._league() == Path(sources.DEFAULT_LEAGUE)


def test_8_1c_development_count_covers_every_source():
    from vespasian.verify import phase8
    from vespasian.verify.thresholds8 import THRESHOLDS as T

    assert tuple(phase8.DEV["sources"]) == tuple(T["8.1c"]["sources"]) == ("latest", "v0", "golden")


def test_8_1c_names_the_league_store(tmp_path, monkeypatch):
    """c_8_1c's result carries the store's name, the league folder and the golden file (no session needed: the
    sessions are replaced by a stub that reports the model the session would load)."""
    from contextlib import contextmanager

    from vespasian.league import sources
    from vespasian.verify import phase8

    p8 = phase8.Phase8(tmp_path / "out", 123458, formal=False)

    class S:
        def __init__(self, info):
            self.info = info

    @contextmanager
    def session(name, *, model=None, top=False):
        _, meta = sources.load(model, p8._league(), 1)
        yield S({"model": {k: meta.get(k) for k in ("version", "source", "file")}})

    monkeypatch.setattr(p8, "session", session)
    monkeypatch.setattr(p8, "standin", lambda s, name, *a, **k: [{"room": "r", "ended": "win", "errors": 0,
                                                                   "invalid": 0}])
    r = p8.c_8_1c()
    m = r["measured"]
    assert m["model_source"] == "league", m
    assert "vespasian/league/versions.py" in m["store"]
    assert m["league"] == str(p8._league())
    assert m["golden_file"].endswith("tests/phase6/fixtures/golden-version.pt")
    assert set(m["sources"]) == {"latest", "v0", "golden"}
    assert all(row["ok"] for row in m["sources"].values()), m["sources"]
    assert "stand-in" not in str(m)
    assert r["ok"] is True and "note" not in r


def test_phase8_avoids_the_development_seeds_of_phases_3_to_7():
    from vespasian.verify import phase8

    regs = {Path(p).resolve() for p in phase8.DEV_REGISTERS}
    for ph in (3, 4, 5, 6, 7, 8):
        assert (ROOT / "runs" / f"phase-{ph}" / "seeds-dev.jsonl").resolve() in regs, ph


def test_plateau_summary_names_the_play_command(tmp_path):
    from vespasian.league import loop

    text = Path(loop.__file__).read_text()
    assert "python showdown-live start --league" in text
