'use strict';
// engine/src/stepcount.js (check 5.12b/c; decisions.md "Phase 5 B: what an engine step is"): the shared counter of
// engine steps (Battle commitChoices calls) and battle copies used by the worker's countSteps and by the replay counter.
//   - a game played with the engine's Game takes as many steps as the same choices replayed from its record
//     (engine/src/replay.js), and neither makes a battle other than its own (copies 0);
//   - the counter is not blind: a toJSON call, a fromJSON copy and a second Battle are counted as copies, and a copied
//     battle stepped forward counts its steps.

const test = require('node:test');
const assert = require('node:assert/strict');

test('steps of a played game equal the steps of its replay; no copies', () => {
	const sc = require('../src/stepcount');
	sc.install();
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const {RandomBot} = require('../src/bots/random');
	const {decide} = require('../src/decide');
	const {replay} = require('../src/replay');
	const src = new TeamSource({seed: 51307});
	let before = sc.snapshot();
	const g = new Game({gameId: 'sc', seed: 51307, teams: {p1: src.next(), p2: src.next()}});
	const bots = {p1: new RandomBot({seed: 1}), p2: new RandomBot({seed: 2})};
	while (!g.ended) for (const s of g.waiting()) decide(g, s, bots[s]);
	const played = sc.since(before);
	assert.ok(played.steps > 0);
	assert.equal(played.constructed, 1);
	assert.equal(played.copies, 0);
	before = sc.snapshot();
	const r = replay(g.record());
	const again = sc.since(before);
	assert.ok(r.outcomesMatch);
	assert.equal(again.steps, played.steps);
	assert.equal(again.copies, 0);
});

test('copies and the steps of a copied battle are counted', () => {
	const sc = require('../src/stepcount');
	sc.install();
	const {Battle} = require('pokemon-showdown/dist/sim/battle');
	const {Game} = require('../src/game');
	const {TeamSource} = require('../src/teams');
	const src = new TeamSource({seed: 51308});
	const before = sc.snapshot();
	const g = new Game({gameId: 'cp', seed: 51308, teams: {p1: src.next(), p2: src.next()}});
	const copy = Battle.fromJSON(g.battle.toJSON()); // a look-ahead style copy
	const d = sc.since(before);
	assert.equal(d.constructed, 2);
	assert.equal(d.copies, 3); // the second battle, the fromJSON and the toJSON
	const s0 = sc.counts.steps;
	copy.makeChoices('default', 'default'); // team preview on the copy
	assert.ok(sc.counts.steps > s0);
});
