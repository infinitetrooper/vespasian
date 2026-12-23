# Phase 10 verification: preparing the release

Built in a Linux x86_64 cloud container on 2026-12-23 (4 cores, no GPU, Python 3.15.3, Node 22.24, Rust 1.97), away from the Mac and its live run.
Every check here has its test in `tests/phase10/` or `engine/test/release_ladder.test.js`, written before the code.

| Part | What must hold | Test |
| --- | --- | --- |
| A | Both Rust builds have the final configuration's hashes; every existing test is run before any change and each non-pass is explained | the table below |
| B | One setup command; `--check` names what is missing and changes nothing; a web client at another commit is refused | `test_bootstrap10.py` |
| C | A version exported to one file gives bit-identical outputs; another schema, dictionary, description table, Showdown commit or model kind is refused; so is a damaged file; pickle is never used | `test_export10.py` |
| D | Rated games start only with every confirmation; exactly N, never two at once; Bo3 counts sets; a clean stop; only this computer is contacted; the password is in no file; nothing changes without `--ladder` | `release_ladder.test.js`, `test_ladder10.py`, `test_results10.py` |
| E | `pnpm audit` 55 to 0; Showdown's installed files byte-identical (sha256 over sim, data, config, server, lib and dist: `f57b27597e2c...` before and after); the calculator's manifest check passes | `test_docs10.py`, by hand |
| F | Links, commands and flags in the documents exist; the licence and notices are complete; no key is tracked | `test_docs10.py` |
| G | A fresh clone sets itself up; no test that passed before fails | the table below |

## Results

RESULTS

## Not checked here

These need the Mac or the real server; see [the checklist](../release/mac-checklist.md).

- The Apple GPU tests, speed, and the setup command on a Mac.
- Exporting the real run's best version.
- The real Showdown server: login, the version guard, matchmaking, the wording of its rating and refusal lines.
