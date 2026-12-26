#!/bin/bash
# Does a bigger pile of games per update make the model learn more? Run by hand while no training runs:
#   tools/learn/mac-trial.sh [--arms ABCD] [--hours H] [--resume FOLDER] [--dry-run]
# (what it does, and the arms: docs/learn-trial.md, vespasian/bench/learn_trial.py, or --help). All four arms take about 8 and
# a half hours. It refuses while a run is live, and never stops, starts or changes one.
# This folder needs its packages and add-ons: the main folder has them; tools/switch/mac-prepare.sh makes a second one ready.
# LEARN_TRIAL_PYTHON: another Python than this folder's .venv (tests).
unset CDPATH
cd "$(dirname "$0")/../.." || exit 1
PY="${LEARN_TRIAL_PYTHON:-.venv/bin/python}"
command -v "$PY" > /dev/null || { echo "refused: this folder has no $PY (tools/switch/mac-prepare.sh makes a folder ready)" >&2; exit 2; }
for x in node_modules calc/target/release/vespasian_calc.node encoder/target/release/vespasian_encoder.node; do
	[ -e "$x" ] || { echo "refused: this folder lacks $x (tools/switch/mac-prepare.sh makes a folder ready)" >&2; exit 2; }
done
export PYTHONPATH="$PWD" PYTHONSAFEPATH=1
exec "$PY" -m vespasian.bench.learn_trial "$@"
