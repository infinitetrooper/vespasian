# Showdown update for MD V2: 24c80ee to 54ec6f0

Asked for by the user on 2026-12-26. From `24c80eefdadc02bbcac1d3a3e69c9f89dad244f7` (10 December 2026) to
`54ec6f0868122a11932f820f89494ad6acb0f733` (24 December 2026), 38 commits. It goes to `main` once V1 is published and the user
merges it.

## Result

Nothing Regulation M-D uses changed. Species, moves, items, abilities, types, natures, conditions, their scripts, learnsets and
the rule table give the same fingerprint on both commits (`engine/tools/showdown_rules.js`):
`4a4fdf8dd04ab3b2a369adb7fa44a2c6ef3fffe3f12ce1f3697e6b6bbebc5d89`.

So the calculator (build `609b198a74e3`), the encoder, and `data/dictionary.json` are the same before and after, and V1 loads.

## What Showdown did change, and what was done

| Change in Showdown | What it touches here | Done |
|---|---|---|
| Its random team sets | V1's benchmark teams, some test teams | The old generator is kept as a copy: `engine/src/teamgen/random-sets-2026-12-10/` |
| The Reg M-C format is gone | Tests, tools, and the legal check | Rebuilt as Reg M-D plus M-C's 36 bans: `REGMC_SPEC` in `engine/src/config.js` |
| A new made-up Pokémon (Mysteria) and older berries | The calculator's codes would shift | Left out by name: `NOT_IN_REGMD` in `engine/src/calc/pack.js` |
| Code moved around in the simulator, team validator changes for Generation 3 | Nothing in Reg M-D | Whole games compared, below |

## Checked

| What | How | Result |
|---|---|---|
| Whole games play out the same | 2,000 games on both Showdowns, half with V1's teams, half with all 289 legal forms; every log line, choice, HP and random number compared | No difference |
| Teams get the same verdict | 20,000 teams, legal and illegal | No difference |
| The comparison can see a change | Earthquake with 5 more power on the new side | Caught |
| What the model is told | State, damage facts and narrowing after every action, 2,000 games | No difference |
| The calculator against the new Showdown | 37,778 damage and 20,000 speed situations | No difference |
| The earlier checks of narrowing, with their planted errors, and check 4.20 | As in the re-checks of 22 and 24 December | Pass, planted errors caught |
| The calculator's fast tests | 309 Node, 30 Rust, 281 Python | Pass, after two tests of the Mac's Rust were left out by name |
| Look-ahead | 60 games, 812 decisions, its simulated turns on both Showdowns with the same seed | The same, apart from timings |
| The full test suite, as production runs it | 360 files on Linux, then the failed ones and every test of the V2 packs again | Left: 11 known failures of a cloud machine (`baseline.md`), and 3 tests of `play` that need Python 3.15, which the cloud doesn't have |

Evidence: [phase-3-showdown-2026-12-24](../phase-3-showdown-2026-12-24/). In the first run the fast tests failed on the two tests that ask whether
Rust came from the Mac's Homebrew. No cloud machine can pass them, and the calculator was not rebuilt, so this basis leaves them
out by name. Every other test ran.

No independent reviewer read this step.

## What it means for trials on the older Showdown

The rules, the inputs, and both compiled builds are identical, so results of speed and learning trials run on `24c80ee` carry
over. Showdown's own speed was not compared on the Mac.
