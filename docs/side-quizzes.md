# Side quizzes

A side quiz is an extra question the model answers while it learns. The idea is that a model which can say what will happen next also understands the position better.

There are three quizzes. **All of them are off by default.** They were built for a trial. Whether a real run uses one is your decision.

The model still learns to win: the reward is win or loss, as before. A quiz never picks a move. The part of the model that answers the quizzes stays in the learner. The model that plays does not have it.

## What each quiz asks

| Quiz | Question | Answers |
| --- | --- | --- |
| `turn` | How much HP does each Pokémon lose this turn? | None, up to 25%, up to 50%, more than 50%, or it faints |
| `turn` | Which of the 4 field positions moves first this turn? | One of the 4 |
| `turn` | Does the weather, the terrain, Trick Room, or a Tailwind change this turn? | Yes or no for each |
| `game` | Does each Pokémon faint in this turn or the 2 after it? | Yes or no |
| `game` | Does each Pokémon faint before the game ends? | Yes or no |
| `game` | How many more Pokémon do I have left than the opponent at the end? | From 4 fewer to 4 more |
| `game` | How many turns are left? | 0, 1, 2, 3 to 4, or 5 and more |
| `hidden` | Which of the Pokémon not seen yet did the opponent bring? | Yes or no for each |
| `hidden` | How fast is each of the opponent's Pokémon? | One of 5 equal bands between the slowest and fastest its species can be |

The right answers come from the rest of the same game, after it has ended. For `hidden` they come from the opponent's own view of the game, which exists because the model plays both sides.

## What it leaves out

An answer that cannot be known is left out. It is never guessed. These are left out too, because there is nothing to learn from them:

- Pokémon that have fainted already, and your own that stayed at home.
- HP and who moves first at team preview.
- Who moves first when you only choose a replacement: that turn has been played already.
- Whether an opponent's Pokémon was brought, once you have seen it or have seen all 4.
- HP and field changes, when the model had no choice to make at the start of the next turn. It has no view of the board then.

## What is not exact

- **The end of the game.** The model does not see the board after the last turn. All of the loser's Pokémon have fainted then, which is certain. For the winner, its last view of the game counts as the end. So a Pokémon the winner lost in the very last turn counts as alive.
- **Draws and games stopped at the turn limit** give no answers about the end of the game.
- **"This turn and the 2 after it"** counts the turn being played as the first of the 3. Team preview counts as turn 0.
- **The opponent's HP** is the percentage shown, so it can be off by about 1%.

## How to try them

The learning trial has an arm for each quiz: T, G, and H. Each one is V1's settings plus one quiz. The command and the rules are in [learn-trial.md](learn-trial.md).

## How to read the trial table

Read the verdict first. It comes from the games against arm A, and it is the only thing that says whether an arm plays better.

Under the table, each quiz arm has a line like this:

`G   game: soon 76.2% (76.4), end 70.2% (55.1), margin 9.4% (18.0), left 38.3% (35.2)`

The first number is how often the model was right in its last update. The number in brackets is what it would get by always giving the commonest answer. In this line the model learned something about `end`, and nothing about `soon`. Most Pokémon do not faint soon, so "no" is right most of the time.

| Name | Question |
| --- | --- |
| hp, first, field | HP lost, who moves first, what changes on the field |
| soon, end, margin, left | Faints in 3 turns, faints before the end, Pokémon left, turns left |
| brought, speed | Brought by the opponent, its Speed |

`updates.jsonl` in each arm's folder has the same numbers for every update, and the loss of each question. A falling loss is an earlier sign of learning than the share that is right.

## How to turn one on for a real run

Add a list to the model's settings file, for example in `models/md-v2.json`:

`"quizzes": ["game"]`

Without the list, or with an empty one, there are no quizzes. A run that has started keeps the settings it started with. Each quiz adds to the loss with a weight of 0.1, the same as guessing the opponent's move.
