#!/bin/bash
# Makes this folder ready after a pull: it builds the calculator and the encoder when the pull changed their source.
# In the main folder that is all it does, and the Showdown bot and the trials (tools/speed, tools/learn) can then run from it.
# In a second folder (for tools/look-ahead/mac-test.sh) it also copies V1's packages, and only reads the main folder.
#
#   tools/look-ahead/mac-prepare.sh [MAIN_FOLDER]
#
# MAIN_FOLDER: the folder V1 was launched from (default /Users/akhilvarma/Developer/vespasian).
# It may be run again: what is there already and right is kept. Exit 0 only when everything below went well.
set -euo pipefail
unset CDPATH            # with it, cd could go elsewhere and print
HERE="$(cd "$(dirname "$0")/../.." && pwd -P)"
case "${1:-}" in -*) echo "refused: unknown option $1" >&2; exit 2;; esac
MAIN="${1:-/Users/akhilvarma/Developer/vespasian}"
stop() { echo "refused: $*" >&2; exit 2; }
[ -d "$MAIN" ] || stop "there is no folder $MAIN"
MAIN="$(cd "$MAIN" && pwd -P)"
V1="$MAIN/runs/final/code"
INPLACE=
if [ "$HERE" = "$MAIN" ]; then INPLACE=1; else
	case "$HERE/" in "$MAIN/"*) stop "this folder lies in the main folder";; esac
	case "$MAIN/" in "$HERE/"*) stop "the main folder lies in this one";; esac
fi
for x in .venv/bin/python node_modules calc/target/release/vespasian_calc.node; do
	[ -e "$V1/$x" ] || stop "V1's own code lacks $x ($V1)"
done
if [ -z "${PREPARE_NICE:-}" ]; then PREPARE_NICE=1 exec nice -n 19 "$HERE/tools/look-ahead/mac-prepare.sh" "$MAIN"; fi
cd "$HERE"
copy() {  # copy SRC DST: a clone on the Mac's disk (no space until a file changes); DST appears whole or not at all
	mkdir -p "$(dirname "$2")"; rm -rf "$2.partial"
	if [ "$(uname)" = Darwin ]; then cp -cRp "$1" "$2.partial"; else cp -a "$1" "$2.partial"; fi
	mv "$2.partial" "$2"
}
fits() { # fits ADDON HASHER: the add-on at this path was built from this folder's source
	[ -e "$1" ] && node -e "const a = require(process.argv[1]), h = require(process.argv[2]); process.exit(a.buildHash() === h.buildHash(process.argv[3]) ? 0 : 1)" "$HERE/$1" "$HERE/$2" "$HERE"
}

if [ -n "$INPLACE" ]; then
	for x in .venv/bin/python node_modules; do [ -e "$x" ] || stop "this folder has no $x (docs/setup.md)"; done
else
echo "== packages, from V1's own copy"
for lock in uv.lock pnpm-lock.yaml; do cmp -s "$V1/$lock" "$lock" || stop "$lock differs from V1's: its packages do not fit this code"; done
for x in .venv node_modules; do
	if [ -e "$x" ]; then echo "$x is there"; else copy "$V1/$x" "$HERE/$x"; echo "$x copied"; fi
done
fi
PY="$HERE/.venv/bin/python"
export PYTHONPATH="$HERE" PYTHONSAFEPATH=1
"$PY" -c "import torch, numpy, vespasian, pathlib; assert pathlib.Path(vespasian.__file__).parent.parent == pathlib.Path('$HERE'), vespasian.__file__"

echo "== the calculator and the encoder"
building() { # a new build under a trial would stop it, or change what it measures
	[ -z "$INPLACE" ] || "$PY" -c "
import sys
from vespasian.bench.chooser_trial import live_runs
live = live_runs()
if live: sys.exit('refused: a build is needed, and something runs from this project; stop it first:\n  ' + '\n  '.join(live))" || exit 2
}
if [ ! -d .cache/cargo ] && [ -d "$MAIN/.cache/cargo" ]; then copy "$MAIN/.cache/cargo" "$HERE/.cache/cargo"; fi
C=calc/target/release/vespasian_calc.node
calc_fits() { "$PY" -c "
import sys
from vespasian.calc import build as b
sys.exit(0 if (b.ROOT / b.ADDON).exists() and b._embedded_hash(b.ROOT / b.ADDON) == b.build_hash(b.ROOT) else 1)"; }
if ! calc_fits; then
	building
	rm -f "$C"; copy "$V1/$C" "$HERE/$C"
	if calc_fits; then echo "calculator: V1's own (its source is the same)"; else rm -f "$C"; "$PY" -m vespasian.calc.build; fi
fi
fits encoder/target/release/vespasian_encoder.node engine/src/encoder4/buildhash.js || { building; "$PY" -m vespasian.rsenc.build; }
node -e "require(process.argv[1] + '/engine/src/calc/binding').load({mode: 'production'}); require(process.argv[1] + '/engine/src/encoder4/index').load();" "$HERE" \
	|| stop "the add-ons do not load"

if [ -n "$INPLACE" ]; then echo "== ready. The bot with look-ahead: tools/look-ahead/mac-bot.sh"; exit 0; fi
echo "== short tests on the processor"
"$PY" -m pytest -q -x -p no:cacheprovider tests/lookahead/test_mac_trial.py tests/lookahead/test_select.py tests/lookahead/test_settings.py
[ -z "$(git status --porcelain)" ] || { git status --short | head; stop "this folder has changed or new files; the test wants it clean"; }
echo "== ready. When V1 is stopped:  cd $(printf %q "$HERE") && tools/look-ahead/mac-test.sh --main $(printf %q "$MAIN")"
