# V2 baseline: what fails for reasons of the machine

Package W0b, 2026-12-24, on branch `v2/w0b` (V2 with PRs 1 to 4, W0, W2 and W3 merged), on the cloud machine: 4 CPU cores, 15 GB, no GPU, Linux, Python 3.13, torch CPU,
Node 22. Calculator build `609b198a74e3`, encoder build `c25a979d819d` then, `b7e6c994fefd` since W13. Other builders used the machine at the same time.

Command: `tools/v2/regress.sh --jobs 2` (276 parts, one per test file). The script now sets `VESPASIAN_CALC_VERIFY=1` itself, so the calculator build of this branch, which
`calc/manifest.json` does not name yet, is loaded in verify mode.

Result: 2,665 passed, 29 skipped, 21 failed, none new, in 2,252 s. The names are in `baseline-failing.txt`. **Since W13 it has 15:** 6 names were of tests
that were deleted later (the Showdown web client's and one of the old play session). Before W0b the list had 487 names; the other 466 now run their
checks and pass.

## Causes

| Failing | Cause | How it was checked |
| --- | --- | --- |
| 6 | macOS commands that Linux does not have: `pmset` (1), `plutil` (4), `/sbin/ifconfig` (1) | The error names the command |
| 2 | The planted-errors calculator add-on is not built (`python -m vespasian.calc.build --planted`) | The error names the file |
| 2 | Not the Mac's Homebrew Rust: another path and version (1), and Rust's own build output names the installer (1) | The error shows both |
| 2 | 4 crates are missing from `.cache/cargo` in this checkout, which was built without `cargo fetch` | The error names the crates. With the crates there, `test_the_built_checkout_passes_the_real_checks` fails on the unapproved calculator build instead: it checks the approval itself (seen by W0 in a clone) |
| 2 | No Mac GPU: a real configuration is refused before the point the test is about | The error says so |
| 1 | `test_a_real_crashing_child_and_its_own_children_are_cleaned_up`: ended child processes can still be probed. Probably this container's first process does not collect them; not proved | Fails the same way alone |

## What the variable changes, and what it does not

- `VESPASIAN_CALC_VERIFY= tools/v2/regress.sh` (set, but empty) runs the suites as production does. **The build has since been approved** (2026-12-24), and that run then gave 3,528 passed, 30 skipped and 13
  failed on the joined code. All 13 are in the list; the other 2 names pass once the planted-errors add-on is built.
- Verify mode uses the same add-on and gives the same answers. It also checks that the add-on is the build of the source tree. What it leaves out is the approval in `calc/manifest.json`.
- So a regression run with the variable says nothing about the approval.
- 12 of the 29 skipped tests are the team builder's tests on the real engine. They run only with `VESPASIAN_TB_ENGINE=1`.
  By their names, 15 of the others need the Mac's GPU, 1 a library and 1 archetype labels. W0b ran the team builder's four files with the variable: 18 of 18 passed.

## Failed on time only (not in the list)

Seen in W0's first run. They failed with 3 parts running and passed alone. They now run in the part of `regress.sh` that runs one file at a time.

- `tests/phase1/test_bridge.py::test_kill_one_worker_recovers`
- `tests/phase1/test_throughput.py::test_smoke_run_uses_frozen_settings_and_logs_env`
- `tests/phase5/test_chooser_trial5.py::test_the_smoke_mode_plays_trains_and_compares`

## Time limits

A part has 570 s. `tests/phase9/test_switch.py` has 3,600 s (`LONG` in `regress.py`): it needs 18 minutes alone, and at 570 s it was cut off, so most of its tests never ran.

On a busy machine the three above can still fail. `tools/v2/regress.sh --retry` runs a file with a new failure once more, alone, and names a test that then passes as FLAKY.
