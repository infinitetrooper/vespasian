'use strict';
// Phase 1 team source: Showdown's own Champions random-doubles generator, unchanged, with teams
// passed through the Reg M-D validator; the battle gets the validator's output (B2 engine note).

const test = require('node:test');
const assert = require('node:assert/strict');
const {Teams, TeamValidator, FORMAT} = require('./helpers/showdown');

test('team source: 30 teams, each 6 sets, each re-validates with 0 problems under Reg M-D', () => {
	const {TeamSource} = require('../src/teams');
	const src = new TeamSource({seed: 3});
	const v = TeamValidator.get(FORMAT);
	for (let i = 0; i < 30; i++) {
		const team = src.next();
		assert.equal(team.length, 6);
		const problems = v.validateTeam(JSON.parse(JSON.stringify(team)));
		assert.ok(!problems || problems.length === 0, `team ${i}: ${problems && problems.join('; ')}`);
		for (const set of team) assert.equal(set.level, 50, 'validator output (Adjust Level 50) is what the battle gets');
	}
	assert.ok(src.stats.teamsBuilt >= 30);
	assert.ok(Number.isInteger(src.stats.teamsRejected));
});

test('team source: same seed gives the same teams; different seeds differ', () => {
	const {TeamSource} = require('../src/teams');
	const a = new TeamSource({seed: 9});
	const b = new TeamSource({seed: 9});
	const c = new TeamSource({seed: 10});
	const pa = [a.next(), a.next()].map(t => Teams.pack(t));
	const pb = [b.next(), b.next()].map(t => Teams.pack(t));
	const pc = [c.next(), c.next()].map(t => Teams.pack(t));
	assert.deepEqual(pa, pb);
	assert.notDeepEqual(pa, pc);
});

test('team source: sets come from the Champions random-doubles generator; Species Clause holds', () => {
	const {TeamSource, GENERATOR_FORMAT} = require('../src/teams');
	assert.equal(GENERATOR_FORMAT, 'gen9championsrandomdoublesbattle');
	const src = new TeamSource({seed: 4});
	for (let i = 0; i < 10; i++) {
		const team = src.next();
		const species = new Set(team.map(s => s.species));
		assert.equal(species.size, 6, 'Species Clause');
	}
});
