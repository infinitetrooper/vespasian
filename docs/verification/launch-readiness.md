# Launch readiness

**Status (2026-12-23): ready for the user to launch, with the exceptions below.** The boxes further down were not ticked
one by one; the evidence is in each phase report.

| Phase | Result on the final code |
|---|---|
| 5 | 5.3a-c passed on the soak; 5.5, 5.10, 5.11 (K = 196) and 5.14 passed |
| 6 | 37 of 37 passed |
| 7 | passed, but for 7.3b and 7.3c; the whole fast suite passed |
| 9 | the 8-hour soak passed, but for 6.8, 6.13d, 7.8a and 9.5 |

**Accepted by the user, not passed:** 6.8 and 6.13d (two promotions, not three), 7.8a (log coverage 36 s short), 7.3b and
7.3c (recovery 71-79 s, mark 60 s), 9.5 (comparison with Phase 7's disk rate). **Skipped by the user:** 3.7, 4.16, 6.9
(speed tests), Phase 8's formal call. Reasons: [decisions.md](../decisions.md), rows of 2026-12-22 and 2026-12-23.

**The workflow stops here. Launching the final run is the user's step.**

## Commands (the final run)

```
python -m vespasian.ops.launch --dry-run      # validates config/final-run-config.json; starts nothing
python -m vespasian.ops.launch                # writes runs/final/run-config.json, copies this commit's code to runs/final/code and
                                              # starts the supervisor from it (vespasian/ops/pin.py; runs launched since 2026-12-24)
python -m vespasian.ops.status runs/final     # one-screen status (7.8b)
kill -TERM <supervisor pid>                   # stop: the supervisor stops the run cleanly (resumable)
python -m vespasian.ops.supervisor runs/final # resume a stopped run from its newest checkpoint
```

Final configuration: [config/final-run-config.json](../../config/final-run-config.json) and its hash
[config/final-run-config.hash.json](../../config/final-run-config.hash.json) (final, K = 196).

## Checklist

Evidence: `pN` = `docs/verification/phase-N.md`, `dec` = [docs/decisions.md](../decisions.md).

**Decisions**
- [ ] Section A, B and C answers are recorded in `docs/decisions.md` — [dec](../decisions.md)
- [ ] The B5 and B8 rules were applied and B7 amended was recorded when Phase 0 finished, and the chosen operating point, worker count, transport, 2 PPO passes and fact calculator (our own, in Rust) are recorded and are the ones in the final run configuration (Phases 0, 9) — [p0](phase-0.md); config `frozen` block; 9.11 in [p9](phase-9.md)
- [ ] No phase was stopped or cut short by a time cap; every phase report holds its periodic progress reviews — every `phase-N.md`
- [ ] Every "workflow reading of a decision" that was used is listed here for the user with its value — list below (to be completed from every phase's readings)
- [ ] Check 4.5 was answered by the user before Phase 4 passed, and the answer is recorded in `docs/decisions.md` — [phase-4-QUESTION.md](phase-4-QUESTION.md), [dec](../decisions.md)
- [ ] Phase 0's report reads GO and no longer carries the draft's "waiting for the user" wording; its frozen-numbers table states the format each number was measured under — [p0](phase-0.md)
- [ ] "Made during build" section lists every small decision — [dec, "Made during build"](../decisions.md)
- [ ] Showdown commit and usage stats are pinned and recorded [A4] — `config.FROZEN` (`showdown_commit`), [p0](phase-0.md)
- [ ] No user decision was changed by the workflow; every `QUESTION` file was answered by the user — [phase-3-QUESTION.md](phase-3-QUESTION.md), [phase-4-QUESTION.md](phase-4-QUESTION.md)

**Correctness**
- [ ] Legal-action list sound and complete, built from the player's view; refusals handled and counted — [p1](phase-1.md)
- [ ] Each side sees only its own allowed information; opponent natures hidden — [p1](phase-1.md), [p4](phase-4.md) (and the leak fix, 8.4c, [p8](phase-8.md))
- [ ] Games end as decided: 150-turn cap, draws 0.5, no discount — [p1](phase-1.md), [p2](phase-2.md)
- [ ] Every game ran under the Reg M-D format id, in the engine, the validator and the soak — [p1](phase-1.md), [p4](phase-4.md), 9.11 in [p9](phase-9.md) (per-worker readback not built yet)
- [ ] No look-ahead: one forward pass per decision in gate play, yardstick play and on the test page — [p5](phase-5.md) 5.12, [p6](phase-6.md) 6.6c, [p8](phase-8.md)
- [ ] Facts come from our own Rust calculator, equal to Showdown's own damage function on one verified build — [p3](phase-3.md), `calc/manifest.json`
- [ ] 100% coverage of damage- and speed-affecting handlers; 'not computed' share ≤ 1% — [p3](phase-3.md)
- [ ] Calculator speed met the floor F; caching is off — [p3](phase-3.md) 3.7, 3.18; [p4](phase-4.md) 4.16; [p7](phase-7.md) 7.11a; 9.12 in [p9](phase-9.md)
- [ ] The calculator's manifest matches the pinned Showdown; the user knows any Showdown upgrade re-runs the whole fact suite — [p3](phase-3.md) 3.19
- [ ] Rust: the user's Homebrew installation was used and left untouched; crates and build output inside the project — [p3](phase-3.md)
- [ ] All C10 fact groups present and right; narrowing never ruled out the truth — [p3](phase-3.md), [p4](phase-4.md) 4.20
- [ ] Pool list built by the C13 rule, 100 entries, re-verified identical in Phase 1 — [p0](phase-0.md), [p1](phase-1.md)
- [ ] All generated teams legal, pool-only, 70/30, archetype file intact — [p4](phase-4.md); kept-table checksums `data/kept-tables.sha256` (9.10)
- [ ] Dictionary covers all Champions data with spare slots; description-vector table saved and checked — [p4](phase-4.md); 9.10
- [ ] Closed-sheet readiness — [p4](phase-4.md), [p5](phase-5.md)
- [ ] Yardstick bots frozen at v1, max-damage bot on the verified Rust calculator, never used in training — [p3](phase-3.md) 3.8, [p6](phase-6.md) 6.6b
- [ ] Trimmed sampling everywhere outside training; full sampling for the learner in training — [p2](phase-2.md), [p6](phase-6.md), [p8](phase-8.md); 9.8 in [p9](phase-9.md)

**Learning**
- [ ] Thin-slice learning proof passed — [p2](phase-2.md)
- [ ] Real-setup learning proof passed on the 80/20 opponent mix — [p5](phase-5.md) 5.5
- [ ] Full-pool 1-hour check passed (was 3 hours; user decision 2026-12-21; folded into the soak's first hour), ≥ 70% vs random, with the same settings — [p5](phase-5.md) 5.10
- [ ] Win chance calibrated — [p2](phase-2.md), [p5](phase-5.md)
- [ ] Opponent prediction on in every proof; hold-out report written — [p2](phase-2.md), [p5](phase-5.md)

**Versioning**
- [ ] Gate rule exact at the boundaries; statistics as intended; same-vs-same never promotes — [p6](phase-6.md)
- [ ] Stored versions reload identically; mismatches refused; golden fixture loads — [p6](phase-6.md)
- [ ] Opponent mix as configured; plateau rule correct and resumable — [p6](phase-6.md)
- [ ] Gate, yardstick and rating games follow fixed seed schedules that survive a restart — [p6](phase-6.md) 6.15; 6.15e on the soak in [p9](phase-9.md)
- [ ] K fixed from the real system's hot speed and frozen — [p5](phase-5.md) 5.11; `k_updates` in the final configuration
- [ ] Adaptive learning rate kept across resumes and rollbacks, no step-down, rollback and not-a-number guard tested; best version's optimiser state kept — [p6](phase-6.md), [p7](phase-7.md)
- [ ] Rating computed for every promoted version; reference versions fixed; rating shown in `status`, the weekly report and the plateau summary — [p6](phase-6.md), [p7](phase-7.md); 6.13d on the soak in [p9](phase-9.md)

**Operations**
- [ ] Checkpoint and resume proven under kills — [p7](phase-7.md) 7.1, 7.3; 7.2 on the soak's trainer kill in [p9](phase-9.md)
- [ ] Disk cap guard (50 GB) and retention working — [p7](phase-7.md) 7.7
- [ ] Monitoring, `status` and the weekly report working; stops and alerts as files and in `status` — [p7](phase-7.md) 7.5, 7.8b, 7.8c; 7.8a on the soak in [p9](phase-9.md)
- [ ] 8-hour soak passed: throughput, memory, disk, recovery — [p9](phase-9.md) 9.1–9.8

**Ready to launch**
- [ ] All fast tests pass on `main`; `git status` clean; nothing pushed — `python -m vespasian.verify fast`
- [ ] `runs/` is empty; no leftover processes; no model from the build kept [C25] — 9.10 (`verify phase-9 --clean-start`)
- [ ] Final run configuration committed with its hash and matching the table above; launch command dry-run passes — 9.10; [config](../../config/final-run-config.json)
- [ ] Projected games per day, checks per day and disk per day stated — 9.9 in [p9](phase-9.md)
- [ ] Phase 8 Showdown bot passed, or skipped with a report — [p8](phase-8.md)
- [ ] Mac on mains, lid open, idle sleep prevented, automatic update restarts off; optionally `runs/` excluded from Spotlight (user; nothing is built for these [C26])
- [ ] The user knows there is no backup and no notification: stops are visible only in `status` and the alert files [C26]
- [ ] The exact launch command and the stop/resume/status commands are written at the top of the report — above

## Workflow readings of decisions (for the user)

To be completed from every phase's readings before launch. Known so far: prediction weight 0.1; names hidden in 25%
of training games; reference versions V0, V5, V15; the max-damage bot's assumed spread and random leads; the
calculator's binding; the 4-hour review interval; no spread fields in the input; no per-option odds on the test page;
Phase 9's readings (decisions.md, block "Phase 9 (built alongside the combined hunt, 2026-12-21)"): 9.2 on training
time, 9.3's per-session fit with a 15-minute settle, 9.5 on the run folder, 9.6's kill moments and work lost.
