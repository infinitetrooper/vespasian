#!/usr/bin/env bash
# The V2 regression: every pytest file under tests/ and showdown-live/tests/, and every node test under engine/test/ and
# showdown-live/tests/, in parallel parts, with the failing test names compared to docs/verification/v2/baseline-failing.txt.
#
#   tools/v2/regress.sh [--jobs N] [--retry] [--out DIR] [--write-baseline FILE] [PATH ...]
#
#   PATH              test files or folders (from the repo root), or one pytest test id (file.py::test); default: all
#   --jobs N          parallel parts (default 3); the files listed as serial in regress.py run alone after them
#   --retry           run each file with a new failure once more, alone; a test that passes then is reported as FLAKY
#                     and does not count (off by default)
#   --out DIR         logs and results (default: a new folder in the repo's tmp/; delete it when you are done)
#   --write-baseline  also write the failing names to FILE (used once, for the baseline)
#
# VESPASIAN_CALC_VERIFY=1 is set for every test unless the variable is set already: the calculator build of this branch is
# not approved yet, and without it production loading refuses it (baseline.md). To run as production does, set it empty:
#   VESPASIAN_CALC_VERIFY= tools/v2/regress.sh
#
# Exit 0: no failure outside the baseline list. Exit 1: at least one. Exit 2: it could not run.
# It works on the checkout this script stands in, whatever the current folder is, so each worktree has its own.
# PY=/path/to/python chooses the Python (default: the one tools/v2/cloud_env.sh makes).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
PY="${PY:-${VESPASIAN_VENV:-/opt/vesp-venv}/bin/python}"
if [ ! -x "$PY" ]; then
	echo "regress: no Python at $PY (run tools/v2/cloud_env.sh, or set PY)" >&2
	exit 2
fi
cd "$ROOT"
export VESPASIAN_CALC_VERIFY="${VESPASIAN_CALC_VERIFY-1}"
echo "regress: VESPASIAN_CALC_VERIFY=$VESPASIAN_CALC_VERIFY"
exec "$PY" "$ROOT/tools/v2/regress.py" "$@"
