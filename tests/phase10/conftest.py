"""Shared fixtures for the Phase 10 fast tests (the open-source release; written before the code).

    client_repo      a small local git repository standing in for Showdown's web client: {"url", "commit", "other"}
                     (two commits on master; "commit" is the pinned one, "other" the later one)
    golden_file      Phase 6's golden version exported once as a model file
"""
from __future__ import annotations

import subprocess

import pytest

# Fixed seeds (named so a scan of the fast tests finds them)
SEED_MODEL_FILE = 101001
SEED_LOCAL_GAME = 101002


def git(cwd, *args) -> str:
    p = subprocess.run(["git", "-C", str(cwd), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True)
    return p.stdout.strip()


@pytest.fixture
def client_repo(tmp_path):
    src = tmp_path / "client-origin"
    src.mkdir()
    git(src, "init", "-q", "-b", "master")
    out = []
    for text in ("pinned", "later"):
        (src / "index.html").write_text(text)
        git(src, "add", ".")
        git(src, "commit", "-q", "-m", text)
        out.append(git(src, "rev-parse", "HEAD"))
    git(src, "config", "uploadpack.allowAnySHA1InWant", "true")
    return {"url": src.as_uri(), "commit": out[0], "other": out[1]}


@pytest.fixture(scope="session")
def golden_file(tmp_path_factory):
    from vespasian.league import export, golden

    dest = tmp_path_factory.mktemp("model-file") / "golden.safetensors"
    export.export_version(golden.GOLDEN, dest)
    return dest
