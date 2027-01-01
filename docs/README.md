# Documentation

New to the project? See [How Vespasian teaches itself Pokémon](https://claude.ai/artifact/BEyfQvV4wyfru9cL1BhqDs) first.

| Read this | For |
| --- | --- |
| [setup.md](setup.md) | Installing it, and fixing problems |
| [play.md](play.md) | Playing against it on your computer or on Pokémon Showdown, and running the bot |
| [goal.md](goal.md) | What the project is trying to do |
| [architecture.md](architecture.md) | How the parts work |
| [learn-rl/index.html](learn-rl/index.html) | An interactive course on self-play. Download it and open it in a browser. |
| [team-builder.md](team-builder.md) | Finding strong teams with a trained model |
| [architecture.md, "What MD V3 changes"](architecture.md#what-md-v3-changes) | How the code that trains MD V3 differs from MD V2's |
| [../sim/README.md](../sim/README.md) | The Rust battle engine for V3: what it is, its tests, and moving it to another Showdown |
| [realistic-teams.md](realistic-teams.md) | Making the training teams of MD V2 and MD V3 from public replays and usage statistics |
| [v2-runbook.md](v2-runbook.md) | Making a model step by step: MD V2, and [MD V3](v2-runbook.md#launching-v3) with its later changes |
| [battles.md](battles.md) | MD V3's games in Rust: how to use them, how they were checked, and their speed |
| [inputs.md](inputs.md) | How MD V3's input rows are made from what a player sees, and how that was checked |
| [chooser.md](chooser.md) | How MD V3 chooses its training moves on the processor, in Rust |
| [scoring.md](scoring.md) | Giving every trial model of MD V3 the same scores |
| [look-ahead.md](look-ahead.md) | Letting a model think 1 to 3 turns ahead: settings, commands, costs |
| [look-ahead-bot.md](look-ahead-bot.md) | V8 with look-ahead on Showdown: how to start it, and how its rating is judged |
| [release/model-card.md](release/model-card.md) | The draft page for the released model |
| [release/mac-checklist.md](release/mac-checklist.md) | What to test on the training Mac before a release |

## The build record

These were written while the project was built, mostly by AI agents working with its author. They are kept as they were, so some parts describe plans that later changed, and speeds are in the unit they were measured in, mostly decisions per second. Everywhere else speed means [average games learned per second](architecture.md#throughput).

| Read this | For |
| --- | --- |
| [decisions.md](decisions.md) | Every decision and its reason. Very long: search it. |
| [implementation-plan.md](implementation-plan.md) | The build plan and its checks |
| [v2-plan.md](v2-plan.md) | The plan for MD V2. [verification/v2/report.md](verification/v2/report.md) says what was tested. |
| [think-ahead-plan.md](think-ahead-plan.md) | The plan for looking ahead. [verification/look-ahead/](verification/look-ahead/) says what was tested. |
| [phase-0-decision-report.md](phase-0-decision-report.md) | The first measurements |
| [verification/](verification/) | A test report for each phase |
| [research/](research/) | Notes on other bots, the Showdown ladder and speed |
