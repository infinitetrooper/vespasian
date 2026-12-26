# Side quizzes: tried for 20 minutes, not kept

Research note, 2026-12-27. **Nothing described here is in the code.** It was built, tried once on the Mac, and taken out again at the owner's request, so that the code holds only what a run uses. The code is in the history: pull request 22 (merge commit `72144d8`), and its removal right after.

## The idea

V1 learns from one answer per game, win or loss, plus a guess at the opponent's move. The simulator knows much more. A side quiz asks the model for some of that at every decision and marks the answer when the game is over. The reward stays win or loss, and a quiz never picks a move. Go's KataGo gained most from targets of this kind ([paper](https://arxiv.org/abs/1902.10565)), and Stratego's Ataraxos trains a guess of the hidden pieces ([paper](https://arxiv.org/abs/2511.07312)).

Three quizzes were built, each with weight 0.1, the same as guessing the opponent's move:

| Quiz | What it asked |
| --- | --- |
| This turn | HP each Pokémon loses this turn in bands, which field position moves first, whether weather, terrain, Trick Room, or a Tailwind changes |
| Rest of the game | Per Pokémon: faints within 3 turns, faints before the end. The final margin and the turns left |
| What is hidden | Which unseen Pokémon the opponent brought, and each opponent Pokémon's true Speed in 5 bands |

## The trial

Four arms from the same fresh weights, V1's settings, pool, and open sheets, 20 minutes each on the Mac with the Showdown bot playing beside them. Then each quiz arm played 1,000 games against the arm without a quiz. Fixed beforehand: a quiz passes at 53% or more with the 95% range above 50%.

| Arm | Updates | Decisions a second | Value loss | Against no quiz (95%) |
| --- | --- | --- | --- | --- |
| No quiz | 54 | 426.9 | 0.1214 | |
| This turn | 51 | 402.9 | 0.1205 | 43.3% (40.3 to 46.4) |
| Rest of the game | 53 | 415.3 | 0.1151 | 45.4% (42.3 to 48.5) |
| What is hidden | 51 | 401.6 | 0.1008 | 46.7% (43.6 to 49.8) |

**No quiz passed.** The model did learn the quizzes. In the last update, with the score of always giving the commonest answer in brackets: who moves first 42.3% (25.3), faints before the end 75.0% (53.6), final margin 40.6% (21.2), turns left 53.1% (35.2), brought 70.6% (51.2), Speed band 55.4% (32.7). Field changes taught nothing: 95.5% (95.5).

## What it does and does not show

- It shows that these quizzes give no quick gain in the first 50 updates, and cost 3 to 6% of speed.
- It does not show what they do over days. Each arm trained once, the arm without a quiz ran first on a cooler Mac and got 2 to 6% more updates, and no arm was repeated to measure how far two equal runs differ.
- A hint, not a finding: in the first update the quiz arms' policy moved about half as far as the plain arm's at the same learning rate (KL 0.016 against 0.031). The quizzes share the gradient-norm clip with the policy, so early on they may take step size from it.

## If it is tried again

A smaller weight (about 0.02) or a separate gradient clip for the quizzes, hours and not minutes per arm, the plain arm run twice, and V2's closed sheets for the hidden quiz, since that is where guessing hidden things should pay.
