#!/bin/sh
# From the main checkout: sh run.sh <new chooser commit> <game maker commit> <learner commit> <weights .pt> <folder with mac_mix.py and mac_bench.py> <old chooser commit>
# Everything it builds is in one temporary folder that is gone at the end. Offline: a missing crate is an error, not a download.
set -e
main=$PWD; T=$(mktemp -d /tmp/v3-mix-repo.XXXXXX); trap 'cd /; rm -rf "$T"' EXIT INT TERM
mkdir "$T/a" "$T/b" "$T/c" "$T/o"; git archive "$6" | tar -x -C "$T/o"; git archive "$3" | tar -x -C "$T/c"; git archive "$1" | tar -x -C "$T/a"; git archive "$2" | tar -x -C "$T/b"
PY=${PY:-$main/.venv/bin/python}
C=${CARGO_HOME:-$main/.cache/cargo}; mkdir "$T/cargo"; cp -R "$C/registry" "$T/cargo/"
export CARGO_HOME="$T/cargo" CARGO_NET_OFFLINE=true PYTHONDONTWRITEBYTECODE=1
(cd "$T/a"; "$PY" -m vespasian.rschooser.build) > "$T/build.txt" 2>&1 || { tail -40 "$T/build.txt"; exit 1; }
(cd "$T/o"; "$PY" -m vespasian.rschooser.build) > "$T/build.txt" 2>&1 || { tail -40 "$T/build.txt"; exit 1; }
(cd "$T/b"; "$PY" -m vespasian.rsbattles.build) > "$T/build.txt" 2>&1 || { tail -40 "$T/build.txt"; exit 1; }
mkdir "$T/run"; cp "$5/mac_mix.py" "$T/run/"; cp "$5/mac_bench.py" "$5/pool.xz" "$T/run/"
"$PY" "$T/run/mac_mix.py" --repo "$T/a" --old "$T/o" --games "$T/b" --learner "$T/c" --weights "$4" $SMOKE 2>&1
