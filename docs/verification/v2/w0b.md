# V2 package W0b: the development switch reaches every place that picks the calculator's mode

## What was built

- One helper per language: `engine/src/calc/mode.js` and `vespasian/calc/mode.py`. They are the only code that reads `VESPASIAN_CALC_VERIFY` to pick a mode (a test looks for others).
- They are used by all the places `baseline.md` listed, by `model_api.facts_option`, run5's facts option and the worker's hand-over to the max-damage bot, and by `ops/pin.py` (below).
- `tools/v2/regress.sh` sets the variable to 1 unless it is set already. `VESPASIAN_CALC_VERIFY= tools/v2/regress.sh` runs the suites as production does.
- Refusals while the variable has any value: a formal check of phases 4 to 9 (`vespasian.verify` without `--dev`), and a bot on a server that is not on this machine
  (`bot/live.py`). A real training run was refused already. They are new because those paths now read the switch, so they could have used an unapproved build.
- `binding.load` does not read the variable: asked for production mode it always checks the manifest.

## Results

- `engine/test/v2_calc_mode.test.js` (9) and `tests/v2/test_w0b.py` (20) pass with the variable set and with it empty. On the code before W0b, the tests of the new behaviour fail.
  They check each place with the variable unset, empty, `0`, `true` and `1`, and in JavaScript also with a manifest that names another build: refused without the switch.
- Full regression: 2,665 passed, 29 skipped, 21 failed, all 21 for reasons of the machine (`baseline.md`). The list went from 487 names to 21.
- With the variable empty, a sample of the old failures still fails with `not loaded (BUILD)`.
- The team builder's tests on the real engine (`VESPASIAN_TB_ENGINE=1`): 18 of 18 pass with the switch; without it 7 fail on the unapproved build.
- No test but the one about it meets the "real run" refusal (every refusal was logged during a run of the command, run and bot tests), so none passes or fails because of it.

## Tests that were changed

- `readback.test.js`: under the switch the worker must report mode `verify`, the hash of the source tree's build and `manifest_ok: false`. Without it the old check stands: the approved build.
- `calc_unapproved_build.test.js` unsets the variable: it tests production loading itself.
- Three tests in `test_integration7.py`, and the unknown-id and refused-attempt tests in `test_verify_cli4` to `8`, call for a real run or a formal check, so they run without the variable.

## Faults from the merge of PRs 1 to 4

- One, small, fixed: `ops/pin.py` (PR 4) checks a pinned copy by loading the calculator in production mode, so a development run under the switch could not be launched. It now asks the
  helper. A real run is refused by `check_settings` right after, as before.
- None of the 466 tests that can now run shows a fault.

## The calculator of PR 3 against Showdown

`python -m vespasian.verify phase-3 --dev` on build `609b198a74e3`, 56 checks at development counts (2 processes, seed 70270002). 0 mismatches in every comparison, among them:
2,957 attacks from real games, 8,413 speeds, 3,000 generated speed situations, 14,179 generated damage situations, 16,368 bucket damage and 17,088 bucket speed values, 53,596 narrowing
evaluations, and 1,500 decision points and 873 scenario states of the state reader. 55 of the 56 checks pass, two of them (3.17c and 3.0b) only when run again alone: 3.17c needs three
processes and the first run had two, and 3.0b then missed a seed in the register.

The one that fails is 3.14b, a count of how often each rule was drawn, not a comparison. Four rows are under the development mark of 15: Phantom Force 0, Sky Attack 0, Electro Shot 7, Revival
Blessing 11. The generator never puts a user between the two turns of a move; `docs/decisions.md` ("Two-turn moves hit with their user no longer semi-invulnerable") says so for
Phantom Force. Sky Attack looks like the same gap. Both rows and the generator are older than PR 3. The other two may be chance; not proved. A full formal Phase 3 needs this solved.

Not run: the formal counts, 3.13b (needs the planted add-on), 3.7 and 3.18 (speed), 3.17b, the Rust hygiene checks. This is not an approval of the build.

## Decision rows (for docs/decisions.md)

| Decision | Choice | Notes |
| --- | --- | --- |
| MD V2 one helper for the calculator's mode (2026-12-24) | `calc/mode.js` and `calc/mode.py` decide; `VESPASIAN_CALC_VERIFY=1` gives verify mode everywhere a caller picks the mode, also where production was asked for by name through the bot's fact path | Unset, empty or any other value: nothing changes. The loader itself never reads it |
| MD V2 refusals under the switch (2026-12-24) | Formal checks of phases 4 to 9 and a bot on a real server refuse to start while the variable has any value | Same rule as a real run |
| MD V2 regression runs under the switch (2026-12-24) | `tools/v2/regress.sh` sets it by default | The approval of the build is not tested here |
