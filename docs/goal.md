# Vespasian: what we're building

## The goal

Build a **VGC doubles battle AI** that, given your team and an opponent's team, tells you what to do to give yourself the best chance of winning:

- which 4 to bring and which 2 to lead (team preview)
- what each of your two active Pokémon should do every turn: which move, which target, when to switch, when to Mega Evolve (the only battle mechanic in Champions Reg M-C and M-D)

It should show a **win chance** with its recommendations, so you can see how much each option matters. *(Narrowed 2026-12-14, decision C8: the first run shows one win chance for the position plus the model's odds for each option, not a separate win chance per option.)*

## How it gets good

It teaches itself by playing. There's no human game data and no hand-written strategy:

1. **I0** (iteration 0) is random.
2. The model plays VGC doubles against itself and past versions, millions of times, by the rules of the Pokémon Showdown battle simulator (MD V3 plays them on a Rust copy of it). There's no UI; it's pure computation.
3. Every move is graded by how much it changed the model's own predicted win chance (reinforcement learning, self-play).
4. Every so often a snapshot is tested. It becomes the next iteration (**I1, I2, I3…**; V1's run calls them V1, V2, V3) only if it beats the current best and doesn't badly lose to any older one.
5. This repeats until improvement plateaus.

## Constraints

- **Everything runs locally** on one Mac: Apple M1, 4 performance + 4 efficiency cores, 16 GB RAM. No cloud training.
- The Mac is dedicated to this and can train around the clock.
- Model size, simulator speed and training method are all chosen to fit that machine.

## What success looks like

- **During training:** each new iteration clears the gate, and win rates against two fixed yardsticks (a random bot and a max-damage bot) keep rising. The first run ends when it plateaus.
- **For you:** you can save your own team, play against a random team controlled by the model, and feel it play sensibly. One command puts the model on Pokémon Showdown as a bot: you challenge it there, and it plays rated games, one game at a time (decided 2026-12-24; before that a local Showdown was planned, 2026-12-15).
- **Later:** a tool you use during real matches. This is deliberately deferred and not part of the first training run.

## Scope of the first training run

This was MD V1. MD V2 and MD V3 go further: all 289 legal Pokémon of Regulation M-D, and half of the games with closed team sheets. What each changed is in [architecture.md](architecture.md#what-md-v2-changes-user-decisions-2026-12-24).

| In scope | Later / out of scope |
|---|---|
| Pokémon Champions regulation (the Showdown format with the most data) | Other formats |
| Top ~100 Pokémon by usage | The full legal list |
| Open team sheets | Closed team sheets (planned as a possible later training run) |
| Single games (Bo1) | Best-of-3 sets |
| Playing the model on a local Showdown; the same bot on the real Showdown ladder when you start it | The in-match recommendation tool |

The model's input was designed so that closed team sheets could be added later (see [architecture.md](architecture.md)). MD V2 added them.

## Related docs
- [decisions.md](decisions.md): every decision and setting we've agreed on
- [architecture.md](architecture.md): how it's built
- [learn-rl/index.html](learn-rl/index.html): interactive beginner course on how self-play training works
