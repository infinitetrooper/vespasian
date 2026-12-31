#!/bin/bash
# Friday's slot. $1: the run folder in the repo's tmp/, holding main/, parts/, both/ (friday.bundle's commits), trial/ (switches.bundle), shapes/ (trial + the
# chooser that knows A and B, if there is one), and these scripts in s/. Started once the overnight proof has ended. Always leaves tmp/slot-chooser.done.
R=$1; TMP=$(dirname "$R"); REPO=$(dirname "$TMP"); PY=$REPO/.venv/bin/python; W=$REPO/runs/md-v2/iterations/I11.pt
export PYTHONDONTWRITEBYTECODE=1 TMPDIR=$R/t; mkdir -p "$TMPDIR"; trap 'touch "$TMP/slot-chooser.done"' EXIT
rm -f "$TMP/choose.stopped"; P="--pool $R/s/flat.pkl.xz"
"$PY" "$R/s/joined5.py" --paces --repo "$R/main" --weights "$W" > "$R/paces.txt" 2>&1; echo "paces $? $(date)"
(cd "$R/both" && "$PY" -m pytest -q tests/phase5/test_metal5.py) > "$R/tests.txt" 2>&1; echo "tests $? $(date)"
(cd "$R/both" && "$PY" "$R/s/sumnorm.py") > "$R/sumnorm.txt" 2>&1; echo "sumnorm $? $(date)"
"$PY" "$R/s/friday.py" $P --weights "$W" --arms "$R/main" "$R/parts" "$R/both" > "$R/friday.txt" 2>&1; echo "friday $? $(date)"
(cd "$R/trial" && "$PY" "$R/s/shapes.py" $P) > "$R/shapes.txt" 2>&1; echo "shapes $? $(date)"
"$PY" "$R/s/joined5.py" --repo "$R/trial" --weights "$W" $([ -d "$R/shapes" ] && echo --shapes "$R/shapes") > "$R/joined5.txt" 2>&1; echo "joined5 $? $(date)"
