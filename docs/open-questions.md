# Open questions for the user

Things the build will need from you. Each says when it blocks. Answers go into [decisions.md](decisions.md), and this file is emptied.

## 1. Check 4.5 (team variety). Blocks Phase 4

Check 4.5 requires (i) at least 99% of 100,000 generated teams to be distinct, and (ii) teammates to pair more often than chance (p < 0.01). It was written for the stats-based team sampler, which your C15 answer replaced. Your C18 answer didn't cover it, and under C15 it will most likely fail:
- 30% of teams come from 100 fixed archetype teams with only the spreads re-drawn, so at most about 70% can be distinct unless spreads count;
- Showdown's random generator doesn't use the teammate table, so the affinity half will probably fail.

Options (the plan, Phase 4 row 4.5, lists the same):
- **(a)** Count spreads towards "distinct", and make the teammate half report-only.
- **(b)** Apply "99% distinct" to the random part only, and make the teammate half report-only.
- **(c)** Drop 4.5. Check 4.3 (rewritten under C18) still covers pool, spreads, validator, 70/30 split and the archetype file.

Recommendation: **(b)**. It still catches a broken random generator, and doesn't test for something C15 deliberately removed.

## 2. Workflow readings to confirm. Never blocks

Where a decision's wording left a number open, the plan picked one and logged it. See [implementation-plan.md](implementation-plan.md), section "Workflow readings of a decision". The main ones:
- opponent-prediction loss weight 0.1;
- names hidden in 25% of training games;
- rating reference versions V0, V5 and V15, with 1,000 games each;
- the 70/30 split drawn per team, not per game;
- reduced-pool proofs use the random part only when fewer than 10 archetype teams fit;
- the "prediction harms learning" trigger at 50% of the shared-layer gradient.

Overrule any of them at any time.
