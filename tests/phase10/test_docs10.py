"""Phase 10, part F: the public documents (docs/verification/phase-10.md). Links, commands, licences and notices."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PRESENTATION = "https://claude.ai/artifact/BEyfQvV4wyfru9cL1BhqDs"
PAGES = ("README.md", "SECURITY.md", "THIRD_PARTY_NOTICES.md", "docs/README.md", "docs/setup.md", "docs/play.md",
         "docs/release/mac-checklist.md", "showdown-live/README.md")
SECRET = re.compile(r"AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{20,}|sk-[A-Za-z0-9-]{20,}|"
                    r"\bhf_[A-Za-z0-9]{25,}|xox[bap]-\w{10,}|BEGIN [A-Z ]*PRIVATE KEY")


def _tracked() -> list[str]:
    return subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()


def test_the_readme_features_the_presentation_near_the_top():
    head = (ROOT / "README.md").read_text()[:900]
    assert f"[How Vespasian teaches itself Pokémon]({PRESENTATION})" in head


@pytest.mark.parametrize("page", PAGES)
def test_every_relative_link_exists(page):
    for target in re.findall(r"\]\(([^)#\s]+)", (ROOT / page).read_text()):
        if not re.match(r"[a-z]+:", target):
            assert ((ROOT / page).parent / target).exists(), f"{page}: {target}"


@pytest.mark.parametrize("page", ("README.md", "docs/setup.md", "docs/play.md", "docs/release/mac-checklist.md",
                                  "docs/release/model-card.md", "showdown-live/README.md"))
def test_every_command_and_flag_exists(page):
    text = (ROOT / page).read_text().replace("\\\n", " ")
    seen = {}
    assert "vespasian.bot" not in text
    text = re.sub(r"\./play\.sh", "python showdown-live play", text)
    for cmd in re.findall(r"python (-m vespasian[^\n`]*|showdown-live[^\n`]*)", text):
        words = cmd.split()
        key = tuple(words[:2])              # `-m MODULE`, or `showdown-live COMMAND`
        seen.setdefault(key, set()).update(w for w in words if w.startswith("--"))
    assert seen
    for key, flags in seen.items():
        r = subprocess.run([sys.executable, *key, "--help"], cwd=ROOT, capture_output=True, text=True)
        says = r.stdout + r.stderr          # ops.status prints its usage and exits 2
        assert "usage:" in says and "No module" not in says, (page, key, says[-500:])
        assert not [f for f in flags if f not in says], (page, key, flags)


def test_the_readme_has_a_models_table_that_points_to_hugging_face():
    section = (ROOT / "README.md").read_text().split("## Models\n")[1].split("\n## ")[0]
    rows = [line for line in section.splitlines() if line.startswith("| **Vespasian ")]
    assert rows and "Hugging Face" in section
    assert all("Coming soon" in r or "https://huggingface.co/" in r for r in rows)


def test_the_licence_is_mit_and_carries_showdowns_notice():
    text = (ROOT / "LICENSE").read_text()
    assert text.startswith("MIT License")
    assert "Copyright (c) 2011-2026 Guangcong Luo and other contributors" in text
    assert text.count("Permission is hereby granted") == 2


def test_the_notices_name_every_locked_package():
    r = subprocess.run([sys.executable, "tools/release/notices.py", "--check"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


def test_the_model_card_has_blanks_for_every_result():
    text = (ROOT / "docs/release/model-card.md").read_text()
    assert text.startswith("---\nlicense: mit\n") and "TBD" not in text
    assert {"SHA256", "MAXDAMAGE_RATE", "SHOWDOWN_RATING"} <= set(re.findall(r"\{\{([A-Z0-9_]+)\}\}", text))

def test_the_package_updates_hold_and_showdown_stays_pinned():
    from vespasian.config import FROZEN

    lock = (ROOT / "pnpm-lock.yaml").read_text()
    names = set(re.findall(r"^  '?((?:@[^/\s]+/)?[^@\s']+)@", lock, re.M))
    assert not names & {"tar", "nodemailer", "sqlite3", "@tootallnate/once"}
    assert "websocket-driver@0.8.3:" in lock and "uuid@11.1.1:" in lock
    dep = json.loads((ROOT / "package.json").read_text())["dependencies"]["pokemon-showdown"]
    assert dep.endswith("#" + FROZEN["showdown_commit"])


def test_no_key_and_no_download_is_tracked():
    files = _tracked()
    assert not [f for f in files if f.startswith((".cache/", "runs/", "node_modules/")) or f.endswith((".safetensors", ".env"))]
    for f in files:
        p = ROOT / f
        if p.suffix not in (".gz", ".npy", ".pt"):
            assert not SECRET.search(p.read_text(errors="ignore")), f


def test_the_verification_page_has_its_results():
    text = (ROOT / "docs/verification/phase-10.md").read_text()
    assert "\nRESULTS\n" not in text and "## Results" in text
