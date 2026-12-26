'use strict';
// node showdown-live/src/lend_team.js --seed N
// Prints one legal team as Showdown's import text, from the generator the bot's own teams come from in a local game
// (every Pokémon in it is one the model trained with). For a person who has no team at hand. No connection to anything.

const {Teams} = require('pokemon-showdown');
const {teamFromSeed} = require('../../engine/src/teamgen');

const i = process.argv.indexOf('--seed');
process.stdout.write(Teams.export(teamFromSeed(+process.argv[i + 1]).team).trim() + '\n');
