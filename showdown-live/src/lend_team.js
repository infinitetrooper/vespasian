'use strict';
// node showdown-live/src/lend_team.js --seed N
// Prints one legal team as Showdown's import text, from the generator the bot's own teams come from in a local game
// (every Pokémon in it is one the model trained with): one built after a real team's plan, not a random one. For a person who has no team at hand. No connection to anything.

const {Teams} = require('pokemon-showdown');
const {teamFromSeed, derive} = require('../../engine/src/teamgen');

const i = process.argv.indexOf('--seed');
const seed = +process.argv[i + 1];
let t, n = 0;
do t = teamFromSeed(derive(seed, n++)); while (t.source !== 'archetype' && n < 100);
process.stdout.write(Teams.export(t.team).trim() + '\n');
