"""python -m vespasian.bot play | stop | live (docs/verification/phase-8.md, Part B).

    play   starts the pinned Showdown server, its page and the bot on this Mac (127.0.0.1 only), prints the page
           address and runs until Ctrl-C or `stop`
    stop   stops the session that `play` started in --runtime
    results  the saved games' results, open-sheet and closed-sheet games apart (closed-sheet games are off-training)
    live   the bot on a real Showdown server; refuses unless --confirm-live is given (exit 2). It plays challenges;
           with --ladder bo1|bo3 --confirm-ladder --max-games N --team FILE it plays N rated games (Bo3: sets) instead
"""
from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from pathlib import Path

DEFAULT_RUNTIME = "runs/bot/session"


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m vespasian.bot", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(q, live=False):
        which = q.add_mutually_exclusive_group()
        which.add_argument("--model", default="latest",
                           help="latest (default: the latest promoted version), v0 (random weights), golden (Phase 6's "
                                "golden fixture) or a stored version number")
        which.add_argument("--model-file", default=None,
                           help="a model file (.safetensors) to play instead; --league is then not used. Keep it in "
                                ".cache/models/, not in runs/, which clean-up wipes")
        q.add_argument("--league", default=None,
                       help="the league (training run) folder holding league.json and versions/V<n>.pt "
                            "(default runs/final, the final run's folder)")
        q.add_argument("--team", default=None, help="a packed team file (default: a generated team per game)")
        q.add_argument("--seed", type=int, default=0)
        q.add_argument("--runtime", default=DEFAULT_RUNTIME)
        q.add_argument("--games-dir", default=None, help="where finished games are saved (default <runtime>/games)")
        q.add_argument("--calc-mode", default="production", choices=("production", "verify"))
        q.add_argument("--top", action="store_true", default=False,
                       help="play the favourite move instead of drawing from the trimmed distribution")

    pl = sub.add_parser("play", help="local mode: server, page and bot on this Mac")
    common(pl)
    pl.add_argument("--no-page", action="store_true", help="start the server and the bot, not the page")
    pl.add_argument("--no-chat", action="store_true", help="the bot says no 'I think I win' lines")

    st = sub.add_parser("stop", help="stop the session in --runtime")
    st.add_argument("--runtime", default=DEFAULT_RUNTIME)

    rs = sub.add_parser("results", help="results so far, open-sheet and closed-sheet games apart")
    rs.add_argument("--runtime", default=DEFAULT_RUNTIME)
    rs.add_argument("--games-dir", default=None, help="the saved games' folder (default <runtime>/games)")

    lv = sub.add_parser("live", help="the bot on a real server (needs --confirm-live)")
    common(lv)
    lv.add_argument("--account", default="", help="the bot's Showdown account name")
    lv.add_argument("--confirm-live", action="store_true", help="required: you mean to connect to a real server")
    lv.add_argument("--chat-win-chance", action="store_true", help="say 'I think I win X%%' (off by default)")
    lv.add_argument("--server", default=None)
    lv.add_argument("--login-server", default=None)
    lv.add_argument("--ladder", choices=("bo1", "bo3"), default=None,
                    help="play rated ladder games instead of challenges (needs --confirm-ladder, --max-games, --team)")
    lv.add_argument("--confirm-ladder", action="store_true", help="required with --ladder: the account's rating changes")
    lv.add_argument("--max-games", type=int, default=None, help="with --ladder: how many rated games (bo3: sets)")
    lv.add_argument("--stop-grace-s", type=float, default=None,
                    help="with --ladder: how long an open game or set may still run after the first Ctrl-C (default "
                         "1200, bo3 3600); a second Ctrl-C ends at once")
    return p


def cmd_play(a) -> int:
    from livetest.session import LocalSession

    s = LocalSession(a.runtime, model=a.model, seed=a.seed, league=a.league, team=a.team, games_dir=a.games_dir,
                     calc_mode=a.calc_mode, page=not a.no_page, chat=not a.no_chat,
                     mode="top" if a.top else "trimmed", model_file=a.model_file)
    stop = {"now": False}
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.__setitem__("now", True))
    try:
        info = s.start(timeout=60)
    except BaseException as e:
        print(f"could not start: {e}", file=sys.stderr)
        s.stop()
        return 1
    if info["url"]:
        print(f"Open {info['url']} in your browser", flush=True)
    else:
        print(f"No page (--no-page). The server is at ws://127.0.0.1:{info['server_port']}/showdown/websocket",
              flush=True)
    print(f"The bot is online as {info['bot']}: challenge it in gen9championsvgc2026regmd or ...regmdbo3. "
          f"Press Ctrl-C (or run `python -m vespasian.bot stop`) to stop.", flush=True)
    try:
        while not stop["now"]:
            time.sleep(0.3)
            dead = [p for p in s.pids() if not _alive(p)]
            if dead:
                print(f"a process of the session ended by itself: {dead}", file=sys.stderr)
                break
    finally:
        left = s.stop()["left"]
        if left:
            print(f"still running after stop: {left}", file=sys.stderr)
        _print_results(s.games_dir)
    return 0


def _print_results(games_dir) -> None:
    from showdown_live.results import format_ladder_summary, format_summary, ladder_summary, summarize

    try:
        for line in format_summary(summarize(games_dir)):
            print(line, flush=True)
        for line in format_ladder_summary(ladder_summary(games_dir)):
            print(line, flush=True)
    except OSError as e:
        print(f"no results: {e}", file=sys.stderr)


def cmd_results(a) -> int:
    games = Path(a.games_dir) if a.games_dir else Path(a.runtime) / "games"
    if not games.is_dir():
        print(f"no saved games in {games}", file=sys.stderr)
        return 1
    _print_results(games)
    return 0


def _alive(pid: int) -> bool:
    from livetest.session import alive

    return alive(pid)


def cmd_stop(a) -> int:
    from livetest.session import read_session

    info = read_session(a.runtime)
    if info is None:
        print(f"no session in {a.runtime}", file=sys.stderr)
        return 1
    owner = info.get("owner")
    if not owner or not _alive(owner):
        (Path(a.runtime) / "session.json").unlink(missing_ok=True)
        print("the session's own process was already gone; its file was removed", file=sys.stderr)
        return 0
    os.kill(owner, signal.SIGTERM)
    end = time.time() + 60
    while time.time() < end and _alive(owner):
        time.sleep(0.2)
    if _alive(owner):
        print("the session did not stop within 60 s", file=sys.stderr)
        return 1
    print("stopped")
    return 0


def cmd_live(a) -> int:
    from showdown_live import run as live
    from vespasian.league import sources

    try:
        password = live.preflight(confirm=a.confirm_live, account=a.account, env=os.environ)
        cfg = live.LiveConfig(a.server or live.DEFAULT_SERVER, a.login_server or live.DEFAULT_LOGIN_SERVER, a.account,
                              allow_remote=True, chat_win_chance=a.chat_win_chance)
        ladder = live.ladder_preflight(a.ladder, confirm=a.confirm_ladder, max_games=a.max_games, team=a.team,
                                       stop_grace_s=a.stop_grace_s)
    except live.LiveRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    runtime = Path(a.runtime)
    games_dir = a.games_dir or runtime / "games"
    try:
        code = live.run(cfg, password=password, model=a.model, league=a.league, games_dir=games_dir,
                        runtime=runtime, calc_mode=a.calc_mode, mode="top" if a.top else "trimmed", seed=a.seed,
                        team=a.team, ladder=ladder, model_file=a.model_file)
    except sources.ModelSourceError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    if ladder and code != 3:
        _print_results(games_dir)
    return code


def _own_code(a, argv) -> None:
    """A version of a pinned run (ops/pin.py) is played with the run's own code: the project folder's may have moved on
    to other model inputs. Folders are named whole, so games are saved where they always were."""
    from vespasian.league.sources import DEFAULT_LEAGUE
    from vespasian.ops import pin

    if a.cmd not in ("play", "live") or getattr(a, "model_file", None) \
            or str(a.model).strip().lower() in ("v0", "0", "golden"):
        return
    league = Path(a.league or DEFAULT_LEAGUE).resolve()
    whole = {"--league": league, "--runtime": a.runtime, "--games-dir": a.games_dir, "--team": a.team}
    pin.hand_over(league, "vespasian.bot",
                  [*argv, *(x for k, v in whole.items() if v for x in (k, str(Path(v).resolve())))])


def main(argv=None) -> int:
    from vespasian.ops import pin

    argv = sys.argv[1:] if argv is None else list(argv)
    a = parser().parse_args(argv)
    try:
        _own_code(a, argv)
    except pin.PinError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    return {"play": cmd_play, "stop": cmd_stop, "live": cmd_live, "results": cmd_results}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
