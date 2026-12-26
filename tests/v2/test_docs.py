"""The V2 documents: every command in docs/v2-runbook.md is one that the programs accept, and every link leads somewhere.

A command is parsed by the program's own argument parser and goes no further, so nothing is started or written. What a
command does is tested elsewhere (docs/verification/v2/report.md); this keeps the page from naming an option that is gone.
"""
from __future__ import annotations

import argparse
import ast
import importlib
import json
import os
import re
import runpy
import shlex
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNBOOK = ROOT / "docs/v2-runbook.md"
DOCS = [RUNBOOK, *(ROOT / "docs" / n for n in ("README.md", "architecture.md", "team-builder.md")),
        *sorted((ROOT / "docs/verification/v2").glob("*.md"))]
PY = ".venv/bin/python"
MADE_LATER = ("runs/", "data/packs/", "config/md-v", "docs/release/md-v", "models/md-v3", ".cache/", ".venv/")
TOOLS = {"git", "node", "tools/v2/regress.sh"}


def commands() -> list[str]:
    """Each command of the page's shell blocks, on one line, with its own variables filled in."""
    out, names = [], {}
    for block in re.findall(r"^```sh\n(.*?)^```", RUNBOOK.read_text(), re.S | re.M):
        for line in block.replace("\\\n", " ").splitlines():
            line = re.sub(r"\$([A-Z]+)\b", lambda m: names[m[1]], line)     # KeyError: used before it is set
            var = re.fullmatch(r"([A-Z]+)=(\S+|\$\(.*\))", line)
            if var:
                names[var[1]] = "7" if var[2].startswith("$(") else var[2]
            elif line.strip():
                out.extend(line.split(" && ") if not line.startswith("node") else [line])
    return out


def words(cmd: str) -> list[str]:
    w = shlex.split(cmd)
    if ">" in w:
        w = w[:w.index(">")]
    while re.match(r"[A-Z_]+=", w[0]):
        w = w[1:]
    return w


class Accepted(Exception):
    pass


def test_the_page_has_its_commands():
    assert len(commands()) > 40


@pytest.mark.parametrize("cmd", [c for c in commands() if f"{PY} -m " in c])
def test_a_module_accepts_its_command(cmd, monkeypatch):
    w = words(cmd)
    assert w[:2] == [PY, "-m"]
    real = argparse.ArgumentParser.parse_args

    def parse(self, args=None, namespace=None):
        real(self, args, namespace)                                        # exits with 2 when it does not accept them
        raise Accepted

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse)
    monkeypatch.setattr(sys, "argv", w[2:])
    if not hasattr(sys.modules.get(w[2]), "__path__"):                     # (a package would be imported a second time and stay)
        monkeypatch.delitem(sys.modules, w[2], raising=False)
    with pytest.raises(Accepted):
        runpy.run_module(w[2], run_name="__main__", alter_sys=True)


@pytest.mark.parametrize("cmd", [c for c in commands() if f"{PY} -c " in c])
def test_a_line_of_python_uses_names_that_exist(cmd):
    code = words(cmd)[2]
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Import):
            for a in node.names:
                importlib.import_module(a.name)
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                assert hasattr(importlib.import_module(node.module), a.name) or importlib.import_module(f"{node.module}.{a.name}")
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "launch":
            assert hasattr(importlib.import_module("vespasian.ops.launch"), node.attr)


def test_the_other_commands_are_programs_that_exist():
    for cmd in commands():
        first = words(cmd)[0]
        if first == PY or first in TOOLS - {"tools/v2/regress.sh"}:
            continue
        assert os.access(ROOT / first, os.X_OK), cmd


def test_the_line_for_k_counts_a_log(tmp_path):
    """The runbook's own line on a stand-in log: 100 updates an hour give K = 200."""
    log = tmp_path / "metrics.jsonl"
    log.write_text("".join(json.dumps({"update": i + 1, "training_s": 36.0 * (i + 1)}) + "\n" for i in range(120)))
    line, = [words(c)[2] for c in commands() if "k_from_log" in c]
    shown = []
    exec(line.replace("runs/md-v2-trial/trainer/metrics.jsonl", str(log)), {"print": shown.append})
    assert shown[0].endswith("200")


def anchors(p: Path) -> set[str]:
    heads = re.findall(r"^#+ (.+)$", p.read_text(), re.M)
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in heads}


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_links_resolve(doc):
    text = re.sub(r"```.*?```|`[^`\n]*`", "", doc.read_text(), flags=re.S)
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if re.match(r"[a-z]+:", target):
            continue
        path, _, anchor = target.partition("#")
        p = (doc.parent / path).resolve() if path else doc
        assert p.exists(), f"{doc.name}: {target}"
        if anchor and p.suffix == ".md":
            assert anchor in anchors(p), f"{doc.name}: {target}"


def test_files_named_in_the_runbook_exist():
    for name in re.findall(r"`((?:[\w.-]+/)+[\w.-]*)`", RUNBOOK.read_text()):
        if name.startswith(MADE_LATER) or name == "release/":
            continue
        assert (ROOT / name).exists(), name


def test_plain_text():
    for doc in (RUNBOOK, ROOT / "docs/verification/v2/report.md"):
        assert "\u2014" not in doc.read_text() and "/Users/" not in doc.read_text()
