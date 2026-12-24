# Approving the faster calculator build: the commands, in order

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
8. The row below into docs/decisions.md. Commit. That commit is the SHA for mac-prepare.sh, mac-test.sh and the switch.

## The row for docs/decisions.md, after the yes

Fill in what stands in angle brackets.

| The faster calculator build is approved | <date> | **Decided by the user (<date>)**: "<the user's words>". Build `609b198a74e3...` replaces `731bab52526f...`; calc/manifest.json was written by `python -m vespasian.verify.phase3_focused --basis speed write-manifest` with all thirteen checks passed on it (reviewed commit 815fab7). The fast tests passed on the Mac: <n> Node, <n> cargo, <n> pytest. Attempts that did not pass, and the reviewer's classification: 4.20 attempt 1 (<class>: <reason>), fast tests attempt 1 (<class>: <reason>). The 3.8 bot tests passed on the approved build (<n>). `pins --write` moved the live build stamps, the final configuration and its hash (`config/final-run-config.hash.json`, now `<hash>`). | V1 goes on with the old build until `python -m vespasian.ops.switch to` moves it. |
