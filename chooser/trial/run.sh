#!/bin/sh
# Run from the main checkout: sh run.sh <this branch's commit> <weights .pt> <folder for the printed results>. Leaves nothing but them.
set -e
main=$PWD; T=$(mktemp -d /tmp/v3-choose-repo.XXXXXX); trap 'cd /; rm -rf "$T"' EXIT INT TERM
git archive "$1" | tar -x -C "$T"
for d in calc encoder; do mkdir -p "$T/$d/target/release"; cp $d/target/release/*.node "$T/$d/target/release/"; done
ln -s "$main/node_modules" "$T/node_modules"
cd "$T"; mkdir run; mv chooser/trial/* run/; PY="$main/.venv/bin/python"
$PY run/timers.py "$T"; $PY -m vespasian.rschooser.build 2>&1 | tail -1
cc -O3 -mcpu=apple-m1 run/amx.c -o run/amx && run/amx 2>&1 | tee "$3/probe.txt"
$PY run/mac_choose.py --repo "$T" --weights "$2" 2>&1 | tee "$3/choose.txt"
