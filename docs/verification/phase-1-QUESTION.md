# Phase 1: question for you (the Mac needs to be plugged in)

Written 2026-12-14, about 15:56 UTC, at the end of fix round 1. Phase 1 has stopped here and is waiting for your answer.

## What happened, in short

Phase 1's formal check run (`verify phase-1`, 14:42-15:51 UTC) is done: **36 of 37 checks pass**. The one left, `exit`, can only run after the work is committed and `runs/phase-1/` is deleted, so it was not run yet on purpose.

The catch is the speed check (1.7a, with 1.7b memory and 1.7c settings riding on the same run). It passed, but **the Mac came off mains power about 3 minutes into its 20-minute timed window** and ran the rest on battery. In Phase 0 we agreed that timing runs taken on battery don't count (Phase 0 report, row 0.10). The independent reviewer asked for 1.7a-c to be re-run on mains before their numbers count. I could not do that because the Mac is still on battery, so I am asking you.

## The measurements

| | Value |
|---|---|
| Pass mark for 1.7a | 0.70 x S0 = 4,079.6 decisions per second (S0 = 5,828, frozen in Phase 0) |
| Average over the 20 minutes (on battery) | 4,549.5 decisions/s = **0.78 x S0** (pass) |
| Average of the last 5 minutes | 4,356.4 decisions/s (pass) |
| Slowest single minute | 4,111.7 decisions/s (minute 20; still above the mark) |
| 1.7b memory growth, last 15 minutes | -5.7% end vs start, +0.05% trend (limit 5%; pass) |
| 1.7c settings | equal to Phase 0's: 8 workers, TCP loopback, full load on all 8 cores (pass) |

Power and heat during the run (logged once a minute):

| Time (UTC) | What happened |
|---|---|
| 14:42-14:53 | 10-minute cool-down and 1-minute warm-up, on mains, 80%, heat "nominal" |
| about 14:56:30 | **Mains lost**, about 3 minutes into the timed window |
| 15:01:49 | Heat went from "nominal" to "fair" and stayed there |
| 15:13:53 | Run ended on battery, 71% |
| 15:55-15:56 | Still on battery: 60%, discharging |

Being on battery and warmer can only slow the Mac down, never speed it up. So 0.78 x S0 is, if anything, an underestimate. But it is still not a valid timing run under the Phase 0 rule.

## The options

**(a) Plug in the Mac, then re-run just the speed checks.** A later round runs:

```
uv run python -m vespasian.verify phase-1 --only 1.7a,1.7b,1.7c
```

(with the project's uv settings), which takes about 31 minutes including the 10-minute cool-down. It then checks that the run says it was on mains the whole time (`env.check.all_on_ac` is true) and updates the report. Nothing else changes: no code, no tests, no pass marks.

**(b) Accept the battery run as it is.** The report keeps the numbers above, clearly flagged as "taken on battery", and the phase moves on. This is quicker, but it breaks the rule we used in Phase 0.

## My recommendation

**(a).** It matches the Phase 0 rule, costs only about half an hour of machine time, and the battery run already suggests it will pass. All you need to do is plug the Mac in (and keep it plugged in for about 31 minutes) and tell me to continue.

## What still has to happen after that

Finishing the phase needs a round that is allowed to commit, in this order:

1. Commit the code, tests, report and `data/stats-table.json.gz` to `main`.
2. Delete `runs/phase-1/` (the git-ignored folder of generated data).
3. Run `verify phase-1 --exit-check` (this is the `exit` check; it confirms `runs/phase-1/` is gone and nothing is left uncommitted).

## Where the work is right now

So that `main` holds only this question, all of Phase 1's uncommitted work (code in `engine/`, `vespasian/`, `tests/`, `data/stats-table.json.gz`, the report `docs/verification/phase-1.md`, and the changes to `docs/decisions.md`, `pyproject.toml` and `uv.lock`) was committed to a **local branch `wip/phase-1`**. Nothing was pushed. `runs/phase-1/` (git-ignored) was kept on disk, so the formal run's logs are still there. The next round should start by bringing that branch's work back onto `main`.
