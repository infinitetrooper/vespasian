"""One setup path (written before the code; phase 10, part B).

    python -m vespasian.ops.bootstrap [--with-page]     does what is missing, in order; what is in place is left alone
    python -m vespasian.ops.bootstrap --check           changes nothing, prints JSON, exits 0 only when all is in place

Nothing here uses the network: the commands go to a fake runner, and the web client comes from a local repository.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ORDER = ["node_packages", "crates", "calculator", "encoder", "web_client"]


class Machine:
    """A fake machine: every item missing until the command that makes it has run."""

    def __init__(self, monkeypatch, have=(), broken=()):
        from vespasian.ops import bootstrap

        self.have, self.calls, self.envs = set(have), [], []
        for name in bootstrap.CHECKS:
            monkeypatch.setitem(bootstrap.CHECKS, name,
                                lambda root, name=name: [] if name in self.have else [f"{name} is not there"])
        for name in bootstrap.STEPS:
            def step(root, run, name=name, real=bootstrap.STEPS[name]):
                if name != "web_client":            # its commands are tested on a real local repository below
                    real(root, run)
                self.calls.append(name)
                if name not in broken:
                    self.have.add(name)
            monkeypatch.setitem(bootstrap.STEPS, name, step)
        self.commands = []

    def run(self, cmd, cwd, env=None):
        self.commands.append([str(c) for c in cmd])
        self.envs.append(env)
        return 0


def test_steps_run_in_order_and_only_when_needed(monkeypatch):
    from vespasian.ops import bootstrap

    m = Machine(monkeypatch, have={"tools"})
    assert bootstrap.setup(ROOT, run=m.run, log=lambda *_: None) == 0
    assert m.calls == ORDER
    m.calls.clear()
    assert bootstrap.setup(ROOT, run=m.run, log=lambda *_: None) == 0
    assert m.calls == []                                     # a second run changes nothing
    assert bootstrap.setup(ROOT, with_page=True, run=m.run, log=lambda *_: None) == 0
    assert m.calls == ["page"]


def test_the_commands_of_the_steps(monkeypatch):
    from vespasian.ops import bootstrap

    m = Machine(monkeypatch, have={"tools"})
    bootstrap.setup(ROOT, run=m.run, log=lambda *_: None)
    text = [" ".join(c) for c in m.commands]
    assert text[0] == "pnpm install --frozen-lockfile"
    assert text[1:3] == [f"cargo fetch --locked --manifest-path {ROOT / w / 'Cargo.toml'}" for w in ("calc", "encoder")]
    assert text[3].endswith("-m vespasian.calc.build") and text[4].endswith("-m vespasian.rsenc.build")
    # the crates and both builds share the project's own cargo folder, so the encoder's offline build finds them
    assert {e["CARGO_HOME"] for e in m.envs[1:5]} == {str(ROOT / ".cache" / "cargo")}


def test_a_step_that_does_not_deliver_stops_the_setup_and_is_named(monkeypatch):
    from vespasian.ops import bootstrap

    m, said = Machine(monkeypatch, have={"tools"}, broken={"calculator"}), []
    assert bootstrap.setup(ROOT, run=m.run, log=said.append) == 1
    assert m.calls == ORDER[:3] and "calculator is not there" in " ".join(said)


def test_a_command_that_fails_stops_the_setup(monkeypatch):
    from vespasian.ops import bootstrap

    m, said = Machine(monkeypatch, have={"tools"}), []
    assert bootstrap.setup(ROOT, run=lambda *a, **k: 7, log=said.append) == 1
    assert m.calls == [] and "exit code 7" in " ".join(said)


def test_missing_tools_stop_the_setup_before_anything_runs(monkeypatch):
    from vespasian.ops import bootstrap

    m, said = Machine(monkeypatch), []
    assert bootstrap.setup(ROOT, run=m.run, log=said.append) == 1
    assert m.calls == [] and m.commands == [] and "tools is not there" in " ".join(said)


def test_tools_are_each_named(monkeypatch):
    from vespasian.ops import bootstrap

    monkeypatch.setattr(bootstrap.shutil, "which", lambda t: None)
    text = " ".join(bootstrap.check_tools(ROOT))
    for tool in ("node", "pnpm", "cargo", "rustc", "git"):
        assert f"{tool} is not on the PATH" in text


@pytest.mark.parametrize("version,ok", [("v22.17.9", False), ("v22.18.0", True), ("v26.15.0", True), ("odd", False)])
def test_node_version(version, ok):
    from vespasian.ops import bootstrap

    assert bootstrap.node_ok(version) is ok


@pytest.mark.parametrize("missing", ORDER)
def test_check_names_each_missing_item(monkeypatch, capsys, missing):
    from vespasian.ops import bootstrap

    m = Machine(monkeypatch, have={"tools", *ORDER} - {missing})
    assert bootstrap.main(["--check"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["missing"] == [missing]
    assert out["items"][missing] == {"ok": False, "needed": True, "problems": [f"{missing} is not there"]}
    assert m.calls == [] and m.commands == []


def test_check_the_page_counts_only_when_asked_for(monkeypatch, capsys):
    from vespasian.ops import bootstrap

    Machine(monkeypatch, have={"tools", *ORDER})
    assert bootstrap.main(["--check"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["missing"] == [] and out["items"]["page"]["needed"] is False
    assert bootstrap.main(["--check", "--with-page"]) == 1
    assert json.loads(capsys.readouterr().out)["missing"] == ["page"]


def test_an_empty_folder_has_nothing_and_stays_empty(tmp_path, monkeypatch):
    """The real checks on a bare folder: every item is reported, no check raises, and nothing is written."""
    from vespasian.bot import webclient
    from vespasian.ops import bootstrap

    root = tmp_path / "bare"
    root.mkdir()
    monkeypatch.setattr(webclient, "SOURCE", root / ".cache" / "showdown-client")
    rep = bootstrap.check(root, with_page=True)
    assert set(rep["missing"]) - {"tools"} == {*ORDER, "page"}
    assert all(rep["items"][n]["problems"] for n in rep["missing"])
    assert list(root.iterdir()) == []


def test_crates_are_checked_by_name_and_checksum(tmp_path):
    from vespasian.ops import bootstrap

    for w in ("calc", "encoder"):
        (tmp_path / w).mkdir()
        shutil.copy(ROOT / w / "Cargo.lock", tmp_path / w / "Cargo.lock")
    assert any("itoa" in p for p in bootstrap.check_crates(tmp_path))
    cache = tmp_path / ".cache" / "cargo" / "registry" / "cache" / "index"
    cache.mkdir(parents=True)
    for c in (ROOT / ".cache" / "cargo" / "registry" / "cache").glob("*/*.crate"):
        shutil.copy(c, cache / c.name)
    assert bootstrap.check_crates(tmp_path) == []
    (hit,) = cache.glob("itoa-*.crate")
    hit.write_bytes(b"half a download")
    assert any("itoa" in p and "checksum" in p for p in bootstrap.check_crates(tmp_path))


def test_node_packages_of_an_older_lock_file_are_reported(tmp_path):
    """A checkout from before a package update: Showdown is the same, the packages under it are not."""
    from vespasian.ops import bootstrap

    lock = (ROOT / "pnpm-lock.yaml").read_text()
    (tmp_path / "pnpm-lock.yaml").write_text(lock)
    had = tmp_path / "node_modules" / ".pnpm" / "lock.yaml"
    assert any("not been installed" in p for p in bootstrap.stale_packages(tmp_path))
    had.parent.mkdir(parents=True)
    had.write_text(lock)
    assert bootstrap.stale_packages(tmp_path) == []
    had.write_text(lock.replace("websocket-driver@0.8.3", "websocket-driver@0.7.5"))
    assert any("websocket-driver@0.7.5" in p for p in bootstrap.stale_packages(tmp_path))


def test_the_built_checkout_passes_the_real_checks():
    from vespasian.ops import bootstrap

    for name in ("node_packages", "crates", "calculator", "encoder"):
        assert bootstrap.CHECKS[name](ROOT) == [], name


# ------------------------------------------------------------------------------------------------- the web client
@pytest.fixture
def client(client_repo, tmp_path, monkeypatch):
    from vespasian.bot import webclient

    monkeypatch.setattr(webclient, "SOURCE", tmp_path / "project" / ".cache" / "showdown-client")
    monkeypatch.setattr(webclient, "CLIENT_COMMIT", client_repo["commit"])
    return dict(client_repo, dest=webclient.SOURCE)


def test_client_is_fetched_at_its_commit(client):
    from vespasian.bot import webclient
    from vespasian.ops import bootstrap

    assert any("missing" in p for p in bootstrap.check_web_client(ROOT))
    bootstrap.fetch_client(url=client["url"])
    assert webclient.source_head() == client["commit"]
    assert (client["dest"] / "index.html").read_text() == "pinned"
    assert bootstrap.check_web_client(ROOT) == []
    assert [p.name for p in client["dest"].parent.iterdir()] == ["showdown-client"]     # no half-made folder left


def test_client_fetch_falls_back_to_recent_history(client):
    from vespasian.bot import webclient
    from vespasian.ops import bootstrap

    cmds = []

    def run(cmd, cwd, env=None):
        cmds.append(cmd)
        return 128 if "--depth" in cmd else bootstrap.run_command(cmd, cwd, env)

    bootstrap.fetch_client(url=client["url"], run=run)
    assert any("--shallow-since=2026-11-26" in c for c in cmds)
    assert webclient.source_head() == client["commit"]


def test_a_wrong_client_commit_is_refused_and_left_alone(client):
    from vespasian.ops import bootstrap

    subprocess.run(["git", "clone", "-q", client["url"], str(client["dest"])], check=True)
    problems = " ".join(bootstrap.check_web_client(ROOT))
    assert client["other"] in problems and client["commit"] in problems
    with pytest.raises(bootstrap.SetupError, match=client["other"]):
        bootstrap.fetch_client(url=client["url"])
    assert (client["dest"] / "index.html").read_text() == "later"


def test_a_fetch_that_gives_another_commit_is_refused(client):
    from vespasian.ops import bootstrap

    def run(cmd, cwd, env=None):                   # a checkout that lands somewhere else
        if "checkout" in cmd:
            cmd = [*cmd[:-1], "FETCH_HEAD"]
        if "--depth" in cmd:
            cmd = [*cmd[:-1], "master"]
        return bootstrap.run_command(cmd, cwd, env)

    with pytest.raises(bootstrap.SetupError, match=client["other"]):
        bootstrap.fetch_client(url=client["url"], run=run)
    assert not client["dest"].exists()


def test_a_changed_client_file_is_reported(client):
    from vespasian.ops import bootstrap

    bootstrap.fetch_client(url=client["url"])
    (client["dest"] / "index.html").write_text("edited")
    assert any("index.html" in p for p in bootstrap.check_web_client(ROOT))


# ------------------------------------------------------------------------------------------------------ the rules
def test_cache_is_ignored_by_git():
    for rel in (".cache/showdown-client/index.html", ".cache/models/model.safetensors", ".cache/cargo/x"):
        assert subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", rel]).returncode == 0, rel
    tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files", ".cache"], capture_output=True, text=True).stdout
    assert tracked == ""


def test_scanners_stay_clean():
    from vespasian.calc import hygiene
    from vespasian.ops import codesearch

    # cargo's own build output names the toolchain it ran with; it is not project code (calc/target is skipped already)
    assert [h for h in hygiene.forbidden_hits(ROOT) if not h[0].startswith("encoder/target/")] == []
    assert codesearch.search(ROOT) == []
