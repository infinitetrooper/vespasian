"""What a training run's promoted models are called: iterations (I8) in new runs, versions (V8) in runs that began with them.

A new run folder writes iterations/I<n>.pt and says I<n> in its records. A folder that holds versions/ goes on with V<n>,
in its files, its logs and its status, whatever this code would do in a new one. A number, I8 and V8 all find the file.
"""
import json

import pytest

from vespasian.league import export, model_api, names, sources, summary, versions
from vespasian.ops import disk, status


def _model(seed):
    return model_api.build({"kind": "full5", "width": 32, "layers": 1}, seed=seed)


def _run(folder, called, n=3):
    records = []
    for v in range(n):
        f = called.file(folder, v)
        meta = versions.save_version(f, _model(v), version=v, training_step=v)
        records.append({"version": v, "path": str(f), "weights_sha256": meta["weights_sha256"]})
    (folder / "league.json").write_text(json.dumps({"best": n - 1, "records": records, "config": {"run_seed": 1}}))
    return folder


def test_a_new_folder_gets_iterations_and_an_old_run_keeps_versions(tmp_path):
    assert names.of_run(tmp_path / "not-there") is names.of_run(tmp_path) is names.ITERATIONS
    assert names.ITERATIONS.file(tmp_path, 8) == tmp_path / "iterations" / "I8.pt"
    (tmp_path / "versions").mkdir()
    assert names.of_run(tmp_path) is names.VERSIONS
    assert names.VERSIONS.file(tmp_path, 8) == tmp_path / "versions" / "V8.pt"


@pytest.mark.parametrize("text, n", [("I8", 8), ("v8", 8), ("8", 8), ("i0", 0), (12, 12)])
def test_a_number_with_or_without_its_letter(text, n):
    assert names.number(text) == n


@pytest.mark.parametrize("text", ["latest", "x8", "I", "vv8", "I8.5", "-3", "", "MD-V1"])
def test_anything_else_is_no_number(text):
    assert names.number(text) is None


def test_files_leaves_out_optimiser_states_and_other_names(tmp_path):
    d = tmp_path / "iterations"
    d.mkdir()
    for f in ("I0.pt", "I10.pt", "I10.pt.optim.pt", "V3.pt", "I2.txt", "Ix.pt"):
        (d / f).write_bytes(b"")
    assert names.ITERATIONS.files(tmp_path) == {0: d / "I0.pt", 10: d / "I10.pt"}


@pytest.mark.parametrize("called", [names.ITERATIONS, names.VERSIONS], ids=["new run", "old run"])
def test_every_way_to_ask_finds_the_runs_own_file(tmp_path, called):
    run = _run(tmp_path, called)
    assert sources.newest(run) == called.file(run, 2)
    for spec in ("I1", "v1", "1", 1):
        meta = sources.load(spec, run)[1]
        assert meta["file"] == str(called.file(run, 1)) and names.of_meta(meta) == called.name(1)
    (run / "league.json").unlink()
    assert sources.newest(run) == called.file(run, 2)


@pytest.mark.parametrize("called", [names.ITERATIONS, names.VERSIONS], ids=["new run", "old run"])
def test_status_and_the_disk_rule(tmp_path, called):
    run = _run(tmp_path, called)
    text = status.render(status.status(run))
    assert ("Best iteration: I2 " if called is names.ITERATIONS else "Best version: 2 ") in text      # V1's line is as it was
    for v in (1, 2):
        versions.optim_path(called.file(run, v)).write_bytes(b"o")
    assert disk.prune(run)["deleted"] == [f"{called.folder}/{called.name(1)}.pt.optim.pt"]      # only the best keeps its own


@pytest.mark.parametrize("called", [names.ITERATIONS, names.VERSIONS], ids=["new run", "old run"])
def test_an_exported_model_file_keeps_its_name(tmp_path, called):
    from vespasian.league import golden

    file, out = called.file(tmp_path, 2), tmp_path / "model.safetensors"
    file.parent.mkdir()
    file.write_bytes(golden.GOLDEN.read_bytes())            # a stored file that needs no settings to be exported
    export.export_version(file, out)
    meta = sources.from_file(out)[1]
    assert names.of_meta(meta) == (called.name(2) if called is names.ITERATIONS else called.name(meta["version"])) and ("name" in meta) == (called is names.ITERATIONS)


def test_the_plateau_summary_uses_the_runs_word():
    info = {"reason": "x", "versions": [{"version": 3, "rating": 1.0}], "yardsticks": [{"version": 3, "random": 1, "maxdamage": 1}]}
    new, old = summary.build({**info, "names": "iteration"})["markdown"], summary.build(info)["markdown"]
    assert "## Iterations and ratings" in new and "| I3 |" in new and "V3" not in new and "ersion" not in new
    assert "## Versions and ratings" in old and "| V3 |" in old
