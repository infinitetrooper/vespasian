"""python showdown-live play | start [MODEL] [VERSION] | results        (showdown-live/README.md)

    play      a downloaded model against you, on this computer only: no account, no password. Downloads the model the
              first time, and does what is missing of the project's setup
    start     the bot on Pokemon Showdown, from this folder's .env and team.txt, and on vgc.bot too when the .env one folder
              up (the project's) holds VGC_BOT_TOKEN; `--only showdown` or `--only vgc` plays on one of them. `start MD-V1 latest` plays the newest
              promoted version and changes to a newer one by itself, between games; `start MD-V1 V7` stays with that
              version; without a name it is the first model in models.json, latest. It plays rated games and takes
              challenges, one game at a time, until Ctrl-C (or --max-games). A lost connection is made again.
              The first Ctrl-C, or closing the terminal, finishes the open game; the second Ctrl-C leaves at once
    results   the saved games' results, per model
"""
from __future__ import annotations

import argparse
import math
import os
import re
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parents[1]


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python showdown-live", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    home = {"default": str(HOME), "help": "the folder with .env, team.txt and games/ (default: showdown-live)"}

    pl = sub.add_parser("play", help="play against a published model on this computer; no account needed")
    pl.add_argument("which", nargs="?", metavar="MODEL", help="a model in published.json, such as MD-V1 (default: the first)")
    pl.add_argument("--model-file", default=None, help="a model file (.safetensors) you already have; nothing is downloaded")
    pl.add_argument("--team", default=None, help="a file with the bot's team, as Showdown's export text (default: a new "
                                                 "one for every game, from Pokémon it knows)")
    pl.add_argument("--no-browser", action="store_true", help="only print the address")

    st = sub.add_parser("start", help="put the bot online")
    st.add_argument("which", nargs="*", metavar="MODEL VERSION",
                    help="a model in models.json and `latest` (default) or a version: MD-V1 latest, MD-V1 V7, MD-V2 I8")
    which = st.add_mutually_exclusive_group()
    which.add_argument("--model", default=None,
                       help="for development: latest, v0 (random weights), golden (Phase 6's "
                            "golden fixture) or a stored version number")
    which.add_argument("--model-file", default=None,
                       help="a model file (.safetensors) to play instead; --league is then not used")
    st.add_argument("--league", default=None,
                    help="the training run's folder, holding league.json and iterations/I<n>.pt (default runs/final); it "
                         "is only read")
    st.add_argument("--format", choices=("bo1", "bo3"), default=None,
                    help="the format of the rated games (default bo1); challenges are taken in both")
    st.add_argument("--only", choices=("showdown", "vgc"), default=None,
                    help="play on this site only (default: on both, once VGC_BOT_TOKEN is in the project's .env). --format, --open, "
                         "--close and --challenges-only are about Showdown; vgc.bot picks its own ladders")
    sheets = st.add_mutually_exclusive_group()
    sheets.add_argument("--open", "--open-team-sheets", dest="sheets", action="store_const", const="open",
                        help="only games with open team sheets: best of three, rated and challenges (default: both kinds)")
    sheets.add_argument("--close", "--closed", "--closed-team-sheets", dest="sheets", action="store_const", const="closed",
                        help="only games with closed team sheets: best of one, where the bot says no to open ones")
    st.add_argument("--challenges-only", action="store_true", help="no rated games")
    st.add_argument("--max-games", type=int, default=None,
                    help="end after so many finished games or sets of either kind, on each site (default: no limit)")
    st.add_argument("--chat-win-chance", action="store_true", help="say 'I think I win X%%' (off by default)")
    st.add_argument("--top", action="store_true",
                    help="play the favourite move instead of drawing from the trimmed distribution")
    st.add_argument("--look-ahead", default=None, metavar="DEPTH|KEY=VALUE,...|off",
                    help="play a few turns of each choice out before choosing: one turn, or a depth from 1 to 3, or settings such as "
                         "depth=2,worlds=2,budget_ms=5000 (default: what the model's own settings say, else off)")
    st.add_argument("--seed", type=int, default=0)
    st.add_argument("--calc-mode", default="production", choices=("production", "verify"))
    st.add_argument("--stop-grace-s", type=float, default=None,
                    help="how long an open game may still run after the first Ctrl-C (default 1200, a Bo3 set 3600)")
    st.add_argument("--home", **home)
    st.add_argument("--server", default=None, help="for tests: a Showdown server on this computer")
    st.add_argument("--login-server", default=None, help="for tests: its login server")
    st.add_argument("--vgc-server", default=None, help="for tests: a stand-in for vgc.bot on this computer")
    st.add_argument("--backoff-s", default=None, help=argparse.SUPPRESS)      # for tests, as is the next one
    st.add_argument("--quiet-s", type=float, default=None, help=argparse.SUPPRESS)

    rs = sub.add_parser("results", help="results so far, per model")
    rs.add_argument("--home", **home)
    return p


def parse(argv=None) -> argparse.Namespace:
    """A version may be written like an option: `--latest`, `-latest`, `--i8`, `--v7`; `--look-ahead` needs no value."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--look-ahead" in argv:              # alone it is one turn. It goes last, so that it may stand before a version
        i = argv.index("--look-ahead")
        has = re.fullmatch(r"\d+|off|.*=.*", (argv[i + 1:] or [""])[0].strip())
        argv = [*argv[:i], *argv[i + 1 + bool(has):], f"--look-ahead={argv[i + 1] if has else 1}"]
    return parser().parse_args([re.sub(r"(?i)^--?(?=(latest|[iv]\d+)$)", "", x) for x in argv])


def _say(text, err: bool = False) -> None:
    """Prints a line. A terminal that was closed must not end a session with a game open: from then on, nothing is
    printed (bot.log still has it)."""
    out = sys.stderr if err else sys.stdout
    try:
        print(f"{text}\n", end="", file=out, flush=True)      # in one piece: two sites print at once
    except (OSError, ValueError):
        null = open(os.devnull, "w")
        if err:
            sys.stderr = null
        else:
            sys.stdout = null


def _pauses(text) -> list[float]:
    from showdown_live import Refused

    try:
        steps = [float(x) for x in text.split(",")]
    except ValueError:
        steps = []
    if not steps or not all(math.isfinite(x) and x >= 0 for x in steps):
        raise Refused(f"--backoff-s {text!r} is not a list of seconds, such as 5,10,20")
    return steps


def _print_results(home) -> None:
    from showdown_live.results import format_by_model, format_vgc
    from showdown_live.run import VGC_GAMES

    for line in [*format_by_model(Path(home) / "games"), *format_vgc(Path(home) / VGC_GAMES)]:
        _say(line)


def _nice() -> None:
    try:
        os.nice(10)                     # training on the same computer goes first
    except OSError as e:
        _say(f"warning: could not lower this process's priority: {e}", err=True)


def cmd_start(a) -> int:
    import torch

    from showdown_live import Refused, models, run
    from showdown_live.env import read_env, read_vgc
    from vespasian.league.sources import DEFAULT_LEAGUE

    _nice()
    home, team = Path(a.home).resolve(), Path(a.home).resolve() / "team.txt"
    try:
        server, login_server = (None, None) if a.only == "vgc" else run.addresses(a.server, a.login_server, os.environ)
        env = home.parent / ".env"
        vgc = None if a.only == "showdown" else read_vgc(env)
        if a.only == "vgc" and not vgc:
            raise Refused(f"no VGC_BOT_TOKEN in {env}")
        vgc_server = vgc and run.vgc_address(a.vgc_server, a.server, os.environ)
        if a.max_games is not None and a.max_games < 1:
            raise Refused("--max-games is a whole number, 1 or more")
        if a.stop_grace_s is not None and not a.stop_grace_s >= 0:
            raise Refused("--stop-grace-s is a number of seconds, 0 or more")
        fmt = run.rated_format(a.format, a.sheets)
        steps = _pauses(a.backoff_s) if a.backoff_s is not None else run.BACKOFF_S
        dev = a.model is not None or a.model_file or a.league
        if a.which and dev:
            raise Refused("a model's name goes without --model, --model-file and --league")
        release, version, folder = None, a.model or "latest", a.league or str(DEFAULT_LEAGUE)
        if not dev:
            listed = models.read_models()
            release, version = models.pick(a.which, listed)
            folder = listed[release]
        league = Path(folder).resolve()
        if home.is_relative_to(league):
            raise Refused(f"--home {home} is inside the league folder {league}, which the bot never writes to")
        name, password, warnings = (None, None, []) if a.only == "vgc" else read_env(home / ".env")
        for w in [*warnings, *(vgc[2] if vgc_server else [])]:
            _say(f"warning: {w}", err=True)
        run.check_team(team)
        follow = models.Follow(folder, release, _say) if version == "latest" and not a.model_file else None
        model, label, sha = follow.first() if follow else run.load_model(version, a.model_file, folder, a.seed, release)
        look = None
        if a.look_ahead is not None or getattr(model, "look_ahead", None):
            from showdown_live import look_ahead

            look = look_ahead.settings(a.look_ahead, getattr(model, "look_ahead", None), model)
        torch.set_num_threads(1)              # so small a model is quicker on one thread, and takes half the processor time
        code = run.run(run.LiveConfig(server, login_server, name, a.chat_win_chance) if server else None, password=password,
                       vgc=run.LiveConfig(vgc_server, None, vgc[0]) if vgc_server else None,
                       vgc_token=vgc[1] if vgc_server else None, model=model,
                       label=label, sha=sha, home=home, team=team, fmt=fmt, sheets=a.sheets, rated=not a.challenges_only,
                       max_games=a.max_games, stop_grace_s=a.stop_grace_s, calc_mode=a.calc_mode,
                       mode="top" if a.top else "trimmed", seed=a.seed, steps=steps,
                       quiet_s=a.quiet_s, look_ahead=look, log=_say, follow=follow)
    except Refused as e:
        _say(f"refused: {e}", err=True)
        return 2
    if code in (0, 1):
        _print_results(home)
    return code


def cmd_play(a) -> int:
    from showdown_live import Refused, local, run
    from vespasian.ops import bootstrap

    try:
        if a.model_file and a.which:
            raise Refused("--model-file goes without a model's name")
        _, repo, revision = local.published(a.which)
        if a.model_file and not Path(a.model_file).is_file():
            raise Refused(f"no such file: {a.model_file}")
        if not bootstrap.check()["ok"] and bootstrap.setup(log=_say):
            return 1
        if a.team:
            run.check_team(a.team)
        file = a.model_file or local.fetch(repo, revision, log=_say, token=os.environ.get("HF_TOKEN"))
        return local.play(file, team=a.team, browser=not a.no_browser, seed=int.from_bytes(os.urandom(4)), log=_say)
    except (Refused, ValueError) as e:                      # ValueError: the model file's own words
        _say(f"refused: {e}", err=True)
        return 2
    except KeyboardInterrupt:                               # during the setup or the download
        _say("Stopped.")
        return 0


def cmd_results(a) -> int:
    _print_results(a.home)
    return 0


def main(argv=None) -> int:
    a = parse(argv)
    return {"play": cmd_play, "start": cmd_start, "results": cmd_results}[a.cmd](a)
