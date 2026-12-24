#!/bin/sh
# Stop a run cleanly; ./start.sh resumes it from its last save:  ./stop.sh [RUN_DIR]
cd "$(dirname "$0")" || exit 1
exec .venv/bin/python -m vespasian.ops.ctl stop "$@"
