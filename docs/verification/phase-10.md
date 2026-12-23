# Phase 10 verification: preparing the release

Built in a Linux x86_64 cloud container on 2026-12-23 (4 cores, no GPU, Python 3.15.3, Node 22.24, Rust 1.97), away from the Mac and its live run.
Every check here has its test in `tests/phase10/` or `engine/test/release_ladder.test.js`, written before the code.

| Part | What must hold | Test |
| --- | --- | --- |
| A | Both Rust builds have the final configuration's hashes; every existing test is run before any change and each non-pass is explained | the table below |
| B | One setup command; `--check` names what is missing and changes nothing; a web client at another commit is refused | `test_bootstrap10.py` |
| C | A version exported to one file gives bit-identical outputs; another schema, dictionary, description table, Showdown commit or model kind is refused; so is a damaged file; pickle is never used | `test_export10.py` |
| D | Rated games start only with every confirmation, and only from an account Showdown lists as a bot; exactly N, never two at once; Bo3 counts sets; a clean stop; only this computer is contacted; the password is in no file; nothing changes without `--ladder` | `release_ladder.test.js`, `test_ladder10.py`, `test_results10.py` |
| E | `pnpm audit` 55 to 0; Showdown's installed files byte-identical (sha256 over sim, data, config, server, lib and dist: `f57b27597e2c...` before and after); the calculator's manifest check passes | `test_docs10.py`, by hand |
| F | Links, commands and flags in the documents exist; the licence and notices are complete; no key is tracked | `test_docs10.py` |
| G | A fresh clone sets itself up; no test that passed before fails | the table below |

## Results

Nothing that passed before the change fails after it. Every failure below also happens on the untouched code (`8feb1cd`).

| Suite | Passed | Failed | Why, and the same on the untouched code |
| --- | --- | --- | --- |
| formal | 15 | 0 | |
| phase 1 | 48 | 1 | `pmset` exists only on a Mac |
| phase 2 | 121 | 0 | |
| phase 3 | 221 | 2 | Rust here is not Homebrew's, and its build folder names `rustup` |
| phase 4 | 316 | 0 | |
| phase 5 | 207 (12 skipped) | 0 | the skipped ones need an Apple GPU |
| phase 6 | 184 | 0 | |
| phase 7 | 206 (1 skipped) | 7 | 3 need `plutil`, 1 more needs it indirectly, 2 need an Apple GPU, 1 expects a killed child to be reaped, which this container does not do |
| phase 8 | 116 | 1 | `/sbin/ifconfig` exists only on a Mac |
| phase 9 | 71 | 0 | |
| phase 10 (new) | 130 (1 skipped) | 0 | the skipped one needs the safetensors library, and passes with it |
| Node (`engine/test`) | 597 (1 skipped) | 0 | |

- **Baseline:** formal, phases 1 to 4 and Node ran in full on the untouched code. For phases 5 to 9 only the tests that failed were repeated there.
- **Which commit:** formal, phases 1, 2 and 4 ran before the review fixes, which touched only the bot, the model file and the setup command. Everything else ran after them (phases 1 and 3 in part again).
- **Timing:** `test_kill_one_worker_recovers` has a 10-second limit. It took 10.6 and 12 seconds while other suites were using the machine, and passed when run without them.
- **Fresh clone:** `uv sync` and `bootstrap --with-page` took 2 min 49 s, and `--check` then found nothing missing.
- **Review:** a second agent, which had not written the code, found five defects. All are fixed, each with a test that failed first: setup kept old packages after an update; a failing bot went on losing rated games; a match made just as the search was cancelled was abandoned; a small model file could ask for a huge model; one malformed file gave a traceback instead of a refusal.

## Not checked here

These need the Mac or the real server; see [the checklist](../release/mac-checklist.md).

- The Apple GPU tests, speed, and the setup command on a Mac.
- Exporting the real run's best version.
- The real Showdown server: login, the version guard, matchmaking, the wording of its rating and refusal lines.
