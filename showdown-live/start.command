#!/bin/sh
# Start the bot on Showdown: double-click this in Finder. Options go to `showdown-live start` (docs/play.md).
cd "$(dirname "$0")/.." || exit 1
if [ ! -x .venv/bin/python ]; then
	echo "The project is not set up yet: see docs/setup.md."
	exit 1
fi
exec .venv/bin/python showdown-live start "$@"
