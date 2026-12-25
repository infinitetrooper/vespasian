'use strict';
// Look-ahead LA2 (docs/think-ahead-plan.md section 5, LA2.3, LA2.4, LA2.6): the leak harness finds nothing on the real
// code and finds every leak put in on purpose. The formal counts are run by engine/tools/lookahead_leak.js; small here.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Teams} = require('pokemon-showdown');
const leak = require('../src/harness/lookahead_leak');

// (its own teams: how many twins with another sheet stay alike depends on who plays, and the tiny pack changes with V2)
const TEAMS = require('./fixtures/lookahead-teams.json').teams.map(t => Teams.unpack(t));

const rootOnly = [{name: 'root', of: text => text}];

test('the marks are the plan\'s', () => {
	assert.deepEqual({...leak.MARKS}, {producers: 10000, twins: 2000, shadow: 10000, shadowEqual: 0.99, restores: 200, untouched: 1000});
});

test('LA2.3 (small): twin games of every kind give the same text and the same built world', async () => {
	const r = await leak.twins({decisions: 150, seed: 21});
	assert.equal(r.different, 0, JSON.stringify(r.examples));
	for (const k of leak.KINDS) assert.ok(r.byKind[k] > 0, k);
	assert.ok(Object.values(r.laterTurns).reduce((a, b) => a + b, 0) > 50, 'most are past turn 1');
});

test('LA2.4 every planted leak is reported by both checks', async () => {
	for (const plant of Object.keys(leak.PLANTS)) {
		if (plant === 'counters') continue; // below
		const p = leak.producers({decisions: 25, seed: 3, plant, scramble: false, untouched: 0});
		assert.ok(p.different > 0, `${plant}: producer equality`);
		const t = await leak.twins({decisions: 70, seed: 3, plant, compare: rootOnly});
		assert.ok(t.different > 0, `${plant}: twins`);
	}
});

test('LA2.4 a hidden counter is caught by changing the battle under the text', () => {
	const r = leak.producers({decisions: 900, seed: 3, plant: 'counters', untouched: 0});
	assert.ok(r.different > 0 && r.scrambledBy.counters > 0, JSON.stringify(r.scrambledThings));
});

test('LA2.4 a leak in a later stage is caught there: the comparison is pluggable and may be async', async () => {
	let n = 0;
	const r = await leak.twins({decisions: 20, seed: 4, compare: [...rootOnly, {name: 'run', of: async () => String(n++)}]});
	assert.equal(r.differentBy.run, r.decisions);
	assert.equal(r.differentBy.root, undefined);
	await assert.rejects(leak.twins({decisions: 1, plant: 'nosuch'}), /unknown plant/);
});

test('LA2.6 (small): closed sheets, a battle-free player: no unrevealed item or move, twins with other sheets agree', async () => {
	const r = await leak.twins({decisions: 200, seed: 8, rules: 'closed', from: TEAMS});
	assert.deepEqual([r.different, r.revealedLeaks], [0, 0], JSON.stringify(r.examples));
	const {item, ability, move, sheet} = r.byKind;
	assert.ok(item + ability + move + sheet > 40 && r.revealedChecked === 2 * r.decisions && r.hiddenDetails > 1000);
});
