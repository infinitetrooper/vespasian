"""Phase 6: league, gate, yardsticks, rating, plateau, step-down, rollback (docs/verification/phase-6.md).

Module map (who builds what: docs/verification/phase-6.md, "Build parts"):

  Part A (bookkeeping and statistics, no model)
    gate.py       6.1  the gate rule, exact at the boundaries; A7's choice of older versions; one check's order
    gatestats.py  6.2  the gate statistics simulation (coin-flip players, vectorised)
    schedule.py   6.15 fixed seed and team-pair schedules from the run seed; training seeds kept apart
    state.py      6.7, 6.10, 6.11  the plateau / step-down / rollback state machine, saved as JSON
    rating.py     6.13 the joint Elo-style rating and the fixed reference versions
    cost.py       6.9  gate cost arithmetic
    summary.py    6.7  the plateau summary and its required contents
  Part B (the model side)
    model_api.py  the only door to the model: Phase 5's full model (FullNet) and its Rust-encoded inputs
    versions.py   6.4  stored versions: metadata, atomic save, load with mismatch refusal, optimiser state beside it
    golden.py     6.4  the committed golden fixture (tests/phase6/fixtures/)
    mix.py        6.5  the 80/20 opponent mix, struggle weighting, frozen opponents, who samples how
    guard.py      6.12 the not-a-number guard and the checkpoint writer that never writes a bad value
    purity.py     6.6, 6.13  what may enter training data
    play.py       6.1, 6.3, 6.6  scheduled games on the real engine, counted by 5.12's one-forward-pass counter
    trainer5.py   the league's trainer on Phase 5's real self-play (actor + learner process, FastPPOTrainer)
  Part C (Sonnet: formatting)
    report.py     6.14 the weekly report
  After the parts
    loop.py       6.8  the league loop (training, checks, promotions, rollback, rating, reports)
    vespasian/verify/phase6.py   `python -m vespasian.verify phase-6`
"""
