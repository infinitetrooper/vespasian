"""Which model the bot plays: a release's name, and one of its versions or its latest one.

    ../models.json: {name: its training run's folder}, the default first. A new model needs one more line there.
    read_models(file) -> {name: folder}                  Refused when the file cannot be used
    pick(words, models) -> (name, "latest" | n)          the words after `start`: "MD-V1 latest", "mdv1 v7", "MD-V1-V7", "V7", "MD-V2 I8", none
                                                         (a run's models are its iterations, I8; V1's run says V8)
    Follow(league, name, log)                            the latest promoted version of a run, also while it trains. A copy of one
                                                         (copy.copy) follows by itself, and holds the same model
        .first() -> (model, label, hash)
        .newer() -> the same for a version promoted since, once; None when there is none. A version that cannot be
            played is said once, and the bot goes on with the one it has
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from showdown_live import Refused

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "showdown-live" / "models.json"
_LOADING = threading.Lock()
_VERSION = re.compile(r"latest|[iv]?[1-9]\d*")


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def read_models(file=FILE) -> dict[str, str]:
    file = Path(file)
    try:
        d = json.loads(file.read_text())
    except (OSError, ValueError) as e:
        raise Refused(f"{file} cannot be read: {e}") from None
    if not (isinstance(d, dict) and d and all(isinstance(v, str) and v for v in d.values())):
        raise Refused(f"{file} must hold at least one model: its name and its training run's folder")
    names = [_plain(k) for k in d]
    if len(set(names)) < len(names) or not all(n and not _VERSION.fullmatch(n) for n in names):
        raise Refused(f"{file}: two models have the same name, or a name reads like a version")
    return {k: str(ROOT / v) for k, v in d.items()}


def pick(words, models) -> tuple:
    names = {_plain(k): k for k in models}
    bad = Refused(f"no model {' '.join(words)!r}. Give a model and a version, such as `{next(iter(models))} latest` or "
                  f"`{next(iter(models))} V7`. The models: {', '.join(models)}")
    if not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", w) for w in words):
        raise bad
    words = [_plain(w) for w in words]
    name = next(iter(names))
    if words and not _VERSION.fullmatch(words[0]):
        # in one word, the number needs its letter, i or v: MD-V10 is another model than MD-V1
        found = [n for n in names if words[0] == n or re.fullmatch(r"latest|[iv][1-9]\d*", words[0].removeprefix(n))]
        if len(found) != 1:
            raise bad
        name = found[0]
        words = [w for w in (words[0].removeprefix(name), *words[1:]) if w]
    if len(words) > 1 or not all(_VERSION.fullmatch(w) for w in words):
        raise bad
    version = words[0] if words else "latest"
    return names[name], version if version == "latest" else int(version.lstrip("iv"))


class Follow:
    def __init__(self, league, name=None, log=print):
        self.league, self.name, self.log = league, name, log
        self.shared = {}                       # with its copies: {the newest file loaded: what load_model gave}
        self.file = self.label = self.sha = None

    def _load(self, file):
        from showdown_live.run import load_model
        from vespasian.league import names

        self.file = file                       # looked at once, whatever comes of it
        with _LOADING:
            got = self.shared.get(file)
            if got is None:
                got = load_model(names.number(file.stem), None, self.league, 0, self.name)
                self.shared.clear()
                self.shared[file] = got
        self.label, self.sha = got[1:]
        return got

    def _newest(self):
        from vespasian.league import sources

        try:
            return sources.newest(self.league)
        except sources.ModelSourceError as e:
            raise Refused(str(e)) from None

    def first(self):
        return self._load(self._newest())

    def newer(self):
        try:
            file = self._newest()
        except Refused:                        # league.json is being written: next time
            return None
        if file == self.file:
            return None
        before = self.sha
        try:
            got = self._load(file)
        except Refused as e:
            self.log(f"A newer version cannot be played, so {self.label} stays: {e}")
            return None
        return got if self.sha != before else None
