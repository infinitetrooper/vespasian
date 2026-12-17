'use strict';
// engine/tools/steps5.js (check 5.12b/c's replay side): a replayed game takes exactly the steps the live game took, and
// a planted look-ahead (a battle copied and stepped forward) is counted, so the counters are not blind.

const test = require('node:test');
const assert = require('node:assert/strict');
const {Teams} = require('pokemon-showdown');
const {installCounters, countsBetween, replayOne} = require('../tools/steps5');
const {Game} = require('../src/game');
const {TeamGenerator} = require('../src/teamgen');

const SEED = 51205;

function play(k, gen, c, lookAhead) {
	const before = {...c};
	const g = new Game({gameId: `s${k}`, seed: SEED + k, teams: {p1: Teams.pack(gen.next().team), p2: Teams.pack(gen.next().team)}});
	let i = 0;
	while (!g.ended && i < 5000) {
		for (const s of g.waiting()) {
			if (lookAhead && i === 3) {
				const B = g.battle.constructor;
				const copy = B.fromJSON(JSON.stringify(g.battle.toJSON()));
				copy.makeChoices('default', 'default');
			}
			const l = g.legal(s).actions;
			g.choose(s, l[(i * 7 + k) % l.length].choice);
			i++;
		}
	}
	return {live: countsBetween(before, {...c}), record: g.record()};
}

test('5.12b: replayed steps equal the live game, no copies', () => {
	const c = installCounters();
	const gen = new TeamGenerator({seed: SEED});
	for (let k = 0; k < 2; k++) {
		const {live, record} = play(k, gen, c, false);
		assert.equal(live.copies, 0);
		assert.ok(live.steps > 0);
		const r = replayOne(record);
		assert.ok(r.outcomesMatch);
		assert.equal(r.steps, live.steps);
		assert.equal(r.copies, 0);
	}
});

test('5.12c negative control: a copied battle stepped forward is counted', () => {
	const c = installCounters();
	const gen = new TeamGenerator({seed: SEED + 1});
	const {live, record} = play(7, gen, c, true);
	assert.ok(live.copies >= 2, JSON.stringify(live)); // toJSON + the fromJSON construction
	assert.ok(live.makeChoices >= 1);
	const r = replayOne(record);
	assert.ok(r.outcomesMatch);
	assert.ok(live.steps > r.steps, `live ${live.steps} replay ${r.steps}`);
});
