# Rows for docs/decisions.md: the faster calculator (checked, not approved yet)

Paste them after the last row of the table in docs/decisions.md. The first is true now. The second is for after the user's yes
only: fill in what stands in angle brackets.

## Now

| The faster calculator build is checked on a cloud computer, not approved yet | 2026-12-24 | Build `609b198a74e3...` (the speed work of 2026-12-23) would replace `731bab52526f...`, the build V1 runs. The focused re-check has a second basis, "speed re-check, waiting for the user's approval" (`python -m vespasian.verify.phase3_focused --basis speed`, evidence in docs/verification/phase-3-speed-recheck-2026-12-24/); the first one, its marks and its evidence are unchanged. While the basis names no reviewed commit, the manifest cannot be written. **Eleven of thirteen checks pass.** Old against new, call by call: 1,707,538 calls that reach every species, ability, item and move legal in Reg M-D, 0 differences. Generated situations: 40,000 damage and 20,000 speed (133,781 calls), 0 differences, and 0 against Showdown among those it computes. The old tree's narrowing and calculator beside the new one's after every action of 2,000 games (400 Illusion, 450 stress): 0 differences. A planted calculator error (1,009 of 2,721 calls) and two planted narrowing errors are caught. Electro Shot in rain: 5,002 hits, 0 outside the calculator's values; Electrified Fly, Dig, Phantom Force: 5,002, 0; Dive, Bounce: 2,003, 0; the planted old errors are caught (149 of 301, 283 of 303, 272 of 300 outside). 3.1c passes on the review of 2026-12-22. 4.20, second attempt: 2,000 games, 99,610 observations, the truth never ruled out. **Two wait.** 4.20's first attempt did not finish: the cloud computer ran out of memory and ended one of its 20 processes; an independent reviewer has to classify it. The calculator's fast tests: 309 Node and 30 cargo tests pass, and 262 of 263 pytest; the one that fails wants Rust from Homebrew, so this check has to run on the Mac, and its first attempt needs the reviewer too. | The oldnew checks compare two builds, so an error both share is not seen by them; Showdown is the measure in the generated situations, the game checks and 4.20. All of it ran on Linux x86; `tools/switch/mac-prepare.sh` compares old and new on the Mac's own builds for three minutes. calc/manifest.json, config/ and the lock files are unchanged; approval is the user's step. |

## Only after the user's yes

| The faster calculator build is approved | <date> | **Decided by the user (<date>)**: "<the user's words>". Build `609b198a74e3...` replaces `731bab52526f...`; calc/manifest.json was written by `python -m vespasian.verify.phase3_focused --basis speed write-manifest` with all thirteen checks passed on it (reviewed commit 815fab7). The fast tests passed on the Mac: <n> Node, <n> cargo, <n> pytest. Attempts that did not pass, and the reviewer's classification: 4.20 attempt 1 (<class>: <reason>), fast tests attempt 1 (<class>: <reason>). The 3.8 bot tests passed on the approved build (<n>). `pins --write` moved the live build stamps, the final configuration and its hash (`config/final-run-config.hash.json`, now `<hash>`). | V1 goes on with the old build until `python -m vespasian.ops.switch to` moves it. |

## The switch trial (true now)

| The switch to the faster code is tried on the Mac by one script first | 2026-12-24 | `tools/switch/mac-prepare.sh` makes the second folder ready while V1 trains (V1's own packages, both add-ons, three minutes of old against new on the Mac's own builds, short tests, all at the lowest priority). `tools/switch/mac-test.sh --commit SHA`, while V1 is stopped, runs `vespasian/bench/switch_trial.py`: the GPU tests, V1's newest save loaded from a copy by the new code and trained on for 3 updates, the switch command rehearsed on a copy (to, kill, restart, stop, undo), the learner alone, then the whole loop timed in the order old, new, new with `flat_adam`, old again (18 counted minutes each after a warm-up), and one page, REPORT.md. V1's folder is only read, and compared before and after. **The rule, fixed before any number was seen**: FASTER only when the new arm's decisions per second beat both old arms, by more than 3% of their mean and by more than they differ from each other; NOT FASTER when it is not above the slower old arm; otherwise UNCLEAR. `flat_adam` is read against the new arm by the same rule and must also be faster in `learner_trial`. | The old arms run V1's own code and calculator from a copy, through the same timing file (`vespasian/bench/loop_arm.py`), so clock and counting are the same. It times training only, not the self-tests between versions. Turning `flat_adam` on stays the user's decision. |

## The commands, in order

`P` is the folder's `.venv/bin/python`; every line runs from the top of one checkout that holds this work.

Before the user is asked (nothing here writes the approval), on the Mac, in the second folder; V1 may train:

    tools/switch/mac-prepare.sh --not-approved
    P -m vespasian.calc.build --planted
    PATH="$PWD/.venv/bin:$PATH" nice -n 19 P -m vespasian.verify.phase3_focused --basis speed run --only calc-fast-tests
    git add docs/verification && git commit

An independent reviewer, who has read the evidence of each attempt that did not pass:

    P -m vespasian.verify.phase3_focused --basis speed classify --check 4.20 --n 1 --class CLASS --reason TEXT --reviewer WHO
    P -m vespasian.verify.phase3_focused --basis speed classify --check calc-fast-tests --n 1 --class CLASS --reason TEXT --reviewer WHO

After the user's yes:

1. In vespasian/calc/focused.py: `SPEED_BASIS = "speed re-check, user decision <date>"`, and in `APPROVED[SPEED_BASIS]`
   `"reviewed_commit"`: the full hash of 815fab7 (`git rev-parse 815fab7`). Commit.
2. `P -m vespasian.verify.phase3_focused --basis speed record`          (must say: "not_passed": {})
3. `P -m vespasian.verify.phase3_focused --basis speed write-manifest`
4. `P -m vespasian.verify.phase3_focused --basis speed bot-tests`       (needs both add-ons built in this checkout)
5. `P -m vespasian.verify.phase3_focused --basis speed pins`            (shows what would change)
6. `P -m vespasian.verify.phase3_focused --basis speed pins --write`
7. `P -m pytest tests/phase3 tests/phase7 tests/phase9`                 (on the Mac: one test wants Homebrew's Rust)
8. The rows above into docs/decisions.md. Commit. That commit is the SHA for mac-prepare.sh, mac-test.sh and the switch.
