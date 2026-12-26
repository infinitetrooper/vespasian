'use strict';
// V1's team generator stays the one it trained on (engine/src/teamgen/showdown_sets.js). The checksums were made with
// Showdown 24c80ee's own Teams.getGenerator, before the update to 54ec6f0.
const test = require('node:test');
const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const {Teams} = require('pokemon-showdown');
const {seedString} = require('../src/teams');
const {randomDoubles, GENERATOR_FORMAT} = require('../src/teamgen/showdown_sets');

const teams = make => {
	const h = createHash('sha256');
	for (let i = 0; i < 500; i++) h.update(JSON.stringify(make(seedString(i * 7919 + 1)).getTeam()));
	return h.digest('hex');
};
const RANDOM = 'c0dfec5a5e04a6b1be8006a6a32fb776574d0ef55bdb2962bff807faddda0136';
const FULL = 'b2931337ef1e9d527137da86cbae10542a48defb1d3c7d871fa4e022ac5e0e2c';

test('500 random-doubles teams are the ones Showdown 24c80ee made', () => {
	assert.equal(teams(randomDoubles), RANDOM);
});

test("the installed Showdown's own generator makes others, which is why this one is kept", () => {
	assert.notEqual(teams(seed => Teams.getGenerator(GENERATOR_FORMAT, seed)), RANDOM);
});

test("300 teams of V1's training and benchmark generator are the ones made before the update", () => {
	const {TeamGenerator} = require('../src/teamgen');
	const gen = new TeamGenerator({seed: 77});
	const h = createHash('sha256');
	for (let i = 0; i < 300; i++) h.update(JSON.stringify(gen.next().team));
	assert.equal(h.digest('hex'), FULL);
});

test('nothing in the engine takes teams from the installed generator', () => {
	const {spawnSync} = require('node:child_process');
	const root = require('node:path').resolve(__dirname, '../..');
	const p = spawnSync('git', ['grep', '-lF', 'getGenerator(', '--', 'engine/src', 'engine/tools', 'showdown-live', 'vespasian'], {cwd: root, encoding: 'utf8'});
	assert.ok(p.status === 0 || p.status === 1, p.stderr); // 1: no file has it
	assert.equal(p.stdout, '');
});
