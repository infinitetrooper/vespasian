#!/bin/sh
# On the Mac, from the main checkout:  sh tmp/night/night.sh        (tmp/night holds night.py, arms.json, this file, and night.bundle; or NIGHT_COMMIT names a commit the main checkout already has)
# Waits for tmp/final.done or tmp/final.stopped (the launch rehearsal's sign) and for no training process, then plays the pairs of night.py until 09:45.
# Everything it writes is in tmp/night. At the end the clone is gone; results stay in tmp/night/results until they are copied, and tmp/night/ended says so.
set -eu
main=$PWD; W=$main/tmp/night; PY=$main/.venv/bin/python; export PYTHONDONTWRITEBYTECODE=1 VESPASIAN_CALC_VERIFY=1 TMPDIR=$W/t
[ -f "$main/models/md-v2.json" ] && [ -f "$W/night.py" ] || { echo "start it in the repo's top folder"; exit 1; }
mkdir -p "$W/t" "$W/results"; rm -f "$W/ended"
state() { git -C "$main" status --porcelain | shasum; }
before=$(state); trap 'cd "$main"; rm -rf "$W/clone" "$W/cargo" "$W/t"; [ "$before" = "$(state)" ] && echo "the checkout is as before" || echo "CHANGED: look at git status"; date > "$W/ended"' EXIT
trap 'exit 1' INT TERM
busy() { "$PY" -c 'import sys; from vespasian.ops import ctl; sys.exit(0 if ctl.processes() else 1)'; }
until { [ -f "$main/tmp/final.done" ] || [ -f "$main/tmp/final.stopped" ]; } && ! busy; do sleep 30; done
rm -f "$main/tmp/final.done" "$main/tmp/final.stopped"; echo "started $(date)"
rm -rf "$W/clone" "$W/cargo"; git clone -q --shared "$main" "$W/clone"; cd "$W/clone"
[ ! -f "$W/night.bundle" ] || git fetch -q "$W/night.bundle" night; git checkout -q --detach "${NIGHT_COMMIT:-FETCH_HEAD}"; git log --oneline -1
ln -s "$main/node_modules" node_modules; mkdir -p "$W/cargo" .cache; cp -R "$main/.cache/cargo/registry" "$W/cargo/"; ln -s "$W/cargo" .cache/cargo; export CARGO_HOME="$W/cargo" CARGO_NET_OFFLINE=true
for m in rsbattles rschooser rsinputs calc; do "$PY" -m vespasian.$m.build > "$W/build.txt" 2>&1 || { tail -40 "$W/build.txt"; exit 1; }; done
mkdir -p encoder/target/release; cp "$main"/encoder/target/release/*.node encoder/target/release/
"$PY" "$W/night.py" --repo "$W/clone" --out "$W/results" --arms "$W/arms.json" --minutes "${NIGHT_MINUTES:-74}" --until "${NIGHT_UNTIL:-09:45}" ${NIGHT_MORE:-}
