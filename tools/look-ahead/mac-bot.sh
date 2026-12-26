#!/bin/sh
# The Showdown bot with look-ahead, from this second folder, with the main folder's account, team, model and saved games:
#   tools/look-ahead/mac-bot.sh [VERSION] [options of `showdown-live start`]        (default V8, 1 turn; docs/look-ahead-bot.md)
# MAIN=FOLDER: the main folder (default /Users/akhilvarma/Developer/vespasian). TURNS=N: how far it looks (1 to 3).
# The bot that is running must be stopped first. Stop this one with the main folder's showdown-live/stop.command, or Ctrl-C.
unset CDPATH
cd "$(dirname "$0")/../.." || exit 1
MAIN="${MAIN:-/Users/akhilvarma/Developer/vespasian}"
[ -x .venv/bin/python ] || { echo "refused: run tools/look-ahead/mac-prepare.sh first" >&2; exit 2; }
[ -f "$MAIN/showdown-live/.env" ] || { echo "refused: there is no $MAIN/showdown-live/.env" >&2; exit 2; }
V=V8
case "${1:-}" in [Vv][0-9]*|latest) V="$1"; shift;; esac
mkdir -p runs
[ -e runs/final ] || ln -s "$MAIN/runs/final" runs/final       # the bot only reads it
[ "$(cd runs/final && pwd -P)" = "$(cd "$MAIN/runs/final" && pwd -P)" ] || { echo "refused: runs/final here is not $MAIN/runs/final" >&2; exit 2; }
export PYTHONPATH="$PWD" PYTHONSAFEPATH=1
exec .venv/bin/python showdown-live start MD-V1 "$V" --look-ahead "${TURNS:-1}" --home "$MAIN/showdown-live" "$@"
