#!/bin/sh
# Does look-ahead help V1, in play and in training? Run while V1 is stopped, after mac-prepare.sh:
#   tools/look-ahead/mac-test.sh [--only play|learn] [--hours 4]      (what it does: docs/look-ahead-mac-test.md)
unset CDPATH
cd "$(dirname "$0")/../.." || exit 1
exec .venv/bin/python -m vespasian.bench.look_ahead_trial "$@"
