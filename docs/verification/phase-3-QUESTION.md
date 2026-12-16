# Phase 3 question: check 3.13c and random draws other than the damage roll

Date: 2026-12-16. Build unit U13 (the `verify phase-3` command and the formal runs).
Phase 3 is paused at this point. Its work in progress is kept on the local branch
`wip/phase-3`, nothing has been pushed.

## What check 3.13c is

The calculator is checked against Showdown's own damage code. To get Showdown's
answer, a test-only helper (the "reference", `engine/src/reference/damage.js`)
takes a copy of the battle and makes Showdown compute the damage 32 times: each
of the 16 damage rolls, with and without a critical hit. To do that it has to
take over Showdown's random numbers.

Check 3.13c (plan, Phase 3) makes sure this helper can be trusted. In the plan's
words, the reference "forces only the damage roll and the critical hit and
nothing else", and leaves the live battle and its random-number state
unchanged, over 10,000 checks. If the reference controlled any other random
number, it could report a value Showdown would not have produced, and every
later comparison would rest on it.

The current rule (decisions.md row "Phase 3 3.13c: Showdown's tie shuffles in the
reference", which the workflow decided and flagged for you) allows one more
kind of draw: when Showdown breaks a tie between two effects by shuffling, the
reference runs every order and requires all of them to give identical
results. Every other random draw on the copy fails the check. That row names
Fickle Beam as a failure.

## What happened

Two other kinds of random draw appear in ordinary games, so the formal run
(10,000 checks, about 180 games) will fail under the current rule:

1. **Fickle Beam.** This move has a 30% chance of doubling its power, and
   Showdown draws that chance inside its damage code. Hydrapple carries it in 13
   of the 1,000 teams the check uses. On development seed 1500, 5 of 300 checks
   failed for this reason. Over about 180 games a failure is close to certain.
   The two outcomes really do give different damage (power 80 versus 160).
2. **A hit into a Substitute** (in Reg M-D made by Shed Tail). While preparing
   the hit, Showdown works out how much damage the Substitute itself takes,
   which draws its own damage roll and critical hit before the reference takes
   over. On development seed 1595, 4 of 3,000 checks did this
   (`runs/phase-3/dev/u13/ref-1595-walk.json`; U-turn, Fake Out, Foul Play and
   Body Press into a Substitute). About 13 are expected in 10,000. These draws
   only change the Substitute's own remaining HP. In the 4 cases seen they did
   not change the 32 values, but in rare cases (a resist berry or Disguise
   behind a Substitute that the hit breaks) they can.

Nothing the model sees depends on these draws. The calculator already answers
"not computed" (with the cause written down) for Fickle Beam (decisions.md row
"Phase 3 Fickle Beam (U8, [C12])") and for the Substitute cases whose value can
change (rows "Phase 3 moves 'not computed' causes" and "Phase 3 merge full
check: Substitute broken by its own hit"). These count toward the 1% cap on
"not computed" (check 3.12).

Other development runs passed 3.13c (seed 1503: 300 of 300, 33 tie cases, all
orders identical) because no such draw happened to come up.

## Options

**A (recommended): extend "try every order" to every other random draw.** On
the copy, each such draw is answered with every value it can take, each on a
fresh copy, the same way the tie rule works today and the way U11's reference
already handles 3.16c. A check passes if every outcome gives exactly the same
answer (the draw is proven not to matter). If the outcomes differ, the check
passes only when the calculator answers "not computed" for that case, with its
cause; that case is counted under 3.12's 1% cap like every other "not
computed". A computed calculator answer in such a case stays a failure.
- The Substitute cases seen so far would pass by proof (all outcomes equal).
- Fickle Beam would pass only as a listed "not computed" case.
- The live battle still must stay byte-identical, the independent cross-check
  stays, and no draw is ever left to chance. Nothing already checked is
  removed.
- Cost: small. The walk already exists for ties; Fickle Beam has 2 outcomes,
  the Substitute cases a bounded number per value.

**B: keep the current rule.** 3.13c then fails in every formal run, so Phase 3
can never pass. This is not a real way forward.

**C: leave such cases out of 3.13c's count.** This loosens a check, which the
plan forbids. Not recommended.

## Why I am asking instead of deciding

Option A is the only workable choice, but it is not a pure tightening like the
tie rule was. For the Substitute it is: every outcome is tried and must agree.
For Fickle Beam the outcomes do not agree, so A lets 3.13c pass a case that it
reads as "the value is genuinely random, and the calculator correctly declined
to answer". That is a different reading of the plan's words "forces only the
damage roll and the critical hit and nothing else", on the check that guards
the build's top priority (damage correctness). It also changes a rule the
workflow already flagged for you. The plan names "an exact check that can't
reach 0 mismatches" as a case to stop and ask, so this is your call.

## Question

Which option should the build use for 3.13c: A (try every value of every other
random draw; pass on identical outcomes, or on a listed "not computed" answer
when the outcomes differ), B, or C? If A, should Fickle Beam's "not computed"
pass count inside 3.13c's 10,000 (my recommendation, it is still a check that
ran in full), or should those checks also be shown as a separate line in the
report?
