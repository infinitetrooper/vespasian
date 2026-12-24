# V2 baseline: what fails before V2

Measured 2026-12-24 on commit `7735df5` (before any V2 change) in a separate worktree, on the cloud machine: 4 CPU cores, 15 GB, no GPU, Linux, Python 3.13.18, torch
2.16.0 (CPU), numpy 2.5.5, pytest 9.2.0, Node 22.24.0, rustc 1.97.0. Calculator build `609b198a74e3`, encoder build `c25a979d819d`. Two other builders used the machine
at the same time.

Command: `tools/v2/regress.sh` (269 parts, one per test file, 3 at a time, the ones that use ports, processes or time alone afterwards).

Result: 2,001 passed, 29 skipped, 490 failed. Three of the 490 failed on time only and passed when run alone, so they are not in the list. **487 names are in
`baseline-failing.txt`.**

Run again on W0's finished code: 2,016 passed, 29 skipped, the same 487 failed, none new, exit 0, in 1,575 s (26 minutes) on the shared machine.

## Causes

| Failing | Cause | How it was checked |
| --- | --- | --- |
| 466 | The calculator build of this branch is not approved: `calc/manifest.json` names `731bab52...`, the sources build `609b198a...`, and production loading refuses it | See below |
| 6 | macOS commands that Linux does not have: `pmset` (1), `plutil` (4), `/sbin/ifconfig` (1) | The error names the command |
| 6 | The Showdown web client's source is not in `.cache/showdown-client` | The error names the folder |
| 2 | The planted-errors calculator add-on is not built (`python -m vespasian.calc.build --planted`) | The error names the file |
| 2 | Not the Mac's Homebrew Rust: another path and version (1), and Rust's own build output names the installer (1) | The error shows both |
| 2 | 4 crates are missing from `.cache/cargo` in this checkout, which was built without `cargo fetch` | In a clone made by `cloud_env.sh` (which fetches) the crates check passes; `test_the_built_checkout_passes_the_real_checks` then fails on the unapproved calculator build |
| 2 | No Mac GPU: a real configuration is refused before the point the test is about | The error says so |
| 1 | `test_a_real_crashing_child_and_its_own_children_are_cleaned_up`: ended child processes can still be probed. Probably this container's first process does not collect them; not proved | Fails the same way alone |

None is caused by Python 3.13 instead of 3.15.

**The 466.** In a throwaway worktree every place that picks the production calculator was changed to verify mode, nothing else, and all 70 files with a failure were run
again: 452 of the names passed. The other 14 are in 6 files where the test (or `vespasian/bench/throughput4.py`) asks for production mode itself; with those changed too,
13 passed. The last one (`readback.test.js`, the worker's readback) checks that the approved build is loaded, so it can only pass once the build is approved.

## What this means for later packages

466 tests, most of phases 4 to 7 (encoder, leaks, history, league, run), cannot show a new fault here: they fail before they reach it. "No name outside the baseline"
is therefore weak evidence for those areas. `VESPASIAN_CALC_VERIFY=1` does not change this by itself, because the test tools choose the mode on their own. These places
would have to read the variable: `engine/tools/positions4.js`, `engine/tools/encoder_identity.js`, `engine/src/bots/maxdamage.js` (`botCalculator`),
`engine/src/bot/factpath.js` (`loadCalc`), `engine/src/teambuilder/service.js`, `vespasian/model5/routing.py`, `vespasian/model5/rustcheck.py`,
`vespasian/rsenc/match_identity.py`, `vespasian/bench/throughput4.py`, and four test files (`engine/test/encoder4.test.js`, `tests/phase4/test_rsenc_bridge.py`,
`tests/phase4/test_rsenc_match.py`, `tests/phase5/test_frames5_bridge.py`). Approving the build on the M1 removes the cause.

## Failed on time only (not in the list)

They failed with 3 parts running and passed alone. They now run in the part of `regress.sh` that runs one file at a time.

- `tests/phase1/test_bridge.py::test_kill_one_worker_recovers`
- `tests/phase1/test_throughput.py::test_smoke_run_uses_frozen_settings_and_logs_env`
- `tests/phase5/test_chooser_trial5.py::test_the_smoke_mode_plays_trains_and_compares`

On a busy machine they can still fail. `tools/v2/regress.sh --retry` runs a file with a new failure once more, alone, and names a test that then passes as FLAKY.
