#!/bin/sh
# Play against a published Vespasian model on this computer: ./play.sh   (options: docs/play.md)
cd "$(dirname "$0")" || exit 1
if ! command -v uv >/dev/null; then
	echo "uv is missing. Install it from https://docs.astral.sh/uv/ and run this again." >&2
	exit 1
fi
exec uv run python showdown-live play "$@"
