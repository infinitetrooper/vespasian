#!/bin/sh
# Show whether a run is going, and how it is doing:  ./status.sh [RUN_DIR]
cd "$(dirname "$0")" || exit 1
exec .venv/bin/python -m vespasian.ops.ctl status "$@"
