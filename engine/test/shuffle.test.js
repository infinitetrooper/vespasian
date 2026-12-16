'use strict';
// Check 4.26a (track E2): team slot order and move order are shuffled each game, and all orders occur over 10,000
// games. Written before the code. The shuffle moves from engine/src/worker.js into engine/src/shuffle.js unchanged
// (decisions.md, "Phase 4 shuffle function (4.26)"):
//   shuffleTeam(packed, rng) -> packed     the team's order and each set's move order shuffled (Rng from rng.js)
//   gameShuffle({p1, p2}, gameSeed) -> {p1, p2}   what the worker does for a game with shuffle on: one Rng seeded
//                                          ((gameSeed >>> 0) ^ 0x2545f491) >>> 0, p1's team then p2's

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {Teams} = require('pokemon-showdown');

function team() {
	const {TeamSource} = require('../src/teams');
	return Teams.pack(new TeamSource({seed: 4260}).next());
}

test('4.26a: over 10,000 game seeds every one of the 720 team orders and the 24 move orders occurs', () => {
	const {gameShuffle} = require('../src/shuffle');
	const packed = team();
	const base = Teams.unpack(packed);
	const names = base.map(s => s.species);
	const teamOrders = new Set();
	const moveOrders = base.map(() => new Set());
	for (let seed = 0; seed < 10000; seed++) {
		const out = Teams.unpack(gameShuffle({p1: packed, p2: packed}, 4_260_000 + seed).p1);
		teamOrders.add(out.map(s => s.species).join('|'));
		for (const s of out) {
			const i = names.indexOf(s.species);
			if (base[i].moves.length === 4) moveOrders[i].add(s.moves.join('|'));
		}
	}
	assert.equal(teamOrders.size, 720);
	for (let i = 0; i < base.length; i++) {
		if (base[i].moves.length === 4) assert.equal(moveOrders[i].size, 24, names[i]);
	}
});

test('the shuffle is a permutation and is the same for the same seed', () => {
	const {gameShuffle} = require('../src/shuffle');
	const packed = team();
	const key = s => [s.species, s.item, s.ability, [...s.moves].sort().join(',')].join('/');
	const base = Teams.unpack(packed).map(key).sort();
	for (let seed = 0; seed < 50; seed++) {
		const a = gameShuffle({p1: packed, p2: packed}, seed);
		assert.deepEqual(a, gameShuffle({p1: packed, p2: packed}, seed));
		assert.deepEqual(Teams.unpack(a.p1).map(key).sort(), base);
		assert.deepEqual(Teams.unpack(a.p2).map(key).sort(), base);
	}
});

test('the worker uses this shuffle (no copy of its own)', () => {
	const src = fs.readFileSync(path.join(__dirname, '../src/worker.js'), 'utf8');
	assert.match(src, /require\('\.\/shuffle'\)/);
	assert.doesNotMatch(src, /function shuffleTeam\b/);
});
