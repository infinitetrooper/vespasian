"""Puts the folder package.py made on Hugging Face: private first, public only when asked.

    uv run --with huggingface_hub python tools/release/upload.py --tag MD-V1      makes the private repository, or updates it, and
        puts that tag on what was uploaded: `play.sh MD-V1` downloads that tag, so a later model in the same
        repository changes nothing for it
    uv run --with huggingface_hub python tools/release/upload.py --make-public    makes that repository public; uploads nothing

The token is read from HF_TOKEN, or from the line HF_TOKEN=... in the project's .env, which git ignores. It is never
printed. It has to belong to the account in --repo; any other account is refused.
huggingface_hub is not one of the project's packages: `--with` brings it for this command alone.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOKEN_FILE = ROOT / ".env"
REPO = "infinitetrooper/vespasian-md"


class UploadError(ValueError):
    """Nothing more was sent."""


def token(file=TOKEN_FILE) -> str:
    found = os.environ.get("HF_TOKEN", "").strip()
    if not found and Path(file).is_file():
        lines = [x.strip().removeprefix("export ") for x in Path(file).read_text().splitlines()]
        found = next((x.split("=", 1)[1].strip().strip("'\"") for x in lines if x.startswith("HF_TOKEN=")), "")
    if not found:
        raise UploadError(f"no token: put HF_TOKEN=... in {file}")
    return found


def _account(api, repo: str) -> None:
    name = api.whoami()["name"]
    if name != repo.split("/")[0]:
        raise UploadError(f"the token belongs to {name}, not to {repo.split('/')[0]}")


def check_folder(folder) -> tuple[Path, str]:
    """The model file and its sha256; the folder holds it, config.json and a model card without blanks, and nothing else."""
    folder = Path(folder)
    names = sorted(p.name for p in folder.glob("*")) if folder.is_dir() else []
    files = [n for n in names if n.endswith(".safetensors")]
    if len(files) != 1 or names != sorted(["README.md", "config.json", *files]):
        raise UploadError(f"{folder} must hold README.md, config.json and one .safetensors file, and holds {names}")
    card = (folder / "README.md").read_text()
    sha = hashlib.sha256((folder / files[0]).read_bytes()).hexdigest()
    config = json.loads((folder / "config.json").read_text())
    if (config.get("file"), config.get("sha256")) != (files[0], sha):
        raise UploadError(f"{folder}/config.json names another file: make the folder again")
    if "{{" in card or "TBD" in card or sha not in card:
        raise UploadError(f"{folder}/README.md has blanks, or names another file's checksum: make the folder again")
    return folder / files[0], sha


def upload(api, folder, repo: str, public_ok: bool = False, *, tag: str) -> str:
    file, sha = check_folder(folder)
    _account(api, repo)
    api.create_repo(repo, private=True, exist_ok=True)
    if not api.repo_info(repo).private and not public_ok:
        raise UploadError(f"{repo} is public already, so an upload is public at once: add --update-public if you mean that")
    api.upload_folder(repo_id=repo, folder_path=str(folder), commit_message=f"Release {tag}",
                      delete_patterns=["*.safetensors"])        # the page holds the newest release only; older ones stay under their tags
    there = api.get_paths_info(repo, [file.name])
    if len(there) != 1 or there[0].lfs is None or there[0].lfs.sha256 != sha:
        raise UploadError(f"uploaded, but {repo} does not show the same checksum for {file.name}: look at it before going on")
    if any(t.name == tag for t in api.list_repo_refs(repo).tags):
        api.delete_tag(repo, tag=tag)
    api.create_tag(repo, tag=tag)
    return f"uploaded and checked: https://huggingface.co/{repo} ({'private' if api.repo_info(repo).private else 'PUBLIC'})"


def make_public(api, repo: str) -> str:
    _account(api, repo)
    names = {s.rfilename for s in api.repo_info(repo).siblings}
    if "README.md" not in names or not any(n.endswith(".safetensors") for n in names):
        raise UploadError(f"{repo} has no model in it yet")
    api.update_repo_settings(repo, private=False)
    return f"public: https://huggingface.co/{repo}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--folder", default=str(ROOT / ".cache" / "release" / "vespasian-md"))
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--tag", help="the release's name in showdown-live/published.json, such as MD-V1; an upload needs it")
    ap.add_argument("--update-public", action="store_true", help="upload even though the repository is public already")
    ap.add_argument("--make-public", action="store_true", help="make the repository public; nothing is uploaded")
    a = ap.parse_args(argv)
    if not a.make_public and not a.tag:
        ap.error("--tag is missing: the release's name, such as MD-V1")
    try:
        t = token()
        from huggingface_hub import HfApi

        api = HfApi(token=t)
        print(make_public(api, a.repo) if a.make_public else upload(api, a.folder, a.repo, a.update_public, tag=a.tag))
    except (UploadError, OSError) as e:                  # the library's own errors are OSErrors and name no token
        print(f"stopped: {e}", file=sys.stderr)
        return 2
    except ImportError:
        print("stopped: start it with `uv run --with huggingface_hub python tools/release/upload.py`", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
