'use strict';
// Showdown's Champions random-doubles generator as it was on 2026-12-10 (commit 24c80ee), kept in this repository.
//
// V1 learned on this generator's teams, and the benchmark a new model has to pass is played with "V1's own teams"
// (models/md-v2.json benchmark.teams "full"). Showdown keeps rewriting its random sets: between 24c80ee and 54ec6f0 it
// changed roles, moves and items (Choice Band and Choice Specs, for example). Taken from the installed Showdown, V1's
// teams would change with every update, and results before and after it could not be compared. So everything here that
// wants these teams asks this file, never Teams.getGenerator. V2's training teams do not come from it.
//
//   randomDoubles(seed) -> a generator: getTeam() gives the team Showdown's own did on that commit for that seed
//                          (engine/test/showdown_sets.test.js holds it to teams made there)
//   GENERATOR_FORMAT

const {Dex} = require('pokemon-showdown');
const Generator = require('./random-sets-2026-12-10/champions_teams').default;

const GENERATOR_FORMAT = 'gen9championsrandomdoublesbattle';

const randomDoubles = seed => new Generator(Dex.formats.get(GENERATOR_FORMAT), seed);

module.exports = {randomDoubles, GENERATOR_FORMAT};
