#!/bin/bash
# Makes this folder (the second one, with the new code) ready for tools/switch/mac-test.sh. V1 may go on training: everything
# here runs at the lowest priority, uses no GPU, and only reads the main folder.
#
#   tools/switch/mac-prepare.sh [--not-approved] [MAIN_FOLDER]
#
# MAIN_FOLDER: the folder V1 was launched from (default /Users/akhilvarma/Developer/vespasian). --not-approved: the new
# calculator has no approval in this commit yet; it is then loaded in verify mode.
# It may be run again: what is there already and right is kept. Exit 0 only when everything below went well.
# PREPARE_COMPARE_S=SECONDS: how long old and new are compared (default 600).
set -euo pipefail
unset CDPATH            # with it, cd could go elsewhere and print
HERE="$(cd "$(dirname "$0")/../.." && pwd -P)"
MODE=production
if [ "${1:-}" = "--not-approved" ]; then MODE=verify; shift; fi
case "${1:-}" in -*) echo "refused: unknown option $1" >&2; exit 2;; esac
MAIN="${1:-/Users/akhilvarma/Developer/vespasian}"
stop() { echo "refused: $*" >&2; exit 2; }
[ -d "$MAIN" ] || stop "there is no folder $MAIN"
MAIN="$(cd "$MAIN" && pwd -P)"
V1="$MAIN/runs/final/code"
case "$HERE/" in "$MAIN/"*) stop "this is the main folder, or lies in it; run it from the second folder";; esac
case "$MAIN/" in "$HERE/"*) stop "the main folder lies in this one";; esac
for x in .venv/bin/python node_modules calc/target/release/vespasian_calc.node encoder/target/release/vespasian_encoder.node; do
	[ -e "$V1/$x" ] || stop "V1's own code lacks $x ($V1)"
done
if [ -z "${PREPARE_NICE:-}" ]; then PREPARE_NICE=1 exec nice -n 19 "$HERE/tools/switch/mac-prepare.sh" $([ $MODE = verify ] && echo --not-approved) "$MAIN"; fi
cd "$HERE"
T0=$(date +%s)
step() { echo; echo "== $* ($(( ($(date +%s) - T0) / 60 )) min so far)"; }
copy() {  # copy SRC DST: a clone on the Mac's disk (no space until a file changes); DST appears whole or not at all
	mkdir -p "$(dirname "$2")"; rm -rf "$2.partial"
	if [ "$(uname)" = Darwin ]; then cp -cRp "$1" "$2.partial"; else cp -a "$1" "$2.partial"; fi
	mv "$2.partial" "$2"
}

step "packages, from V1's own copy"
for x in .venv node_modules; do
	if [ -e "$x" ]; then echo "$x is there"; else copy "$V1/$x" "$HERE/$x"; echo "$x copied"; fi
	for lock in uv.lock pnpm-lock.yaml; do cmp -s "$V1/$lock" "$lock" || stop "$lock differs from V1's: its packages do not fit this code"; done
done
PY="$HERE/.venv/bin/python"
export PYTHONPATH="$HERE" PYTHONSAFEPATH=1
"$PY" -c "import torch, numpy, vespasian, pathlib; assert pathlib.Path(vespasian.__file__).parent.parent == pathlib.Path('$HERE'), vespasian.__file__"

step "the calculator"
# Cargo's own files go to .cache/cargo, never into calc/: whatever lies in calc/ is part of the build's checksum.
if [ ! -d .cache/cargo ] && [ -d "$MAIN/.cache/cargo" ]; then copy "$MAIN/.cache/cargo" "$HERE/.cache/cargo"; fi
fits() { # fits ADDON HASHER: the add-on at this path was built from this folder's source
	[ -e "$1" ] && node -e "const a = require(process.argv[1]), h = require(process.argv[2]); process.exit(a.buildHash() === h.buildHash(process.argv[3]) ? 0 : 1)" "$HERE/$1" "$HERE/$2" "$HERE"
}
if "$PY" -c "
import subprocess, sys
from vespasian.calc import build as b
sys.exit(0 if (b.ROOT / b.ADDON).exists() and b._embedded_hash(b.ROOT / b.ADDON) == b.build_hash(b.ROOT) else 1)"; then echo "built already"
else "$PY" -m vespasian.calc.build; fi

step "the encoder"
E=encoder/target/release/vespasian_encoder.node; H=engine/src/encoder4/buildhash.js
if fits $E $H; then echo "there already"; else
	rm -f "$E"; copy "$V1/$E" "$HERE/$E"
	if fits $E $H; then echo "V1's own (its source is the same)"; else rm -f "$E"; "$PY" -m vespasian.rsenc.build; fi
fi

step "both load in $MODE mode"
node -e "require(process.argv[1] + '/engine/src/calc/binding').load({mode: '$MODE'}); require(process.argv[1] + '/engine/src/encoder4/index').load();" "$HERE" \
	|| stop "the add-ons do not load in $MODE mode$([ $MODE = production ] && echo ' (is the new calculator approved in this commit?)')"
echo yes

COMPARE_S="${PREPARE_COMPARE_S:-600}"
step "old against new on this Mac's own builds, $(( (COMPARE_S + 59) / 60 )) minutes"
OLD="$HERE/.cache/switch/old-code"
if [ ! -d "$OLD" ]; then copy "$V1" "$OLD"; fi          # a copy: nothing runs in V1's folder
passed() { # the last line of a harness, and the number of things it compared; stops at the first difference
	"$PY" - "$1" <<'PYEND'
import json, sys
d = json.loads(open(sys.argv[1]).read().strip().splitlines()[-1])
n = d["totals"]["actions"] if "totals" in d else d["compared"]
ok = d.get("passed", True) and not d.get("mismatches", 0) and n > 0
print(n)
if not ok:
    sys.exit(f"DIFFERENT: {json.dumps(d)[:2000]}")
PYEND
}
LOG="$HERE/.cache/switch/old-new.json"; S=$(( $(date +%s) % 100000000 )); GAMES=0; ACTIONS=0; CALLS=0; ROUND=0
END=$(( $(date +%s) + COMPARE_S ))
harness() { node "$@" > "$LOG" || { tail -c 2000 "$LOG"; stop "$1 did not run to its end"; }; }
while [ "$(date +%s)" -lt "$END" ]; do
	SRC=$(echo gen illusion stress | cut -d' ' -f$(( ROUND % 3 + 1 )))
	TOPIC=$(echo sweepMoves sweepAbilities sweepItems damagestep modifiers speed hpreads sweepSpecies | cut -d' ' -f$(( ROUND % 8 + 1 )))
	harness engine/src/harness/speed_games.js --old "$OLD" --games 5 --seed $(( S + ROUND )) --source "$SRC"
	N=$(passed "$LOG") || exit 1; GAMES=$(( GAMES + 5 )); ACTIONS=$(( ACTIONS + N ))
	harness engine/src/harness/speed_recheck.js --old "$OLD/calc/target/release/vespasian_calc.node" --part situations --topic "$TOPIC" \
		--n 60 --seed $(( S + ROUND ))
	N=$(passed "$LOG") || exit 1; CALLS=$(( CALLS + N ))
	ROUND=$(( ROUND + 1 ))
done
[ $ROUND -gt 0 ] || stop "nothing was compared"
echo "$GAMES games ($ACTIONS actions) and $CALLS calls to the calculator, seed $S: no difference"

step "short tests on the processor"
node --test engine/test/calc_narrow_order.test.js engine/test/calc_pack_generated.test.js engine/test/calc_state_kept.test.js \
	> .cache/switch/node-tests.txt 2>&1 || { tail -40 .cache/switch/node-tests.txt; stop "a test failed (.cache/switch/node-tests.txt)"; }
grep -E '^(#|ℹ) (pass|fail|skipped) ' .cache/switch/node-tests.txt || true       # (only for the eye: another Node may word it otherwise)
TESTS="tests/phase3/test_buildhash.py"
if [ $MODE = production ]; then       # these play with the approved calculator
	TESTS="$TESTS tests/phase5/test_actor_tape5.py tests/phase5/test_kept_tables5.py tests/phase5/test_flatadam5.py tests/phase5/test_plan_ahead5.py
		tests/phase5/test_model_switches5.py tests/phase6/test_trainer5.py"
else echo "(without the approval the actor's, the learner's and the trainer's tests are left out: they load the approved calculator)"; fi
"$PY" -m pytest -x -p no:cacheprovider -k "not mps and not on_the_gpu" $TESTS

C=$(git rev-parse HEAD)
step "ready"
[ -z "$(git status --porcelain)" ] || { git status --short | head; stop "this folder has changed or new files; the test wants it clean"; }
echo "When V1 is stopped:  cd $(printf %q "$HERE") && tools/switch/mac-test.sh --commit $C --main $(printf %q "$MAIN")$([ $MODE = verify ] && echo ' --not-approved')"
