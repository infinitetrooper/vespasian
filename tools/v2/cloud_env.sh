#!/usr/bin/env bash
# Makes the scratch environment V2 is built and tested in on a Linux cloud machine without a GPU: a Python 3.13 venv
# outside the repo with CPU torch, numpy and pytest, the Node packages, and both Rust add-ons. Safe to run again.
#
#   tools/v2/cloud_env.sh          then: PY=/opt/vesp-venv/bin/python
#
#   VESPASIAN_VENV=/path           the venv (default /opt/vesp-venv; a path inside the repo is refused)
#   VESPASIAN_BASE_PYTHON=python   the Python it is made from (default python3.13)
#
# This is not the Mac's setup: the project itself wants Python 3.15 and torch 2.15 (pyproject.toml), which cannot be
# installed here. Needs node, pnpm, cargo and rustc on the PATH and the network. It works on the checkout this script
# stands in, so run it once in each worktree; they share the venv.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
VENV="$(realpath -m "${VESPASIAN_VENV:-/opt/vesp-venv}")"
BASE="${VESPASIAN_BASE_PYTHON:-python3.13}"
PY="$VENV/bin/python"

case "$VENV/" in
	"$ROOT"/*) echo "cloud_env: the venv must be outside the repo, not $VENV" >&2; exit 2 ;;
esac
for tool in "$BASE" node pnpm cargo rustc git; do
	command -v "$tool" >/dev/null || { echo "cloud_env: $tool is not on the PATH" >&2; exit 2; }
done

cd "$ROOT"
[ -x "$PY" ] || "$BASE" -m venv "$VENV"
"$PY" -m pip install --quiet --disable-pip-version-check --index-url https://download.pytorch.org/whl/cpu \
	--extra-index-url https://pypi.org/simple "torch==2.16.0+cpu"
"$PY" -m pip install --quiet --disable-pip-version-check "numpy==2.5.5" "pytest==9.2.0"

CI=true pnpm install --frozen-lockfile

# the crates of both add-ons go to the project's own cargo folder; the encoder's build is offline and reads them there
export CARGO_HOME="$ROOT/.cache/cargo"
cargo fetch --locked --manifest-path calc/Cargo.toml
cargo fetch --locked --manifest-path encoder/Cargo.toml
"$PY" -m vespasian.calc.build
"$PY" -m vespasian.rsenc.build

"$PY" -c "import sys, numpy, pytest, torch; print('cloud_env: ready: Python', sys.version.split()[0], 'torch', torch.__version__, 'numpy', numpy.__version__, 'pytest', pytest.__version__)"
node -e "
const calc = require('./engine/src/calc/binding').load({mode: 'verify'}), enc = require('./engine/src/encoder4').load();
console.log('cloud_env: calculator build', calc.buildHash().slice(0, 12), 'encoder build', enc.info.buildHash.slice(0, 12));"
echo "cloud_env: PY=$PY"
