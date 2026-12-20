'use strict';
// U13 (3.14b): the differential generator's row focus (engine/src/calc/gen/differential.js drawRowFocus). The rows
// the weighted draw never or almost never made active (dev seed 1599, 30,000 situations: Detect, Ally Switch,
// Clangorous Soul, Destiny Bond, Growth, Healing Wish, Revival Blessing and Shed Tail 0 times; Heavy Metal 3 and
// Light Metal 4, about 500 and 700 at the formal 5,000,000 against 3.14b's 2,000) are drawn on purpose in about 3%
// of non-plain damage situations, and their situations are compared exactly like every other.

const test = require('node:test');
const assert = require('node:assert/strict');

const diff = () => require('../src/calc/gen/differential');

test('3.14b row focus: the focus list is built by rule and holds the rows the weighted draw missed', () => {
	const P = diff().pools();
	const keys = P.rowFocus.list.map(x => `${x.kind}:${x.id}`);
	for (const id of ['allyswitch', 'clangoroussoul', 'destinybond', 'detect', 'growth', 'healingwish', 'revivalblessing', 'shedtail']) {
		assert.ok(keys.includes(`selfMove:${id}`), `${id} in the row focus`);
	}
	assert.ok(keys.includes('weight:heavymetal') && keys.includes('weight:lightmetal'));
	assert.deepEqual(P.rowFocus.weightMoves, ['lowkick', 'grassknot', 'heavyslam', 'heatcrash']);
	// the rows of speed or order only are listed for 3.14b's speed-mode count
	for (const k of ['condition:par', 'item:quickclaw', 'ability:prankster', 'move:tailwind', 'move:trickroom']) {
		assert.ok(P.speedOnlyRows.includes(k), k);
	}
	assert.ok(!P.speedOnlyRows.includes('item:ironball'), 'Iron Ball also changes damage (grounding)');
});

test('3.14b row focus: drawn from its own stream, in about 3% of draws, never in plain draws, asked as the scenarios ask', () => {
	const d = diff();
	let focus = 0;
	const n = 400;
	for (let i = 0; i < n; i++) {
		const s = d.makeSituation({seed: 1597, index: i});
		if (!s.features.rowFocus) continue;
		focus++;
		const P = d.pools();
		const self = P.rowFocus.selfMoves.includes(s.move);
		assert.ok(self || P.rowFocus.weightMoves.includes(s.move), s.move);
		if (self) {
			const ally = `${s.attacker.slice(0, 2)}${s.attacker[2] === 'a' ? 'b' : 'a'}`;
			assert.equal(s.target, s.move === 'helpinghand' ? ally : s.attacker);
		} else {
			const steps = s.setup.steps.filter(st => st.op === 'ability' && [s.attacker, s.target].includes(st.slot));
			assert.ok(steps.some(st => ['Heavy Metal', 'Light Metal'].includes(st.ability)), JSON.stringify(s.setup.steps));
		}
	}
	assert.ok(focus >= 3 && focus <= 30, `row focus in ${focus} of ${n}`);
	for (let i = 0; i < 60; i++) assert.equal(d.makeSituation({seed: 1597, index: i, plain: true}).features.rowFocus, 0);
});

test('3.14b row focus: focus situations are compared exactly and make their row active', () => {
	const d = diff();
	const found = [];
	for (let i = 0; i < 400 && found.length < 6; i++) {
		const s = d.makeSituation({seed: 1597, index: i});
		if (s.features.rowFocus) found.push(i);
	}
	assert.ok(found.length >= 3);
	for (const index of found) {
		const r = d.run({n: 1, seed: 1597, start: index});
		assert.equal(r.mismatches, 0, `index ${index}`);
		assert.equal(r.errors + r.uncounted, 0, `index ${index}`);
		assert.equal(r.dimensions.rowFocus, 1);
		const s = d.makeSituation({seed: 1597, index});
		if (d.pools().rowFocus.selfMoves.includes(s.move)) assert.ok(r.perHandler[`move:${s.move}`] >= 1, `move:${s.move} active`);
	}
});

test('U13 generator: a Mega holder is the form the Mega Evolves from, always a Reg M-D species (dev seed 1500, speed index 511)', () => {
	const d = diff();
	const {Dex} = require('pokemon-showdown');
	const D = Dex.mod('champions');
	for (const m of d.pools().megas) {
		assert.ok(!D.species.get(m.base).isNonstandard, `${m.mega} held by ${m.base}`);
		assert.equal(D.species.get(m.mega).changesFrom || D.species.get(m.mega).baseSpecies, m.base);
	}
	assert.equal(d.pools().megas.find(m => m.mega === 'Floette-Mega').base, 'Floette-Eternal');
	// the situation that held a 'Floette' (not in Reg M-D) and made 3.16a's bucket Speeds fail with an error
	const r = d.run({n: 1, seed: 1500, start: 511, mode: 'speed', allGuesses: 1});
	assert.equal(r.errors + r.uncounted, 0, JSON.stringify(r.examples));
	assert.equal(r.mismatches, 0);
});
