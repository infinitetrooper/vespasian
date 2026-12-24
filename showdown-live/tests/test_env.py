"""The bot account's name and password (showdown_live/env.py), and what git may see of this folder."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from showdown_live import Refused
from showdown_live.env import read_env

ROOT = Path(__file__).resolve().parents[2]


def _env(tmp_path, text, mode=0o600):
    f = tmp_path / ".env"
    f.write_text(text)
    f.chmod(mode)
    return f


def test_values_quotes_comments_and_no_expansion(tmp_path):
    f = _env(tmp_path, "# a comment\n\nSHOWDOWN_USERNAME = Vespasianus\nOTHER=x\n"
                       "SHOWDOWN_PASSWORD='p#a$HOME=\"b\" c'\n")
    assert read_env(f) == ("Vespasianus", 'p#a$HOME="b" c', [])
    assert read_env(_env(tmp_path, "SHOWDOWN_USERNAME=a\nSHOWDOWN_PASSWORD=x#y z\n"))[1] == "x#y z"
    assert read_env(_env(tmp_path, "SHOWDOWN_USERNAME=a\nSHOWDOWN_PASSWORD=x # y\n"))[1] == "x # y"   # no comments there


@pytest.mark.parametrize("text, says", [
    ("SHOWDOWN_USERNAME=a\nSHOWDOWN_PASSWORD=\n", "SHOWDOWN_PASSWORD is empty"),
    ("SHOWDOWN_USERNAME=a\nSHOWDOWN_PASSWORD=''\n", "SHOWDOWN_PASSWORD is empty"),
    ("SHOWDOWN_USERNAME=a\n#SHOWDOWN_PASSWORD=x\n", "SHOWDOWN_PASSWORD is empty"),
    ("SHOWDOWN_PASSWORD=x\n", "SHOWDOWN_USERNAME is empty"),
])
def test_a_missing_value_is_refused_and_the_environment_is_never_used(tmp_path, monkeypatch, text, says):
    monkeypatch.setenv("SHOWDOWN_USERNAME", "from-the-environment")
    monkeypatch.setenv("SHOWDOWN_PASSWORD", "from-the-environment")
    with pytest.raises(Refused, match=says) as e:
        read_env(_env(tmp_path, text))
    assert str(tmp_path) in str(e.value)


def test_no_file_says_what_to_do(tmp_path):
    with pytest.raises(Refused, match="copy .env.example to .env"):
        read_env(tmp_path / ".env")


def test_a_file_others_can_read_gives_a_warning(tmp_path):
    text = "SHOWDOWN_USERNAME=a\nSHOWDOWN_PASSWORD=secret\n"
    assert read_env(_env(tmp_path, text))[2] == []
    (w,) = read_env(_env(tmp_path, text, 0o644))[2]
    assert "chmod 600" in w and "secret" not in w


def test_git_ignores_the_private_files_and_keeps_the_example():
    def ignored(rel):
        return subprocess.run(["git", "check-ignore", "-q", rel], cwd=ROOT).returncode == 0

    for rel in (".env", "showdown-live/.env", "showdown-live/.env.local", "showdown-live/team.txt",
                "showdown-live/games/results.jsonl"):
        assert ignored(rel), rel
    assert not ignored("showdown-live/.env.example")
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    assert "showdown-live/.env.example" in tracked
    assert not [f for f in tracked if f.endswith(("/.env", "/team.txt")) or f == ".env"
                or f.startswith("showdown-live/games/")]
    example = (ROOT / "showdown-live" / ".env.example").read_text()
    assert "write comments on lines of their own" in example
    assert "SHOWDOWN_USERNAME=Vespasianus\n" in example and example.endswith("SHOWDOWN_PASSWORD=\n")
