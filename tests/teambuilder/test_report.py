"""The report and the `all` command on the made-up judge (plan 5.5, 6). Exported teams need Node: test_end_to_end.py."""
from __future__ import annotations

import json

import numpy as np
import pytest

from vespasian.teambuilder import __main__ as cli
from vespasian.teambuilder import report as rp
from vespasian.teambuilder import search as se

TINY = ["--survivors", "20", "--children", "30", "--immigrants", "5", "--opponents", "6", "--panel", "8", "--generations",
        "2", "--finalists", "15", "--top", "8", "--games-per-pair", "4", "--top-up", "4", "--n", "40", "--field-size", "32"]
SECTIONS = ["Verdicts first", "The top teams", "Elo against tournaments", "Variety", "How the search went",
            "Settings and caveats"]


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    d = tmp_path_factory.mktemp("all") / "run"
    assert cli.main(["all", "--judge", "synthetic:1", "--run", str(d), *TINY]) == 0
    return d


def read(run):
    return json.loads((run / "report.json").read_text()), (run / "report.md").read_text()


def test_every_step_left_its_files(run):
    for name in ("config.json", "universe.json", "timings.json", "final/top.jsonl", "final/matrix_preview.npy",
                 "games/matrix_games.npy", "tournament/summary_games.json", "tournament/summary_preview.json",
                 "report.json", "report.md"):
        assert (run / name).stat().st_size > 0, name
    assert set(json.loads((run / "timings.json").read_text())) == {"search", "finalists", "games", "tournament"}


def test_the_report_ranks_by_real_games_and_says_so(run):
    d, text = read(run)
    elo = {r["id"]: r for r in json.loads((run / "games" / "elo_games.json").read_text())["ratings"]}
    assert [t["id"] for t in d["teams"]] == sorted(elo, key=lambda i: elo[i]["rank"])
    top = [r["id"] for r in se.read_rows(run / "final" / "top.jsonl")]
    m = np.load(run / "games" / "matrix_games.npy")
    for t in d["teams"]:
        w, k = t["worst_matchup"], top.index(t["id"])
        assert w["p"] == pytest.approx(np.delete(m[k], k).min(), abs=1e-6)
        assert w["p"] == pytest.approx(m[k, top.index(w["opponent"])], abs=1e-6)
        assert w["games"] >= 4 and len(t["pokemon"]) == 6 and {"elo_games", "elo_preview", "cut", "win"} <= set(t)
    assert d["ranked_by"] == "games" and d["calibration"] is None
    at = [text.index(f"## {s}") for s in SECTIONS]
    assert at == sorted(at)
    assert "not measured" in text and "real games" in text and "—" not in text


def test_the_calibration_is_repeated_at_the_top(run):
    good = {"verdict": "PASS", "rank_agreement": 0.9, "skill": 0.1, "gap": 0.01}
    (run / "calibration.json").write_text(json.dumps({"judge": {}, "strata": {"random": {**good, "verdict": "FAIL"}, "pool": good}}))
    try:
        assert cli.main(["report", "--run", str(run)]) == 0
        d, text = read(run)
        assert d["calibration"]["applies"] == {"stratum": "random", "verdict": "FAIL"}
        assert "--pool judge" in text and text.index("FAIL") < text.index("## The top teams")
    finally:
        (run / "calibration.json").unlink()


def test_a_report_before_any_game_uses_the_preview(run, tmp_path):
    import shutil
    d = tmp_path / "run"
    shutil.copytree(run, d)
    shutil.rmtree(d / "games")
    (d / "tournament" / "summary_games.json").unlink()
    assert cli.main(["tournament", "--run", str(d), "--source", "preview", "--n", "10", "--field-size", "32"]) == 0
    assert cli.main(["report", "--run", str(d)]) == 0
    r, text = read(d)
    assert r["ranked_by"] == "preview" and r["teams"][0]["elo_games"] is None and "No real games" in text
    assert cli.main(["tournament", "--run", str(d), "--n", "10"]) == 2, "both needs the real games"


def test_results_of_other_finalists_are_refused(run, tmp_path):
    import shutil
    d = tmp_path / "run"
    shutil.copytree(run, d)
    rows = se.read_rows(d / "final" / "top.jsonl")
    (d / "final" / "top.jsonl").write_text(se.jsonl(rows[:-1]))
    assert cli.main(["tournament", "--run", str(d), "--n", "10"]) == 2
    assert cli.main(["report", "--run", str(d)]) == 2


def test_teams_that_elo_and_tournaments_rank_apart():
    teams = [{"id": f"t{k}", "win": w} for k, w in enumerate([0.01, *(0.5 - k / 100 for k in range(1, 30))])]
    assert [(x["id"], x["rank"], x["tournament_rank"]) for x in rp.disagreements(teams)] == [("t0", 1, 30)]


def test_the_owner_checks_l5_by_hand():
    preview = np.array([[0.5, 0.7, 0.9], [0.3, 0.5, 0.6], [0.1, 0.4, 0.5]])
    won, played = np.array([[0, 5, 6], [5, 0, 5], [4, 5, 0]], float), np.full((3, 3), 10) - 10 * np.eye(3, dtype=int)
    r = rp.judge_fooled(preview, won, played, [1600, 1500, 1400], [1550, 1500, 1450])
    assert r["spearman"] == 1 and r["optimism"] == pytest.approx(((0.8 - 0.55) + (0.45 - 0.5) + (0.25 - 0.45)) / 3)
    assert r["miss"] is False
    assert rp.judge_fooled(preview, won, played, [3, 2, 1], [1, 2, 3])["miss"] is True
