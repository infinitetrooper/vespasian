#!/bin/bash
# Is training faster when the GPU and the processor share the learner's work? Run by hand while no training runs:
#   tools/speed/mac-trial.sh [--quick] [--dry-run] [--parts 1,2,3] [--arms ASCPA] [--split split50-4] [--minutes M] [--run FOLDER]
# (what it does: docs/speed-trial.md, vespasian/bench/speed_trial.py or --help). It refuses while a run is live, never stops,
# starts or changes one, and removes what it made except its table.
# SPEED_TRIAL_PYTHON: another Python than this folder's .venv (tests).
unset CDPATH
cd "$(dirname "$0")/../.." || exit 1
PY="${SPEED_TRIAL_PYTHON:-.venv/bin/python}"
command -v "$PY" > /dev/null || { echo "refused: this folder has no $PY (docs/setup.md)" >&2; exit 2; }
for x in node_modules calc/target/release/vespasian_calc.node encoder/target/release/vespasian_encoder.node; do
	[ -e "$x" ] || { echo "refused: this folder lacks $x (docs/setup.md)" >&2; exit 2; }
done
export PYTHONPATH="$PWD" PYTHONSAFEPATH=1
exec "$PY" -m vespasian.bench.speed_trial "$@"
