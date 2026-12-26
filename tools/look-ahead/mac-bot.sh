#!/bin/sh
# The Showdown bot with look-ahead, from this folder:
#   tools/look-ahead/mac-bot.sh [VERSION] [options of `showdown-live start`]        (default V8, 1 turn; docs/look-ahead-bot.md)
# TURNS=N: how far it looks (1 to 3). The same as showdown-live/start.command MD-V1 V8 --look-ahead 1.
# The bot that is running must be stopped first. Stop this one with showdown-live/stop.command, or Ctrl-C.
unset CDPATH
cd "$(dirname "$0")/../.." || exit 1
V=V8
case "${1:-}" in [Vv][0-9]*|latest) V="$1"; shift;; esac
exec showdown-live/start.command MD-V1 "$V" --look-ahead "${TURNS:-1}" "$@"
