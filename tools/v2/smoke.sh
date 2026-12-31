#!/usr/bin/env bash
# MD V2 from end to end with random weights (docs/v2-plan.md, section 4): legal list, stand-in judge and stand-in V1, team
# search, pack, odds, settings, a training run that is killed and goes on, model file, benchmark, soak. CPU only.
# It proves that the parts fit together, nothing about the strength of a model.
#
#   tools/v2/smoke.sh [FOLDER]      FOLDER: a new or empty folder for everything it writes, in the repo's tmp/ or outside the repo
#                                   (default: a new one in tmp/); it is kept, so delete it when you are done
#   PY=/path/to/python              the Python to use (default: the one tools/v2/cloud_env.sh makes)
#   SMOKE_SOAK_GAMES=N              games of the last step (default 500)
#
# Every step must exit 0 (or with the code named), and tools/v2/smoke_check.py checks its facts. The first thing that is
# wrong ends the script with exit code 1 and the step's name. Each step's output is in FOLDER/logs.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
PY="${PY:-${VESPASIAN_VENV:-/opt/vesp-venv}/bin/python}"
SOAK="${SMOKE_SOAK_GAMES:-500}"
[ -x "$PY" ] || { echo "smoke: no Python at $PY (run tools/v2/cloud_env.sh, or set PY)" >&2; exit 2; }
mkdir -p "$ROOT/tmp"
S="${1:-$(mktemp -d "$ROOT/tmp/vespasian-smoke-XXXXXX")}"
mkdir -p "$S"
S="$(cd "$S" && pwd -P)"
case "$S/" in "$ROOT"/tmp/?*) ;; "$ROOT"/*) echo "smoke: the folder must be in the repo's tmp/ or outside the repo, not $S" >&2; exit 2 ;; esac
[ -z "$(ls -A "$S")" ] || { echo "smoke: $S is not empty" >&2; exit 2; }
mkdir "$S/logs"
cd "$ROOT"
export VESPASIAN_CALC_VERIFY=1 OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
T0=$SECONDS
RUN="$S/run"
RUN_PID=

STEP=start
trap 'code=$?; [ -z "$RUN_PID" ] || kill -9 -- "-$RUN_PID" 2>/dev/null || true
	[ $code -eq 0 ] || echo "smoke: FAILED at step \"$STEP\" (exit $code); see $S/logs" >&2' EXIT

step() {        # step NAME COMMAND...        the output goes to the step's log; the last lines of a failed one are shown
	STEP="$1"; shift
	local t=$SECONDS log="$S/logs/${STEP// /-}.log" code=0
	"$@" >"$log" 2>&1 || code=$?
	if [ $code -ne 0 ]; then tail -n 30 "$log" >&2; return $code; fi
	echo "ok  $STEP ($((SECONDS - t)) s)"
}
check() { step "check $1" "$PY" tools/v2/smoke_check.py "$S" "$@"; tail -n 1 "$S/logs/check-$1.log"; }

echo "smoke: $S, commit $(git rev-parse --short HEAD)"

# 1 and 2: the legal list, a stand-in judge, a stand-in for V1 (its input schema's stamp)
step universe "$PY" -m vespasian.teambuilder universe --out "$S/universe.json"
check universe
step judge "$PY" -m vespasian.v2.standin --out "$S/judge.pt" --seed 1
step v1-standin "$PY" -m vespasian.v2.standin --out "$S/v1-standin.pt" --seed 2 --schema v1

# 3 to 5: teams, the pack, the odds
step search "$PY" -m vespasian.teambuilder search --judge "$S/judge.pt" --judge-pool all --run "$S/tb" --generations 3 \
	--survivors 60 --children 120 --immigrants 20 --niche-keep 3 --niche-children 4 --niche-screen 2 --niche-pass 1 --six-keep 4 --uncounted
# a stand-in judge rated these teams, so the pack can only be a test pack: the lower floors, and no real render takes it
code=0
"$PY" -m vespasian.teambuilder pack --run "$S/tb" --out "$S/not-a-pack" --top 60 --coverage 3 --mutants 300 --legal 200 \
	>"$S/logs/pack-without-test.log" 2>&1 || code=$?
STEP="pack without --test"
[ $code -eq 1 ] && grep -q "effective teams" "$S/logs/pack-without-test.log" && [ ! -e "$S/not-a-pack/pack.json.gz" ] || { echo "smoke: a small pack must be refused without --test (exit 1, the floors named), not $code" >&2; exit 1; }
step pack "$PY" -m vespasian.teambuilder pack --run "$S/tb" --out "$S/pack" --top 60 --coverage 3 --mutants 300 --legal 200 --test
check pack
step odds-build "$PY" -m vespasian.odds build --pack "$S/pack/pack.json.gz" --out "$S/pack" --settings models/md-v2.json
step odds-check "$PY" -m vespasian.odds check --pack "$S/pack/pack.json.gz" --dir "$S/pack"
step odds-report "$PY" -m vespasian.odds report --dir "$S/pack" --stats data/stats-table.json.gz --out "$S/pack/report.md"

# 6 and 7: one run configuration; the run is killed (every process at once, as a power cut would) after its first check
# and goes on with the supervisor, the command a stopped run is resumed with
step render "$PY" -m vespasian.models render models/md-v2.json --dev --paths "$S/pack" --model tiny --k 2 --gate-pairs 4 \
	--dev-run '{"batch": 256, "max_in_flight": 4, "max_checks": 2}' --out "$RUN/run-config.json"
STEP="training until the kill"
setsid "$PY" -m vespasian.ops.run "$RUN" >"$S/logs/training-until-the-kill.log" 2>&1 &
RUN_PID=$!
"$PY" tools/v2/smoke_check.py "$S" wait-for-kill "$RUN_PID" || { tail -n 30 "$S/logs/training-until-the-kill.log" >&2; exit 1; }
kill -9 -- "-$RUN_PID"
wait "$RUN_PID" 2>/dev/null || true
RUN_PID=
echo "ok  $STEP"
step "training after the kill" "$PY" -m vespasian.ops.supervisor "$RUN"
check training
step status "$PY" -m vespasian.ops.status "$RUN"
check status

# 8: the model file
step export "$PY" -m vespasian.league.export "$RUN/iterations/I0.pt" "$S/export/md-v2-smoke.safetensors"
check export

# 9: the benchmark, as a rehearsal: exit 0 when it was played to its end, and never a valid result (--check exits 3)
step benchmark "$PY" -m vespasian.league.benchmark --model "$RUN/iterations/I0.pt" --settings "$RUN/settings.json" \
	--opponent "$S/v1-standin.pt" --opponent-settings models/md-v1.json --pairs 4 --seed 7 --out "$S/bench" --also pack
code=0
"$PY" -m vespasian.league.benchmark --check "$S/bench" >"$S/logs/benchmark-again.log" 2>&1 || code=$?
STEP="benchmark --check"
[ $code -eq 3 ] || { echo "smoke: --check on a rehearsal must exit 3 (NOT VALID), not $code" >&2; exit 1; }
check benchmark

# 10: closed games on the pack
step soak "$PY" -m vespasian.v2.soak --games "$SOAK" --rules closed --seed 3 --team-source "pack:$S/pack/pack.json.gz" \
	--processes 1 --out "$S/soak.json"
check soak
STEP=end
echo "smoke: PASS in $(((SECONDS - T0) / 60)) min $(((SECONDS - T0) % 60)) s ($S)"
