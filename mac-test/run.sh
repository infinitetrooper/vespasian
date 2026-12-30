#!/bin/sh
# From the main checkout: sh run.sh <results folder, which holds pace.py> first | room | full
# first: V3's whole trainer in a few settings, about 30 minutes. full: V2 against V3 in games, about 2 hours.
# Everything it builds is in one temporary folder that is gone at the end. Offline: a missing crate is an error, not a download.
set -e
main=$PWD; out=$1; mode=$2; RUN=$main/runs/md-v2
CODE=bc5d06e        # main with PRs 47, 49, 50, 51, 52, and 56
PY=$main/.venv/bin/python; export PYTHONDONTWRITEBYTECODE=1 VESPASIAN_CALC_VERIFY=1
T=$(mktemp -d /tmp/v3-real.XXXXXX); trap 'cd /; rm -rf "$T"' EXIT INT TERM
state() { git -C "$main" status --porcelain | shasum; (cd "$RUN" && ls -lR league.json run-config.json rolling versions checks 2>/dev/null | shasum); }
before=$(state)
export TMPDIR=$T; git clone -q --shared . "$T/v3"; cd "$T/v3"
git checkout -q "$CODE"; git log --oneline -1
ln -s "$main/node_modules" node_modules
mkdir "$T/cargo"; cp -R "$main/.cache/cargo/registry" "$T/cargo/"; export CARGO_HOME="$T/cargo" CARGO_NET_OFFLINE=true
mkdir -p .cache; ln -s "$T/cargo" .cache/cargo        # (the calculator's build looks only there)
for m in rsbattles rschooser rsinputs calc; do "$PY" -m vespasian.$m.build > "$T/build.txt" 2>&1 || { tail -40 "$T/build.txt"; exit 1; }; done
mkdir -p encoder/target/release; cp "$main"/encoder/target/release/*.node encoder/target/release/
v3() { name=$1; games=$2; shift 2; (cd "$T/v3"; "$PY" "$out/pace.py" v3 --run "$RUN" --games "$games" --out "$out/$name.json" "$@") 2>&1 | tee "$out/$name.txt"; }
v2() { name=$1; games=$2; shift 2; (cd "$RUN/code"; "$PY" "$out/pace.py" v2 --run "$RUN" --games "$games" --out "$out/$name.json" "$@") 2>&1 | tee "$out/$name.txt"; }
if [ "$mode" = first ]; then
  v3 first-2-threads 60000 --self-test 400
  v3 first-3-threads 40000 --set '{"threads": 3}'
  v3 first-1-thread 40000 --set '{"threads": 1}'
  v3 first-2-threads-4096 40000 --set '{"in_flight": 4096}'
  v3 first-all-decisions 24000 --set '{"keep": 1}'
elif [ "$mode" = room ]; then
  for i in 1 2; do for r in 0 1024; do v3 room-$r-$i 25000 --set "{\"room\": $r, \"slices\": 8}"; done; done
else
  v2 full-v2-a 25000 --self-test 400; sleep 300
  v3 full-v3-a 250000 --self-test 400 ${V3_SET:+--set "$V3_SET"}; sleep 300
  v3 full-v3-b 250000 ${V3_SET:+--set "$V3_SET"}; sleep 300
  v2 full-v2-b 25000
fi
after=$(state); [ "$before" = "$after" ] && echo "V2's files and the checkout are as before" || echo "CHANGED: look at V2's files or the checkout"
