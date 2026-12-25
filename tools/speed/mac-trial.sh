#!/bin/bash
# How much faster are the new speed switches on this Mac? Run by hand while training is paused:
#   tools/speed/mac-trial.sh [--quick] [--arms ABC] [--minutes M] [--run RUN_FOLDER] [--dry-run]
# (what it does, and the arms: vespasian/bench/speed_trial.py, or --help). All seven arms take about 70 minutes, --quick about
# 30. It refuses while a run is live, and never stops, starts or changes one.
# This folder needs its packages and add-ons: the main folder has them; tools/switch/mac-prepare.sh makes a second one ready.
# SPEED_TRIAL_PYTHON: another Python than this folder's .venv (tests).
unset CDPATH
cd "$(dirname "$0")/../.." || exit 1
PY="${SPEED_TRIAL_PYTHON:-.venv/bin/python}"
command -v "$PY" > /dev/null || { echo "refused: this folder has no $PY (tools/switch/mac-prepare.sh makes a folder ready)" >&2; exit 2; }
for x in node_modules calc/target/release/vespasian_calc.node encoder/target/release/vespasian_encoder.node; do
	[ -e "$x" ] || { echo "refused: this folder lacks $x (tools/switch/mac-prepare.sh makes a folder ready)" >&2; exit 2; }
done
export PYTHONPATH="$PWD" PYTHONSAFEPATH=1
exec "$PY" -m vespasian.bench.speed_trial "$@"
