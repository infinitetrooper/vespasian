#!/bin/sh
# On the Mac, from the main checkout:  I2=... I10=... NIGHT_COMMIT=... sh tmp/night/judge.sh      Waits for the morning's other tests, then lets the night's models play each other.
set -eu
main=$PWD; W=$main/tmp/night; PY=$main/.venv/bin/python; export PYTHONDONTWRITEBYTECODE=1 VESPASIAN_CALC_VERIFY=1 TMPDIR=$W/t
[ -f "$main/models/md-v2.json" ] && [ -f "$W/judge.py" ] && [ -f "$I2" ] && [ -f "$I10" ] || { echo "start it in the repo's top folder, with I2 and I10"; exit 1; }
mkdir -p "$W/t"; rm -f "$W/judged"
state() { git -C "$main" status --porcelain | shasum; }
before=$(state); trap 'cd "$main"; rm -rf "$W/clone" "$W/cargo" "$W/t"; [ "$before" = "$(state)" ] && echo "the checkout is as before" || echo "CHANGED: look at git status"; date > "$W/judged"' EXIT
trap 'exit 1' INT TERM
until [ -n "${JUDGE_NOW:-}" ] || [ -f "$main/tmp/ne.done" ] || [ -f "$main/tmp/ne.stopped" ]; do sleep 20; done
echo "started $(date)"
rm -rf "$W/clone" "$W/cargo"; git clone -q --shared "$main" "$W/clone"; cd "$W/clone"
[ ! -f "$W/night.bundle" ] || git fetch -q "$W/night.bundle" night; git checkout -q --detach "${NIGHT_COMMIT:-FETCH_HEAD}"; git log --oneline -1
ln -s "$main/node_modules" node_modules; mkdir -p "$W/cargo" .cache; cp -R "$main/.cache/cargo/registry" "$W/cargo/"; ln -s "$W/cargo" .cache/cargo; export CARGO_HOME="$W/cargo" CARGO_NET_OFFLINE=true
for m in rsbattles rschooser rsinputs calc; do "$PY" -m vespasian.$m.build > "$W/build.txt" 2>&1 || { tail -40 "$W/build.txt"; exit 1; }; done
mkdir -p encoder/target/release; cp "$main"/encoder/target/release/*.node encoder/target/release/
"$PY" "$W/judge.py" --repo "$W/clone" --out "$W/results" --i2 "$I2" --i10 "$I10" --jobs "${JOBS:-8}"
