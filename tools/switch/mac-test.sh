#!/bin/sh
# Is the new code really faster on this Mac? Run while V1 is stopped, after mac-prepare.sh:
#   tools/switch/mac-test.sh --commit SHA [--short]          (what it does: vespasian/bench/switch_trial.py)
unset CDPATH
cd "$(dirname "$0")/../.." || exit 1
exec .venv/bin/python -m vespasian.bench.switch_trial "$@"
