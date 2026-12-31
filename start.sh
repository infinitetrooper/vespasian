#!/bin/sh
# Resume a stopped run, or start a new one:  ./start.sh [RUN_DIR]  |  ./start.sh --new RUN_DIR [--model models/NAME.json] [--config PATH]
cd "$(dirname "$0")" || exit 1
exec .venv/bin/python -m vespasian.ops.ctl start "$@"
