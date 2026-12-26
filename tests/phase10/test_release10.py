"""tools/release/package.py and upload.py: the release's files with its real results, private before public. No network:
the Hugging Face library is replaced."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[2]


def tool(name):
    spec = importlib.util.spec_from_file_location(f"release_{name}", ROOT / "tools/release" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture()
def run(tmp_path):
    """A run with two versions, the second the best, and a bot that played both, one of them also with look-ahead."""
    from vespasian.league import export, model_api, versions      # (V1's files carry the inputs of its own schema)

    d, records, shas = tmp_path / "run", [], {}
    for n in (1, 2):
        model = versions.mark(model_api.build(model_api.tiny_config(), seed=101001 + n), {"schema_version": export.V1_STAMP})
        meta = versions.save_version(d / "versions" / f"V{n}.pt", model, version=n, training_step=1000 * n)
        shas[n] = meta["weights_sha256"]
        records.append({"version": n, "training_step": 1000 * n, "weights_sha256": shas[n], "yardstick_detail": {
            "random": {"games": 1000, "rate": 0.9 + n / 100}, "maxdamage": {"games": 1000, "rate": 0.7 + n / 100}}})
    (d / "league.json").write_text(json.dumps({"best": 2, "records": records}))
    games = tmp_path / "games"
    games.mkdir()
    rows = [(1, "", "open", True, 1010), (2, "", "open", True, 1100), (2, "", "open", False, 1090), (2, "", "closed", False, 1080),
            (2, "+la1", "open", True, 1500), (2, "+la1", "closed", False, 1470), (1, "+la1", "open", True, 1900)]
    (games / "ladder.jsonl").write_text("".join(json.dumps({
        "t": i, "set": False, "room": f"r{i}", "sheets": sheets, "won": won, "ended": "win", "rating_before": 1000,
        "rating_after": after, "model": f"V{n}", "model_sha": shas[n][:12] + mark}) + "\n"
        for i, (n, mark, sheets, won, after) in enumerate(rows)))
    return NS(dir=d, games=games, shas=shas, out=tmp_path / "out")


def test_the_card_holds_the_best_versions_own_results_and_the_file_loads(run):
    from vespasian.league import export

    d = tool("package").package("latest", run.dir, run.games, "vespasian-md", run.out)
    file, card = run.out / "vespasian-md.safetensors", (run.out / "README.md").read_text()
    assert sorted(p.name for p in run.out.iterdir()) == ["README.md", "config.json", file.name] and d["iteration"] == 2
    assert export.load_model_file(file)[1]["weights_sha256"] == run.shas[2]
    assert "{{" not in card and hashlib.sha256(file.read_bytes()).hexdigest() in card
    assert "| 1,000 | 72.0% won |" in card and "| 1,000 | 92.0% won |" in card
    assert "| 1 won, 0 lost | 1 won, 1 lost |" in card and "| 0 won, 1 lost | 0 won, 1 lost |" in card
    assert "| 2: 1 won, 1 lost | 3: 1 won, 2 lost |" in card
    config = json.loads((run.out / "config.json").read_text())
    assert config["file"] == file.name and config["sha256"] == hashlib.sha256(file.read_bytes()).hexdigest()
    assert "value: 72.0\n" in card and "value: 92.0\n" in card
    model = export.load_model_file(file)[0]
    assert f"{sum(p.numel() for p in model.parameters()) / 1e6:.1f} million parameters" in card
    assert "iteration" not in config and not re.search(r"\biterations?\b|\bI2\b|\bV2\b", card)     # the page shows the outcome only
    assert "| **1500** | 1100 |" in card and "| 1470 | 1080 |" in card       # look-ahead games are another player
    assert "with open sheets." in card
    assert "1900" not in card and "1010" not in card                       # and so is another version


def test_nothing_is_made_when_something_is_missing(run, tmp_path):
    p = tool("package")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(p.ReleaseError, match="no rated games"):
        p.package("latest", run.dir, empty, "x", run.out)
    d = json.loads((run.dir / "league.json").read_text())
    d["records"][1]["weights_sha256"] = "0" * 64
    (run.dir / "league.json").write_text(json.dumps(d))
    with pytest.raises(p.ReleaseError, match="not the ones"):
        p.package("latest", run.dir, run.games, "x", run.out)
    assert not run.out.exists()
    run.out.mkdir()
    with pytest.raises(p.ReleaseError, match="already exists"):
        p.package("latest", run.dir, run.games, "x", run.out)


def test_a_blank_without_a_value_is_refused():
    p = tool("package")
    assert p.fill("a {{B}}", {"B": 1}) == "a 1"
    for text, values in (("{{B}} {{C}}", {"B": 1}), ("{{B}}", {"B": 1, "C": 2})):
        with pytest.raises(p.ReleaseError, match="C"):
            p.fill(text, values)


class Hub:
    """What upload.py uses of huggingface_hub.HfApi."""

    def __init__(self, name="infinitetrooper", private=None, sha=None):
        self.name, self.private, self.sha, self.files, self.calls = name, private, sha, {}, []
        self.tags = {}

    def whoami(self):
        return {"name": self.name}

    def create_repo(self, repo, private, exist_ok):
        self.calls.append("create")
        self.private = private if self.private is None else self.private

    def upload_folder(self, repo_id, folder_path, commit_message, delete_patterns):
        self.calls.append("upload")
        self.files = {n: s for n, s in self.files.items() if not any(fnmatch(n, x) for x in delete_patterns)}
        self.files |= {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(folder_path).iterdir()}

    def get_paths_info(self, repo, paths):
        return [NS(lfs=NS(sha256=self.sha or self.files[p])) for p in paths]

    def list_repo_refs(self, repo):
        return NS(tags=[NS(name=t) for t in self.tags])

    def delete_tag(self, repo, tag):
        del self.tags[tag]

    def create_tag(self, repo, tag):
        assert tag not in self.tags
        self.tags[tag] = dict(self.files)

    def repo_info(self, repo):
        return NS(private=self.private, siblings=[NS(rfilename=n) for n in self.files])

    def update_repo_settings(self, repo, private):
        self.calls.append("public" if not private else "private")
        self.private = private


REPO = "infinitetrooper/vespasian-md"


@pytest.fixture()
def folder(run):
    tool("package").package("latest", run.dir, run.games, "vespasian-md", run.out)
    return run.out


def test_an_upload_is_private_and_public_is_its_own_step(folder):
    u, hub = tool("upload"), Hub()
    with pytest.raises(u.UploadError, match="no model"):
        u.make_public(hub, REPO)
    assert "(private)" in u.upload(hub, folder, REPO, tag="MD-V1")
    assert hub.calls == ["create", "upload"] and hub.private is True
    assert hub.tags == {"MD-V1": hub.files}
    (folder / "README.md").write_text((folder / "README.md").read_text() + "more\n")
    u.upload(hub, folder, REPO, tag="MD-V1")
    assert hub.tags == {"MD-V1": hub.files}                       # an updated page moves the tag along
    (folder / "vespasian-md.safetensors").rename(folder / "next.safetensors")
    (folder / "config.json").write_text((folder / "config.json").read_text().replace("vespasian-md.safe", "next.safe"))
    u.upload(hub, folder, REPO, tag="MD-V2")                      # the next model: alone on the page, the first one under its tag
    assert "vespasian-md.safetensors" not in hub.files and "vespasian-md.safetensors" in hub.tags["MD-V1"]
    assert hub.tags["MD-V2"] == hub.files and set(hub.files) == {"README.md", "config.json", "next.safetensors"}
    u.make_public(hub, REPO)
    assert hub.private is False
    with pytest.raises(u.UploadError, match="public already"):
        u.upload(hub, folder, REPO, tag="MD-V1")
    assert hub.calls.count("upload") == 3


def test_another_account_or_a_changed_folder_sends_nothing(folder):
    u, hub = tool("upload"), Hub(name="akhil-other")
    for go in (lambda: u.upload(hub, folder, REPO, tag="MD-V1"), lambda: u.make_public(hub, REPO)):
        with pytest.raises(u.UploadError, match="belongs to"):
            go()
    hub = Hub()
    (folder / "notes.txt").write_text("private")
    with pytest.raises(u.UploadError, match="must hold"):
        u.upload(hub, folder, REPO, tag="MD-V1")
    (folder / "notes.txt").unlink()
    good = (folder / "config.json").read_text()
    (folder / "config.json").write_text(good.replace("vespasian-md.safetensors", "other.safetensors"))
    with pytest.raises(u.UploadError, match="names another file"):
        u.upload(hub, folder, REPO, tag="MD-V1")
    (folder / "config.json").write_text(good)
    (folder / "README.md").write_text("{{SHA256}}")
    with pytest.raises(u.UploadError, match="blanks"):
        u.upload(hub, folder, REPO, tag="MD-V1")
    assert hub.calls == []


def test_a_file_that_arrived_differently_is_reported(folder):
    u = tool("upload")
    with pytest.raises(u.UploadError, match="same checksum"):
        u.upload(Hub(sha="0" * 64), folder, REPO, tag="MD-V1")


def test_the_token_file(tmp_path, monkeypatch):
    u, f = tool("upload"), tmp_path / "hf.env"
    monkeypatch.delenv("HF_TOKEN", raising=False)
    with pytest.raises(u.UploadError, match="no token"):
        u.token(f)
    f.write_text("# mine\nHF_TOKEN='planted-token'\n")
    assert u.token(f) == "planted-token"
    monkeypatch.setenv("HF_TOKEN", "from-the-environment")
    assert u.token(f) == "from-the-environment"
    assert subprocess.run(["git", "check-ignore", "-q", str(u.TOKEN_FILE)], cwd=ROOT).returncode == 0


def test_the_command_itself_uploads_and_makes_public(folder, monkeypatch, capsys):
    u, hub = tool("upload"), Hub()
    monkeypatch.setenv("HF_TOKEN", "planted-token")
    monkeypatch.setitem(sys.modules, "huggingface_hub", NS(HfApi=lambda token: hub))
    with pytest.raises(SystemExit):
        u.main(["--folder", str(folder)])                         # without a tag
    assert hub.calls == []
    assert u.main(["--folder", str(folder), "--tag", "MD-V1"]) == 0 and hub.private and set(hub.tags) == {"MD-V1"}
    assert u.main(["--make-public"]) == 0 and hub.private is False
    assert "planted-token" not in "".join(capsys.readouterr())
