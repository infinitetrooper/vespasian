# Testing the release on the Mac

A run pinned to its own copy of the code (`runs/<name>/pin.json` exists) is not affected by merging or pulling. Setup and tests use
the same processor, though, and would slow it down, so do the steps below once training has ended.

1. **Check that training has ended and nothing of it is running:** `.venv/bin/python -m vespasian.ops.status runs/final`
2. **Keep a copy of `runs/final` somewhere else.** There is no other backup of the model.
3. **Pull `main`,** if you have not already.
4. **Set up again:** `uv sync`, then `uv run python -m vespasian.ops.bootstrap`, then the same command with `--check`.
5. **Run the tests:** `uv run python -m vespasian.verify fast`. This includes the Apple GPU tests that the cloud could not run.
6. **Export the best version:** `uv run python -m vespasian.league.export`
7. **Play it from the file:** `uv run python showdown-live start --challenges-only --max-games 1 --model-file .cache/models/<file>`, then challenge the bot on Showdown yourself. See [play.md](../play.md) for the account and the team.
8. **Copy its results:** its last self-test in `runs/final` already holds 1,000 games each against the random and max-damage bots.
9. **Play 1 to 3 rated sets:** `uv run python showdown-live start --format bo3 --max-games 3 --model-file .cache/models/<file>`. Watch them.
10. **Play the full rated session,** then fill in the [model card](model-card.md).
11. **Publish the model on Hugging Face,** with the model card as its page. Then replace "Coming soon" in the README's models table with the link. The model file itself never goes into this repository.

If the bot refuses the real server because its version or rules changed, stop there. That needs a decision, not a workaround.

**A pinned run can still be resumed** with `./start.sh`, because it uses its own copy. `python -m vespasian.ops.pin update` refuses to move a
run from before this release to the newer code, because `pnpm-lock.yaml` changed and is part of the run's fingerprint. A fix for
such a run must be made on top of the commit it is pinned to.
