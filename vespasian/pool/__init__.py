"""The pool list (check 1.9) and the compact stats table kept after Phase 1's cleanup.

    stats.py    the pinned Smogon stats: Phase 0's checksum list, download, checksum check (1.9a)
    frozen.py   Phase 0's frozen pool list, read from docs/phase-0-decision-report.md (1.9d)
    forms.py    Showdown's own form data, through engine/tools/species_forms.js
    rule_a.py   pool script A: ranks from the usage summary tables (1.9b)
    rule_b.py   pool script B: ranks from the detailed "chaos" files, written separately from A (1.9b)
    check.py    the C13 rule check on a built list (1.9c)
    table.py    the compact stats table (data/stats-table.json.gz) and its check (cleanup exception)
    run.py      checks 1.9a-d and the table check on the real data, in order (for `verify phase-1`)
The max-damage bot's assumed spread is read from the table by engine/src/spreads.js (Node side).
"""
